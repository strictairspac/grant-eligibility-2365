from unittest import TestCase

from app.domain.contracts import DEMOS, OTHER_POLICY, POLICY, Q, RECORDS
from app.domain.engine import evaluate
from app.domain.rewrite import compile_aliases, resolve
from app.domain.workflow import apply


class FacadeRoundTests(TestCase):
    def check(self, **changes):
        return evaluate({**Q, **changes}, RECORDS, POLICY, {})

    def test_examples(self):
        for query, expected in DEMOS:
            self.assertEqual(next(iter(evaluate(query, RECORDS, POLICY, {})["items"]), {}).get("id"), expected)

    def test_unicode_and_exact_token_boundaries(self):
        self.assertEqual(self.check(text="ＦＡＰ 来信")["items"][0]["id"], "G-N6")
        self.assertEqual(self.check(text="preFAP")["state"], "unknown_label")

    def test_specific_phrase_disambiguates_acronym(self):
        parsed = resolve("FAP storefront repair", compile_aliases(POLICY["aliases"]))
        self.assertEqual(parsed.candidates, {"facade"})
        self.assertEqual(len(parsed.spans), 2)

    def test_conflicting_terms_ask_before_choosing(self):
        self.assertEqual(self.check(text="shop ramp storefront repair")["state"], "conflicting_labels")

    def test_quote_and_calendar_boundaries(self):
        self.assertEqual(self.check(day=100)["items"][0]["id"], "G-N7")
        self.assertTrue(self.check(quote_cents=600000)["items"][0]["full_quote_within_cap"])
        self.assertFalse(self.check(quote_cents=600001)["items"][0]["full_quote_within_cap"])

    def test_unapproved_tenant_is_filtered(self):
        self.assertEqual(self.check(actor_type="tenant-unapproved")["skipped"]["ownership"], 2)

    def test_alias_publication_checks_cross_district_destination(self):
        payload = {"version": "D13", "aliases": OTHER_POLICY["aliases"], "examples": [
            {"query": {**Q, "text": "front wall"}, "expected": "G-N6"},
            {"query": {**Q, "district": "shore"}, "expected": "G-S3"},
        ]}
        self.assertEqual(apply("publish_aliases", payload, RECORDS, POLICY, {})["policy"], OTHER_POLICY)
        payload["examples"][1]["expected"] = "G-N6"
        with self.assertRaisesRegex(ValueError, "failed"):
            apply("publish_aliases", payload, RECORDS, POLICY, {})

    def test_closed_round_releases_search_to_next_program_round(self):
        fresh = apply("close_round", {"id": "G-N6", "reason": "budget_exhausted"}, RECORDS, POLICY, {})["changes"][0]
        rows = [fresh if row["id"] == fresh["id"] else row for row in RECORDS]
        self.assertEqual(evaluate(Q, rows, POLICY, {})["items"][0]["id"], "G-N7")
