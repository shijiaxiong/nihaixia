"""核对讲义中可见的直接证据。题目和预期只供离线测试使用。"""

import contextlib
import io
import json
import unittest
from unittest.mock import patch

from scripts import ab_compare_upstream as ab
from scripts import local_retrieve_ext as ext
from scripts import nishi_retrieve as n


def cases(path):
    return json.loads((ab.ROOT / path).read_text(encoding="utf-8"))["cases"]


class DirectEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.titles = {e["a"]: e["t"] for e in n.load_index() if e["s"] == "shanghan"}
        cls.targets = [c for c in cases("scripts/eval_cases.json") if c["expect"].get("formula")]
        cls.names = n.load_formulas()[2] + [c["expect"]["formula"] for c in cls.targets]
        cls.adversarial = [c for c in cases("data/local/eval_cases_adversarial.json")
                           if c["kind"] != "out_of_scope"]

    def retrieve(self, q):
        with patch.object(n, "_local_cards", False):
            r = n.prepare(q)
            context = n.build_context(r, q)
        self.assertNotIn(ext.CARD_HEADER, context)
        material, marker, question = context.rpartition("【提问】\n")
        self.assertTrue(marker)
        self.assertEqual(question, q)
        visible = list(ab.visible_hits(r["classics"], material, n.MAX_SNIPPET_CHARS))
        return r, visible

    def test_formulas_without_cards(self):
        self.assertEqual(len(self.targets), 14)
        for case in self.targets:
            with self.subTest(case=case["id"]):
                r, visible = self.retrieve(case["q"])
                name = case["expect"]["formula"]
                self.assertFalse(n.unverified_formulas(name, r))
                self.assertIsNotNone(ab.formula_rank(n, visible, name, self.names))

    def test_adversarial_without_cards(self):
        self.assertEqual(len(self.adversarial), 18)
        for case in self.adversarial:
            with self.subTest(case=case["id"]):
                _, visible = self.retrieve(case["q"])
                self.assertIsNotNone(ab.clause_rank(visible, self.titles, case["source"]["songben"]))

    def test_independent_variants(self):
        path = ab.ROOT / "data/local/evidence_probes.jsonl"
        probes = list(map(json.loads, path.read_text(encoding="utf-8").splitlines()))
        self.assertEqual(len(probes), len({p["id"] for p in probes}))
        for p in probes:
            with self.subTest(probe=p["id"]):
                terms = n.symptom_terms(p["q"])
                self.assertTrue(set(p.get("terms", [])).issubset(terms))
                self.assertTrue(set(p.get("absent", [])).isdisjoint(terms))
                if "songben" in p:
                    _, visible = self.retrieve(p["q"])
                    self.assertIsNotNone(ab.clause_rank(visible, self.titles, p["songben"]))
                if "source" in p:
                    _, visible = self.retrieve(p["q"])
                    self.assertTrue(any(h["source"] == p["source"] and p["contains"] in h["title"]
                                        for _, h, _ in visible))

    def test_drinking_not_established(self):
        for q in ("喝水。隔天还是口渴。", "喝了水，但不是还很渴", "没怎么喝水还是渴",
                  "不能饮水，还是渴", "想饮水，仍口渴", "喝完水就吐，还是渴",
                  "喝完水" + "啊" * 13 + "还很渴", "还是口渴，后来才喝水"):
            with self.subTest(q=q):
                self.assertNotIn("渴不解", n.symptom_terms(q))

    def test_scope_and_formula_groups(self):
        self.assertIsNone(ext._source_scope(n, "伤寒论与金匮要略有何异同"))
        self.assertIsNone(ext._source_scope(n, "太阳病与阳明病"))
        for name in n.SUTRA_OUTLINE:
            self.assertEqual(ext._source_scope(n, name + "篇"), "shanghan")
        self.assertEqual(ext._source_scope(n, "金匮要略"), "jingui")
        ext._rank_index(n)
        ranker = ext._Ranker(n, "附子泻心汤证，附子，心下痞，其脉关上浮", ["附子泻心汤", "附子", "心下痞"])
        self.assertIn("附子泻心汤", ranker.named["附子泻心汤"].terms)
        self.assertIn("附子", ranker.terms)
        self.assertNotIn("附子泻心汤", ranker.terms)
        self.assertNotIn("泻心汤证", ranker.terms)
        comparison = ext._Ranker(n, "桂枝汤与麻黄汤怎么区分", ["桂枝汤", "麻黄汤"])
        self.assertFalse(comparison.masked)
        self.assertFalse(comparison.weights)

    def test_explain_independent_effects(self):
        probes = (("喝完水还很渴。", "FIX-001", 26),
                  ("我以为是附子泻心汤。心下痞，按之濡，其脉关上浮，怎么核对？", "FIX-002", 154))
        for q, fix, number in probes:
            with self.subTest(fix=fix), contextlib.redirect_stderr(io.StringIO()) as err, \
                    contextlib.redirect_stdout(io.StringIO()):
                n.main(["n", "--json", "--explain", q])
                report = json.loads(err.getvalue())
                title = self.titles[f"assets/shanghan/clause_{number:03d}.md"]
                slot = next(s for s in report["slots"] if s["title"] == title)
                self.assertIn(fix, slot["via"])
                self.assertIsNone(slot["rank_without"][fix])
                self.assertEqual(report["cap"] + report["reserve"], 8)

    def test_reject_indirect_or_partial_matches(self):
        h = dict(label="讲稿", title="桂枝加葛根汤", snippet="正文", source="shanghan", asset="")
        material = "【讲义片段】\n【讲稿·桂枝加葛根汤】\n正文\n\n" + ext.CARD_HEADER + "\n葛根汤"
        visible = list(ab.visible_hits([h], material, 20))
        self.assertIsNone(ab.formula_rank(n, visible, "葛根汤", self.names))
        self.assertEqual(ab.formula_rank(n, visible, h["title"], self.names), 1)
        self.assertFalse(list(ab.visible_hits([h], "【提问】\n" + material, 20)))
        self.assertFalse(list(ab.visible_hits([h], material.replace("正文", "正"), 20)))
        self.assertFalse(list(ab.visible_hits([h], material.replace("正文", "正文续"), 20)))
        nine = "【讲义片段】\n" + "\n\n".join(["【讲稿·桂枝加葛根汤】\n正文"] * 9)
        self.assertEqual(len(list(ab.visible_hits([h] * 9, nine, 20))), 8)
        asset = "assets/shanghan/clause_026.md"
        actual = dict(h, title=self.titles[asset], asset=asset)
        for change in (dict(source="jingui"), dict(asset=""), dict(title="二六、错引")):
            self.assertIsNone(ab.clause_rank([(1, dict(actual, **change), "")], self.titles, 26))


if __name__ == "__main__":
    unittest.main()
