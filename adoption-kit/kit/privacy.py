"""가명처리·명단 결합·k-익명 집계.

처리 순서(보고서 한 묶음 = 같은 Report Refresh Date):
1. CSV 행을 하나씩 읽는 즉시 UPN을 키 기반 HMAC-SHA256 가명으로 바꾸고,
   UPN·표시 이름·User Id·테넌트 이름 같은 식별 열은 버린다. 원본 행은 저장하지 않는다.
2. 학교 명단(UPN→학교)도 같은 키로 가명화해 결합한다.
3. 학교·학교급·교육청 단위로 바로 집계한다. 사용자 단위 값은 디스크에 쓰지 않는다.
4. 라이선스 사용자 수가 k 미만인 학교는 숨기고(1차), 같은 학교급에서 숨긴 인원 합이
   k 미만이면 가장 작은 학교를 더 숨긴다(2차, 차감 공격 방지).
5. 활성 사용자 수가 k 미만이면 활성자 기준 값(프롬프트 수, 앱별 사용)은 저장하지 않는다.

Graph가 사용자 이름을 숨긴 보고서(기본값)는 명단과 결합할 수 없으므로 교육청 전체만 집계한다.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import shutil
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

from . import schema
from .config import KIT_ROOT

log = logging.getLogger("kit.privacy")

KEY_ENV = "ADOPTION_KIT_HMAC_KEY"
KEY_FILE_ENV = "ADOPTION_KIT_HMAC_KEY_FILE"
MIN_KEY_BYTES = 32
SCHOOL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
STORE_SCHEMA_VERSION = 1


class PrivacyError(RuntimeError):
    """개인정보 보호 규칙 위반이나 키 문제."""


# ---------------------------------------------------------------------------
# 키·가명
# ---------------------------------------------------------------------------
def load_key(required: bool) -> tuple[bytes, bool]:
    """HMAC 키를 읽는다. (키, 임시 키 여부)를 돌려준다.

    - ADOPTION_KIT_HMAC_KEY_FILE: 키 파일 경로(권장). 저장소 안이면 .secrets/ 아래만 허용.
    - ADOPTION_KIT_HMAC_KEY: 키 문자열.
    - 둘 다 없고 required=False면 이번 실행에서만 쓰는 임시 키를 만든다.
      (저장소에는 집계값만 남으므로 합성 데이터 데모에는 충분하다.)
    """
    path = os.environ.get(KEY_FILE_ENV)
    value = os.environ.get(KEY_ENV)
    if path:
        p = Path(path).expanduser().resolve()
        try:
            inside_repo = p.is_relative_to(KIT_ROOT)
        except ValueError:
            inside_repo = False
        if inside_repo and not p.is_relative_to(KIT_ROOT / ".secrets"):
            raise PrivacyError("HMAC 키 파일을 저장소 안에 두지 마세요(.secrets/ 아래 또는 저장소 밖에 두세요).")
        key = p.read_bytes().strip()
        ephemeral = False
    elif value:
        key = value.encode("utf-8")
        ephemeral = False
    elif required:
        raise PrivacyError(f"실데이터 처리에는 HMAC 키가 필요합니다. {KEY_FILE_ENV} 또는 {KEY_ENV}를 설정하세요.")
    else:
        key = secrets.token_bytes(MIN_KEY_BYTES)
        ephemeral = True
    if len(key) < MIN_KEY_BYTES:
        raise PrivacyError(f"HMAC 키는 {MIN_KEY_BYTES}바이트 이상이어야 합니다.")
    return key, ephemeral


def write_new_key(path: str | os.PathLike[str]) -> Path:
    """새 키 파일을 권한 600으로 만든다(이미 있으면 덮어쓰지 않음)."""
    p = Path(path).expanduser()
    if p.exists():
        raise PrivacyError("키 파일이 이미 있습니다. 덮어쓰지 않습니다.")
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(secrets.token_hex(32) + "\n")
    return p


class Pseudonymizer:
    """UPN → HMAC-SHA256(key, 소문자 UPN) 16진수. 키가 없으면 되돌리거나 다시 만들 수 없다."""

    def __init__(self, key: bytes):
        if len(key) < MIN_KEY_BYTES:
            raise PrivacyError(f"HMAC 키는 {MIN_KEY_BYTES}바이트 이상이어야 합니다.")
        self._key = key

    def __call__(self, upn: str) -> str:
        norm = upn.strip().casefold().encode("utf-8")
        return hmac.new(self._key, norm, hashlib.sha256).hexdigest()

    def __repr__(self) -> str:  # 키가 로그·예외에 찍히지 않게
        return "Pseudonymizer(<key hidden>)"


# ---------------------------------------------------------------------------
# CSV 읽기·분류
# ---------------------------------------------------------------------------
def iter_csv(path: Path) -> tuple[list[str], Iterator[dict[str, str]]]:
    """(헤더, 행 반복자). BOM이 있어도 읽는다."""
    fh = path.open("r", encoding="utf-8-sig", newline="")
    reader = csv.reader(fh)
    try:
        headers = [h.strip() for h in next(reader)]
    except StopIteration:
        fh.close()
        return [], iter(())

    def rows() -> Iterator[dict[str, str]]:
        with fh:
            for raw in reader:
                if raw:
                    yield dict(zip(headers, raw))

    return headers, rows()


def classify_headers(headers: Iterable[str]) -> str | None:
    """열 이름으로 보고서 종류를 판별한다(파일 이름은 보지 않는다)."""
    hs = set(headers)
    if "Copilot Chat Last Activity Date" in hs and "User Principal Name" in hs:
        return "copilot"
    if "Last Activation Date" in hs and "User Principal Name" in hs:
        return "m365app"
    if "Team Chat Message Count" in hs and "User Principal Name" in hs:
        return "teams"
    return None


def parse_date(value: str | None) -> int | None:
    """'2026-10-26' → 서수. 빈 값이면 None."""
    if not value:
        return None
    v = value.strip()[:10]
    try:
        return date.fromisoformat(v).toordinal()
    except ValueError:
        return None


def parse_int(value: str | None) -> int:
    try:
        return int(float(value)) if value not in (None, "") else 0
    except ValueError:
        return 0


def parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("yes", "true", "1", "y")


def is_concealed(upns: list[str]) -> bool:
    """UPN 열이 Graph의 숨김 값(32자리 16진수)으로 채워졌는지."""
    values = [u for u in upns if u]
    if not values:
        return False
    hidden = sum(1 for u in values if "@" not in u and schema.CONCEALED_ID_RE.match(u))
    return hidden / len(values) >= 0.9


# ---------------------------------------------------------------------------
# 명단
# ---------------------------------------------------------------------------
@dataclass
class Roster:
    user_school: dict[str, str]  # 가명 → schoolId
    schools: dict[str, dict[str, str]]  # schoolId → {name, level}
    skipped_rows: int = 0


def load_roster(path: Path, pseudo: Pseudonymizer) -> Roster:
    headers, rows = iter_csv(Path(path))
    missing = [h for h in schema.ROSTER_HEADERS if h not in headers]
    if missing:
        raise ValueError(f"명단 CSV에 필요한 열이 없습니다: {', '.join(missing)}")
    user_school: dict[str, str] = {}
    schools: dict[str, dict[str, str]] = {}
    skipped = 0
    for row in rows:
        upn = row.get("userPrincipalName", "")
        sid = row.get("schoolId", "").strip()
        level = row.get("level", "").strip().lower()
        name = row.get("schoolName", "").strip()
        if not upn or not SCHOOL_ID_RE.match(sid) or level not in schema.LEVELS or not name:
            skipped += 1
            continue
        user_school[pseudo(upn)] = sid
        schools.setdefault(sid, {"name": name, "level": level})
    if skipped:
        log.warning("명단에서 형식이 맞지 않는 행 %d개를 건너뛰었습니다.", skipped)
    return Roster(user_school=user_school, schools=schools, skipped_rows=skipped)


# ---------------------------------------------------------------------------
# 사용자 단위 중간값(메모리 안에서만)
# ---------------------------------------------------------------------------
APP_KEYS = list(schema.COPILOT_APP_COLUMNS)


@dataclass
class UserActivity:
    last_any: int | None = None
    last_app: dict[str, int | None] = field(default_factory=dict)
    prompts: dict[int, int] = field(default_factory=dict)  # 기간 일수 → 프롬프트 수
    active_days: dict[int, int] = field(default_factory=dict)  # 기간 일수 → 활성 일수
    m365_doc: dict[int, bool] = field(default_factory=dict)  # M365 보고서 기간 일수 → 문서 앱 사용
    teams_meetings: dict[int, int] = field(default_factory=dict)  # Teams 보고서 기간 일수 → 참석 회의 수


@dataclass
class ReportBatch:
    """같은 새로 고침 날짜의 보고서 묶음. 행은 가명 처리 직후 UserActivity로만 남는다."""

    refresh: int | None = None
    users: dict[str, UserActivity] = field(default_factory=dict)
    copilot_periods: set[int] = field(default_factory=set)
    copilot_has_active_days: set[int] = field(default_factory=set)
    copilot_has_prompts: set[int] = field(default_factory=set)
    m365_periods: set[int] = field(default_factory=set)
    teams_periods: set[int] = field(default_factory=set)
    concealed_votes: list[bool] = field(default_factory=list)
    other_users: dict[str, UserActivity] = field(default_factory=dict)  # Copilot 라이선스 없는 사용자(M365·Teams만)

    @property
    def concealed(self) -> bool:
        return bool(self.concealed_votes) and all(self.concealed_votes)


def _report_period(rows_peek: dict[str, str]) -> int:
    return parse_int(rows_peek.get("Report Period"))


def add_rows(batch: ReportBatch, kind: str, headers: list[str], rows: Iterable[dict[str, str]],
             pseudo: Pseudonymizer) -> int:
    """보고서 행을 배치에 더한다. 식별 열은 이 함수 밖으로 나가지 않는다. 처리한 행 수를 돌려준다."""
    count = 0
    upn_sample: list[str] = []
    hs = set(headers)
    period = None
    for row in rows:
        count += 1
        upn = row.get("User Principal Name", "")
        if len(upn_sample) < 200:
            upn_sample.append(upn)
        if period is None:
            period = _report_period(row)
        refresh = parse_date(row.get("Report Refresh Date"))
        if refresh and (batch.refresh is None or refresh > batch.refresh):
            batch.refresh = refresh
        pid = pseudo(upn) if upn else None
        if pid is None:
            continue
        if kind == "copilot":
            ua = batch.users.setdefault(pid, UserActivity())
            dates = [parse_date(row.get(c)) for c in schema.COPILOT_ACTIVITY_DATE_COLUMNS if c in hs]
            dates = [d for d in dates if d]
            if dates:
                ua.last_any = max([ua.last_any or 0, *dates])
            for app, col in schema.COPILOT_APP_COLUMNS.items():
                d = parse_date(row.get(col))
                if d and (ua.last_app.get(app) or 0) < d:
                    ua.last_app[app] = d
            if schema.COPILOT_PROMPTS_ALL in hs:
                ua.prompts[period] = parse_int(row.get(schema.COPILOT_PROMPTS_ALL))
            if schema.COPILOT_ACTIVE_DAYS in hs:
                ua.active_days[period] = parse_int(row.get(schema.COPILOT_ACTIVE_DAYS))
        elif kind == "m365app":
            target = batch.users.get(pid) or batch.other_users.setdefault(pid, UserActivity())
            target.m365_doc[period] = any(parse_bool(row.get(c, "")) for c in schema.M365_DOC_APP_COLUMNS)
        elif kind == "teams":
            target = batch.users.get(pid) or batch.other_users.setdefault(pid, UserActivity())
            target.teams_meetings[period] = parse_int(row.get("Meetings Attended Count"))
        # row(원본 dict)는 여기서 버려진다.
    if period is None:
        return 0
    if kind == "copilot":
        batch.copilot_periods.add(period)
        if schema.COPILOT_ACTIVE_DAYS in hs:
            batch.copilot_has_active_days.add(period)
        if schema.COPILOT_PROMPTS_ALL in hs:
            batch.copilot_has_prompts.add(period)
        batch.concealed_votes.append(is_concealed(upn_sample))
    elif kind == "m365app":
        batch.m365_periods.add(period)
    elif kind == "teams":
        batch.teams_periods.add(period)
    return count


def finalize_batch(batch: ReportBatch) -> None:
    """Copilot 보고서보다 M365·Teams 보고서를 먼저 읽은 경우를 맞춘다."""
    for pid, other in list(batch.other_users.items()):
        ua = batch.users.get(pid)
        if ua is not None:
            ua.m365_doc.update(other.m365_doc)
            ua.teams_meetings.update(other.teams_meetings)
    batch.other_users.clear()


# ---------------------------------------------------------------------------
# 집계
# ---------------------------------------------------------------------------
def _in_window(ordinal: int | None, refresh: int, days: int) -> bool:
    return ordinal is not None and refresh - days + 1 <= ordinal <= refresh


def count_group(pids: list[str], batch: ReportBatch, cfg: dict[str, Any],
                weekly_history: dict[str, set[int]] | None = None,
                history_dates: list[int] | None = None) -> dict[str, Any]:
    """사용자 집합 하나의 집계값. k 규칙은 호출하는 쪽에서 적용한다.

    습관화(PLAN 정의): 최근 28일 중 활성 일수 >= 8(주 2회)인 사용자. D28 보고서의 활성 일수 열로 세고,
    기간 창 안에서 활성인 사용자만 센다(그래서 항상 습관화 <= 활성, D28 이상 기간에서는 같은 값).
    """
    k = cfg["privacy"]["k_anonymity"]
    hw = int(cfg["habitual"]["window_days"])
    dpw = cfg["habitual"]["days_per_week"]
    refresh = batch.refresh
    users = batch.users
    habit: set[str] | None = None
    approx = False
    if hw in batch.copilot_has_active_days:
        thr = schema.habitual_threshold_days(hw, dpw)
        habit = {p for p in pids if users[p].active_days.get(hw, 0) >= thr}
    elif weekly_history is not None and history_dates is not None:
        # 근사: 창 안의 모든 주간 스냅숏에서 최근 7일 활동이 있었던 사용자(매주 1회 이상)
        need = [refresh - 7 * i for i in range(hw // 7)]
        if all(d in history_dates for d in need):
            habit = {p for p in pids if all(d in weekly_history.get(p, ()) for d in need)}
            approx = True
    by_period: dict[str, Any] = {}
    for api_period, n in schema.API_PERIODS.items():
        active_ids = [p for p in pids if _in_window(users[p].last_any, refresh, n)]
        a = len(active_ids)
        entry: dict[str, Any] = {"active": a, "habitual": None, "habitualApprox": approx, "prompts": None,
                                 "apps": None, "m365DocActive": None, "teamsMeetingUsers": None,
                                 "teamsCopilotUsers": None}
        if habit is not None:
            entry["habitual"] = sum(1 for p in active_ids if p in habit)
        if n in batch.copilot_has_prompts:
            entry["prompts"] = sum(users[p].prompts.get(n, 0) for p in pids)
        entry["apps"] = {app: sum(1 for p in active_ids if _in_window(users[p].last_app.get(app), refresh, n))
                         for app in APP_KEYS}
        m_days = int(schema.M365_PERIOD_FOR[api_period][1:])
        if m_days in batch.m365_periods:
            entry["m365DocActive"] = sum(1 for p in pids if users[p].m365_doc.get(m_days))
        if m_days in batch.teams_periods:
            entry["teamsMeetingUsers"] = sum(1 for p in pids if users[p].teams_meetings.get(m_days, 0) >= 2)
            entry["teamsCopilotUsers"] = sum(1 for p in active_ids if _in_window(users[p].last_app.get("teams"), refresh, n))
        if a < k:
            # 활성자 기준 값의 분모가 k 미만 → 저장하지 않는다.
            entry["prompts"] = None
            entry["apps"] = None
            entry["teamsCopilotUsers"] = None
        by_period[api_period] = entry
    return {"licensed": len(pids), "byPeriod": by_period}


def secondary_suppress(sizes: dict[str, int], groups: dict[str, list[str]], k: int,
                       already: set[str]) -> set[str]:
    """그룹마다 숨긴 인원 합이 1~k-1이면 가장 작은 공개 셀을 더 숨긴다."""
    hidden = set(already)
    for members in groups.values():
        while True:
            total = sum(sizes[m] for m in members if m in hidden)
            if total == 0 or total >= k:
                break
            candidates = sorted((m for m in members if m not in hidden), key=lambda m: (sizes[m], m))
            if not candidates:
                break
            hidden.add(candidates[0])
    return hidden


def build_snapshot(batch: ReportBatch, roster: Roster | None, cfg: dict[str, Any],
                   weekly_history: dict[str, set[int]] | None = None,
                   history_dates: list[int] | None = None) -> dict[str, Any]:
    """배치 하나 → k-안전 집계 스냅숏(dict). 사용자 단위 값은 들어가지 않는다."""
    finalize_batch(batch)
    if batch.refresh is None:
        raise ValueError("보고서에 Report Refresh Date가 없습니다.")
    k = cfg["privacy"]["k_anonymity"]
    all_ids = sorted(batch.users)
    district = count_group(all_ids, batch, cfg, weekly_history, history_dates)
    district["suppressed"] = district["licensed"] < k
    if district["suppressed"]:
        district.pop("byPeriod")
    snap: dict[str, Any] = {
        "refreshDate": date.fromordinal(batch.refresh).isoformat(),
        "copilotPeriods": sorted(batch.copilot_periods),
        "m365Periods": sorted(batch.m365_periods),
        "teamsPeriods": sorted(batch.teams_periods),
        "concealed": batch.concealed,
        "district": district,
        "levels": {},
        "schools": {},
        "unmappedUsers": None,
    }
    if batch.concealed or roster is None:
        return snap

    members: dict[str, list[str]] = defaultdict(list)
    unmapped = 0
    for pid in all_ids:
        sid = roster.user_school.get(pid)
        if sid is None:
            unmapped += 1
        else:
            members[sid].append(pid)
    snap["unmappedUsers"] = unmapped if (unmapped == 0 or unmapped >= k) else f"<{k}"

    school_sizes = {sid: len(p) for sid, p in members.items()}
    level_of = {sid: roster.schools[sid]["level"] for sid in members}
    level_groups: dict[str, list[str]] = defaultdict(list)
    for sid in sorted(members):
        level_groups[level_of[sid]].append(sid)
    primary = {sid for sid, n in school_sizes.items() if n < k}
    hidden_schools = secondary_suppress(school_sizes, level_groups, k, primary)

    level_sizes = {lv: sum(school_sizes[s] for s in sids) for lv, sids in level_groups.items()}
    hidden_levels = secondary_suppress(level_sizes, {"district": list(level_sizes)}, k,
                                       {lv for lv, n in level_sizes.items() if n < k})
    for lv, sids in level_groups.items():
        if lv in hidden_levels:
            snap["levels"][lv] = {"licensed": level_sizes[lv], "suppressed": True}
            continue
        pids = [p for s in sids for p in members[s]]
        agg = count_group(pids, batch, cfg, weekly_history, history_dates)
        agg["suppressed"] = False
        snap["levels"][lv] = agg

    for sid in sorted(members):
        if sid in hidden_schools:
            snap["schools"][sid] = {"licensed": school_sizes[sid], "suppressed": True}
            continue
        agg = count_group(members[sid], batch, cfg, weekly_history, history_dates)
        agg["suppressed"] = False
        snap["schools"][sid] = agg
    return snap


# ---------------------------------------------------------------------------
# 저장소
# ---------------------------------------------------------------------------
def collect_batches(src: Path, pseudo: Pseudonymizer) -> list[ReportBatch]:
    """폴더 아래 CSV를 모두 읽어 새로 고침 날짜별 배치로 묶는다(명단 CSV는 제외)."""
    batches: dict[int, ReportBatch] = {}
    files = sorted(p for p in Path(src).rglob("*.csv") if p.is_file())
    for path in files:
        headers, rows = iter_csv(path)
        kind = classify_headers(headers)
        if kind is None:
            continue
        # 같은 날짜끼리 묶기 위해 첫 행에서 새로 고침 날짜를 본다.
        first = next(rows, None)
        if first is None:
            continue
        refresh = parse_date(first.get("Report Refresh Date"))
        if refresh is None:
            continue
        batch = batches.setdefault(refresh, ReportBatch())

        def chain(first_row=first, rest=rows):
            yield first_row
            yield from rest

        n = add_rows(batch, kind, headers, chain(), pseudo)
        log.info("읽음: %s 보고서 %d행 (%s)", kind, n, date.fromordinal(refresh).isoformat())
    return [batches[d] for d in sorted(batches)]


def update_weekly_history(batch: ReportBatch, history: dict[str, set[int]], dates: list[int]) -> None:
    """습관화 근사용: 이 스냅숏에서 최근 7일 안에 활동한 가명 ID를 기록(메모리 안에서만)."""
    dates.append(batch.refresh)
    for pid, ua in batch.users.items():
        if _in_window(ua.last_any, batch.refresh, 7):
            history.setdefault(pid, set()).add(batch.refresh)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def read_meta(store: Path) -> dict[str, Any] | None:
    p = Path(store) / "meta.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def write_store(store: Path, snapshots: list[dict[str, Any]], roster: Roster | None, cfg: dict[str, Any],
                data_mode: str, source: str, ephemeral_key: bool, replace: bool) -> dict[str, Any]:
    """집계 스냅숏과 meta.json을 쓴다. 기존 저장소와 데이터 종류가 다르면 거부한다."""
    store = Path(store)
    old = read_meta(store)
    if old and old.get("dataMode") != data_mode and not replace:
        raise PrivacyError("저장소에 다른 종류의 데이터가 있습니다. --replace로 비우고 다시 실행하세요.")
    snap_dir = store / "snapshots"
    if replace and snap_dir.exists():
        shutil.rmtree(snap_dir)
    for snap in snapshots:
        _write_json(snap_dir / f"{snap['refreshDate']}.json", snap)
    all_dates = sorted(p.stem for p in snap_dir.glob("*.json"))
    latest = json.loads((snap_dir / f"{all_dates[-1]}.json").read_text(encoding="utf-8")) if all_dates else {}
    notices: list[str] = []
    if latest.get("concealed"):
        notices.append("보고서의 사용자 이름이 숨김 처리되어 있어 학교 명단과 결합할 수 없습니다. 교육청 전체 지표만 제공합니다.")
    if latest.get("unmappedUsers") not in (None, 0):
        notices.append(f"명단에 없는 라이선스 사용자 {latest['unmappedUsers']}명은 교육청 합계에만 포함했습니다.")
    district_periods = latest.get("district", {}).get("byPeriod", {})
    if any(e.get("habitualApprox") for e in district_periods.values()):
        notices.append("D28 보고서에 활성 일수 열이 없어 습관화율은 주간 스냅숏으로 낸 근사치입니다"
                       "(최근 4주 동안 매주 1회 이상 사용한 사용자).")
    if ephemeral_key:
        notices.append("이번 집계는 실행할 때만 쓰는 임시 HMAC 키로 가명처리했습니다(합성 데이터 데모용).")
    schools_dir = []
    if roster is not None:
        schools_dir = [{"schoolId": sid, "name": v["name"], "level": v["level"]} for sid, v in sorted(roster.schools.items())]
    elif old:
        schools_dir = old.get("schools", [])
    meta = {
        "schemaVersion": STORE_SCHEMA_VERSION,
        "district": cfg["district"]["name"],
        "dataMode": data_mode,
        "source": source,
        "generatedAt": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "kAnonymity": cfg["privacy"]["k_anonymity"],
        "habitualWindowDays": cfg["habitual"]["window_days"],
        "habitualDaysPerWeek": cfg["habitual"]["days_per_week"],
        "snapshots": all_dates,
        "concealed": bool(latest.get("concealed")),
        "schools": schools_dir,
        "notices": notices,
        "pseudonymKey": "ephemeral" if ephemeral_key else "configured",
    }
    _write_json(store / "meta.json", meta)
    return meta


def ingest_directory(src: Path, roster_path: Path | None, store: Path, cfg: dict[str, Any],
                     replace: bool = False, require_key: bool | None = None) -> dict[str, Any]:
    """CSV 폴더(합성 또는 내려받은 Graph CSV) → 집계 저장소."""
    src = Path(src)
    manifest_path = src / "manifest.json"
    synthetic = False
    if manifest_path.exists():
        synthetic = bool(json.loads(manifest_path.read_text(encoding="utf-8")).get("synthetic"))
    data_mode = "synthetic" if synthetic else "graph"
    key, ephemeral = load_key(required=not synthetic if require_key is None else require_key)
    pseudo = Pseudonymizer(key)
    roster = load_roster(roster_path, pseudo) if roster_path else None
    batches = collect_batches(src, pseudo)
    if not batches:
        raise ValueError("Copilot·M365 앱·Teams 보고서 CSV를 찾지 못했습니다.")
    history: dict[str, set[int]] = {}
    dates: list[int] = []
    snapshots = []
    for batch in batches:
        if not batch.copilot_periods:
            continue
        update_weekly_history(batch, history, dates)
        snapshots.append(build_snapshot(batch, roster, cfg, history, dates))
        batch.users.clear()  # 사용자 단위 값 즉시 폐기
    history.clear()
    meta = write_store(store, snapshots, roster, cfg, data_mode, "csv", ephemeral, replace)
    log.info("집계 저장소 갱신: 스냅숏 %d개, 학교 %d곳", len(snapshots), len(meta["schools"]))
    return meta


def ingest_batches(batches: list[ReportBatch], roster: Roster | None, store: Path, cfg: dict[str, Any],
                   data_mode: str, source: str, ephemeral: bool, replace: bool = False) -> dict[str, Any]:
    """이미 가명 처리된 배치(Graph 실시간 호출 결과) → 집계 저장소."""
    snapshots = []
    for batch in batches:
        if not batch.copilot_periods:
            raise ValueError("Copilot 사용 보고서가 비어 있습니다(Copilot 라이선스 사용자가 없을 수 있음).")
        snapshots.append(build_snapshot(batch, roster, cfg))
        batch.users.clear()
    return write_store(store, snapshots, roster, cfg, data_mode, source, ephemeral, replace)
