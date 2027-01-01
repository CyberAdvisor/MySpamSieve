# Change log: v3.1.0 (2027-01-01) Verify alternative conditions and exceptions.
import unittest

from tests.pretend import rule
import common
import rules


def fields(**given):
    return {"subject": "", "from": "", "to": "", "body": "", **given}


class Rules(unittest.TestCase):
    def first(self, items, **given):
        ready, wrong = rules.compile_rules(items)
        self.assertEqual(wrong, [])
        found = rules.first_match(fields(**given), ready)
        return found and found.name

    def test_old_rule_works_unchanged(self):
        old = {"name": "A", "field": "subject", "pattern": "free.*prize|you.?ve won", "perm_delete": True, "last_hit": "2026-01-01"}
        self.assertEqual(self.first([old], subject="A FREE big Prize"), "A")
        self.assertIsNone(self.first([old], subject="Hello", body="free prize"))

    def test_every_condition_and_no_exception(self):
        item = {"name": "P", "all": [{"field": "from", "match": "contains", "pattern": "paypal"},
                                     {"field": "body", "match": "contains", "pattern": "call to cancel"}],
                "except": [{"field": "from", "match": "contains", "pattern": "@paypal.com"},
                           {"field": "subject", "match": "is", "pattern": "receipt"}]}
        self.assertEqual(self.first([item], **{"from": "PayPal <x@evil.example>"}, body="Call to\r\n  CANCEL now"), "P")
        self.assertIsNone(self.first([item], **{"from": "PayPal <x@evil.example>"}, body="hello"))
        self.assertIsNone(self.first([item], **{"from": "PayPal <x@paypal.com>"}, body="call to cancel"))
        self.assertIsNone(self.first([item], **{"from": "PayPal <x@evil.example>"}, body="call to cancel", subject="Receipt"))

    def test_alternatives_share_exceptions_and_respect_order(self):
        item = {"name": "Either", "any": [rule("", "subject", "deal"), rule("", "body", "reward")],
                "except": [rule("", "from", "library@example.org", "address"), rule("", "subject", "receipt")]}
        fallback = rule("Next", "body", "reward")
        self.assertEqual(self.first([item], subject="Deal"), "Either")
        self.assertEqual(self.first([item, fallback], body="Reward"), "Either")
        self.assertEqual(self.first([item, fallback], subject="Deal", body="Reward"), "Either")
        self.assertIsNone(self.first([item], body="ordinary"))
        self.assertEqual(self.first([item, fallback], subject="Receipt", body="Reward"), "Next")
        self.assertIsNone(self.first([item], subject="Deal", **{"from": "library@example.org"}))
        self.assertEqual(rules.evaluate(rules.compile_rule(item), fields(subject="Deal", unreadable=True)), "unknown")

    def test_invalid_alternatives_skip_entire_rule(self):
        valid = rule("", "subject", "deal")
        for item in ({"any": []}, {"any": "all"}, {"any": [valid, {}]}, {"any": [valid], "all": [valid]},
                     {"any": [valid], "except": [{}]}, {**valid, "any": [valid]}):
            with self.assertRaises(rules.Mistake):
                rules.compile_rule(item)

    def test_plain_matches_are_plain(self):
        self.assertIsNone(self.first([rule("A", "subject", "a.c")], subject="abc"))
        self.assertEqual(self.first([rule("A", "subject", "50% (off)")], subject="now 50% (OFF)!"), "A")
        self.assertIsNone(self.first([rule("A", "subject", "hello", "is")], subject="hello you"))

    def test_address(self):
        item = [rule("A", "from", "bob@shop.com", "address")]
        for sender, caught in (("Bob <bob@shop.com>", True), ("BOB@SHOP.COM", True), ("x <notbob@shop.com>", False),
                               ("x <bob@shop.com.evil.example>", False), ('"bob@shop.com" <x@evil.example>', False)):
            self.assertEqual(bool(self.first(item, **{"from": sender})), caught, sender)

    def test_order_decides(self):
        self.assertEqual(self.first([rule("one", "subject", "x"), rule("two", "subject", "x")], subject="x"), "one")

    def test_a_mistake_skips_the_whole_rule(self):
        good = {"field": "subject", "pattern": "x"}
        bad = [{"name": "r", "field": "subject", "pattern": ""}, {"name": "r", "field": "subject", "pattern": "  "},
               {"name": "r", "field": "subject", "pattern": "(a"}, {"name": "r", "field": "cc", "pattern": "x"},
               {"name": "r", "field": "subject", "pattern": 5}, {"name": "r", "all": []}, {"name": "r", "all": good},
               {"name": "r", "all": [good], "field": "subject"}, {"name": "r", "all": [good, {"field": "body"}]},
               {"name": "r", "all": [good], "except": [{"field": "from", "pattern": "("}]}, {"name": "r", "all": [good], "except": good},
               {"name": "r", "match": "like", **good}, {"name": "r", "enabled": "false", **good}, "words", {}, None]
        for item in bad:
            ready, wrong = rules.compile_rules([item])
            self.assertEqual((ready, len(wrong)), ([], 1), item)
        self.assertEqual(rules.compile_rules([{"name": "r", "enabled": False, "pattern": ""}]), ([], []))

    def test_runaway_pattern_is_dropped_and_the_next_rule_used(self):
        ready, _ = rules.compile_rules([rule("slow", "body", r"(a+)+$", "regex"), rule("next", "subject", "x")])
        dropped, before = [], rules.SLOW_SECONDS
        rules.SLOW_SECONDS = 0.2
        try:
            found = rules.first_match(fields(body="a" * 40 + "!", subject="x"), ready, dropped.append)
        finally:
            rules.SLOW_SECONDS = before
        self.assertEqual((found.name, [r.name for r in dropped], [r.name for r in ready]), ("next", ["slow"], ["next"]))


class HeadersAsShown(unittest.TestCase):
    """A rule must catch a header however it was written, if it reads the same."""
    def test_split_and_odd_spaces(self):
        words = "Re: Special Offer for Garden Furniture"
        old = {"name": "Offer", "field": "subject", "pattern": r"\b(Purchase|Offer)\b.*Garden Furniture"}
        plain = {"name": "Plain", "all": [{"field": "subject", "match": "is", "pattern": words}]}
        for subject in (words, words.replace("n F", "n\r\n F"), words.replace("r G", "r\r\n\tG"), words.replace("n F", "n  F"),
                        "=?utf-8?Q?Re:_Special_Offer_for_Garden=C2=A0Furniture?=", "=?utf-8?Q?Re:_Special_Offer_for_Gar=E2=80=8Bden_Furniture?="):
            fields = common.extract_fields(common.parse_message(f"From: a@b.example\r\nSubject: {subject}\r\n\r\nText".encode()))
            for item in (old, plain):
                self.assertTrue(rules.matches(rules.compile_rule(item), fields), (item["name"], subject))
            kept = {"name": "Kept", "all": [{"field": "from", "match": "contains", "pattern": "@"}], "except": plain["all"]}
            self.assertFalse(rules.matches(rules.compile_rule(kept), fields), subject)
