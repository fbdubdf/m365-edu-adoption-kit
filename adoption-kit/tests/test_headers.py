"""합성 CSV 열 이름이 Microsoft Learn 문서의 Graph 보고서 열 이름과 같은지 확인한다.

아래 목록은 kit.schema와 별개로 문서에서 다시 옮겨 적은 것이다(2026-10-29 확인).
"""

from __future__ import annotations

import csv
import re

from kit import schema, synth
from kit.privacy import classify_headers

# https://learn.microsoft.com/en-us/microsoft-365-copilot/extensibility/api/admin-settings/reports/copilotreportroot-getmicrosoft365copilotusageuserdetail
DOC_COPILOT_V1 = (
    "Report Refresh Date,User Principal Name,Display Name,Last Activity Date,Copilot Chat Last Activity Date,"
    "Microsoft Teams Copilot Last Activity Date,Word Copilot Last Activity Date,Excel Copilot Last Activity Date,"
    "PowerPoint Copilot Last Activity Date,Outlook Copilot Last Activity Date,OneNote Copilot Last Activity Date,"
    "Loop Copilot Last Activity Date,Report Period"
).split(",")
DOC_COPILOT_V2_EXTRA = [
    "Prompts submitted for all apps",
    "Prompts submitted for Copilot Chat (work)",
    "Prompts submitted for Copilot Chat (web)",
    "Active Usage Days for all apps",
    "Copilot Chat (work) Last Activity Date",
    "Copilot Chat (web) Last Activity Date",
    "Microsoft 365 Copilot Last Activity Date",
    "Edge Last Activity Date",
    "Copilot Agent Last Activity Date",
]
# https://learn.microsoft.com/en-us/graph/api/reportroot-getm365appuserdetail?view=graph-rest-1.0 (예시 CSV 헤더 줄)
DOC_M365_APP = (
    "Report Refresh Date,User Principal Name,Last Activation Date,Last Activity Date,Report Period,Windows,Mac,Mobile,Web,"
    "Outlook,Word,Excel,PowerPoint,OneNote,Teams,Outlook (Windows),Word (Windows),Excel (Windows),PowerPoint (Windows),"
    "OneNote (Windows),Teams (Windows),Outlook (Mac),Word (Mac),Excel (Mac),PowerPoint (Mac),OneNote (Mac),Teams (Mac),"
    "Outlook (Mobile),Word (Mobile),Excel (Mobile),PowerPoint (Mobile),OneNote (Mobile),Teams (Mobile),Outlook (Web),"
    "Word (Web),Excel (Web),PowerPoint (Web),OneNote (Web),Teams (Web)"
).split(",")
# https://learn.microsoft.com/en-us/graph/api/reportroot-getteamsuseractivityuserdetail?view=graph-rest-1.0 (예시 CSV 헤더 줄)
DOC_TEAMS = (
    "Report Refresh Date,Tenant Display Name,Shared Channel Tenant Display Names,User Id,User Principal Name,"
    "Last Activity Date,Is Deleted,Deleted Date,Assigned Products,Team Chat Message Count,Private Chat Message Count,"
    "Call Count,Meeting Count,Post Messages,Reply Messages,Urgent Messages,Meetings Organized Count,"
    "Meetings Attended Count,Ad Hoc Meetings Organized Count,Ad Hoc Meetings Attended Count,"
    "Scheduled One-time Meetings Organized Count,Scheduled One-time Meetings Attended Count,"
    "Scheduled Recurring Meetings Organized Count,Scheduled Recurring Meetings Attended Count,Audio Duration,"
    "Video Duration,Screen Share Duration,Audio Duration In Seconds,Video Duration In Seconds,"
    "Screen Share Duration In Seconds,Has Other Action,Is Licensed,Report Period"
).split(",")


def _header(path):
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return next(csv.reader(fh))


def test_schema_constants_match_docs():
    assert schema.COPILOT_V1_HEADERS == DOC_COPILOT_V1
    assert schema.COPILOT_V2_EXTRA_HEADERS == DOC_COPILOT_V2_EXTRA
    assert schema.M365_APP_HEADERS == DOC_M365_APP
    assert schema.TEAMS_USER_ACTIVITY_HEADERS == DOC_TEAMS
    assert len(DOC_M365_APP) == 39 and len(DOC_TEAMS) == 33


def test_synthetic_csv_headers_exact(dataset):
    latest = sorted((dataset / "reports").iterdir())[-1]
    copilot = _header(latest / f"{schema.COPILOT_REPORT}_D28.csv")
    assert copilot[: len(DOC_COPILOT_V1)] == DOC_COPILOT_V1
    assert copilot[len(DOC_COPILOT_V1):] == DOC_COPILOT_V2_EXTRA
    assert _header(latest / f"{schema.M365_APP_REPORT}_D30.csv") == DOC_M365_APP
    assert _header(latest / f"{schema.TEAMS_REPORT}_D30.csv") == DOC_TEAMS


def test_every_generated_csv_has_documented_header_and_period(dataset):
    files = sorted((dataset / "reports").rglob("*.csv"))
    assert files
    for f in files:
        h = _header(f)
        kind = classify_headers(h)
        expected = {"copilot": schema.COPILOT_V2_HEADERS, "m365app": DOC_M365_APP, "teams": DOC_TEAMS}[kind]
        assert h == expected, f.name
        period = re.search(r"_D(\d+)\.csv$", f.name).group(1)
        with f.open(encoding="utf-8-sig", newline="") as fh:
            row = next(csv.DictReader(fh))
        assert row["Report Period"] == period
        assert row["Report Refresh Date"] == f.parent.name


def test_weekly_snapshots_and_periods(dataset):
    weeks = sorted(p.name for p in (dataset / "reports").iterdir())
    assert len(weeks) == 12
    latest = dataset / "reports" / weeks[-1]
    names = {p.name for p in latest.iterdir()}
    for n in (7, 28, 90, 180):
        assert f"{schema.COPILOT_REPORT}_D{n}.csv" in names
    for n in (7, 30, 90, 180):
        assert f"{schema.M365_APP_REPORT}_D{n}.csv" in names
        assert f"{schema.TEAMS_REPORT}_D{n}.csv" in names


def test_json_property_names_normalize_to_csv_headers():
    # 문서 JSON 예시의 속성 이름 → CSV 열 이름
    pairs = {
        "lastActivationDate": "Last Activation Date",
        "powerPointWindows": "PowerPoint (Windows)",
        "teamsWeb": "Teams (Web)",
        "oneNoteMac": "OneNote (Mac)",
        "microsoftTeamsCopilotLastActivityDate": "Microsoft Teams Copilot Last Activity Date",
        "copilotChatLastActivityDate": "Copilot Chat Last Activity Date",
        "reportPeriod": "Report Period",
        "scheduledOneTimeMeetingsOrganizedCount": "Scheduled One-time Meetings Organized Count",
    }
    for js, header in pairs.items():
        assert schema.normalize_key(js) == schema.normalize_key(header)


def test_roster_and_staff_only(dataset):
    with (dataset / "roster.csv").open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert list(rows[0]) == schema.ROSTER_HEADERS
    assert all(r["level"] in schema.LEVELS for r in rows)
    # 교직원만: 예약 도메인(.example)의 teacher/staff 계정, 학생 계정 없음
    assert all(re.fullmatch(r"(teacher|staff)\d{5}@ulsan-demo\.example", r["userPrincipalName"]) for r in rows)


def test_school_names_are_generated_fictional_compounds(dataset):
    with (dataset / "roster.csv").open(encoding="utf-8-sig", newline="") as fh:
        names = {r["schoolName"] for r in csv.DictReader(fh)}
    stems = "|".join(synth.STEM_A)
    tails = "|".join(synth.STEM_B)
    pattern = re.compile(rf"^({stems})({tails})(초등학교|중학교|고등학교)$")
    assert names and all(pattern.match(n) for n in names)


def test_synth_is_deterministic(tmp_path):
    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    synth.generate(a, seed=11, n_schools=6, weeks=3)
    synth.generate(b, seed=11, n_schools=6, weeks=3)
    synth.generate(c, seed=12, n_schools=6, weeks=3)
    files = sorted(p.relative_to(a) for p in a.rglob("*.csv"))
    assert files == sorted(p.relative_to(b) for p in b.rglob("*.csv"))
    assert all((a / f).read_bytes() == (b / f).read_bytes() for f in files)
    assert (a / "roster.csv").read_bytes() != (c / "roster.csv").read_bytes()
