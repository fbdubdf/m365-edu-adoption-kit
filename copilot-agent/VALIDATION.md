# 검증 기록 — Copilot 도입 코치 (Track B1)

- 실행일: 2026-10-29, macOS (darwin), Node v22.17.0, npm 10.9.2
- 도구: `@microsoft/m365agentstoolkit-cli` 1.1.18 (`atk`, 번들 `@microsoft/app-manifest` 1.1.3), `@redocly/cli` 2.72.0, `ajv` 8.20.0 + `ajv-draft-04` 1.0.0, `adaptivecards-templating` 2.3.1, `adaptivecards` 3.0.6, `@microsoft/wiqd` 0.21.0 (+ npm `node` 24.18.0, `tools/wiqd/`에만 설치)
- 로그인 상태: Microsoft 365·Azure 모두 **로그인 안 함** (`npx atk auth list` → "Use `atk auth login azure` or `atk auth login m365` to log in…")
- "네트워크 차단"은 macOS 샌드박스로 바깥 IP 연결을 막고 돌린 것이다:
  `sandbox-exec -p '(version 1)(allow default)(deny network-outbound (remote ip))' <command>`
  (같은 프로필에서 `curl https://learn.microsoft.com`은 exit 7로 실패함을 먼저 확인했다.)

한 번에 돌리기: `npm run validate` (네트워크가 있으면 전부 통과한다. 완전 오프라인에서는 아래 2번만 실패한다.)

## 결과 요약

| # | 검사 | 명령 | 네트워크 | 결과 |
|---|---|---|---|---|
| 1 | Teams 매니페스트 v1.30 + 참조된 선언형 에이전트·플러그인 스키마 검사 (toolkit) | `npx atk validate --manifest-file appPackage/manifest.json --env dev` | 켜짐, 로그인 없음 | **PASS** (exit 0) |
| 2 | 같은 명령 | 위와 같음 | **차단** | **FAIL** (exit 1): DA v1.9 스키마를 내려받으려다 실패. 아래 설명 |
| 3 | 앱 패키지 zip 만들기 | `npx atk package --env dev` | 차단 | **PASS** (exit 0) → `appPackage/build/appPackage.dev.zip` |
| 4 | 공식 JSON 스키마 + 문서 제한 + 계약 + 카드 템플릿 (121개 항목) | `node scripts/validate-schemas.mjs` | 차단 | **PASS** 121 / FAIL 0 |
| 5 | OpenAPI 린트 (공개용·API 키용 두 파일) | `npx redocly lint … --config redocly.yaml` | 차단 | **PASS** "Your API descriptions are valid" |
| 6 | toolkit 자체 Copilot 플러그인용 OpenAPI 검사 | `node scripts/validate-openapi-toolkit.cjs` | 차단 (첫 실행만 Kiota 바이너리 다운로드에 네트워크 필요) | **PASS** 두 파일 모두 `status=Valid errors=0 warnings=0 validAPIs=4/4` |
| 7 | Track A 실제 OpenAPI와 차이 비교 | `node scripts/compare-track-a.mjs` | 불필요 | **PASS** 0 drift, 참고 2건 |
| 8 | Work IQ Dev Tools (Microsoft Validation Layer) | `wiqd --no-banner agent validate --path . --env dev` | 차단 | **실행 못 함** (exit 3): EULA 동의가 필요. 아래 설명 |

## 1–2. `atk validate --manifest-file` (로그인 없음)

네트워크 켜짐:

```
$ npx atk validate --manifest-file appPackage/manifest.json --env dev
Microsoft 365 Agents Toolkit has checked manifest(s) with the corresponding schema:
Summary:
All passed.
Microsoft 365 Agents Toolkit has completed checking your app package against validation rules. All passed.
```

네트워크 차단:

```
$ sandbox-exec -p '…deny network-outbound (remote ip)' ./node_modules/.bin/atk validate --manifest-file appPackage/manifest.json --env dev
(✖) Error: AppStudioPlugin.ManifestValidationFailed: Manifest Validation is unsuccessful! Unable to get schema from
https://developer.microsoft.com/json-schemas/copilot/declarative-agent/v1.9/schema.json, message: Failed to get
manifest at url https://developer.microsoft.com/json-schemas/copilot/declarative-agent/v1.9/schema.json due to: fetch failed
```

원인: CLI 1.1.18에 번들된 `@microsoft/app-manifest` 1.1.3의 `build/json-schemas/`에는 Teams v1.29·v1.30, 플러그인 v2.1~v2.4, **선언형 에이전트 v1.0~v1.8**만 있고 v1.9가 없다. 그래서 `$schema`가 v1.9이면 스키마를 내려받는다.
확인 방법 (`/tmp`의 복사본에서, 원본은 건드리지 않음):

- DA를 v1.8로 바꾼 복사본 + 네트워크 차단 → `All passed.` 번들 스키마만으로 끝까지 돈다.
- 같은 복사본에 대화 시작 문구 16개 + 모르는 필드 + 잘못된 플러그인 namespace를 넣으면 네트워크 차단 상태에서도 4건을 잡는다:
  ```
  (×) Error:  property name must be valid. Details: {"propertyName":"bogusField"}
  (×) Error: /conversation_starters must NOT have more than 12 items. Details: {"limit":12}
  (×) Error: /namespace must match pattern "^[A-Za-z0-9-]+$". Details: {"pattern":"^[A-Za-z0-9-]+$"}
  ```
  즉 `atk validate --manifest-file`은 참조된 DA·플러그인 파일까지 스키마로 검사한다(검사 자체는 오프라인, 로그인 불필요).

결론: docs/ms-research.md §3.1의 "대체로 네트워크 불필요"는 **DA v1.9에서는 틀리다**. 완전 오프라인 CI에서는 4번(`validate-schemas.mjs`, 저장소에 둔 공식 스키마 사본 사용)이 같은 검사를 대신하고, toolkit 검사는 `developer.microsoft.com`만 열어 두거나 v1.9 스키마가 번들된 CLI가 나오면 그대로 쓴다.
또 `atk new -c declarative-agent`(1.1.18)는 아직 v1.8 템플릿을 만든다(`/tmp/atk-ref`에서 확인). 이 프로젝트는 템플릿 구조를 따르되 v1.9로 올렸다.

## 3. `atk package --env dev` (네트워크 차단)

```
(√)Done: App Package …/copilot-agent/appPackage/build/appPackage.dev.zip built successfully!
$ unzip -l appPackage/build/appPackage.dev.zip
    17478  ai-plugin.json
    17612  apiSpecificationFile/openapi.yaml
     4379  color.png
    10712  declarativeAgent.json
     1970  manifest.json
      374  outline.png
    52525  6 files
sha256 5f0eda0b2b7e8f5ae7d75ea3c5215082b89c9264b4d7fbfabeb9942f839b87bd (이번 실행; 타임스탬프가 들어가므로 실행마다 바뀐다)
```

패키저가 하는 일(zip 안 파일로 확인): `${{ENV}}` 치환, `"$[file('instruction.txt')]"`를 지침 본문으로 치환, 플러그인 v2.4의 `static_template: {"file": "adaptiveCards/…json"}` 참조를 **인라인 카드로 바꿔 넣음**(그래서 `adaptiveCards/` 폴더는 zip에 없다). `ai-plugin.apikey.json`과 `openapi.apikey.yaml`은 참조되지 않으므로 zip에 들어가지 않는다.

## 4. `node scripts/validate-schemas.mjs` (네트워크 차단, 121 PASS / 0 FAIL)

공식 스키마 사본: `schemas/` (2026-10-29 내려받음, `--refresh`로 다시 받음)

| 파일 | 원본 URL |
|---|---|
| `declarativeAgent.v1.9.schema.json` | https://developer.microsoft.com/json-schemas/copilot/declarative-agent/v1.9/schema.json |
| `plugin.v2.4.schema.json` | https://developer.microsoft.com/json-schemas/copilot/plugin/v2.4/schema.json |
| `MicrosoftTeams.v1.30.schema.json` | https://developer.microsoft.com/json-schemas/teams/v1.30/MicrosoftTeams.schema.json |
| `adaptive-card.1.5.0.json` | https://raw.githubusercontent.com/microsoft/AdaptiveCards/main/schemas/1.5.0/adaptive-card.json (adaptivecards.io의 1.5.0 경로는 404) |

검사 묶음과 결과:

- [1–3] 원본 매니페스트(환경 변수·`$[file()]` 치환 후) → `manifest.json` v1.30, `declarativeAgent.json` v1.9, `ai-plugin.json`·`ai-plugin.apikey.json` v2.4: PASS
- [4] zip 안의 세 파일을 같은 스키마로 다시 검사, 남은 `${{ }}`·`$[file()]` 없음, zip의 지침 = `instruction.txt`: PASS
- [5] 응답 카드 템플릿 `listSchools`·`listInsights`: `version 1.5`, Adaptive Card 1.5 스키마(템플릿 키 `$data`·`$when`만 뺀 구조), `Action.OpenUrl`/`ToggleVisibility` 없음(응답 템플릿에서 미지원), 샘플 응답 4건씩으로 템플릿을 펼친 카드 8장 각각 스키마 PASS, 펼친 뒤 `${…}` 잔여 없음
- [6] 스키마에 없는 문서 제한: 지침 4,417자 ≤ 8,000, 대화 시작 문구 8개(과제 6~8, 최대 12), 액션 1개(1~10), 면책 문구 ≤ 500, WebSearch 사이트 4개(최대 4)·각 경로 2단계 이하·쿼리 없음·adoption/learn.microsoft.com만, `name_for_human` 13자 ≤ 20, `description_for_human` ≤ 100, `description_for_model` ≤ 2,048, namespace 영숫자, 앱 이름·설명 길이
- [7] OpenAPI: 3.0.3, 서버 `https://adoption.example.com`, `oneOf/anyOf/allOf/not` 없음, 요청 본문 없는 GET, 모든 파라미터가 설명이 있는 원시 타입(평평함), 각 작업에 operationId·설명·200 응답, `x-openai-isConsequential: false`, operationId가 정확히 getSummary·listSchools·getSchool·listInsights, PLAN.md 계약의 enum·범위·필드 목록 일치
- [8] 샘플 응답(`tests/fixtures/*.sample.json`)이 OpenAPI 응답 스키마에 맞음

## 5. Redocly 린트

```
$ npx redocly lint appPackage/apiSpecificationFile/openapi.yaml appPackage/apiSpecificationFile/openapi.apikey.yaml --config redocly.yaml
appPackage/apiSpecificationFile/openapi.yaml: validated in 11ms
appPackage/apiSpecificationFile/openapi.apikey.yaml: validated in 6ms
Woohoo! Your API descriptions are valid. 🎉
```

`recommended` 규칙 + operation-description/summary/4xx/2xx, parameter-description, info-contact/license, no-unused-components를 error로 올렸다. 처음 실행에서 `security-defined` 오류 4건이 나와, 공개 데모 파일에 `security: []`(인증 없음을 명시)를 넣어 고쳤다.

## 6. toolkit의 Copilot 플러그인용 OpenAPI 검사

`atk new/add action`이 플러그인을 만들기 전에 쓰는 내부 검사(`@microsoft/teamsfx-core/build/common/daSpecParser.js`의 `validateOpenAPISpec`·`listAPIInfo`)를 직접 불렀다. 내부 모듈이라 CLI 버전이 바뀌면 경로가 바뀔 수 있다.

```
openapi.yaml: status=Valid errors=0 warnings=0 validAPIs=4/4
  ok  GET /api/v1/insights
  ok  GET /api/v1/schools
  ok  GET /api/v1/schools/{schoolId}
  ok  GET /api/v1/summary
openapi.apikey.yaml: status=Valid errors=0 warnings=0 validAPIs=4/4  (같은 4개 ok)
```

첫 실행은 Kiota 바이너리를 GitHub에서 `node_modules/@microsoft/kiota/dist/cjs/.kiotabin`으로 내려받는다(네트워크 차단 첫 실행은 `connect EPERM <IP>:443`로 실패). 그 뒤로는 네트워크 차단 상태에서도 통과한다.

## 7. Track A와 계약 비교

```
$ node scripts/compare-track-a.mjs
Compared appPackage/apiSpecificationFile/openapi.yaml with …/adoption-kit/openapi/openapi.yaml
  info  listSchools: Track A also accepts parameter 'offset' (not exposed to Copilot)
  info  Track A operation getHealth (GET /healthz) is not exposed to Copilot
Result: 0 drift(s), 2 note(s)
```

작업 ID·경로, 파라미터의 위치·필수 여부·타입·enum·최소/최대, 200 응답 필드의 이름·타입·nullable·enum, 응답 코드 목록까지 비교했다. Track A 서버를 띄워 실제 응답으로도 확인했다(adoption-kit/notify의 `docs/e2e_live.py`, 11개 통과).

## 8. Work IQ Dev Tools `wiqd agent validate`

- npm으로 설치된다(`@microsoft/wiqd` 0.21.0, engines `node >=24.15.0`). 시스템 Node는 22.17이라 npm `node@24.18.0` 패키지로 `tools/wiqd/` 안에만 Node 24를 깔았다.
- 실행하면 네트워크 차단 여부와 상관없이 바로 멈춘다:

```
$ cd tools/wiqd && PATH="$PWD/node_modules/.bin:$PATH" wiqd --no-banner agent validate --path ../.. --env dev
✗ wiqd requires you to accept its End User License Agreement (EULA) before it can run.
  EULA:   https://aka.ms/wiqd/eula
  To accept (a deliberate action you confirm yourself), run:
    wiqd eula accept wiqd
  A human must explicitly consent — interactively, or by relaying their own explicit
  consent through an agent. CI and unattended automation can never accept.
(exit 3)
```

- 사용자 대신 라이선스에 동의하지 않았다. 사용자가 EULA를 읽고 직접 `wiqd eula accept wiqd`를 실행하면 다음으로 돌릴 수 있다:
  `cd tools/wiqd && PATH="$PWD/node_modules/.bin:$PATH" wiqd --no-banner --json agent validate --path ../.. --env dev`
  (EULA 정책상 CI에서는 쓸 수 없다.)

## 테넌트 없이는 확인할 수 없는 것

| 항목 | 왜 못 하나 | 필요한 것 |
|---|---|---|
| Developer Portal 규칙 검사 (`teamsApp/validateAppPackage`, `atk validate --app-package-file`, `atk validate -m test-cases`) | Developer Portal API를 M365 토큰으로 호출한다 | M365 로그인 |
| 앱 등록·사이드로딩 (`atk provision`: `teamsApp/create`, `teamsApp/update`, `copilotAgent/publish`) | 테넌트에 앱을 올린다 | 사용자 지정 앱 업로드가 켜진 테넌트 + 로그인 |
| 업로드 때 RAI(책임 있는 AI) 매니페스트 검증 | 서버 쪽에서만 돈다 | 사이드로딩 |
| Copilot 오케스트레이션: 질문마다 맞는 함수·파라미터를 고르는지(예: "중학교만 습관화 비율 순" → `level=middle&sort=habitualRate&order=desc`), 지침의 숫자 규칙·합성 데이터 안내·k-익명 존중·학생 데이터 거절·언어 따라가기 | 모델 동작은 실제 Copilot에서만 관찰된다 | Copilot Chat 접근(무료 Copilot Chat으로도 지침·API 액션·웹 검색은 가능, ms-research §2.2) |
| 응답 카드가 Copilot 안에서 어떻게 보이는지, 인용(title/subtitle) 표시, 첫 호출 때 허용 확인과 이후 GET 무확인 | 클라이언트 렌더링 | 위와 같음. 로컬에서는 `adaptivecards` SDK로 펼친 카드만 확인함(`docs/response-cards.png`) |
| WebSearch 범위 제한이 실제로 지켜지는지, 대화 시작 문구·면책 문구 표시 | 클라이언트 | 위와 같음 |
| API 호출 자체 | `adoption.example.com`이 아직 없다(`curl` exit 6, DNS 없음). Copilot은 Microsoft 클라우드에서 호출하므로 `127.0.0.1`은 쓸 수 없다 | 공개 https 호스트(Cloudflare Access 제외, 앱 단 레이트 리밋), 배포는 사용자 승인 후 |
| API 키 변형 (`apiKey/register`, Developer Portal auth config) | 토큰 저장소에 등록 | M365 로그인 |
| `privacyUrl`·`termsOfUseUrl`(`https://example.com/privacy`, `/terms`) | 자리표시자. 아직 페이지가 없다 | 게시 전에 페이지를 만든다 |

## 문서끼리 어긋나서 고른 것

1. **확인 프롬프트 확장 이름:** [Confirmation prompts 문서](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/api-plugin-confirmation-prompts)는 `x-openai-isConsequential`, [plugin manifest 2.4](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/plugin-manifest-2.4) 본문과 스키마 설명은 `x-oai-isConsequential`이라고 쓴다. OpenAPI에는 `x-openai-isConsequential: false`를 넣고, 매니페스트에도 `confirmation: {type: "None", isNonConsequential: true}`를 넣었다. 어느 쪽이든 GET은 첫 허용 뒤 다시 묻지 않는 것이 기본 동작이다.
2. **API 키 위치:** [API key 인증 문서](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/plugin-authentication-api-key)는 bearer·헤더·쿼리를 모두 지원한다고 하지만 [Known issues](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/known-issues)는 헤더·쿼리·쿠키 API 키를 미지원으로 적는다. 양쪽이 모두 허용하는 **bearer(`Authorization: Bearer`)**로 만들었다.
3. **namespace 규칙:** 문서는 `^[A-Za-z0-9]+`, v2.4 스키마는 `^[A-Za-z0-9-]+$`. 둘 다 만족하는 `adoptionmetrics`를 썼다.
4. **`security_info.data_handling`:** 문서에는 `DataExport`가 있지만 v2.4 스키마 enum에는 없다. 쓰지 않았다(`GetPublicData`, API 키 변형은 `GetPrivateData`).
5. **Adaptive Card 1.5 스키마는 `additionalProperties: false`:** 템플릿 언어 키(`$data`, `$when`)와 Teams 전용 `msteams` 속성을 거부한다. 응답 템플릿은 템플릿 키를 뺀 구조 + 펼친 카드로 검사했고, 주간 알림 카드는 `msteams`(전체 폭)를 쓰지 않았다.
