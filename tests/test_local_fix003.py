"""FIX-003 入桶门槛、部位遮蔽和 A/B 文件边界。"""

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts import ab_compare_upstream as ab
from scripts import nishi_retrieve as n


TAILS = (
    ("从前天晚上开始躺在床上翻来覆去睡不着早上起来头昏眼花手脚冰凉还想吐", ("冰凉", "想吐")),
    ("我在读伤寒论时看到少阴病脉沉要急温之又看到阳明病发热汗多却要急下之怎样辨别扶阳和存阴", ("存阴",)),
    ("这几天晚上躺在床上翻来覆去睡不着早上起来头昏眼花想知道本草里面如何讲附子", ("附子",)),
    ("昨晚睡覺翻來覆去到了半夜才睡著早上起來頭暈眼花一聞到飯菜味就想吐", ("想吐",)),
)


def trace(q):
    with contextlib.redirect_stdout(io.StringIO()) as body, contextlib.redirect_stderr(io.StringIO()) as err:
        n.main(["n", "--explain", "--json", q])
    assert body.getvalue().split("\n---JSON---\n")[0].rstrip() == n.build_context(n.prepare(q), q).rstrip()
    return json.loads(err.getvalue())


class FilterTests(unittest.TestCase):
    def test_unpunctuated_tails_and_switch(self):
        code = ("import json,sys; from scripts import nishi_retrieve as n; "
                "print(json.dumps([n.keywords_for(q) for q in sys.argv[1:]]))")
        old = json.loads(subprocess.check_output(
            [sys.executable, "-c", code, *(q for q, _ in TAILS)], cwd=ab.ROOT,
            env=dict(os.environ, NISHI_FIX_003="0")))
        guard = n._json("local/collision_guard.json")
        for (q, targets), before in zip(TAILS, old):
            with self.subTest(q=q):
                self.assertEqual(sum(len(w) == 2 for w in before), 16)
                self.assertTrue(set(targets).isdisjoint(before))
                words = n.keywords_for(q)
                self.assertTrue(set(targets).issubset(words))
                self.assertEqual(words, n.prepare(q)["keywords"])
                for w in words:
                    self.assertGreaterEqual(n.search(w, max_results=0)[0], 3)
                    if n.normalize(w) not in guard["tier1_exempt"]:
                        self.assertGreaterEqual(n.free_ratio(w), n.FREE_MIN)

    def test_scoring_only_never_occupies_a_keyword_or_case_slot(self):
        report = trace(TAILS[1][0])
        self.assertIn("存阴", report["buckets"]["2"])
        for w in ("急温", "扶阳"):
            self.assertEqual(report["dropped"][w], "total<3")
            self.assertIn(w, report["rank_only"])
            self.assertIn(w, report["ranking"]["terms"])
            self.assertNotIn(w, report["tiers"]["keyword"])
            self.assertNotIn(w, report["case_terms"])
            self.assertFalse(any(w in v for v in report["ranking"]["formula_support"].values()))
        self.assertFalse(n.keywords_for("扶阳"))
        self.assertFalse(n.retrieve_cases("扶阳"))
        self.assertTrue(n.prepare("扶阳")["classics"])  # 原整句直达仍有效
        report = trace("腰痛扎哪个穴")
        self.assertNotIn("痛扎", report["tiers"]["keyword"])
        self.assertEqual(report["dropped"]["痛扎"], f"free_ratio<{n.FREE_MIN}")

    def test_exemptions_are_sourced_and_only_for_tier_one(self):
        guard = n._json("local/collision_guard.json")
        for word, proof in guard["tier1_evidence"].items():
            with self.subTest(word=word):
                self.assertIn(word, guard["tier1_exempt"])
                self.assertIn(word, proof["quote"])
                asset = f'assets/shanghan/clause_{proof["songben"]:03d}.md'
                self.assertTrue(any(e["s"] == "shanghan" and e["a"] == asset and proof["quote"] in e["x"]
                                    for e in n.load_index()))
                self.assertLess(n.free_ratio(word), n.FREE_MIN)
                self.assertGreaterEqual(n.search(word, max_results=0)[0], 3)
                report = trace(word + "，口苦")
                self.assertIn(word, report["tiers"]["keyword"])
                self.assertNotIn(word, report["tiers"]["priority"])
                self.assertEqual(report["case_rejected"][word], "free_ratio")
                self.assertIn("FIX-003", report["slots"][0]["rank_without"])

    def test_mask_locality_and_fallback(self):
        for q, symptom in (("太阳穴胀痛", "胀痛"), ("太陽穴兩邊脹痛", "脹痛"),
                           ("疼痛在太阳穴", "疼痛"), ("子宫胀痛", "胀痛")):
            with self.subTest(q=q):
                self.assertFalse(n.is_acupuncture_query(q))
                self.assertEqual(n.keywords_for(q), [symptom])
                self.assertEqual(n.retrieve_cases(q), n.retrieve_cases(symptom))
        report = trace("太阳穴胀痛，口苦，咽干，目眩。")
        self.assertEqual(report["masked_anatomy"], [{"start": 0, "end": 3, "text": "太阳穴"}])
        self.assertTrue({"太阳", "阳穴", "太阳穴"}.isdisjoint(report["case_terms"]))
        self.assertIn("太阳病", n.keywords_for("太阳穴胀痛，太阳病"))
        self.assertIn("太阳", n.keywords_for("太阳穴胀痛，太阳穴主治什么"))
        self.assertEqual(n._local_mask("腰太阳穴痛"), "腰   痛")
        self.assertEqual(n._local_mask("太阳穴胀痛如何针灸"), "太阳穴胀痛如何针灸")
        self.assertTrue(n.is_acupuncture_query("太阳穴胀痛如何针灸"))

    def test_mask_without_local_buckets(self):
        code = ("from scripts import nishi_retrieve as n; "
                "print(n.keywords_for('太阳穴胀痛') == n.keywords_for('胀痛'))")
        for fix in ("0", "1"):
            out = subprocess.check_output([sys.executable, "-c", code], cwd=ab.ROOT,
                                          env=dict(os.environ, NISHI_OPT_001="0", NISHI_FIX_003=fix))
            self.assertEqual(out.strip(), b"True" if fix == "1" else b"False")


class LedgerTests(unittest.TestCase):
    def record(self):
        def row(case_id):
            return dict(q="不应出现在摘要的题干" + case_id, id=case_id, ok=True, ms=1.25, first=None,
                        top8=[], cards=[])
        before = list(map(row, ("D01", "D02", "D03", "D04")))
        after = [dict(item) for item in before]
        after[0]["first"] = {"title": "只在明细可见"}
        after[1]["top8"] = ["资源路径"]
        after[2]["ok"] = False
        return dict(commit="a" * 40, inputs_sha256="b" * 64, inputs_dirty=True, time_utc="test",
                    python=sys.version.split()[0], hash_seed=0, limit_ms=200, local_switches={"NISHI_FIX_003": "1"},
                    baseline_55={"pure": ab.summarize(before), "local": ab.summarize(after)},
                    suites={"differential": ab.compare(before, after)}, failures=["示例未通过"])

    def test_summary_append_and_detail_replace(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "audit" / "ledger.jsonl"
            detail = Path(tmp) / "runs" / "latest.json"
            record = self.record()
            ab.write_result(record, ledger, detail)
            self.assertEqual(json.loads(detail.read_text(encoding="utf-8")), record)
            record["time_utc"] = "second"
            record["failures"] = []
            ab.write_result(record, ledger, detail)
            self.assertEqual(json.loads(detail.read_text(encoding="utf-8")), record)
            lines = ledger.read_bytes().splitlines(keepends=True)
            self.assertEqual(len(lines), 2)
            self.assertTrue(json.loads(lines[0])["failures"])
            for line in lines:
                self.assertLessEqual(len(line), 3000)
                self.assertTrue(line.endswith(b"\n"))
                data = json.loads(line)
                self.assertNotIn("suites", data)
                self.assertNotIn("题干", line.decode())
                self.assertNotIn("资源路径", line.decode())
                self.assertNotIn("只在明细", line.decode())
                self.assertEqual(data["changed_ids"], ["D01", "D02", "D03"])
                self.assertEqual(data["metrics"]["differential"]["first"], 1)
                self.assertEqual(data["local_switches"], record["local_switches"])

    def test_reject_oversize_invalid_ids_and_shared_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger, detail = Path(tmp) / "a", Path(tmp) / "b"
            record = self.record()
            with self.assertRaises(ValueError):
                ab.write_result(record, ledger, ledger)
            record["failures"] = ["超" * 1000]
            with self.assertRaises(ValueError):
                ab.write_result(record, ledger, detail)
            record["failures"] = []
            record["suites"]["differential"]["gains"] = ["原题文本"]
            with self.assertRaises(ValueError):
                ab.write_result(record, ledger, detail)
            self.assertFalse(ledger.exists() or detail.exists())


if __name__ == "__main__":
    unittest.main()
