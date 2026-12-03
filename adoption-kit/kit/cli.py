"""명령줄: python -m kit {synth, ingest, serve, report, openapi, keygen}"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

from .config import KIT_ROOT, load_config
from .graph import RedactingFilter

DEFAULT_DATA = KIT_ROOT / "data" / "synthetic"
DEFAULT_STORE = KIT_ROOT / "out" / "store"


def _setup_logging(verbose: bool) -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.addFilter(RedactingFilter())
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO if verbose else logging.WARNING)
    # httpx는 요청 URL을 INFO로 남긴다. 사전 인증 다운로드 URL이 찍히지 않게 WARNING으로 올린다.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def cmd_synth(args: argparse.Namespace) -> int:
    from . import synth

    m = synth.generate(args.out, seed=args.seed, n_schools=args.schools, weeks=args.weeks,
                       end=date.fromisoformat(args.end), concealed=args.concealed)
    print(f"합성 데이터 생성: {args.out} (학교 {m['schools']}곳, 교직원 {m['staff']}명, "
          f"Copilot 라이선스 {m['licensedUsers']}명, 주간 스냅숏 {len(m['weeks'])}개, seed={m['seed']})")
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    from . import privacy

    cfg = load_config(args.config)
    if args.graph:
        from . import graph

        if not args.roster:
            print("오류: --graph에는 --roster(UPN→학교 명단 CSV)가 필요합니다.", file=sys.stderr)
            return 2
        key, ephemeral = privacy.load_key(required=True)
        pseudo = privacy.Pseudonymizer(key)
        roster = privacy.load_roster(Path(args.roster), pseudo)
        settings = graph.GraphSettings.from_env()
        with graph.GraphReportsClient(graph.msal_token_provider(settings)) as client:
            batch = graph.pull_batch(client, pseudo, fmt=args.format)
        meta = privacy.ingest_batches([batch], roster, Path(args.store), cfg, "graph", "graph", ephemeral, args.replace)
    else:
        src = Path(args.source)
        roster = Path(args.roster) if args.roster else (src / "roster.csv" if (src / "roster.csv").exists() else None)
        meta = privacy.ingest_directory(src, roster, Path(args.store), cfg, replace=args.replace)
    print(f"집계 저장소: {args.store} (데이터 {meta['dataMode']}, 스냅숏 {len(meta['snapshots'])}개, "
          f"학교 {len(meta['schools'])}곳, k={meta['kAnonymity']})")
    for n in meta["notices"]:
        print(f"참고: {n}")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .api import create_app

    app = create_app(args.store, load_config(args.config))
    uvicorn.run(app, host=args.host, port=args.port, log_level="info", proxy_headers=False, server_header=False)
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    from .metrics import Metrics
    from .report import write_report

    m = Metrics(args.store, load_config(args.config))
    path = write_report(m, args.period, args.out)
    print(f"보고서: {path}")
    return 0


def cmd_openapi(args: argparse.Namespace) -> int:
    from .openapi_spec import spec_json, spec_yaml

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "openapi.yaml").write_text(spec_yaml(), encoding="utf-8")
    (out / "openapi.json").write_text(spec_json(), encoding="utf-8")
    print(f"OpenAPI 3.0.3: {out / 'openapi.yaml'}, {out / 'openapi.json'}")
    return 0


def cmd_keygen(args: argparse.Namespace) -> int:
    from .privacy import write_new_key

    p = write_new_key(args.out)
    print(f"HMAC 키 파일을 만들었습니다(권한 600): {p}\n  export ADOPTION_KIT_HMAC_KEY_FILE={p}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m kit", description="Copilot 도입 지표 키트")
    p.add_argument("--config", help="config.toml 경로(기본: 저장소의 config.toml)")
    p.add_argument("-v", "--verbose", action="store_true", help="진행 로그 출력")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("synth", help="합성 데이터(Graph 보고서 CSV 구조) 생성")
    s.add_argument("--out", default=str(DEFAULT_DATA))
    s.add_argument("--seed", type=int, default=42)
    s.add_argument("--schools", type=int, default=200)
    s.add_argument("--weeks", type=int, default=12)
    s.add_argument("--end", default="2026-10-26", help="마지막 보고서 새로 고침 날짜(YYYY-MM-DD)")
    s.add_argument("--concealed", action="store_true", help="사용자 이름이 숨김 처리된 보고서로 생성")
    s.set_defaults(func=cmd_synth)

    i = sub.add_parser("ingest", help="CSV 폴더 또는 Graph 실시간 호출 → 가명·k-익명 집계 저장소")
    src = i.add_mutually_exclusive_group()
    src.add_argument("--from", dest="source", default=str(DEFAULT_DATA), help="보고서 CSV 폴더(하위 폴더 포함)")
    src.add_argument("--graph", action="store_true", help="Microsoft Graph에서 직접 받기(환경 변수 인증)")
    i.add_argument("--roster", help="명단 CSV(userPrincipalName,schoolId,schoolName,level)")
    i.add_argument("--store", default=str(DEFAULT_STORE))
    i.add_argument("--format", choices=["csv", "json"], default="csv", help="--graph 응답 형식")
    i.add_argument("--replace", action="store_true", help="기존 스냅숏을 지우고 새로 쓰기")
    i.set_defaults(func=cmd_ingest)

    v = sub.add_parser("serve", help="API + 대시보드 서버")
    v.add_argument("--store", default=str(DEFAULT_STORE))
    v.add_argument("--host", default="127.0.0.1")
    v.add_argument("--port", type=int, default=8000)
    v.set_defaults(func=cmd_serve)

    r = sub.add_parser("report", help="인쇄용 한국어 보고서(HTML) 생성")
    r.add_argument("--store", default=str(DEFAULT_STORE))
    r.add_argument("--period", choices=["D7", "D28", "D90", "D180"], default="D28")
    r.add_argument("--out", default=str(KIT_ROOT / "out" / "report.html"))
    r.set_defaults(func=cmd_report)

    o = sub.add_parser("openapi", help="OpenAPI 3.0.3 문서 파일 다시 만들기")
    o.add_argument("--out", default=str(KIT_ROOT / "openapi"))
    o.set_defaults(func=cmd_openapi)

    k = sub.add_parser("keygen", help="HMAC 키 파일 만들기(저장소 밖 권장)")
    k.add_argument("--out", default=str(Path.home() / ".config" / "adoption-kit" / "hmac.key"))
    k.set_defaults(func=cmd_keygen)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    _setup_logging(args.verbose)
    try:
        return args.func(args)
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1
