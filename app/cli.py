from pathlib import Path
import json
import logging
import signal
import sys

from app.access import cli_actor, from_environment
from app.cli_args import parser
from app.errors import BusinessError, PayloadTooLarge
from app.http_api import create_server
from app.jsoncodec import MAX_BODY, dump, load, object_value
from app.service import CatalogService


def input_file(path):
    if path == "-":
        raw = sys.stdin.buffer.read(MAX_BODY + 1)
    else:
        with Path(path).open("rb") as handle:
            raw = handle.read(MAX_BODY + 1)
    if len(raw) > MAX_BODY:
        raise PayloadTooLarge("JSON input exceeds 1 MiB")
    return object_value(load(raw))


def write_json_file(path, value):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def stop_server(_signum, _frame):
    raise KeyboardInterrupt


def command_handler(args, service, actor):
    command = args.command
    if command == "serve":
        tokens = from_environment()
        if args.seed:
            service.seed()
        previous_handler = signal.signal(signal.SIGTERM, stop_server)
        with create_server((args.host, args.port), service, tokens) as server:
            print(dump({"status": "listening", "port": server.server_port}), flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                return None
            finally:
                signal.signal(signal.SIGTERM, previous_handler)
    if command in {"seed", "profile", "demo", "status"}:
        return getattr(service, command)()
    if command == "releases":
        return service.info(actor)
    if command == "deltas":
        return service.deltas(actor, args.after, args.ceiling, args.limit)
    if command == "audit":
        return {"events": service.events(actor, args.after)}
    if command == "measurements":
        return service.measurements(actor, args.generation)
    if command == "beijie-init":
        return service.beijie.seed_case(actor)
    if command == "beijie-report":
        result = service.beijie.report(actor)
        if args.out:
            write_json_file(args.out, result)
        return result
    if command == "beijie-manifest":
        result = service.beijie.issue_manifest(actor, args.shift, args.at, args.key)
        if args.out:
            write_json_file(args.out, result)
        return result
    if command == "beijie-publish":
        return service.beijie.publish_new_notices(actor, args.at)
    if command == "beijie-perf":
        return service.beijie.perf(actor, args.windows, args.repeats)
    if command == "beijie-artifacts":
        return service.beijie.export_artifacts(actor, args.out_dir)
    if command == "beijie-restore":
        body = input_file(args.input)
        return service.beijie.restore(actor, body.get("order_no"), body.get("notice_id"), args.key)
    if command == "beijie-search":
        body = input_file(args.input)
        return service.beijie.search_notices(actor, body.get("q", ""))
    body = input_file(args.input)
    if command == "search":
        return service.search(actor, body, args.observe)
    if command == "preview":
        return service.preview(actor, body)
    if command == "feedback":
        return service.add_feedback(actor, body)
    return service.edit(actor, command, body, args.key)


def main(argv=None):
    args = parser().parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    try:
        actor = cli_actor(args.actor, args.role)
        service = CatalogService(args.db)
        result = command_handler(args, service, actor)
        if result is not None:
            print(dump(result))
    except BusinessError as error:
        print(dump(error.body()), file=sys.stderr)
        return 2
    except (ValueError, OSError) as error:
        print(dump({"error": "configuration", "message": str(error)}), file=sys.stderr)
        return 2
    return 0
