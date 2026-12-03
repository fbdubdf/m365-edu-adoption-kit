# Copilot 도입 코치 (Adoption Coach) — 선언형 에이전트 + API 플러그인

교육청·학교의 Microsoft 365 Copilot 담당자가 학교별 도입 지표를 읽고 다음 단계를 계획하도록 돕는 Microsoft 365 Copilot **선언형 에이전트**다. 모든 숫자는 Track A의 읽기 전용 도입 지표 API(`adoption-kit/`)를 API 플러그인으로 불러서 얻는다. 공개 데모의 학교와 숫자는 모두 **합성 데이터**다.

- 선언형 에이전트 스키마 **v1.9**, 플러그인 매니페스트 **v2.4**(OpenAPI 런타임), Microsoft 365 앱 매니페스트 **v1.30**, OpenAPI **3.0.3**, 응답 카드 **Adaptive Card 1.5**
- Microsoft 365 Agents Toolkit 프로젝트 구조(`m365agents.yml`, `env/`, `appPackage/`)를 따른다
- **배포하지 않았다.** 무엇을 오프라인으로 확인했고 무엇이 테넌트에서만 확인되는지는 [VALIDATION.md](VALIDATION.md)에 있다

## 구조

```
copilot-agent/
├─ m365agents.yml                 # provision / publish 단계 (toolkit 1.1.18 템플릿 기반)
├─ env/env.dev.example                   # 자리표시자만. env/.env.dev로 복사해 쓴다. 비밀값은 env/.env.dev.user (git 제외)
├─ appPackage/
│  ├─ manifest.json               # 앱 매니페스트 v1.30, copilotAgents.declarativeAgents
│  ├─ declarativeAgent.json       # v1.9: 지침, WebSearch(4개 사이트), 대화 시작 문구 8개, 액션 1개
│  ├─ instruction.txt             # 지침 본문(4,417자, 한국어 + 영어), $[file()]로 포함
│  ├─ ai-plugin.json              # v2.4, OpenApi 런타임, auth None (합성 공개 데모)
│  ├─ ai-plugin.apikey.json       # 실제 배포용 변형: ApiKeyPluginVault + reference_id (생성 파일)
│  ├─ adaptiveCards/              # listSchools, listInsights 응답 템플릿 (static_template.file)
│  ├─ apiSpecificationFile/
│  │  ├─ openapi.yaml             # 공개 데모용 (security: [])
│  │  └─ openapi.apikey.yaml      # API 키 변형 (BearerAuth, 생성 파일)
│  ├─ color.png (192×192), outline.png (32×32, 흰색 + 투명)
├─ schemas/                       # 공식 JSON 스키마 사본 (오프라인 검증용)
├─ scripts/                       # 아이콘, API 키 변형 생성, 검증 스크립트
├─ tests/fixtures/                # 계약 모양의 샘플 응답 (카드 템플릿·스키마 검사용)
├─ tools/wiqd/                    # Work IQ Dev Tools (Node 24 필요, 격리 설치)
├─ docs/response-cards.png        # 응답 카드 미리보기 (adaptivecards SDK 렌더, Teams 캡처 아님)
└─ VALIDATION.md
```

## 동작 설계

**함수 4개 (OpenAPI operationId = 플러그인 function name)**

| 함수 | API | 언제 |
|---|---|---|
| `getSummary` | `GET /api/v1/summary?period=` | 전체 현황, dataMode(합성 여부) 확인 |
| `listSchools` | `GET /api/v1/schools?period=&level=&status=&sort=&order=&limit=` | 정체(`status=stalled`), 챔피언(`status=leading`), 학교급별 순위 |
| `getSchool` | `GET /api/v1/schools/{schoolId}?period=` | 한 학교의 앱 폭·주간 추세·권고 |
| `listInsights` | `GET /api/v1/insights?period=&limit=` | 연수 우선순위, 다음 단계 |

- 모든 요청 파라미터는 평평한 쿼리 문자열(enum·범위 포함)이다. Copilot 플러그인은 중첩 객체와 `oneOf/anyOf/allOf`를 지원하지 않는다.
- 모두 GET이라 첫 허용 뒤에는 확인을 다시 묻지 않는다(`x-openai-isConsequential: false`, `isNonConsequential: true`).
- `security_info.data_handling`을 넣었다. 문서상 이 값이 없으면 함수가 에이전트의 다른 기능과 함께 쓰이지 못한다.
- `listSchools`와 `listInsights`는 `response_semantics`(data_path `$.items`, title/subtitle 매핑)와 Adaptive Card 1.5 정적 템플릿을 쓴다. 응답 템플릿에서 지원하지 않는 `Action.OpenUrl`·`ToggleVisibility`는 넣지 않았다. 숨김 학교는 "비공개(k 미만)"로만 보인다.

**단위 (Track A 구현에 맞춤):** 비율은 퍼센트 0~100(소수 첫째 자리), 변화량은 퍼센트포인트, `kAnonymity`는 정수 k, 숨김 학교는 비율·`status`가 `null`. 지침과 `description_for_model`에 "100을 다시 곱하지 말 것"을 적었다.

**지침의 핵심 규칙:** 숫자는 액션에서만 가져온다 / 데모는 합성 데이터라고 알린다 / 학교 단위 집계만, 개인 교직원 데이터는 묻지도 추정하지도 않는다 / `suppressed` 값을 역산하지 않는다 / 학생 데이터 요청은 거절한다 / 챔피언·시나리오 연수·오피스아워·리더 메시지 같은 도입 실천에 근거해 제안하고 Copilot Success Kit·Scenario Library Education을 링크한다 / 사용자의 언어로 답한다.

**WebSearch 범위 (최대 4개, 경로 2단계 이하, 쿼리 없음):** `https://adoption.microsoft.com`, `https://learn.microsoft.com/en-us/microsoft-365`, `https://learn.microsoft.com/ko-kr/microsoft-365`, `https://learn.microsoft.com/en-us/training`

## 실행

```sh
npm install                 # atk, redocly, ajv, adaptivecards 등 (devDependencies)
npm run validate            # API 키 변형 생성 → OpenAPI 린트 → toolkit OpenAPI 검사 →
                            # atk validate → atk package → 스키마·계약 검사 → Track A 비교
npm run icons               # 아이콘 다시 만들기 (pixel-plaza의 sharp 사용, SHARP_PATH로 변경)
```

`atk validate`는 로그인 없이 돌지만 DA v1.9 스키마를 내려받으므로 `developer.microsoft.com`에 닿아야 한다(VALIDATION.md 1–2). 완전 오프라인에서는 `npm run validate:schemas`가 저장소의 공식 스키마 사본으로 같은 검사를 한다.

## 테넌트가 생기면

1. API를 공개 https 호스트(`adoption.example.com`)에 올린다. Copilot은 Microsoft 클라우드에서 직접 호출하므로 Cloudflare Access 대화형 로그인 뒤에 두면 안 된다. 앱 단 레이트 리밋은 Track A에 있다(IP당 분당 120회).
2. `env/env.dev.example`을 `env/.env.dev`로 복사하고, 그 안의 `PRIVACY_URL`, `TERMS_URL` 페이지를 만든다.
3. `npx atk auth login m365` → `npx atk provision --env dev` (앱 등록, Developer Portal 규칙 검사, 사이드로딩).
4. Copilot Chat에서 대화 시작 문구 8개로 함수 선택·파라미터·카드·거절 동작을 확인하고 VALIDATION.md의 "테넌트에서만" 표를 채운다.

**실데이터(dataMode `graph`)로 갈 때는 API 키 변형을 쓴다:** `npm run gen:apikey`로 만든 `ai-plugin.apikey.json`을 `declarativeAgent.json`의 `actions[0].file`에 연결하고, `m365agents.yml`의 `apiKey/register` 단계 주석을 풀고, 키는 `env/.env.dev.user`의 `SECRET_ADOPTIONAPI_KEY`에만 둔다. 매니페스트에는 auth config ID(`reference_id`)만 들어간다.

## 출처

- [Declarative agent schema 1.9](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/declarative-agent-manifest-1.9)
- [Plugin manifest schema 2.4](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/plugin-manifest-2.4)
- [Microsoft 365 app manifest schema reference](https://learn.microsoft.com/en-us/microsoft-365/extensibility/schema/)
- [Adaptive Card response templates for API plugins](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/api-plugin-adaptive-cards)
- [Confirmation prompts for API plugins](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/api-plugin-confirmation-prompts)
- [Configure API key authentication](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/plugin-authentication-api-key)
- [Known issues](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/known-issues)
- [Microsoft 365 Agents Toolkit CLI](https://learn.microsoft.com/en-us/microsoftteams/platform/toolkit/teams-toolkit-cli)
