"""Decisions depend on both the source span and the current speaker's turn."""

import unittest

from semantic_guard.nlp.japanese_decisions import parse


def read(*statements):
    sources = [
        {"id": f"source-{n}", "actor": actor, "text": text} for n, (actor, text) in enumerate(statements)
    ]
    return parse(sources)


class TurnBoundaries(unittest.TestCase):
    def test_elliptical_correction_keeps_the_edition_only_for_the_same_speaker(self):
        first = ("A", "文案pの第２版を採る。今のは間違いだ。")
        reply = ("A", "採らない。")
        same = read(first, reply)
        self.assertEqual([x["op"] for x in same], ["vote", "marker", "revise"])
        last = same[-1]
        self.assertEqual((last["subject"], last["version"], last["target_kind"]), ("p", 2, "wording"))
        self.assertEqual((last["source"], last["start"], last["stop"], last["sign"]), (1, 0, 5, "exclude"))

        # Both a speaker change and an intervening turn end the pending correction.
        for terms in ((first, ("B", reply[1])), (first, ("B", "提案qを採る。"), reply)):
            with self.subTest(terms=terms):
                rows = read(*terms)
                self.assertEqual((rows[1]["op"], rows[1]["subject"]), ("hold", "p"))
                self.assertEqual((rows[-1]["op"], rows[-1]["subject"]), ("hold", ""))
                self.assertNotIn("revise", [x["op"] for x in rows])

    def test_an_explicit_scope_does_not_transfer_to_another_speaker(self):
        title = ("A", "今回は表紙の採否を決める。")
        detail = "本文には提案pを採る。"
        outside = read(title, ("A", detail))[-1]
        self.assertEqual((outside["op"], outside["voice"]), ("mention", "outside"))
        own = read(title, ("B", detail))[-1]
        self.assertEqual(
            (own["op"], own["subject"], own["label"], own["sign"]), ("vote", "p", "本文", "support")
        )

    def test_adoption_does_not_overwrite_the_reported_speaker(self):
        quote, adoption = read(("A", "上司は「文案pを採る」と言った。"), ("A", "それでいく。"))
        self.assertEqual(quote["reported_by"], {"start": 0, "stop": 2, "exact": "上司"})
        self.assertEqual((quote["op"], quote["voice"]), ("quote", "quotation"))
        self.assertEqual((adoption["op"], adoption["voice"], adoption["source"]), ("adopt", "self", 1))
        self.assertEqual(adoption["target_kind"], "wording")
        self.assertNotIn("reported_by", adoption)

    def test_normalized_predicates_keep_the_original_span_and_pair_order(self):
        first, second, withdrawal = read(("A", "提案pを採り、提案qを採らない。後者の決定を撤回する。"))
        self.assertEqual((first["exact"], first["start"], first["stop"]), ("提案pを採り、", 0, 7))
        self.assertEqual((second["exact"], second["start"], second["stop"]), ("提案qを採らない。", 7, 16))
        self.assertEqual((first["subject"], first["sign"]), ("p", "support"))
        self.assertEqual((second["subject"], second["sign"]), ("q", "exclude"))
        self.assertEqual((withdrawal["op"], withdrawal["ordinal"]), ("cancel", 2))
