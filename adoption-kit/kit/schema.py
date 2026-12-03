"""Graph 사용량 보고서의 열 이름과 기간 상수.

열 이름은 Microsoft Learn 문서를 그대로 옮겼다(2026-10-29 확인).

- Copilot 사용(v1.0, version 기본 v2):
  https://learn.microsoft.com/en-us/microsoft-365-copilot/extensibility/api/admin-settings/reports/copilotreportroot-getmicrosoft365copilotusageuserdetail
  문서는 v1 열 목록과 "v2에 추가되는 정보" 목록을 따로 적고, v2 CSV의 열 순서 예시는 싣지 않는다.
  그래서 이 키트는 v1 순서 뒤에 v2 추가 열을 붙여 쓰고, 읽을 때는 순서가 아니라 이름으로 찾는다.
- M365 앱 사용자 상세:
  https://learn.microsoft.com/en-us/graph/api/reportroot-getm365appuserdetail?view=graph-rest-1.0
- Teams 사용자 활동 상세:
  https://learn.microsoft.com/en-us/graph/api/reportroot-getteamsuseractivityuserdetail?view=graph-rest-1.0
"""

from __future__ import annotations

import math
import re

# ---------------------------------------------------------------------------
# getMicrosoft365CopilotUsageUserDetail
# ---------------------------------------------------------------------------
COPILOT_REPORT = "getMicrosoft365CopilotUsageUserDetail"

COPILOT_V1_HEADERS: list[str] = [
    "Report Refresh Date",
    "User Principal Name",
    "Display Name",
    "Last Activity Date",
    "Copilot Chat Last Activity Date",
    "Microsoft Teams Copilot Last Activity Date",
    "Word Copilot Last Activity Date",
    "Excel Copilot Last Activity Date",
    "PowerPoint Copilot Last Activity Date",
    "Outlook Copilot Last Activity Date",
    "OneNote Copilot Last Activity Date",
    "Loop Copilot Last Activity Date",
    "Report Period",
]

COPILOT_V2_EXTRA_HEADERS: list[str] = [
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

COPILOT_V2_HEADERS: list[str] = COPILOT_V1_HEADERS + COPILOT_V2_EXTRA_HEADERS

# API 계약의 appBreadth 키 → Copilot 보고서의 앱별 마지막 활동일 열
COPILOT_APP_COLUMNS: dict[str, str] = {
    "word": "Word Copilot Last Activity Date",
    "excel": "Excel Copilot Last Activity Date",
    "powerpoint": "PowerPoint Copilot Last Activity Date",
    "outlook": "Outlook Copilot Last Activity Date",
    "teams": "Microsoft Teams Copilot Last Activity Date",
    "onenote": "OneNote Copilot Last Activity Date",
}

# "활성" 판정에 쓰는 모든 마지막 활동일 열(있는 것만 사용)
COPILOT_ACTIVITY_DATE_COLUMNS: list[str] = [
    h for h in COPILOT_V2_HEADERS if h.endswith("Last Activity Date")
]

COPILOT_PROMPTS_ALL = "Prompts submitted for all apps"
COPILOT_ACTIVE_DAYS = "Active Usage Days for all apps"

# ---------------------------------------------------------------------------
# getM365AppUserDetail
# ---------------------------------------------------------------------------
M365_APP_REPORT = "getM365AppUserDetail"

_M365_APPS = ["Outlook", "Word", "Excel", "PowerPoint", "OneNote", "Teams"]
_M365_PLATFORMS = ["Windows", "Mac", "Mobile", "Web"]

M365_APP_HEADERS: list[str] = (
    [
        "Report Refresh Date",
        "User Principal Name",
        "Last Activation Date",
        "Last Activity Date",
        "Report Period",
    ]
    + _M365_PLATFORMS
    + _M365_APPS
    + [f"{app} ({plat})" for plat in _M365_PLATFORMS for app in _M365_APPS]
)

# 연수 공백(training_gap) 판단에 쓰는 문서 작성 앱
M365_DOC_APP_COLUMNS: list[str] = ["Word", "Excel", "PowerPoint"]

# ---------------------------------------------------------------------------
# getTeamsUserActivityUserDetail
# ---------------------------------------------------------------------------
TEAMS_REPORT = "getTeamsUserActivityUserDetail"

TEAMS_USER_ACTIVITY_HEADERS: list[str] = [
    "Report Refresh Date",
    "Tenant Display Name",
    "Shared Channel Tenant Display Names",
    "User Id",
    "User Principal Name",
    "Last Activity Date",
    "Is Deleted",
    "Deleted Date",
    "Assigned Products",
    "Team Chat Message Count",
    "Private Chat Message Count",
    "Call Count",
    "Meeting Count",
    "Post Messages",
    "Reply Messages",
    "Urgent Messages",
    "Meetings Organized Count",
    "Meetings Attended Count",
    "Ad Hoc Meetings Organized Count",
    "Ad Hoc Meetings Attended Count",
    "Scheduled One-time Meetings Organized Count",
    "Scheduled One-time Meetings Attended Count",
    "Scheduled Recurring Meetings Organized Count",
    "Scheduled Recurring Meetings Attended Count",
    "Audio Duration",
    "Video Duration",
    "Screen Share Duration",
    "Audio Duration In Seconds",
    "Video Duration In Seconds",
    "Screen Share Duration In Seconds",
    "Has Other Action",
    "Is Licensed",
    "Report Period",
]

# ---------------------------------------------------------------------------
# 학교 명단(키트 고유 형식)
# ---------------------------------------------------------------------------
ROSTER_HEADERS: list[str] = ["userPrincipalName", "schoolId", "schoolName", "level"]
LEVELS: tuple[str, ...] = ("elementary", "middle", "high")
LEVEL_KO: dict[str, str] = {"elementary": "초등학교", "middle": "중학교", "high": "고등학교"}

# ---------------------------------------------------------------------------
# 기간
# ---------------------------------------------------------------------------
# API period → 일수 (Copilot v2 보고서 기준)
API_PERIODS: dict[str, int] = {"D7": 7, "D28": 28, "D90": 90, "D180": 180}

# M365 앱·Teams 보고서는 D28이 없어서 D30으로 근사한다.
M365_PERIOD_FOR: dict[str, str] = {"D7": "D7", "D28": "D30", "D90": "D90", "D180": "D180"}

STATUSES: tuple[str, ...] = ("leading", "growing", "stalled", "not_started")
INSIGHT_TYPES: tuple[str, ...] = ("not_started", "stalled", "training_gap", "champion")


def period_days(period: str) -> int:
    """'D28' → 28. 알 수 없는 값이면 ValueError."""
    if period not in API_PERIODS:
        raise ValueError(f"지원하지 않는 기간: {period}")
    return API_PERIODS[period]


def habitual_threshold_days(days: int, days_per_week: float = 2) -> int:
    """기간 일수에 맞춘 습관화 최소 활성 일수. D28·주 2회 → 8일."""
    return math.ceil(days * days_per_week / 7)


# Graph가 사용자 정보를 숨길 때 나오는 32자리 16진수 문자열
CONCEALED_ID_RE = re.compile(r"^[0-9A-Fa-f]{32}$")


def normalize_key(name: str) -> str:
    """CSV 열 이름과 JSON 속성 이름을 같은 키로 맞춘다.

    'PowerPoint (Windows)' 와 'powerPointWindows' → 'powerpointwindows'
    """
    return re.sub(r"[^0-9a-z]", "", name.lower())
