# m365-edu-lab 실행 계획 (2026-10-29)

목표: "학교·교육청이 Microsoft 365 Copilot을 도입하고 계속 쓰게 만드는 사람"이라는 포지셔닝을, 말이 아니라 **돌아가는 결과물 + 측정 + 거버넌스**로 증명한다.
근거: docs/portfolio-audit.md, docs/ms-research.md, docs/resume.md.

## 원칙
- Microsoft 경험을 부풀리지 않는다. 테넌트가 없어서 못 해 본 것은 "검증 범위"에 정확히 적는다.
- 학생·교사 실데이터는 쓰지 않는다. 데모는 전부 **합성 데이터**(Graph 보고서 CSV와 같은 열 구조).
- 오프라인에서 끝까지 검증 가능한 것부터 만든다. 테넌트가 생기면 설정값만 넣고 바로 실데이터로 돌릴 수 있게 한다.
- 공개 배포(포트폴리오 문구 변경, 새 서브도메인)는 사용자 확인 후.

## 트랙
| # | 결과물 | 위치 | 검증 |
|---|---|---|---|
| A | **Copilot 도입 지표 키트** (Graph Reports → 가명처리·k-익명 집계 → 교육청 KPI 대시보드·한국어 보고서·읽기 전용 API) | `adoption-kit/` | pytest, 합성 데이터 E2E, 모의 Graph 서버로 실데이터 경로, Playwright 화면 |
| B | **Copilot 선언형 에이전트 "도입 코치"** (v1.9) + API 플러그인(v2.4, OpenAPI 3.0) → A의 API 호출 / **Teams Workflows 주간 알림**(Adaptive Card 1.5) | `copilot-agent/`, `adoption-kit/notify` | `atk validate --manifest-file`(오프라인), 패키지 zip, OpenAPI 린트, Adaptive Card 스키마 검증, 모의 웹훅 |
| C | **포트폴리오 업그레이드 미리보기** (/en/ 경력 페이지, 히어로·숫자·Microsoft 증거·메타·JSON-LD·접근성) | `portfolio/intro-site` (브랜치 `career-upgrade`) | 로컬 미리보기, Playwright 스크린샷, Lighthouse성 측정. **배포는 승인 후** |
| D (다음) | PixelPlaza for Teams: 회의 사이드 패널/스테이지 탭 + Entra(NAA) 로그인 | `pixel-plaza` | 테넌트 생기면 |

## A ↔ B 계약: 도입 지표 API (읽기 전용, 합성 데이터 데모는 인증 없음)
Base: `https://adoption.example.com` (로컬 `http://127.0.0.1:8000`). 모든 응답 JSON, UTF-8, 한국어 메시지. 요청 파라미터는 평평한 쿼리 문자열만(Copilot 플러그인 제약: 중첩 객체·oneOf 금지).

- `GET /api/v1/summary?period=D28` → `{district, period, generatedAt, dataMode:'synthetic'|'graph', schoolCount, licensedUsers, activeUsers, activeRate, habitualRate, promptsPerActiveUser, weekOverWeekDelta, kAnonymity}`
- `GET /api/v1/schools?period=D28&level=all|elementary|middle|high&status=all|leading|growing|stalled|not_started&sort=activeRate|habitualRate|trendDelta|name&order=asc|desc&limit=1..50` → `{items:[{schoolId, name, level, licensedUsers, activeRate, habitualRate, promptsPerActiveUser, trendDelta, status, suppressed}], total}`
  - `suppressed:true`면 라이선스 사용자 수가 k 미만이라 비율 값은 `null`.
- `GET /api/v1/schools/{schoolId}?period=D28` → 위 항목 + `{appBreadth:{word,excel,powerpoint,outlook,teams,onenote}, weekly:[{week, activeRate}], recommendations_ko:[string]}`
- `GET /api/v1/insights?period=D28&limit=1..20` → `{items:[{type:'stalled'|'champion'|'training_gap'|'not_started', schoolIds:[...], title_ko, detail_ko, action_ko}]}`
- `GET /healthz` → `{ok:true}`
- `period` ∈ `D7, D28, D90, D180` (Copilot v2 보고서 기준. M365 앱·Teams 보고서는 D30을 D28 창으로 근사하고 문서화)
- 오류: `{error:'한국어', code}` + 4xx.

## 지표 정의 (A)
- 라이선스 사용자: Copilot 사용 보고서에 나온 사용자(=라이선스 보유) 수.
- 활성: 기간 안에 Copilot 앱 중 하나라도 마지막 활동일이 있는 사용자 비율.
- 습관화(habitual): 기간 28일 중 활성 일수 ≥ 8(주 2회 이상)인 사용자 비율(v2 보고서의 활성 일수 필드 사용, 없으면 근사치 표시).
- 상태: not_started(활성 < 5%), stalled(활성 ≥ 5%이지만 최근 2주 연속 하락 또는 습관화 < 15%), growing, leading(활성 ≥ 60% & 습관화 ≥ 35%). 임계값은 설정 파일.
- 개인정보: 원본 보고서는 처리 직후 메모리에서 버리고, 사용자 식별자는 키 기반 HMAC으로 가명화, 학교 매핑은 별도 명단 CSV(UPN→학교)와 결합 후 즉시 집계, k(기본 10) 미만 셀 숨김. 개인 단위 결과는 어떤 출력에도 없음.
