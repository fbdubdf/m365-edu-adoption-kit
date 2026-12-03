# Test fixtures

| File | What | Source |
|---|---|---|
| `adaptive-card-1.5.0.schema.json` | Official Adaptive Card 1.5 JSON schema (draft-06) | `https://raw.githubusercontent.com/microsoft/AdaptiveCards/main/schemas/1.5.0/adaptive-card.json`, fetched 2026-10-29T00:28Z, last changed upstream in commit `93695cf2df1117ab08e36ebe707d0ced18e4e9b3` (2021-11-15). sha256 `32c91fb285180a266a55b3475dd0396e63fe079311714d3a14963b41f5e17920`. `adaptivecards.io/schemas/1.5.0/adaptive-card.json` returns 404; the site only serves the latest schema. |
| `api/*.json` | Fake responses for the adoption metrics API | Hand-written to match docs/PLAN.md (A↔B contract) and the shapes adoption-kit returns: rates in percent (0–100), deltas in percentage points, `kAnonymity` integer, `status: null` when `suppressed`. All synthetic. |

Refresh the schema (needs network):

```sh
curl -sSL -o tests/fixtures/adaptive-card-1.5.0.schema.json \
  https://raw.githubusercontent.com/microsoft/AdaptiveCards/main/schemas/1.5.0/adaptive-card.json
```
