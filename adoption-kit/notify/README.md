# notify — 주간 Copilot 도입 요약을 Teams 채널로 (Track B2)

도입 지표 API에서 숫자를 읽어 **Adaptive Card 1.5** 카드 "주간 Copilot 도입 요약"을 만들고, Teams **Workflows**의 "When a Teams webhook request is received" 트리거 URL로 POST한다.

![주간 Copilot 도입 요약 카드](docs/card.png)

*`docs/card.png`: 테스트용 가짜 API 데이터로 만든 카드를 `adaptivecards` 3.0.6 JS SDK와 Teams 비슷한 host config로 렌더링한 그림이다. Teams 화면 캡처가 아니다. Track A 서버의 합성 데이터로 만든 카드는 `docs/card-live.png`.*

카드 내용: 요약 숫자(활성률·전주 대비, 습관화율, 활성 사용자/라이선스, 1인당 프롬프트, 학교 수), 정체 학교 TOP 3(하락 폭 큰 순), 챔피언 학교 TOP 3(습관화율 높은 순), 이번 주 할 일 3가지(인사이트에서 정체 → 미시작 → 연수 공백 → 챔피언 순으로 한 개씩), k-익명 안내, "대시보드 열기" 버튼. `dataMode`가 `synthetic`이면 "합성(가상) 데이터" 안내가 붙는다.

## 사용

```sh
cd adoption-kit
python -m notify.digest --dry-run                      # 요청 본문 JSON만 출력, 게시 안 함
TEAMS_WORKFLOW_URL='…' python -m notify.digest          # 게시
python -m notify.digest --period D7 --out /tmp/p.json  # 기간 변경, 본문을 파일로도 저장
```

| 환경 변수 | 기본값 | 설명 |
|---|---|---|
| `ADOPTION_API_BASE` | `http://127.0.0.1:8000` | 지표 API 주소. 이 패키지는 adoption-kit의 다른 코드를 import하지 않고 HTTP로만 읽는다 |
| `TEAMS_WORKFLOW_URL` | (없음) | Workflows 웹훅 URL. **비밀값**: 로그·오류·예외 어디에도 출력하지 않는다. https만 받는다(테스트용 localhost 제외) |
| `ADOPTION_DASHBOARD_URL` | `ADOPTION_API_BASE` + `/` | 카드 버튼 링크. Teams에서 열려면 https 공개 주소여야 한다 |

- 종료 코드: 0 성공, 1 API 오류, 2 설정 오류, 3 게시 실패.
- 표준 라이브러리만 쓴다(Python 3.12에서 확인). 테스트 의존성은 `notify/requirements.txt`.
- 시간 제한: 요청당 10초(`--timeout`). 재시도: 3회(`--retries`), 지수 백오프 + `Retry-After` 존중. 재시도 대상은 연결 오류·시간 초과·408/429/500/502/503/504이고, 그 밖의 4xx는 바로 멈춘다. 시간 초과 뒤 재시도는 드물게 같은 카드를 두 번 올릴 수 있다(주간 요약에서는 누락보다 낫다고 판단).
- 본문이 28 KB를 넘으면 보내지 않는다(Teams 웹훅 메시지 한도). 지금 카드는 실제로 보내는 형태로 약 9.6 KB(Track A 합성 데이터 기준).
- API가 `409 school_breakdown_unavailable`(보고서 사용자 이름 숨김)을 주면 학교 목록 없이 교육청 요약만 보낸다.

요청 본문 (공식 형식, [Teams 커넥터 참조 "Microsoft Teams Webhook" 절](https://learn.microsoft.com/en-us/connectors/teams/#microsoft-teams-webhook)):

```json
{
  "type": "message",
  "attachments": [
    {
      "contentType": "application/vnd.microsoft.card.adaptive",
      "contentUrl": null,
      "content": { "type": "AdaptiveCard", "version": "1.5", "body": [ … ] }
    }
  ]
}
```

같은 문서에 따르면 `type`은 항상 `"message"`, `attachments`의 각 항목은 `contentType`이 `application/vnd.microsoft.card.adaptive`, `contentUrl`은 `null`, `content`는 Adaptive Card JSON이다.

## 테스트

```sh
cd adoption-kit
python3.12 -m venv notify/.venv && notify/.venv/bin/pip install -r notify/requirements.txt
notify/.venv/bin/python -m pytest notify/tests          # 31 passed, 11 skipped (live 테스트는 기본 건너뜀)
notify/.venv/bin/python notify/docs/e2e_live.py --render  # Track A 서버를 띄워 실제 응답으로 확인 (11 passed)
```

- `tests/conftest.py`: `http.server`로 만든 **가짜 API**(`tests/fixtures/api/*.json`, PLAN.md 계약과 Track A 응답 모양)와 **모의 Workflows 수신기**(기본 202 Accepted, 응답 순서를 바꿔 429·5xx·400 재현). 둘 다 127.0.0.1 임시 포트.
- 카드는 공식 **Adaptive Card 1.5 JSON 스키마**(`tests/fixtures/adaptive-card-1.5.0.schema.json`, 출처는 `tests/fixtures/SOURCES.md`)로 `jsonschema` Draft 6 검증. 일부러 망가뜨린 카드는 실패하는지도 확인한다.
- 비밀값 테스트: 웹훅 URL에 `sig=SUPERSECRETSIGNATURE`를 넣고, 성공·429 재시도·500 실패·연결 거부·형식이 잘못된 URL(`http.client.InvalidURL`은 포트 값을 메시지에 그대로 넣는다) 경로에서 stdout·stderr·로그 어디에도 나오지 않는지 확인한다. 이 테스트로 실제 누출 경로 하나를 찾아 고쳤다.
- `jsonschema`가 없는 환경(예: adoption-kit의 `.venv`)에서는 스키마 테스트 5개만 건너뛴다. adoption-kit의 `pytest.ini`는 `testpaths = tests`라 기본 실행에는 이 폴더가 들어가지 않는다.
- `tests/test_live_contract.py`: `NOTIFY_LIVE_API_BASE`가 있을 때만 돈다. 실제 API의 필드 목록, 퍼센트 단위, 숨김 처리, 필터·정렬, 오류 `{error, code}` 모양을 확인한다.

카드 그림 다시 만들기 (Playwright는 `pixel-plaza/node_modules`, `adaptivecards`·`markdown-it`은 `copilot-agent/node_modules`를 쓴다):

```sh
notify/.venv/bin/python notify/docs/make_sample.py
node notify/docs/render-card.mjs notify/docs/sample-payload.json notify/docs/card.png 520
```

## 교사(관리자 아님)가 Teams 채널에 Workflows 웹훅 만들기

관리자 권한은 필요 없다. 웹훅 템플릿과 Teams 웹훅 트리거는 프리미엄 라이선스가 필요 없다([Support](https://support.microsoft.com/en-us/office/create-incoming-webhooks-with-workflows-for-microsoft-teams-8ae491c7-0394-4861-ba59-055e33f75498)). 다만 학교 테넌트에서 Workflows(Power Automate) 앱이 막혀 있으면 정보 담당자에게 허용을 요청해야 한다.

1. Teams에서 요약을 받을 팀의 채널로 간다.
2. 채널 이름 옆 **…(추가 옵션)** → **Workflows**를 고른다.
3. 템플릿 **"Send webhook alerts to a channel"**(채널에 웹훅 알림 보내기)을 검색해 고른다.
   - 이 스크립트는 인증 없이 POST하므로 이 템플릿이 맞다. "…from specific people…", "…from people in an org…" 템플릿은 호출자 인증을 요구하는 다른 인증 방식이라 이 스크립트로는 게시되지 않는다(템플릿마다 인증 방식이 다르다: [Support](https://support.microsoft.com/en-us/office/create-incoming-webhooks-with-workflows-for-microsoft-teams-8ae491c7-0394-4861-ba59-055e33f75498), [트리거 설명](https://learn.microsoft.com/en-us/connectors/teams/#microsoft-teams-webhook)).
4. 팀과 채널을 확인하고 **저장**한다.
5. 만들어지면 흐름 상세 화면에서 **웹훅 URL을 복사**한다(나중에 Power Automate 디자이너에서 흐름을 열어도 볼 수 있다).
6. URL을 서버의 비밀 파일에만 둔다. 예: `~/.config/adoption-kit/notify.env` (권한 600)
   ```sh
   TEAMS_WORKFLOW_URL='https://…'
   ADOPTION_API_BASE='http://127.0.0.1:8000'
   ADOPTION_DASHBOARD_URL='https://adoption.example.com/'
   ```
   저장소, 메신저, 공문, 화면 공유에 붙이지 않는다. URL만 알면 누구나 그 채널에 게시할 수 있다. 새어 나갔으면 흐름을 지우고 새로 만들어 URL을 바꾼다.
7. 먼저 `python -m notify.digest --dry-run`으로 카드를 보고, 그다음 한 번 게시해 채널을 확인한다.
8. 매주 보내기 (예: 월요일 08:30, 서버가 KST 기준일 때 crontab):
   ```cron
   30 8 * * 1  cd /path/to/adoption-kit && set -a && . ~/.config/adoption-kit/notify.env && set +a && .venv/bin/python -m notify.digest >> ~/.local/state/adoption-kit/notify.log 2>&1
   ```

알아 둘 점 ([Learn: Incoming webhook](https://learn.microsoft.com/en-us/microsoftteams/platform/webhooks-and-connectors/how-to/add-incoming-webhook)):

- 게시자는 Workflows 기본 봇(Flow bot)으로 표시되고 이름·아이콘을 바꿀 수 없다.
- 흐름은 채널이 아니라 **만든 사람(소유자)**에게 묶인다. 담당 교사가 전보·퇴직하면 흐름이 멈출 수 있으니 동료 교사를 **공동 소유자**로 추가해 둔다.
- 메시지 한도 28 KB, 초당 4건을 넘으면 제한된다(이 스크립트는 주 1건).
- 공유 채널은 지원된다. 비공개 채널은 Power Automate 포털에서 설정할 수 있고, Workflows 앱 안에서의 선택은 2026-04-20까지 배포됐다([Dev Blog](https://devblogs.microsoft.com/microsoft365dev/retirement-of-office-365-connectors-within-microsoft-teams/)).

## 왜 Workflows인가: Office 365 커넥터 종료

- Teams의 Office 365 Connectors(커넥터 기반 Incoming Webhook 포함)는 **2026-05-18에 비활성화를 시작해 2026-05-22에 끝났다**. 이후 커넥터 기반 웹훅은 동작하지 않는다. 마감은 여러 번 미뤄졌다(2025-10-28 공지에서 2026-03-31로, 2026-02-05 공지에서 2026-04-30으로, 2026-04-14 최종 공지에서 5월 롤아웃 확정) ([Microsoft 365 Developer Blog](https://devblogs.microsoft.com/microsoft365dev/retirement-of-office-365-connectors-within-microsoft-teams/)).
- 대체 방법은 Workflows 앱의 웹훅 템플릿이나 "When a Teams webhook request is received" 트리거다 ([Learn: Incoming webhook](https://learn.microsoft.com/en-us/microsoftteams/platform/webhooks-and-connectors/how-to/add-incoming-webhook), [Support](https://support.microsoft.com/en-us/office/create-incoming-webhooks-with-workflows-for-microsoft-teams-8ae491c7-0394-4861-ba59-055e33f75498)).
- Workflows 웹훅은 Adaptive Card와 MessageCard를 모두 받지만 MessageCard의 HttpPost 버튼은 동작하지 않는다. 대화형 요소가 필요하면 Adaptive Card를 쓴다(같은 출처). 이 카드는 Adaptive Card 1.5이고 버튼은 `Action.OpenUrl` 하나다.
- 옛 Office 웹훅과 달리 이 트리거는 누가 호출할 수 있는지(누구나 / 테넌트 사용자 / 지정한 사용자)를 고를 수 있다 ([트리거 설명](https://learn.microsoft.com/en-us/connectors/teams/#microsoft-teams-webhook)).
- Teams는 Adaptive Card 1.6 이하를 렌더링한다 ([Cards reference](https://learn.microsoft.com/en-us/microsoftteams/platform/task-modules-and-cards/cards/cards-reference)). 1.5로 맞췄다.

## 테넌트에서만 확인되는 것

- 실제 Teams 채널 렌더링(폰트, 색, 좁은 모바일 폭). 로컬에서는 `adaptivecards` SDK로 520px·360px만 확인했다.
- Workflows 트리거의 실제 응답 코드와 제한 동작, 학교 테넌트에서 Workflows 사용 허용 여부.
- 공식 Adaptive Card 1.5 스키마는 Teams 전용 `msteams` 속성(전체 폭 카드 등)을 거부하므로 쓰지 않았다. 그래서 Teams에서는 기본 폭으로 보인다.
