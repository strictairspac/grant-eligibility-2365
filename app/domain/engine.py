from collections import Counter
from dataclasses import dataclass

from .rewrite import compile_aliases, resolve


def number(value, field, low=0, high=1000000000):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"invalid {field}")
    return value


@dataclass(frozen=True)
class Applicant:
    district: str | None
    day: int
    actor_type: str
    quote: int
    round: str | None

    @classmethod
    def parse(cls, query, policy):
        district, reason, choice = (query.get(key) for key in ("district", "actor_type", "round"))
        if district is not None and district not in policy["districts"] or reason not in policy["actors"]:
            raise ValueError("invalid district or ownership category")
        if choice is not None and (not isinstance(choice, str) or not choice.strip() or len(choice) > 30):
            raise ValueError("invalid funding round")
        return cls(district, number(query.get("day"), "filing day", 1, 366), reason,
                   number(query.get("quote_cents"), "quote", 1), choice)


def offer(row, applicant):
    start = number(row.get("opens"), "opening day", 1, 366)
    end = number(row.get("closes"), "closing day", start + 1, 367)
    if row.get("status") != "open" or not start <= applicant.day < end:
        return None, "out_of_window"
    if applicant.round is not None and row.get("round") != applicant.round:
        return None, "different_round"
    actors = row.get("eligible")
    if not isinstance(actors, list):
        raise ValueError("missing eligibility categories")
    if applicant.actor_type not in actors:
        return None, "ownership"
    cap = number(row.get("max_cents"), "maximum", 1)
    left = number(row.get("unspent"), "balance")
    amount = min(cap, applicant.quote)
    if amount > left:
        return None, "funds_exhausted"
    return {"id": row["id"], "program": row["program"], "round": row["round"], "deadline": end,
            "amount_within_cap_cents": amount, "full_quote_within_cap": amount == applicant.quote}, None


def evaluate(query, records, policy, context):
    applicant = Applicant.parse(query, policy)
    intent = resolve(query.get("text"), compile_aliases(policy["aliases"]))
    result = {"items": [], "query_evidence": list(intent.spans), "dictionary": policy["dictionary"]}
    if not intent.candidates:
        return {**result, "state": "conflicting_labels" if len(intent.spans) > 1 else "unknown_label"}
    if applicant.district is None:
        return {**result, "state": "ask_district"}
    candidates = [row for row in records if row.get("kind") == "grant" and row.get("district") == applicant.district
                  and row.get("program") in intent.candidates]
    if len({row["program"] for row in candidates}) > 1:
        return {**result, "state": "ask_program"}
    options, skipped = [], Counter()
    for row in candidates:
        try:
            item, reason = offer(row, applicant)
        except ValueError:
            skipped["bad_funding_record"] += 1
            continue
        if reason:
            skipped[reason] += 1
        else:
            options.append(item)
    options.sort(key=lambda item: (-item["amount_within_cap_cents"], item["deadline"], item["id"]))
    return {**result, "items": options, "state": "matched" if options else "no_current_round", "skipped": dict(skipped)}
