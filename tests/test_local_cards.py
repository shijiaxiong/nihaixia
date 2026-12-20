"""OPT-006 可重建、无归因扩张、按需挂卡及预算约束。"""

import json
import os
import subprocess
import sys
import unittest
from collections import Counter
from unittest.mock import patch

from scripts import build_differential_cards as build
from scripts import local_retrieve_ext as ext, nishi_retrieve as n


class CardBuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = build.build()
        cls.cards = cls.data["cards"]
        cls.cases = build._read_cases()
        cls.titles = build._read_classics()

    def test_generated_file_is_exact_and_stable(self):
        self.assertEqual(build.OUTPUT.read_bytes(), build.render(self.data).encode("utf-8"))
        self.assertEqual(Counter(c["kind"] for c in self.cards),
                         dict(contrast=18, branch=17, same_disease=3, followup=10))
        self.assertEqual(len({c["id"] for c in self.cards}), len(self.cards))
        for seed in ("0", "73"):
            subprocess.run([sys.executable, build.__file__, "--check"], check=True, capture_output=True,
                           env=dict(os.environ, NISHI_UPSTREAM_PURE="1", PYTHONHASHSEED=seed))

    def test_all_quotes_have_exact_provenance(self):
        for c in self.cards:
            with self.subTest(card=c["id"]):
                self.assertTrue(c["formulas"])
                self.assertEqual(set(c["case_frequency"]), set(c["formulas"]))
                for e in c["sources"]:
                    if "songben" in e:
                        self.assertEqual(e["quote"], self.titles[e["songben"]])
                        self.assertIn(c.get("anchor", ""), e["quote"])
                    else:
                        self.assertGreaterEqual(e["column"], 4)
                        self.assertIn(e["quote"], self.cases[e["case"]][e["column"]-1])
                        self.assertIn(c.get("shared", ""), self.cases[e["case"]][3])
                if c["kind"] == "followup":
                    self.assertEqual(len({e["case"] for e in c["sources"]}), 1)
                if c["kind"] == "contrast":
                    self.assertGreaterEqual(len(c["formulas"]), 2)
        self.assertTrue(all(any(word in ext._card_line(c) for c in self.cards)
                            for word in ("若", "更作", "不可与", "更莫复服")))

    def test_reject_drift_and_mixed_cases(self):
        with self.assertRaises(ValueError):
            build._classic_card(self.titles, [224], "改写原文")
        specs = json.loads((build.LOCAL / "card_case_sources.json").read_text())
        with self.assertRaises(ValueError):
            build._case_card(self.cases, dict(specs[0], shared="不存在"))
        bad = next(c for c in specs if c["kind"] == "followup")
        bad["sources"][1]["case"] += 1
        with self.assertRaises(ValueError):
            build._case_card(self.cases, bad)
        with self.assertRaises(ValueError):
            build._case_card(self.cases, dict(specs[0], formulas=["桂枝汤", "麻黄汤"]))


class CardContextTests(unittest.TestCase):
    def show(self, q):
        r = n.prepare(q)
        before = json.dumps(r, sort_keys=True)
        text = n.build_context(r, q)
        self.assertEqual(json.dumps(r, sort_keys=True), before)
        self.assertTrue(text.endswith("【提问】\n" + q))
        candidates = ext._cards_for(n, r, q)
        self.assertLessEqual(len(candidates), 2)
        self.assertTrue(all(ext._card_line(c) in text for c in candidates))
        return text

    def test_differentials_and_chapter_link(self):
        self.assertIn("S13-35｜", self.show("桂枝汤和麻黄汤有什么区别"))
        self.assertIn("S71-223｜", self.show("猪苓汤和五苓散鉴别"))
        cross = self.show("少阴病脉沉要急温，阳明病发热汗多却要急下，扶阳和存阴怎么权衡？")
        self.assertIn("S323-253｜", cross)
        self.assertIn("宋本253条", cross)

    def test_stop_and_exception_only_with_source(self):
        text = self.show("小承气汤服后")
        self.assertIn("S213｜", text)
        self.assertIn("更莫复服", text)
        self.assertIn("不可与「猪苓汤」", self.show("服猪苓汤要注意什么？"))
        self.assertIn("不可服之", self.show("大青龙汤禁忌"))

    def test_followup_and_same_disease(self):
        text = self.show("服十枣汤后如何复诊")
        self.assertIn("医案 #21", text)
        self.assertIn("十枣汤证转射干麻黄汤证", text)
        self.assertNotIn("C19-920", text)
        self.assertIn("勿将复方或前方的反应归因于单方", text)
        text = self.show("同病异治，肾结石医案如何区别？")
        self.assertIn("医案 #658", text)
        self.assertIn("医案 #164", text)

    def test_no_false_support_or_emergency(self):
        for q in ("QZ9V", "胃痛针哪里", "心里烦躁，翻来覆去睡不着。",
                  "伤寒二三日，心中悸而烦，用什么方？"):
            self.assertNotIn(ext.CARD_HEADER, self.show(q))
        q = "大青龙汤禁忌"
        r = n.prepare(q)
        self.assertFalse(ext._cards_for(n, dict(r, emergency=True), q))
        self.assertFalse(ext._cards_for(n, dict(r, formulas=[], caseFormulas=[]), q))

    def test_atomic_cards_do_not_overrun_or_change_question(self):
        q = "小承气汤服后"
        r = n.prepare(q)
        cards = ext._cards_for(n, r, q)
        self.assertEqual(len(cards), 2)
        block = ext._card_block(cards)
        warnings = []
        with patch.object(n, "MAX_EXTRA_CHARS", len(block) - 1):
            clipped = ext._pack(n, [block], warnings)
        self.assertEqual(clipped, ext._card_block(cards[:1]))
        self.assertEqual(len(warnings), 1)
        with patch.object(n, "MAX_EXTRA_CHARS", 10):
            self.assertNotIn(ext.CARD_HEADER, n.build_context(r, q))
        self.assertTrue(n.build_context(r, q).endswith(q))

    def test_visible_cases_and_cautions_are_reserved(self):
        for q in ("项背强几几，无汗恶风", "下利清谷，手足厥冷，脉微欲绝",
                  "少阴病脉沉要急温，阳明病发热汗多却要急下，扶阳和存阴怎么权衡？"):
            r = n.prepare(q)
            with patch.object(n, "_local_cards", False):
                baseline = n.build_context(r, q)
            text = n.build_context(r, q)
            self.assertIn(ext.CARD_HEADER, text)
            for block in baseline.split("\n\n"):
                if not block.startswith("【方剂见于经典"):
                    self.assertIn(block, text)

    def test_opt006_off_and_independence(self):
        q = "大青龙汤禁忌"
        for enabled, atomic in (("0", "1"), ("1", "0"), ("1", "1")):
            env = dict(os.environ, NISHI_OPT_006=enabled, NISHI_OPT_002=atomic)
            result = subprocess.run([sys.executable, n.__file__, "--explain", q],
                                    env=env, capture_output=True, text=True, check=True)
            trace = json.loads(result.stderr)
            self.assertEqual("OPT-006" in trace["enabled"], enabled == "1")
            self.assertEqual(ext.CARD_HEADER in result.stdout, enabled == "1")
            if enabled == "1":
                self.assertTrue(trace["cards"][0]["rendered"])


if __name__ == "__main__":
    unittest.main()
