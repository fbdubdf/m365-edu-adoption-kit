# m365-edu-adoption-kit

Microsoft 365 사용 보고서(Graph 사용량 보고서 CSV)로 교육청·학교 단위의 Microsoft 365 Copilot 도입 현황
(활성률·습관화율·추세·정체 학교)을 보여 주는 키트입니다. 합성 데이터 생성기(기본: 가상 교육청의 학교 200곳·12주)를
함께 넣어, 실제 테넌트 없이도 끝까지 돌려 볼 수 있습니다. 실제 테넌트에는 아직 연결해 보지 않았습니다.

세 부분으로 되어 있습니다.

| 폴더 | 내용 |
|---|---|
| `adoption-kit/` | 파이썬(FastAPI) 집계·API·대시보드·인쇄용 보고서. 사용자 이름은 읽는 즉시 HMAC 가명으로 바꾸고 학교 단위 숫자만 저장하며, 인원이 적은 학교는 비율을 숨깁니다(k-익명) |
| `adoption-kit/notify/` | 주간 도입 요약을 Adaptive Card로 만들어 Teams Workflows 웹훅으로 보내는 스크립트 |
| `copilot-agent/` | 위 API를 API 플러그인으로 부르는 Microsoft 365 Copilot 선언형 에이전트(Agents Toolkit 프로젝트). 배포는 하지 않았고, 오프라인으로 확인한 범위는 `copilot-agent/VALIDATION.md`에 있습니다 |
| `docs/PLAN.md` | 지표 정의와 API 계약 |

## 실행

Python 3.12 이상.

```bash
cd adoption-kit
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m kit synth                    # 합성 보고서 CSV 만들기(data/)
.venv/bin/python -m kit ingest --replace         # 가명·집계 저장소 만들기
.venv/bin/python -m kit serve                    # http://127.0.0.1:8000/ (대시보드 + API)
.venv/bin/python -m kit report                   # 인쇄용 보고서(out/report.html)
.venv/bin/python -m pytest tests notify/tests    # 시험(2026-12-03 실행: 163 통과, 16 건너뜀)
```

설정은 `adoption-kit/config.toml`, 실제 Graph 연결과 API 자세한 내용은 `adoption-kit/README.md`를 봅니다.
선언형 에이전트는 `copilot-agent/env/env.dev.example`을 `env/.env.dev`로 복사한 뒤 `copilot-agent/README.md`의 순서를 따릅니다.
`adoption-kit/web/privacy.html`은 배포하는 기관이 채우는 처리방침 틀입니다.

## 폴더 구조

```
adoption-kit/
  kit/            집계·가명 처리·API·보고서·합성 데이터 코드
  web/            대시보드 화면
  openapi/        OpenAPI 3.0.3 문서(JSON·YAML)
  notify/         Teams 주간 요약 카드
  tests/          시험
  docs/shots/     합성 데이터 화면 캡처
copilot-agent/
  appPackage/     에이전트·플러그인·앱 매니페스트, 응답 카드
  schemas/        Microsoft 공개 JSON 스키마 사본(오프라인 검증용)
  scripts/        스키마 검증·아이콘·API 키 판 만들기
docs/PLAN.md      지표 정의와 API 계약
```

## 라이선스

| 대상 | 라이선스 |
|---|---|
| 코드·설정·OpenAPI·앱 패키지 | MIT (`LICENSE`) |
| 문서(`*.md`)와 화면 캡처(`docs/`, `notify/docs/`, `copilot-agent/docs/`의 그림) | CC BY-NC-SA 4.0 (`LICENSE-CONTENT`) |
| `copilot-agent/schemas/`, `adoption-kit/notify/tests/fixtures/adaptive-card-1.5.0.schema.json` | 원 배포처 조건 (`THIRD_PARTY_NOTICES.md`) |

만든 사람: https://cmhong95.com

---

## English summary

A self-hosted kit that turns Microsoft Graph usage reports into school-level Microsoft 365 Copilot adoption
KPIs for an education office: a Korean dashboard, a printable report, a read-only JSON API, a Teams weekly
digest card, and a Copilot declarative agent that calls the API. User names are pseudonymised with HMAC on
read and only school-level aggregates are stored, with k-anonymity suppression for small schools. A synthetic
data generator (200 schools, 12 weeks by default) lets you run everything without a tenant; it has not been
run against a real tenant yet. Code is MIT; docs and screenshots are CC BY-NC-SA 4.0; bundled Microsoft
schemas keep their original terms.
