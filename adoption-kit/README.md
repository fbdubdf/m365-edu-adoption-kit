# Copilot Adoption Metrics Kit (Copilot 도입 지표 키트)

A small, self-hosted tool for a school district (교육청) that turns Microsoft Graph usage reports into
school-level Microsoft 365 Copilot adoption KPIs: a Korean dashboard, a printable Korean report for the
education office, and a read-only JSON API that a Copilot declarative agent can call (Track B).

> **Status (2026-10-29):** runs end to end on **synthetic data** with the exact Graph CSV column names, and
> against a **mocked Graph server** in tests. It has **not yet been run against a real tenant.**
> See [Verification scope](#verification-scope).

![Dashboard, desktop](docs/shots/desktop.png)

| Mobile (390×844) | School detail | Printable report |
|---|---|---|
| ![mobile](docs/shots/mobile.png) | ![detail](docs/shots/mobile-detail.png) | ![report](docs/shots/report-preview.png) |

## Why

Rolling out a platform is the easy part; getting staff to keep using it is the work. When I rolled
Google Workspace out to 200+ schools in Ulsan, the questions from the education office were always the
same: *which schools are actually using it, which ones stalled, and what do we do next week?*
Answering that for Copilot takes two things:

1. **Measurement**: consistent definitions (active, habitual, trend) computed the same way every week, per school.
2. **Governance**: the data comes from staff accounts, so identities must never leave the processing step,
   small schools must not be identifiable, and the default "concealed names" setting has to be respected.

This kit does both and ties each finding to a concrete adoption action: champion network,
scenario-based training from the Microsoft Scenario Library (Education), office hours, leader messaging.

## Architecture

```
  Microsoft Graph v1.0 (app-only, Reports.Read.All)          CSV folder
  /copilot/reports/getMicrosoft365CopilotUsageUserDetail      (Graph CSV exports, or kit/synth.py output)
  /reports/getM365AppUserDetail                                      │
  /reports/getTeamsUserActivityUserDetail                            │
          │ kit/graph.py                                             │
          │  MSAL client credentials (secret or certificate)         │
          │  CSV: 302 → pre-authenticated URL, fetched WITHOUT the   │
          │       Authorization header                               │
          │  JSON: $format=application/json + @odata.nextLink        │
          │  429/503/504: Retry-After, else exponential backoff      │
          ▼                                                          ▼
  kit/privacy.py  ── in memory only ───────────────────────────────────────────
     UPN ──HMAC-SHA256(secret key)──▶ pseudonym ──join──▶ roster.csv (UPN→school, same HMAC)
     Display Name, User Id, tenant name: dropped as each row is read
     aggregate per school / level / district → k-anonymity (k=10, primary + secondary suppression)
          ▼
  out/store/meta.json + out/store/snapshots/<refreshDate>.json      (k-safe aggregates only)
          ▼
  kit/metrics.py   KPIs, status (thresholds in config.toml), insights + recommendations (Korean)
     ├──▶ kit/api.py   FastAPI: /api/v1/summary, /schools, /schools/{schoolId}, /insights, /healthz
     │                 /openapi.json + /openapi.yaml (hand-written OpenAPI 3.0.3)
     │       ├──▶ web/  dashboard served at /  (same origin, strict CSP, no CDN, no framework)
     │       └──▶ Track B: Copilot declarative agent + API plugin (copilot-agent/)
     └──▶ kit/report.py  one self-contained A4 HTML report
```

## Quick start (synthetic data)

Python 3.12+ (tested with 3.12.3 and 3.13).

```sh
cd adoption-kit
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt

.venv/bin/python -m kit synth                 # data/synthetic/: 200 fictional schools, 12 weekly snapshots, --seed 42
.venv/bin/python -m kit ingest --replace      # → out/store/ (aggregates only)
.venv/bin/python -m kit report --period D28 --out out/report.html
.venv/bin/python -m kit serve                 # http://127.0.0.1:8000/  (dashboard + API)
.venv/bin/python -m pytest                    # 129 tests
```

Other commands: `python -m kit openapi` (regenerates `openapi/openapi.yaml|json`), `python -m kit keygen`
(creates a 600-permission HMAC key file outside the repo), `synth --concealed` (generates reports whose
names are concealed, to see the district-only fallback).
Helper scripts: `scripts/devserver.sh start|stop`, `scripts/curl_check.sh` (calls every endpoint),
`scripts/shots.cjs` (Playwright screenshots; run it from a folder that has Playwright installed).

**The synthetic district.** "울산(가상) 교육청 데모": 110 elementary, 55 middle, 35 high schools; 8,475 staff,
5,570 with a Copilot license. School names are generated two-stem compounds (e.g. 윤슬마루초등학교) and
accounts use the reserved `.example` domain with display names like "가상 교사 ES-004-017".
**Staff only, no students**: Copilot Chat for K-12 learners is off by default and students are minors.
Schools follow archetypes (pilot/leading, growing, slow growth with heavy Word/Excel/PowerPoint use, fading
after a training burst, shallow use, not started, late start), about 8% are small schools under k, and a
Korean school calendar (summer break, Chuseok, public holidays) shapes daily activity. Assumption, documented
in `kit/synth.py`: Word usage is set low because Korean schools write official documents in HWP.

## Connecting a real tenant

1. **Register an app** in the Microsoft Entra admin center (single tenant).
2. Add the **Microsoft Graph application permission `Reports.Read.All`** and have an administrator
   **grant admin consent**. This is the least-privileged permission for all three reports.
   Prefer a certificate over a client secret.
3. Set the environment (never commit these):

   ```sh
   export ADOPTION_KIT_TENANT_ID=...  ADOPTION_KIT_CLIENT_ID=...
   export ADOPTION_KIT_CLIENT_SECRET=...            # or:
   export ADOPTION_KIT_CERT_KEY_PATH=/secure/app.pem ADOPTION_KIT_CERT_THUMBPRINT=...
   .venv/bin/python -m kit keygen                   # ~/.config/adoption-kit/hmac.key, mode 600
   export ADOPTION_KIT_HMAC_KEY_FILE=~/.config/adoption-kit/hmac.key
   ```

4. Prepare the **roster** CSV `userPrincipalName,schoolId,schoolName,level` (level = elementary|middle|high),
   e.g. from the HR/NEIS staff list. Keep it outside the repo.
5. Run weekly (cron/systemd timer). Each run adds one snapshot; the trend needs 2 runs and the
   "2 consecutive weekly declines" rule needs 3:

   ```sh
   .venv/bin/python -m kit ingest --graph --roster /secure/roster.csv            # CSV (default) or --format json
   ```

**Reports Reader alternative (no app registration).** If the district will not consent to an application
permission, an administrator can give one person the **Reports Reader** role. That person downloads the same
Graph CSVs with delegated access (for example Graph Explorer, after admin consent for Graph Explorer, or
Graph PowerShell `Invoke-MgGraphRequest ... -OutputFilePath`), drops them in a folder, and runs
`python -m kit ingest --from <folder> --roster roster.csv`. Files are recognized by their column headers, not
their names. CSV exports from the admin center UI use different column names and are not supported.
This path has not been tested.

**Concealed names.** Since 2021-09-01 Microsoft 365 conceals user, group and site names in all reports by
default; Graph then returns 32-character hex values instead of UPNs. Those values cannot be joined with a
roster, so the kit detects them and falls back to **district-level only**: `/api/v1/summary` works,
`/api/v1/schools*` return `409 school_breakdown_unavailable`, insights are empty, and the dashboard and
report say why. School-level results require a Global Administrator to turn the setting off (admin center:
Settings > Org settings > Services > Reports, or `PATCH /admin/reportSettings {"displayConcealedNames": false}`).

**Why the kit still pseudonymizes when names are shown.** Turning concealment off is tenant-wide: it shows names
in every usage report to every report reader, not only to this kit. The kit only needs "which school", so it
replaces the UPN with a keyed HMAC the moment a row is read, drops all other identifying columns, aggregates
immediately, and writes only k-safe aggregates. A leaked store, log or report then contains no names and no
pseudonyms. Decide on the concealment setting with the district's privacy officer (개인정보 보호책임자).

## Metric definitions

All rates are percentages (0–100, one decimal, half-up); changes are percentage points (%p).

| Metric | Definition |
|---|---|
| Licensed users | Users in the Copilot usage report (the report lists users licensed at any point in the last 180 days). |
| Active rate | Share of licensed users whose latest Copilot activity date (any app column) falls in the period window (`D7/D28/D90/D180`, ending on the report refresh date). |
| Habitual rate | Share of licensed users with **≥ 8 active days in the last 28 days** (`Active Usage Days for all apps` in the v2 D28 report, i.e. twice a week) **who are also active in the selected window**. It equals the D28 value for D28/D90/D180 and never exceeds the active rate. Without that column it is approximated from 4 weekly snapshots (active every week) and flagged. |
| Prompts per active user | `Prompts submitted for all apps` in the period ÷ active users. |
| Trend / week-over-week | Active rate recomputed for the same window at each weekly snapshot; latest minus previous. |
| App breadth | Share of active users with Copilot activity in Word, Excel, PowerPoint, Outlook, Teams, OneNote in the window. |
| Status | Evaluated in order: `not_started` active < 5% → `stalled` active rate fell ≥ 0.5%p in each of the last 2 weeks, or habitual < 15% → `leading` active ≥ 60% and habitual ≥ 35% → `growing`. Thresholds live in `config.toml`. |
| Training gap (insight) | ≥ 60% of licensed users used Word/Excel/PowerPoint (M365 apps report) and that share is ≥ 35%p above the Copilot active rate. |

The M365 apps and Teams reports have no 28-day window, so `D28` uses their `D30` report (documented in the API).
Graph only reports **licensed** Copilot usage; free Copilot Chat usage is not in these reports.

## Privacy design

- **Keyed pseudonymization**: `HMAC-SHA256(key, casefold(UPN))`. The key comes from `ADOPTION_KIT_HMAC_KEY_FILE`
  or `ADOPTION_KIT_HMAC_KEY` (≥ 32 bytes); a key file inside the repo is refused unless it is under the
  git-ignored `.secrets/`. Real data requires a configured key; synthetic data uses a one-run ephemeral key.
- **Data minimization**: raw rows exist only while a file is being read. Per-user values live in memory for one
  snapshot and are cleared after aggregation. Pseudonyms are never written to disk.
- **k-anonymity (default k = 10)**: schools with fewer than k licensed users show `licensedUsers` only;
  rates, status, trend, weekly series and app breadth are `null`. **Secondary suppression**: within each level,
  if the suppressed schools add up to 1…k−1 users, the next smallest school is also suppressed, so nobody can
  subtract published schools from the level or district total. Values whose denominator is *active* users
  (prompts per active user, app breadth) are suppressed when active users < k.
- **Logs**: only report names, status codes and row counts. A redacting log filter masks emails, bearer tokens
  and JWTs; `httpx` request logging is raised to WARNING so pre-authenticated download URLs are never logged.
- **API**: read-only, GET only, flat query parameters, Korean error messages, CORS off unless origins are listed in
  `config.toml`, strict CSP and security headers, in-memory per-IP rate limit (120/min), `Cache-Control: no-store`.

## API (the A↔B contract)

| Endpoint | Notes |
|---|---|
| `GET /api/v1/summary?period=D28` | District summary. `kAnonymity` is the integer k. |
| `GET /api/v1/schools?period&level&status&sort&order&limit&offset` | Defaults: D28, all, all, activeRate, desc, limit 20. `null` values sort last in both directions. |
| `GET /api/v1/schools/{schoolId}?period=D28` | Adds `appBreadth`, `weekly` (`week` = snapshot refresh date), `recommendations_ko`. |
| `GET /api/v1/insights?period=D28&limit=10` | Types alternate (not_started, stalled, training_gap, champion) so small limits still cover several angles. |
| `GET /healthz` | `{ok:true}` |

Errors are `{error: "<Korean>", code}` with 400 `invalid_parameter`, 404 `not_found`, 405, 409
`school_breakdown_unavailable`, 429 `rate_limited` (with `Retry-After`), 503 `no_data`.
`openapi/openapi.yaml` (OpenAPI **3.0.3**, generated from `kit/openapi_spec.py`) has operationIds, descriptions,
parameter descriptions and response schemas with no `oneOf/anyOf/allOf`; tests check that it matches the served
`/openapi.json` and that every live response validates against it with no extra fields.

Where the implementation goes beyond the literal PLAN.md text:

1. **`offset` added to `/api/v1/schools`** (optional, default 0). With `limit ≤ 50` and ~200 schools, the
   dashboard and an agent could not reach every school; `total` is already in the response.
2. **`status` and `trendDelta` are `null` for suppressed schools**: they are derived from the hidden rates and
   would reveal a band (e.g. "below 5%").
3. **`promptsPerActiveUser` and `appBreadth` can be `null` for unsuppressed schools** when fewer than k users are active.
4. **Concealed reports return 409** on the school endpoints instead of empty data, so a client can tell
   "no school breakdown possible" from "no schools".

## Verification scope

| Area | Verified (synthetic or mocked) | Not yet verified |
|---|---|---|
| Report columns | Header lists match Microsoft Learn (tests keep an independent copy). | Real tenant CSVs. Learn lists the v2 extra columns but shows no v2 CSV sample, so their order is unknown; the parser matches by name. Boolean literals (`Yes/No`, `True/False`) are accepted either way. |
| Graph client | `httpx.MockTransport`: 302 → download without Authorization, BOM handling, JSON paging, nested per-period JSON, 429 `Retry-After` (seconds and HTTP date), 503 backoff, retry exhaustion, transport errors, nextLink host check, non-https redirect refused, no token/UPN/URL in logs, full `--graph` ingest. | Real MSAL token, real throttling behavior, certificate credentials, and the JSON property names of the v2-only Copilot fields (undocumented; JSON mode keeps unknown fields out instead of guessing). CSV is the default for that reason. |
| Privacy | Tests grep the store, report, API responses and logs for emails, UPNs, display names and pseudonyms; primary and secondary suppression; concealed fallback; key handling. | Legal review under the Korean Personal Information Protection Act; the exact concealed format in a real tenant (assumed 32 hex characters, as in the docs examples). |
| Metrics | Window boundaries, status thresholds at their edges, half-up rounding, sorting, insights. | Whether the thresholds suit a real district; the 72-hour reporting delay. |
| API | Every endpoint, every documented enum value, limit bounds, 400/404/405/409/429/503, CORS on/off, security headers, OpenAPI 3.0.3 in sync. | Import into a Copilot API plugin (Track B, `atk validate`). Not deployed anywhere. |
| Dashboard | Playwright at 1440×900 and 390×844: zero console errors and failed requests, no horizontal overflow, all form controls labeled, skip link is the first Tab stop. | Screen-reader pass (VoiceOver/NVDA) and an axe audit. |
| Report | Render tests; Chromium prints it to 4 A4 pages with no external requests. | Physical printing; font fallback on Windows (Malgun Gothic is in the font stack). |

## Layout

```
kit/        schema.py (Graph columns, periods) · synth.py · graph.py · privacy.py · metrics.py
            api.py · openapi_spec.py · report.py · cli.py · config.py
web/        index.html · styles.css · app.js · favicon.svg
openapi/    openapi.yaml · openapi.json  (generated)
tests/      129 tests: headers, privacy, metrics, api, graph, report/CLI
docs/shots/ screenshots     scripts/  devserver.sh · curl_check.sh · shots.cjs
config.toml thresholds, k, rate limit, CORS
```

## Microsoft documentation

- Copilot usage user detail (v1.0, v2 columns, periods): https://learn.microsoft.com/en-us/microsoft-365-copilot/extensibility/api/admin-settings/reports/copilotreportroot-getmicrosoft365copilotusageuserdetail
- Microsoft 365 Copilot usage report (admin center definitions, 180-day scope): https://learn.microsoft.com/en-us/microsoft-365/admin/activity-reports/microsoft-365-copilot-usage
- getM365AppUserDetail (columns, 302 redirect, JSON 200-item pages): https://learn.microsoft.com/en-us/graph/api/reportroot-getm365appuserdetail?view=graph-rest-1.0
- getTeamsUserActivityUserDetail: https://learn.microsoft.com/en-us/graph/api/reportroot-getteamsuseractivityuserdetail?view=graph-rest-1.0
- Authorization for usage report APIs (application vs delegated, Reports Reader): https://learn.microsoft.com/en-us/graph/reportroot-authorization
- Concealed names default: https://learn.microsoft.com/en-us/microsoft-365/troubleshoot/miscellaneous/reports-show-anonymous-user-name
- Update adminReportSettings (`displayConcealedNames`): https://learn.microsoft.com/en-us/graph/api/adminreportsettings-update?view=graph-rest-1.0
- Graph throttling and Retry-After: https://learn.microsoft.com/en-us/graph/throttling
- Register an app: https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app
- OpenAPI guidance for Copilot API plugins: https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/openapi-document-guidance
- Known issues (no nested objects, no oneOf/anyOf/allOf): https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/known-issues
- Enable Copilot Chat for learners (off by default for K-12 students): https://learn.microsoft.com/en-us/microsoft-365/education/guide/1-reference/enable-copilot-chat-for-learners
- Scenario Library, Education: https://adoption.microsoft.com/en-us/scenario-library/education/
- Copilot Success Kit: https://adoption.microsoft.com/en-us/copilot/success-kit/

---

## 한국어 요약

**무엇인가.** 교육청이 Microsoft 365 Copilot을 학교에 도입한 뒤 "어느 학교가 쓰고, 어디가 멈췄고, 다음 주에 무엇을 할지"를
매주 같은 기준으로 보여 주는 도구입니다. Graph 사용량 보고서(Copilot 사용 v2, M365 앱, Teams)를 읽어 가명처리·k-익명 집계를 한 뒤
한국어 대시보드, 인쇄용 교육청 보고서(A4), Copilot 에이전트가 부를 수 있는 읽기 전용 API(OpenAPI 3.0.3)를 제공합니다.

**왜.** 도입은 측정과 거버넌스입니다. 지표 정의가 매주 같아야 추세를 믿을 수 있고, 교직원 계정에서 나온 데이터이므로
개인을 알아볼 수 없게 처리해야 합니다. 울산 200여 개 학교에 Google Workspace를 정착시킨 경험을 Copilot에 옮긴 결과물입니다.

**지금 상태.** Graph 문서와 같은 열 이름의 합성 데이터(가상 학교 200곳, 교직원만, 학생 없음)와 모의 Graph 서버로 끝까지 검증했습니다.
실제 테넌트로는 아직 돌려 보지 않았습니다. 자동 테스트 129개가 통과합니다.

**실행.** `python -m kit synth` → `python -m kit ingest --replace` → `python -m kit serve`(http://127.0.0.1:8000/) →
`python -m kit report --period D28 --out out/report.html`.

**실데이터 연결.** Entra 앱 등록 → Graph 애플리케이션 권한 `Reports.Read.All` + 관리자 동의 → 환경 변수(테넌트·클라이언트 ID,
비밀 또는 인증서, HMAC 키 파일) → 학교 명단 CSV 준비 → 매주 `python -m kit ingest --graph --roster 명단.csv`.
앱 권한이 어렵다면 담당자 한 명에게 Reports Reader 역할을 주고 Graph CSV를 내려받아 `--from 폴더`로 넣는 방법도 있습니다(미검증).

**개인정보.** UPN은 읽는 즉시 비밀 키 HMAC-SHA256으로 바꾸고 표시 이름 등은 버립니다. 명단과 결합한 뒤 바로 학교 단위로 집계하고,
디스크에는 k-안전 집계만 남습니다(가명 ID도 저장하지 않음). 라이선스 사용자 10명 미만 학교는 비율·상태를 숨기고,
같은 학교급에서 빼기 계산으로 숨긴 값을 알아낼 수 없도록 보조 숨김을 합니다. 관리 센터의 사용자 이름 숨김(기본값)이 켜져 있으면
명단과 결합할 수 없으므로 교육청 전체 지표만 냅니다. 숨김을 끄더라도 키트는 가명처리를 그대로 합니다. 숨김 해제는 테넌트 전체 보고서에
적용되는 설정이고, 키트에는 "어느 학교인가"만 필요하기 때문입니다.

**지표.** 활성률(기간 창 안에 Copilot 사용), 습관화율(최근 28일 중 8일 이상, 기간 창 안에서도 활성), 활성 1인당 프롬프트,
전주 대비(같은 창으로 매주 다시 계산), 상태(미시작 → 정체 → 선도 → 성장 순서, 임계값은 `config.toml`).
인사이트는 미시작·정체·연수 공백·챔피언 후보를 학교급별로 묶고, 학교장 메시지, 챔피언 네트워크, Scenario Library(교육) 기반 시나리오 연수,
오피스아워 같은 구체적 조치를 붙입니다.

**PLAN.md 계약과 다른 점.** ① `/api/v1/schools`에 선택 파라미터 `offset` 추가(학교 200곳을 limit 50 안에서 다 보려면 필요),
② 숨김 학교는 `status`·`trendDelta`도 `null`, ③ 활성 사용자가 k명 미만이면 `promptsPerActiveUser`·`appBreadth`가 `null`,
④ 사용자 이름이 숨김 처리된 보고서에서는 학교 엔드포인트가 409를 돌려줍니다.
