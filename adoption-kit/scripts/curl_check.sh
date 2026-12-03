#!/bin/sh
# 실행 중인 서버의 모든 계약 엔드포인트를 curl로 호출하고 상태 코드·본문 앞부분을 출력한다.
# 사용법: sh scripts/curl_check.sh [BASE]   (기본 http://127.0.0.1:8000)
BASE="${1:-http://127.0.0.1:8000}"
check() {
  expected="$1"; path="$2"
  out=$(curl -sS -w '\n%{http_code}' "$BASE$path")
  code=$(printf '%s' "$out" | tail -n 1)
  body=$(printf '%s' "$out" | sed '$d' | tr -d '\n' | cut -c1-150)
  mark="OK "; [ "$code" = "$expected" ] || mark="BAD"
  printf '%s %s %-62s %s\n' "$mark" "$code" "$path" "$body"
}
check 200 "/healthz"
check 200 "/api/v1/summary"
check 200 "/api/v1/summary?period=D7"
check 200 "/api/v1/summary?period=D90"
check 200 "/api/v1/summary?period=D180"
check 200 "/api/v1/schools"
check 200 "/api/v1/schools?period=D28&level=middle&status=stalled&sort=habitualRate&order=asc&limit=3"
check 200 "/api/v1/schools?level=high&sort=name&order=asc&limit=2&offset=2"
check 200 "/api/v1/schools?status=leading&sort=trendDelta&order=desc&limit=1"
check 200 "/api/v1/schools/ES-004?period=D28"
check 200 "/api/v1/insights?period=D28&limit=3"
check 200 "/openapi.json"
check 200 "/openapi.yaml"
check 200 "/"
check 400 "/api/v1/summary?period=D30"
check 400 "/api/v1/schools?limit=51"
check 400 "/api/v1/schools?sort=licensedUsers"
check 400 "/api/v1/insights?limit=0"
check 404 "/api/v1/schools/XX-999"
check 404 "/api/v1/unknown"
echo "--- headers /api/v1/summary"
curl -sS -D - -o /dev/null "$BASE/api/v1/summary" -H 'Origin: https://evil.example' | grep -iE 'content-security|x-frame|x-content|referrer|cache-control|access-control' || true
