import argparse
import os

from app.domain.contracts import PROFILE


def parser():
    root = argparse.ArgumentParser(prog="python3 -m app", description=PROFILE["summary"])
    root.add_argument("--db", default=os.environ.get("CATALOG_DB", "data/catalog.sqlite3"),
                      help="SQLite state file")
    root.add_argument("--actor", default="local-operator")
    root.add_argument("--role", choices=("editor", "publisher", "viewer"), default="publisher")
    commands = root.add_subparsers(dest="command", required=True)
    for name, help_text in {
        "seed": "Load the local sample data", "profile": "Print fields and operation names",
        "demo": "Run the sample catalog and query cases", "status": "Check database and active generation",
        "releases": "Inspect release and policy history",
    }.items():
        commands.add_parser(name, help=help_text)
    search = commands.add_parser("search", help="Run a query from JSON")
    search.add_argument("input")
    search.add_argument("--observe", action="store_true")
    preview = commands.add_parser("preview", help="Preview a staged policy on a draft snapshot")
    preview.add_argument("input")
    for name in ("ingest", "stage", "publish", "rollback", "operate"):
        edit = commands.add_parser(name, help="Apply a versioned JSON change")
        edit.add_argument("input")
        edit.add_argument("--key", required=True, help="Retry key, unique per actor")
    responses = commands.add_parser("feedback", help="Record feedback on a visible result")
    responses.add_argument("input")
    metrics = commands.add_parser("measurements", help="Read indicators for a released version")
    metrics.add_argument("generation", type=int)
    changes = commands.add_parser("deltas", help="Page through staged change metadata")
    changes.add_argument("--after", type=int, default=0)
    changes.add_argument("--ceiling", type=int)
    changes.add_argument("--limit", type=int, default=25)
    events = commands.add_parser("audit", help="Read the mutation trail")
    events.add_argument("--after", type=int, default=0)
    serve = commands.add_parser("serve", help="Start the standard-library HTTP service")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", default=8000, type=int)
    serve.add_argument("--seed", action="store_true")

    # 北街送牌业务切片：案卷初始化、公布状态报告、送牌单、开门公布、回执重试、商户查询、并发性能与交付物导出
    commands.add_parser("beijie-init", help="Seed the North Street eight-notice supplement case")
    bj_report = commands.add_parser("beijie-report", help="Report each North Street notice publication status")
    bj_report.add_argument("--out", help="Optional JSON output path")
    bj_manifest = commands.add_parser("beijie-manifest", help="Issue the attached 北街送牌单")
    bj_manifest.add_argument("--shift", choices=("morning", "evening"), default="morning")
    bj_manifest.add_argument("--at", type=int, default=None, help="Departure minute-of-day override")
    bj_manifest.add_argument("--key", default=None, help="Idempotency key for issuing the manifest")
    bj_manifest.add_argument("--out", help="Optional JSON output path")
    bj_publish = commands.add_parser("beijie-publish", help="Subsidy office publishes the 8 new notices at opening")
    bj_publish.add_argument("--at", type=int, default=9 * 60, help="Publication minute-of-day")
    bj_restore = commands.add_parser("beijie-restore", help="Retry an interrupted original-announcement restore receipt")
    bj_restore.add_argument("input", help="JSON file with order_no and notice_id, or - for stdin")
    bj_restore.add_argument("--key", required=True, help="Original restore idempotency key")
    bj_search = commands.add_parser("beijie-search", help="Merchant search over published North Street notices")
    bj_search.add_argument("input", help="JSON file with q, or - for stdin")
    bj_perf = commands.add_parser("beijie-perf", help="Run 7-window concurrent change-order query benchmark")
    bj_perf.add_argument("--windows", type=int, default=7)
    bj_perf.add_argument("--repeats", type=int, default=100)
    bj_artifacts = commands.add_parser("beijie-artifacts", help="Write the report and 北街送牌单 deliverables")
    bj_artifacts.add_argument("--out-dir", default="deliverables")
    return root
