"""按词候选重排、来源边界和跨章多意图。仅用本地检索实测。"""

import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from scripts import local_retrieve_ext as ext, nishi_retrieve as n


CROSS = "少阴病脉沉要急温，阳明病发热汗多却要急下，扶阳和存阴怎么权衡？"


def trace(q):
    with contextlib.redirect_stderr(io.StringIO()) as out, contextlib.redirect_stdout(io.StringIO()) as body:
        n.main(["n", "--explain", "--json", q])
    with contextlib.redirect_stdout(io.StringIO()) as standard:
        n.main(["n", "--json", q])
    assert body.getvalue() == standard.getvalue()
    return json.loads(out.getvalue())


class RankingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        n.prepare("太阳病")

    def test_cross_chapter_preserves_both_seeds_reserve_and_second_hop(self):
        data = trace(CROSS)
        slots = data["slots"]
        self.assertEqual([s["lane"] for s in slots[:4]], ["seed.outline"] * 2 + ["priority"] * 2)
        self.assertEqual([s["term"] for s in slots[2:4]], ["少阴病", "阳明病"])
        self.assertEqual([s["title"].split("、")[0] for s in slots[2:4]], ["三二三", "二五三"])
        self.assertTrue(all("OPT-004" in s["via"] for s in slots[2:4]))
        self.assertEqual(data["reserve"], len(data["second_hop"]))
        self.assertEqual([s["term"] for s in slots[data["cap"]:]], data["second_hop"])
        for s in slots[data["cap"]:]:
            self.assertEqual(s["lane"], "second_hop")

    def test_cross_chapter_no_literal_question_dependency(self):
        q = "阳明病，发热汗多，急下之。少阴病，脉沉，急温之。两处如何区分？"
        titles = {h["title"].split("、")[0] for h in n.prepare(q)["classics"]}
        self.assertTrue({"三二三", "二五三"} <= titles)

    def test_bm25_saturation_title_and_cooccurrence(self):
        self.assertGreater(ext._bm25(2, 10, 10), 1)
        self.assertLess(ext._bm25(2, 10, 10), 2)
        self.assertGreater(ext._bm25(1, 10, 10), ext._bm25(1, 20, 10))
        ranker = ext._Ranker(n, "小便不利，渴欲饮水", [])
        row = dict(tl="小便不利", xl="", s="shanghan")
        expected = 3 * dict(ranker.weights)["小便不利"] * ext._bm25(1, 4, n._local_avg[0])
        self.assertAlmostEqual(ranker.score(row)[0], expected)
        self.assertEqual(ranker.score(dict(row, xl="渴欲饮水，小便不利"))[2], 2)

    def test_long_chapter_sliding_is_local(self):
        weights = [("口苦", 1), ("咽干", 1)]
        for src in ext.LONG_SOURCES:
            for gap, count in ((100, 2), (900, 1)):
                text = "甲"*514 + "口苦" + "乙"*gap + "咽干" + "丙"*1900
                score, start, coverage = ext._body_window(dict(s=src, xl=text), weights, 600)
                self.assertEqual(coverage, count)
                self.assertEqual(start % 300, 0)
                if count == 2:
                    self.assertEqual(start, 300)
                    self.assertEqual(score, 4)

    def test_snippet_limits_and_hit_near_tail(self):
        body = "原文" + "甲"*700 + "关键字" + "乙"*720 + "不可与"
        for pos in (-1, 702, len(body) - 3):
            snippet = ext._dual_snippet(body, pos, 3, 180)
            self.assertLessEqual(len(snippet), 360)
            self.assertTrue(snippet.endswith("不可与"))
            self.assertIn("关键字" if pos == 702 else "原文", snippet)
        self.assertEqual(ext._dual_snippet("短条", -1, 3, 180), "短条")
        first = n.prepare("小便不利，渴欲饮水")["classics"][0]
        self.assertTrue(first["snippet"])

    def test_formula_index_real_rows_and_single_symptom_rejection(self):
        self.assertFalse(ext._formula_support(n, ["小便不利"]))
        support = ext._formula_support(n, ["小便不利", "渴欲饮水"])
        score, name, terms, row = support[id(n._local_classics["s", 222])]
        self.assertEqual(name, "猪苓汤")
        self.assertLessEqual(score, .8)
        self.assertTrue(row["t"].startswith("二二三、"))
        self.assertIn(name, row["x"])
        self.assertEqual(len(terms), 2)
        self.assertFalse(ext._formula_support(n, ["心烦不得", "烦不得眠"]))

    def test_formula_backfill_only_in_unused_slots(self):
        data = trace("胸胁苦满，往来寒热")
        slots = [s for s in data["slots"] if s["lane"] == "formula_backfill"]
        self.assertEqual([s["term"] for s in slots], ["小柴胡汤"])
        self.assertLessEqual(slots[0]["rank"], data["cap"])
        self.assertTrue(slots[0]["title"].startswith("九六、"))
        self.assertIn("OPT-004", slots[0]["via"])

    def test_budget_and_stable_title_intersection(self):
        for q, level in [("太阳病", "L1"), ("小便不利，渴欲饮水", "L2"), (CROSS, "L3")]:
            d = trace(q)
            self.assertEqual(d["ranking"]["level"], level)
            self.assertEqual(d["cap"] + d["reserve"], 8)
        first = n.prepare("下利清谷，手足厥冷，脉微欲绝")["classics"][0]
        self.assertTrue(first["title"].startswith("三一七、"))

    def test_all_retrieval_switches_off(self):
        flags = {f"NISHI_OPT_{number:03d}": "0" for number in (1, 2, 4, 5, 6)}
        script = Path(n.__file__)
        for q in (CROSS, "胸口闷得慌，像压了一块大石头。"):
            def invoke(pure):
                return subprocess.check_output([sys.executable, str(script), "--json", q],
                                               env=dict(os.environ, NISHI_UPSTREAM_PURE=pure, **flags))
            self.assertEqual(invoke("0"), invoke("1"))


if __name__ == "__main__":
    unittest.main()
