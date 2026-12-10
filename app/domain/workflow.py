from .engine import evaluate
from .rewrite import compile_aliases


def publish(payload, records, policy, context):
    version = payload.get("version")
    if not isinstance(version, str) or not 1 <= len(version) <= 40 or version == policy["dictionary"]:
        raise ValueError("use a new dictionary version")
    raw = payload.get("aliases")
    aliases = compile_aliases(raw)
    programs = {row["program"] for row in records if row.get("kind") == "grant"}
    if any(targets - programs for targets in aliases.values()):
        raise ValueError("an alias references an unknown funding program")
    examples = payload.get("examples")
    if not isinstance(examples, list) or not 2 <= len(examples) <= 25:
        raise ValueError("two or more real consultation checks required")
    proposed = {**policy, "dictionary": version, "aliases": raw}
    districts = set()
    for fixture in examples:
        if not isinstance(fixture, dict) or not isinstance(fixture.get("query"), dict):
            raise ValueError("invalid consultation check")
        evidence = evaluate(fixture["query"], records, proposed, context)
        actual = next(iter(evidence["items"]), {}).get("id")
        if not actual or actual != fixture.get("expected"):
            raise ValueError("predicted destination failed its check")
        districts.add(fixture["query"].get("district"))
    if len(districts) < 2:
        raise ValueError("checks must cover two districts")
    return {"policy": proposed, "response": {"version": version, "validated": len(examples)}}


def apply(command, payload, records, policy, context):
    if command == "publish_aliases":
        return publish(payload, records, policy, context)
    if command != "close_round":
        raise ValueError("unknown grant operation")
    reason = payload.get("reason")
    if reason not in ("budget_exhausted", "window_cancelled", "office_suspension"):
        raise ValueError("choose an official closure reason")
    row = next((row for row in records if row.get("kind") == "grant" and row["id"] == payload.get("id")), None)
    if row is None or row.get("status") != "open":
        raise ValueError("round is unavailable")
    return {"changes": [{**row, "status": "closed", "closure": reason}],
            "response": {"round": row["round"], "status": "closed", "closure": reason}}
