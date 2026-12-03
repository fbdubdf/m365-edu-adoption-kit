"""합성 데이터 생성기: 가상 교육청 "울산(가상) 교육청 데모".

- 학교 약 200곳(초·중·고), 학교 이름은 두 어간을 붙여 만든 가상 이름(예: 윤슬마루초등학교).
- 교직원(교사·행정)만 만든다. 학생은 만들지 않는다.
  (K-12 테넌트에서 학생 Copilot Chat은 기본으로 꺼져 있고, 학생은 미성년자다.)
- 주 1회 스냅숏 12주. 각 주에 Copilot 사용 보고서(D28)를 쓰고,
  마지막 주에는 Copilot D7·D28·D90·D180, M365 앱·Teams 보고서 D7·D30·D90·D180을 쓴다.
- 열 이름은 kit.schema에 있는 Graph 문서 열 이름을 그대로 쓴다.
- --seed가 같으면 결과가 바이트 단위로 같다.

사용자 이름은 예약 도메인(RFC 2606의 .example)과 "가상 교사" 표시 이름만 쓴다.
"""

from __future__ import annotations

import bisect
import csv
import hashlib
import json
import random
import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

from . import schema

DISTRICT_NAME = "울산(가상) 교육청 데모"
EMAIL_DOMAIN = "ulsan-demo.example"
DEFAULT_END = date(2026, 10, 26)  # 마지막 보고서 새로 고침 날짜(월요일)
DEFAULT_SCHOOLS = 200
DEFAULT_WEEKS = 12

# 가상 학교 이름 어간. 두 어간을 붙인 4~5음절 이름은 실제 학교 이름과 겹치지 않도록 고른 조합이다.
STEM_A = [
    "해솔", "윤슬", "달빛", "별솔", "물비늘", "너울", "산들", "가람", "솔빛", "은가비",
    "하늬", "다솜", "미리내", "여울", "노을", "바람꽃", "푸른솔", "들꽃", "햇살", "이슬",
]
STEM_B = ["마루", "누리", "숲", "뜰", "언덕", "나루", "가온", "바다", "동산", "고개", "샘", "들녘"]
LEVEL_SUFFIX = {"elementary": "초등학교", "middle": "중학교", "high": "고등학교"}
LEVEL_PREFIX = {"elementary": "ES", "middle": "MS", "high": "HS"}

# 2026년 학사 일정(근사). 공휴일·방학에는 사용 확률을 낮춘다.
SPRING_START = date(2026, 3, 3)
SUMMER_START = date(2026, 7, 22)
FALL_START = date(2026, 8, 18)
PILOT_LICENSE = date(2026, 3, 3)
WAVE_LICENSE = date(2026, 8, 3)
HOLIDAYS = {
    date(2026, 5, 5), date(2026, 5, 25), date(2026, 6, 3), date(2026, 8, 17),
    date(2026, 9, 24), date(2026, 9, 25), date(2026, 10, 5), date(2026, 10, 9),
}

# 사용자마다 한 번 정하는 "쓰는 앱" 비율(합성 가정). 한국 학교는 공문서에 한글(HWP)을 주로 써서 Word 비중을 낮게 잡았다.
SURFACE_AFFINITY = {
    "chat_web": 0.30, "powerpoint": 0.45, "word": 0.25, "excel": 0.28, "teams": 0.38,
    "outlook": 0.10, "onenote": 0.12, "loop": 0.04, "agent": 0.10,
}
CHAT_WORK_DAILY = 0.70  # 활동한 날 Copilot Chat(work)을 쓸 확률
APP_DAILY = 0.35  # 활동한 날, 자기가 쓰는 앱에서 Copilot을 쓸 확률
PAUSE_SHARE = 0.15  # 2학기 중 2~5주 쉬는 사용자 비율
SURFACES = ["chat_work", *SURFACE_AFFINITY]
SURFACE_COLUMN = {
    "teams": "Microsoft Teams Copilot Last Activity Date",
    "word": "Word Copilot Last Activity Date",
    "excel": "Excel Copilot Last Activity Date",
    "powerpoint": "PowerPoint Copilot Last Activity Date",
    "outlook": "Outlook Copilot Last Activity Date",
    "onenote": "OneNote Copilot Last Activity Date",
    "loop": "Loop Copilot Last Activity Date",
    "chat_work": "Copilot Chat (work) Last Activity Date",
    "chat_web": "Copilot Chat (web) Last Activity Date",
    "agent": "Copilot Agent Last Activity Date",
}


@dataclass
class School:
    school_id: str
    name: str
    level: str
    archetype: str
    staff: int
    licensed: int
    doc_heavy: bool  # Word·Excel·PowerPoint는 많이 쓰는데 Copilot은 덜 쓰는 학교


@dataclass
class StaffUser:
    upn: str
    display: str
    school_id: str
    licensed: bool
    # 아래는 Copilot 라이선스 사용자만 채운다(날짜는 date.toordinal()).
    days: list[int] = field(default_factory=list)
    prompts: list[int] = field(default_factory=list)
    work_prompts: list[int] = field(default_factory=list)
    web_prompts: list[int] = field(default_factory=list)
    surface_days: dict[str, list[int]] = field(default_factory=dict)


def day_factor(d: date) -> float:
    """학교 일정에 따른 사용 확률 배율."""
    if d.weekday() >= 5:
        return 0.06
    if d in HOLIDAYS:
        return 0.05
    if SUMMER_START <= d < FALL_START:
        return 0.30
    if d < SPRING_START:
        return 0.10
    return 1.0


def school_days_between(lo: date, hi: date) -> int:
    """lo~hi(포함) 사이 평일 수업일 수(방학 0.3일로 셈)."""
    total = 0.0
    d = lo
    while d <= hi:
        f = day_factor(d)
        total += 1.0 if f >= 1.0 else (0.3 if f >= 0.3 else 0.0)
        d += timedelta(days=1)
    return int(round(total))


# ---------------------------------------------------------------------------
# 학교·교직원 만들기
# ---------------------------------------------------------------------------
def _school_names(rng: random.Random, count: int) -> list[str]:
    combos = [a + b for a in STEM_A for b in STEM_B]
    rng.shuffle(combos)
    if count > len(combos):
        raise ValueError("학교 수가 이름 조합 수보다 많습니다.")
    return combos[:count]


def _level_counts(n: int) -> dict[str, int]:
    elementary = round(n * 0.55)
    middle = round(n * 0.275)
    high = max(1, n - elementary - middle)
    return {"elementary": elementary, "middle": middle, "high": high}


ARCHETYPE_WEIGHTS = [
    ("leading", 0.14), ("growing", 0.42), ("stalled_fade", 0.13), ("stalled_shallow", 0.10),
    ("not_started", 0.11), ("late_start", 0.10),
]


def _pick_archetype(rng: random.Random) -> str:
    r = rng.random()
    acc = 0.0
    for name, w in ARCHETYPE_WEIGHTS:
        acc += w
        if r < acc:
            return name
    return ARCHETYPE_WEIGHTS[-1][0]


def build_schools(rng: random.Random, n_schools: int) -> list[School]:
    schools: list[School] = []
    for level, count in _level_counts(n_schools).items():
        names = _school_names(rng, count)
        for i in range(count):
            small = rng.random() < 0.08
            if small:
                staff = rng.randint(5, 9)
                licensed = staff
            else:
                lo, hi = {"elementary": (22, 60), "middle": (25, 55), "high": (40, 90)}[level]
                staff = rng.randint(lo, hi)
                licensed = max(1, round(staff * rng.uniform(0.45, 0.85)))
            archetype = _pick_archetype(rng)
            doc_heavy = archetype in ("growing", "stalled_shallow", "late_start") and rng.random() < 0.35
            if doc_heavy and archetype == "growing":
                # 문서 앱은 많이 쓰지만 Copilot 확산이 느린 학교로 만든다
                archetype = "growing_slow"
            schools.append(
                School(
                    school_id=f"{LEVEL_PREFIX[level]}-{i + 1:03d}",
                    name=names[i] + LEVEL_SUFFIX[level],
                    level=level,
                    archetype=archetype,
                    staff=staff,
                    licensed=licensed,
                    doc_heavy=doc_heavy,
                )
            )
    return schools


def _rand_date(rng: random.Random, lo: date, hi: date) -> date:
    return lo + timedelta(days=rng.randint(0, (hi - lo).days))


def _adoption_plan(rng: random.Random, archetype: str) -> tuple[float, Callable[[], tuple]]:
    """(채택 비율, 사용자별 (시작일, 중단일|None, 일일 확률) 생성 함수)."""
    d = date

    def leading():
        start = _rand_date(rng, d(2026, 3, 9), d(2026, 4, 30)) if rng.random() < 0.6 else _rand_date(rng, d(2026, 8, 18), d(2026, 9, 30))
        stop = _rand_date(rng, d(2026, 5, 1), d(2026, 10, 20)) if rng.random() < 0.08 else None
        return start, stop, rng.uniform(0.25, 0.70)

    def growing():
        return _rand_date(rng, d(2026, 8, 20), d(2026, 10, 16)), (None if rng.random() > 0.1 else _rand_date(rng, d(2026, 9, 20), d(2026, 10, 25))), rng.uniform(0.25, 0.65)

    def growing_slow():
        return _rand_date(rng, d(2026, 8, 24), d(2026, 10, 16)), None, rng.uniform(0.25, 0.60)

    def stalled_fade():
        start = _rand_date(rng, d(2026, 8, 24), d(2026, 9, 8))
        stop = _rand_date(rng, d(2026, 9, 14), d(2026, 10, 14)) if rng.random() < 0.75 else None
        return start, stop, rng.uniform(0.15, 0.40) if stop else rng.uniform(0.04, 0.10)

    def stalled_shallow():
        return _rand_date(rng, d(2026, 8, 24), d(2026, 10, 5)), None, rng.uniform(0.03, 0.09)

    def not_started():
        day = _rand_date(rng, d(2026, 8, 25), d(2026, 10, 20))
        return day, day + timedelta(days=1), 1.0  # 한 번 써 보고 끝

    def late_start():
        return _rand_date(rng, d(2026, 9, 29), d(2026, 10, 14)), None, rng.uniform(0.35, 0.70)

    plans = {
        "leading": (rng.uniform(0.75, 0.92), leading),
        "growing": (rng.uniform(0.45, 0.75), growing),
        "growing_slow": (rng.uniform(0.25, 0.40), growing_slow),
        "stalled_fade": (rng.uniform(0.45, 0.70), stalled_fade),
        "stalled_shallow": (rng.uniform(0.35, 0.60), stalled_shallow),
        "not_started": (rng.uniform(0.0, 0.035), not_started),
        "late_start": (rng.uniform(0.40, 0.65), late_start),
    }
    return plans[archetype]


def _simulate_copilot(rng: random.Random, user: StaffUser, start: date, stop: date | None,
                      p: float, end: date, apps: list[str]) -> None:
    """사용자 한 명의 일별 Copilot 활동을 만든다. apps는 이 사용자가 Copilot을 쓰는 앱 목록.

    일부 사용자는 2~5주 쉬었다가 돌아온다(평가 기간·행사 등). 그래야 주간 활성률이 실제처럼 오르내린다.
    """
    surface_days: dict[str, list[int]] = {s: [] for s in SURFACES}
    pause_lo = pause_hi = None
    if rng.random() < PAUSE_SHARE:
        pause_lo = _rand_date(rng, date(2026, 8, 25), date(2026, 10, 20))
        pause_hi = pause_lo + timedelta(days=rng.randint(14, 35))
    d = start
    last = min(end, stop - timedelta(days=1)) if stop else end
    while d <= last:
        if pause_lo and pause_lo <= d < pause_hi:
            d += timedelta(days=1)
            continue
        if rng.random() < p * day_factor(d):
            used = [s for s in apps if rng.random() < APP_DAILY]
            if rng.random() < CHAT_WORK_DAILY or not used:
                used.append("chat_work")
            total = work = web = 0
            for s in used:
                n = 1
                while rng.random() < 0.55 and n < 12:  # 기하분포, 평균 약 2.2
                    n += 1
                total += n
                if s == "chat_work":
                    work += n
                elif s == "chat_web":
                    web += n
                surface_days[s].append(d.toordinal())
            user.days.append(d.toordinal())
            user.prompts.append(total)
            user.work_prompts.append(work)
            user.web_prompts.append(web)
        d += timedelta(days=1)
    user.surface_days = surface_days


def build_staff(rng: random.Random, schools: list[School], end: date) -> list[StaffUser]:
    users: list[StaffUser] = []
    seq = 0
    for sch in schools:
        rate, plan = _adoption_plan(rng, sch.archetype)
        licensed_idx = set(rng.sample(range(sch.staff), sch.licensed))
        adopters = max(0, round(sch.licensed * rate))
        if sch.archetype == "not_started":
            adopters = min(adopters, 1)
        adopter_idx = set(rng.sample(sorted(licensed_idx), adopters)) if adopters else set()
        for i in range(sch.staff):
            seq += 1
            role = "staff" if rng.random() < 0.12 else "teacher"
            upn = f"{role}{seq:05d}@{EMAIL_DOMAIN}"
            display = f"가상 {'직원' if role == 'staff' else '교사'} {sch.school_id}-{i + 1:03d}"
            u = StaffUser(upn=upn, display=display, school_id=sch.school_id, licensed=i in licensed_idx)
            if i in adopter_idx:
                start, stop, p = plan()
                apps = [s for s, share in SURFACE_AFFINITY.items() if rng.random() < share]
                _simulate_copilot(rng, u, start, stop, p, end, apps)
            elif u.licensed:
                u.surface_days = {s: [] for s in SURFACES}
            users.append(u)
    return users


# ---------------------------------------------------------------------------
# 보고서 행 만들기
# ---------------------------------------------------------------------------
def _iso(ordinal: int | None) -> str:
    return date.fromordinal(ordinal).isoformat() if ordinal else ""


def _last_le(days: list[int], s: int) -> int | None:
    i = bisect.bisect_right(days, s)
    return days[i - 1] if i else None


def _concealed(text: str, salt: str) -> str:
    """Graph의 숨김 처리처럼 보이는 32자리 16진수(데모용, 실제 Graph 알고리즘 아님)."""
    return hashlib.md5((salt + text).encode()).hexdigest().upper()


def copilot_rows(users: list[StaffUser], refresh: date, period_days: int,
                 concealed: bool, salt: str) -> list[list[str]]:
    s = refresh.toordinal()
    lo = s - period_days + 1
    rows = []
    for u in users:
        if not u.licensed:
            continue
        i_lo = bisect.bisect_left(u.days, lo)
        i_hi = bisect.bisect_right(u.days, s)
        prompts = sum(u.prompts[i_lo:i_hi])
        work = sum(u.work_prompts[i_lo:i_hi])
        web = sum(u.web_prompts[i_lo:i_hi])
        last_by = {col: _last_le(u.surface_days.get(sf, []), s) for sf, col in SURFACE_COLUMN.items()}
        chat_candidates = [x for x in (last_by[SURFACE_COLUMN["chat_work"]], last_by[SURFACE_COLUMN["chat_web"]]) if x]
        chat_last = max(chat_candidates) if chat_candidates else None
        # 진입점 열(Microsoft 365 Copilot 앱, Edge)은 채팅 날짜의 일부로 근사한다(날짜 서수로 결정적으로 고름).
        work_days = [d for d in u.surface_days.get("chat_work", []) if d <= s]
        chat_days = sorted(set(work_days) | {d for d in u.surface_days.get("chat_web", []) if d <= s})
        m365_app_last = next((d for d in reversed(work_days) if d % 5 != 0), None)
        edge_last = next((d for d in reversed(chat_days) if d % 4 == 0), None)
        last_any = _last_le(u.days, s)
        upn = _concealed(u.upn, salt) if concealed else u.upn
        disp = _concealed(u.display, salt) if concealed else u.display
        row = {
            "Report Refresh Date": refresh.isoformat(),
            "User Principal Name": upn,
            "Display Name": disp,
            "Last Activity Date": _iso(last_any),
            "Copilot Chat Last Activity Date": _iso(chat_last),
            "Report Period": str(period_days),
            "Prompts submitted for all apps": str(prompts),
            "Prompts submitted for Copilot Chat (work)": str(work),
            "Prompts submitted for Copilot Chat (web)": str(web),
            "Active Usage Days for all apps": str(i_hi - i_lo),
            "Microsoft 365 Copilot Last Activity Date": _iso(m365_app_last),
            "Edge Last Activity Date": _iso(edge_last),
        }
        for col, val in last_by.items():
            row[col] = _iso(val)
        rows.append([row[h] for h in schema.COPILOT_V2_HEADERS])
    return rows


M365_DAILY = {"Outlook": 0.05, "Word": 0.03, "Excel": 0.035, "PowerPoint": 0.05, "OneNote": 0.03, "Teams": 0.20}
# 공문서는 주로 한글(HWP)로 쓰므로, Word·Excel·PowerPoint를 아예 쓰지 않는 교직원 비율을 둔다(합성 가정).
DOC_USER_SHARE = {"normal": 0.48, "doc_heavy": 0.90}


def m365_app_rows(rng: random.Random, users: list[StaffUser], schools: dict[str, School],
                  refresh: date, concealed: bool, salt: str) -> dict[int, list[list[str]]]:
    """M365 앱 사용자 상세(D7·D30·D90·D180). 기간 사이 일관성을 위해 사용자별 난수를 한 번만 뽑는다."""
    periods = (7, 30, 90, 180)
    sdays = {n: school_days_between(refresh - timedelta(days=n - 1), refresh) for n in periods}
    out: dict[int, list[list[str]]] = {n: [] for n in periods}
    for u in users:
        sch = schools[u.school_id]
        doc_user = rng.random() < DOC_USER_SHARE["doc_heavy" if sch.doc_heavy else "normal"]
        u_app = {app: rng.random() for app in M365_DAILY}
        rates = {app: (0.0 if (app in schema.M365_DOC_APP_COLUMNS and not doc_user) else q * rng.uniform(0.5, 1.5))
                 for app, q in M365_DAILY.items()}
        mac = rng.random() < 0.08
        plat_pref = {"Windows": not mac, "Mac": mac, "Web": rng.random() < 0.45, "Mobile": rng.random() < 0.35}
        activation = _rand_date(rng, date(2024, 3, 1), date(2026, 9, 30))
        last_offset = rng.randint(0, 6)
        used_by = {n: {app: u_app[app] < 1 - (1 - rates[app]) ** sdays[n] for app in M365_DAILY} for n in periods}
        # 가장 짧은 창에서 처음 사용이 잡히면 마지막 활동일을 그 창 안에 둔다(기간과 무관한 하나의 날짜).
        first_period = next((m for m in periods if any(used_by[m].values())), None)
        if first_period is None:
            last_act = ""
        else:
            base, span = {7: (0, 7), 30: (7, 23), 90: (30, 60), 180: (90, 90)}[first_period]
            last_act = (refresh - timedelta(days=base + (last_offset * span) // 7)).isoformat()
        for n in periods:
            used = used_by[n]
            cells: dict[str, bool] = {}
            for app in schema._M365_APPS:
                for plat in schema._M365_PLATFORMS:
                    on = used[app] and plat_pref[plat]
                    if plat == "Mobile" and app not in ("Teams", "Outlook"):
                        on = False
                    cells[f"{app} ({plat})"] = on
                if used[app] and not any(cells[f"{app} ({p})"] for p in schema._M365_PLATFORMS):
                    cells[f"{app} ({'Mac' if mac else 'Windows'})"] = True
            for app in schema._M365_APPS:
                cells[app] = used[app]
            for plat in schema._M365_PLATFORMS:
                cells[plat] = any(cells[f"{a} ({plat})"] for a in schema._M365_APPS)
            row = {
                "Report Refresh Date": refresh.isoformat(),
                "User Principal Name": _concealed(u.upn, salt) if concealed else u.upn,
                "Last Activation Date": activation.isoformat(),
                "Last Activity Date": last_act,
                "Report Period": str(n),
            }
            row.update({k: ("Yes" if v else "No") for k, v in cells.items()})
            out[n].append([row[h] for h in schema.M365_APP_HEADERS])
    return out


def _iso_duration(seconds: int) -> str:
    if seconds <= 0:
        return "PT0S"
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return "PT" + (f"{h}H" if h else "") + (f"{m}M" if m else "") + (f"{s}S" if s else "")


def _binom(rng: random.Random, n: int, p: float) -> int:
    return sum(1 for _ in range(n) if rng.random() < p)


def teams_rows(rng: random.Random, users: list[StaffUser], refresh: date,
               concealed: bool, salt: str) -> dict[int, list[list[str]]]:
    """Teams 사용자 활동 상세. 기간이 겹치므로 짧은 창 값에 증분을 더해 단조 증가하게 만든다."""
    periods = (7, 30, 90, 180)
    bounds = [0, 7, 30, 90, 180]
    seg_days = [school_days_between(refresh - timedelta(days=bounds[i + 1] - 1), refresh - timedelta(days=bounds[i]))
                for i in range(4)]
    out: dict[int, list[list[str]]] = {n: [] for n in periods}
    for u in users:
        meet_rate = rng.uniform(0.02, 0.45)
        chat_rate = rng.uniform(0.0, 1.5)
        user_id = str(uuid.UUID(int=rng.getrandbits(128), version=4))
        totals = {"meet": 0, "org": 0, "chat": 0, "priv": 0, "call": 0, "post": 0, "reply": 0, "audio": 0, "video": 0, "share": 0}
        last_seg = None
        for i, n in enumerate(periods):
            sd = seg_days[i]
            meet = _binom(rng, sd, meet_rate)
            org = _binom(rng, meet, 0.25)
            chat = _binom(rng, sd * 2, min(0.95, chat_rate / 2))
            priv = _binom(rng, sd * 3, min(0.95, chat_rate / 3))
            call = _binom(rng, sd, 0.03)
            post = _binom(rng, sd, 0.05)
            reply = _binom(rng, sd, 0.08)
            totals["meet"] += meet
            totals["org"] += org
            totals["chat"] += chat
            totals["priv"] += priv
            totals["call"] += call
            totals["post"] += post
            totals["reply"] += reply
            totals["audio"] += meet * rng.randint(900, 3000)
            totals["video"] += meet * rng.randint(0, 1500)
            totals["share"] += meet * rng.randint(0, 600)
            if last_seg is None and (meet or chat or priv or call or post or reply):
                last_seg = i
            t = totals
            ad_hoc_o = t["org"] // 4
            rec_o = t["org"] // 2
            one_o = t["org"] - ad_hoc_o - rec_o
            ad_hoc_a = t["meet"] // 5
            rec_a = t["meet"] // 2
            one_a = t["meet"] - ad_hoc_a - rec_a
            last_act = ""
            if last_seg is not None:
                lo, hi = bounds[last_seg], bounds[last_seg + 1] - 1
                # 처음 활동이 잡힌 구간 안의 날짜(UPN 글자 합으로 결정적으로 고름)
                last_act = (refresh - timedelta(days=lo + sum(map(ord, u.upn)) % (hi - lo + 1))).isoformat()
            row = {
                "Report Refresh Date": refresh.isoformat(),
                "Tenant Display Name": DISTRICT_NAME,
                "Shared Channel Tenant Display Names": "",
                "User Id": user_id,
                "User Principal Name": _concealed(u.upn, salt) if concealed else u.upn,
                "Last Activity Date": last_act,
                "Is Deleted": "False",
                "Deleted Date": "",
                "Assigned Products": "MICROSOFT 365 A3 FOR FACULTY" + ("+MICROSOFT 365 COPILOT" if u.licensed else ""),
                "Team Chat Message Count": str(t["chat"]),
                "Private Chat Message Count": str(t["priv"]),
                "Call Count": str(t["call"]),
                "Meeting Count": str(t["meet"]),
                "Post Messages": str(t["post"]),
                "Reply Messages": str(t["reply"]),
                "Urgent Messages": "0",
                "Meetings Organized Count": str(t["org"]),
                "Meetings Attended Count": str(t["meet"]),
                "Ad Hoc Meetings Organized Count": str(ad_hoc_o),
                "Ad Hoc Meetings Attended Count": str(ad_hoc_a),
                "Scheduled One-time Meetings Organized Count": str(one_o),
                "Scheduled One-time Meetings Attended Count": str(one_a),
                "Scheduled Recurring Meetings Organized Count": str(rec_o),
                "Scheduled Recurring Meetings Attended Count": str(rec_a),
                "Audio Duration": _iso_duration(t["audio"]),
                "Video Duration": _iso_duration(t["video"]),
                "Screen Share Duration": _iso_duration(t["share"]),
                "Audio Duration In Seconds": str(t["audio"]),
                "Video Duration In Seconds": str(t["video"]),
                "Screen Share Duration In Seconds": str(t["share"]),
                "Has Other Action": "Yes" if t["post"] else "No",
                "Is Licensed": "Yes",
                "Report Period": str(n),
            }
            out[n].append([row[h] for h in schema.TEAMS_USER_ACTIVITY_HEADERS])
    return out


# ---------------------------------------------------------------------------
# 파일 쓰기
# ---------------------------------------------------------------------------
def _write_csv(path: Path, headers: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Graph CSV 다운로드처럼 UTF-8 BOM을 붙인다(엑셀에서 한글이 깨지지 않게).
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, lineterminator="\r\n")
        w.writerow(headers)
        w.writerows(rows)


def generate(out_dir: str | Path, seed: int = 42, n_schools: int = DEFAULT_SCHOOLS,
             weeks: int = DEFAULT_WEEKS, end: date = DEFAULT_END, concealed: bool = False) -> dict:
    """합성 데이터 세트를 out_dir에 쓰고 manifest를 돌려준다."""
    out = Path(out_dir)
    rng = random.Random(seed)
    salt = f"conceal-{seed}"
    schools = build_schools(rng, n_schools)
    users = build_staff(rng, schools, end)
    by_id = {s.school_id: s for s in schools}

    _write_csv(
        out / "roster.csv",
        schema.ROSTER_HEADERS,
        [[u.upn, u.school_id, by_id[u.school_id].name, by_id[u.school_id].level] for u in users],
    )

    refresh_dates = [end - timedelta(weeks=weeks - 1 - i) for i in range(weeks)]
    reports = out / "reports"
    for refresh in refresh_dates:
        folder = reports / refresh.isoformat()
        periods = (7, 28, 90, 180) if refresh == end else (28,)
        for n in periods:
            _write_csv(folder / f"{schema.COPILOT_REPORT}_D{n}.csv", schema.COPILOT_V2_HEADERS,
                       copilot_rows(users, refresh, n, concealed, salt))
    latest = reports / end.isoformat()
    for n, rows in m365_app_rows(rng, users, by_id, end, concealed, salt).items():
        _write_csv(latest / f"{schema.M365_APP_REPORT}_D{n}.csv", schema.M365_APP_HEADERS, rows)
    for n, rows in teams_rows(rng, users, end, concealed, salt).items():
        _write_csv(latest / f"{schema.TEAMS_REPORT}_D{n}.csv", schema.TEAMS_USER_ACTIVITY_HEADERS, rows)

    manifest = {
        "synthetic": True,
        "notice_ko": "합성 데이터 — 실제 학교·교사 데이터 아님",
        "district": DISTRICT_NAME,
        "seed": seed,
        "schools": len(schools),
        "staff": len(users),
        "licensedUsers": sum(1 for u in users if u.licensed),
        "weeks": [d.isoformat() for d in refresh_dates],
        "concealed": concealed,
        "archetypes": {s.school_id: s.archetype for s in schools},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest
