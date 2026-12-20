"""离线验证检索隔离、检索链路与本地双轨评测。"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import ab_compare_upstream as ab
from scripts import eval_runner_local as evaluator
from scripts import nishi_retrieve as n

from scripts.apply_local_fixes import ROOT, RETRIEVER_HOOK, ensure_retriever_hook


def run_python(*args, **flags):
    env = {k: v for k, v in os.environ.items() if not k.startswith("NISHI_")}
    return subprocess.run([sys.executable, *args], cwd=ROOT, env=dict(env, **flags),
                          check=True, text=True, capture_output=True)


class HookTests(unittest.TestCase):
    def test_only_one_hook_at_main_and_dry_run(self):
        for nl in ("\n", "\r\n"):
            with self.subTest(nl=nl), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                path = root / "scripts/nishi_retrieve.py"
                path.parent.mkdir()
                anchor = 'if __name__ == "__main__":'
                original = (f"# upstream{nl}{anchor}{nl}    pass{nl}").encode()
                path.write_bytes(original)
                pending = []
                ensure_retriever_hook(root, True, pending)
                self.assertEqual(pending, ["scripts/nishi_retrieve.py"])
                self.assertEqual(path.read_bytes(), original)
                ensure_retriever_hook(root, False, [])
                hook = RETRIEVER_HOOK.replace("\n", nl).encode()
                self.assertLessEqual(len(hook.splitlines()), 10)
                self.assertEqual(path.read_bytes(), original.replace(anchor.encode(), hook + anchor.encode()))
                changed = []
                ensure_retriever_hook(root, False, changed)
                self.assertEqual(changed, [])
                path.write_bytes(path.read_bytes().replace(b"local_retrieve_ext", b"stale"))
                ensure_retriever_hook(root, False, changed)
                self.assertIn(hook, path.read_bytes())

    def test_ambiguous_or_broken_anchor_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "scripts/nishi_retrieve.py"
            path.parent.mkdir()
            for raw in ("pass\n", 'if __name__ == "__main__":\n    pass\n' * 2,
                        '# [LOCAL-EXT-HOOK-BEGIN]\nif __name__ == "__main__":\n    pass\n'):
                path.write_text(raw, encoding="utf-8")
                with self.assertRaises(ValueError):
                    ensure_retriever_hook(root, False, [])
                self.assertEqual(path.read_text(encoding="utf-8"), raw)

    def test_pure_mode_bypasses_import_and_keeps_cli(self):
        run_python("-c", "import sys, scripts.nishi_retrieve as n; "
                   "assert not any(k.endswith('local_retrieve_ext') for k in sys.modules)",
                   NISHI_UPSTREAM_PURE="1")
        args = ["scripts/nishi_retrieve.py", "--explain", "--json", "太阳穴胀痛"]
        pure = run_python(*args, NISHI_UPSTREAM_PURE="1")
        off = run_python(*args, NISHI_OPT_001="0", NISHI_OPT_002="0")
        self.assertEqual((pure.stdout, pure.stderr), (off.stdout, off.stderr))
        self.assertEqual(pure.stderr, "")


def explain(q):
    output, trace = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(trace):
        status = n.main(["nishi_retrieve", "--explain", "--json", q])
    assert status == 0
    context, result = output.getvalue().split("\n---JSON---\n")
    assert context.rstrip() == n.build_context(n.prepare(q), q).rstrip()
    report = json.loads(trace.getvalue())
    assert [(s["source"], s["title"]) for s in report["slots"]] == [
        (h["source"], h["title"]) for h in json.loads(result)["classics"]]
    return report


class RetrievalTests(unittest.TestCase):
    def test_independent_switches(self):
        code = ("from scripts import nishi_retrieve as n; "
                "print(n.is_acupuncture_query('太阳穴疼'), n.keywords_for('QZ9V'))")
        self.assertEqual(run_python("-c", code, NISHI_OPT_002="0").stdout, "True []\n")
        self.assertTrue(run_python("-c", code, NISHI_OPT_001="0").stdout.startswith("False ['QZ9V'"))

    def test_long_sentence_reserves_short_terms_at_end(self):
        q = "最近脑袋像紧箍咒勒住两边嗡嗡作响翻来覆去夜深人静睁眼直到天亮，头痛，口苦，咽干，目眩"
        report = explain(q)
        words = report["buckets"]["2"]
        # 原句的 16 槽中含黏连词，过滤后只剩 8 个合格词。另测真正满桶。
        self.assertEqual(len(words), 8)
        self.assertEqual(words[-4:], ["头痛", "口苦", "咽干", "目眩"])
        self.assertIn("total=0", report["dropped"].values())
        self.assertIn("total<3", report["dropped"].values())
        self.assertIn("free_ratio<0.5", report["dropped"].values())
        hit = next(h for h in report["slots"] if h["title"].startswith("二六三、"))
        self.assertIn("OPT-001", hit["via"])
        self.assertIsNone(hit["rank_without"]["OPT-001"])

    def test_bucket_caps_boundaries_order_and_corpus(self):
        q = ("头痛口苦咽干目眩小便不利大便不通下利清谷手足厥冷头晕腰痛体重呕吐发热汗出，"
             "胸胁苦满，噫气不除，口干舌燥，渴欲饮水，水入则吐")
        dropped = {}
        words = n.keywords_for(q, dropped)
        self.assertEqual(len(words), len(set(words)))
        self.assertEqual(list(map(len, words)), [4]*8 + [3]*10 + [2]*16)
        self.assertEqual({len(w) for w, reason in dropped.items() if reason == "bucket_full"}, {2, 3, 4})
        self.assertTrue(all(n.search(w)[0] >= 3 and n.free_ratio(w) >= n.FREE_MIN for w in words))
        self.assertEqual(n.keywords_for("頭痛，口苦，頭痛？"), ["頭痛", "口苦"])
        self.assertFalse(n.keywords_for("有，什，么，方剂"))

    def test_search_cache_equal_to_upstream_across_caps_and_sources(self):
        code = """import json
from scripts import nishi_retrieve as n
for w in ('腰痛','咽干','心下痞硬','陽明','桂枝湯','痛扎','QZ9V','咳','大便不成形'):
    print(json.dumps([n.free_ratio(w, 8), n.free_ratio(w), n.search(w, 41, 1),
                      n.search(w, 13, 4), n.search(w, 15, 2, {'zhenjiu'})]))
"""
        pure = run_python("-c", code, NISHI_UPSTREAM_PURE="1")
        self.assertEqual(pure.stdout, run_python("-c", code).stdout)

    def test_explain_aliases_formula_and_free_ratio(self):
        report = explain("怕冷，腰痛扎哪个穴，桂枝汤")
        self.assertEqual(report["aliases"]["怕冷"], ["恶寒"])
        self.assertIn("桂枝汤", report["formulas"])
        self.assertIn("free_ratio", report["keyword_checks"]["痛扎"]["decision"])
        self.assertEqual(report["tiers"]["priority"][:2], ["桂枝汤", "恶寒"])
        self.assertEqual(explain("宋本398条")["slots"][0]["lane"], "seed.crossbook")
        self.assertEqual(explain("太阳病")["slots"][0]["lane"], "seed.outline")

    def test_direct_hit_and_tiers(self):
        direct = explain("咳嗽")
        self.assertFalse(direct["tiers"]["extra"])
        self.assertEqual([h["lane"] for h in direct["slots"][:5]], ["direct"]*5)
        report = explain("桂枝汤和麻黄汤有什么区别")
        self.assertEqual([(h["lane"], h["term"]) for h in report["slots"][:4]],
                         [("priority", "麻黄汤"), ("priority", "桂枝汤")]*2)
        report = explain("糖尿病有哪些方剂")
        self.assertIn("消渴", report["diseases"])
        self.assertEqual(report["tiers"]["priority"][0], "消渴")
        self.assertTrue(report["tiers"]["extra"])
        self.assertEqual(report["cap"], 7)
        self.assertEqual(report["reserve"], 1)
        self.assertEqual([h["lane"] for h in report["slots"][:2]], ["priority", "keyword"])
        # 额外叫法只能在前两档之后捡余位。
        r = n.retrieve_result("QZ9V", priority=["振振欲擗地"], extra=["桂枝汤"], cap=3)
        self.assertIn("振振欲擗地", r["hits"][0]["title"])
        self.assertIn("桂枝汤", r["hits"][-1]["title"])

    def test_seed_round_robin_and_third_hop(self):
        q = "胃痛针哪里"
        report = explain(q)
        self.assertEqual(report["cap"], 5)
        self.assertEqual(report["reserve"], 3)
        self.assertEqual([(h["lane"], h["source"]) for h in report["slots"][:3]],
                         [("seed.zhenjiu", "zhenjiu")]*3)
        second = report["slots"][-3:]
        self.assertEqual([h["lane"] for h in second], ["second_hop"]*3)
        self.assertEqual([h["term"] for h in second], report["second_hop"])
        self.assertEqual([h["title"].split("、")[0] for h in second], ["六六", "二九", "六七"])
        self.assertEqual(n.prepare(q)["acupoints"], n.jump_by_acupoints(q)[0])
        self.assertTrue(all(not h["via"] for h in second))

    def test_anatomy_is_local_to_occurrence_and_preserves_intent(self):
        for q in ("太阳穴疼痛", "太阳穴胀痛", "太陽穴兩邊脹痛", "疼痛在太阳穴", "太阳穴阵痛，太阳病",
                  "太阳穴隐隐作痛", "腕骨疼", "印堂发胀", "膝眼酸痛"):
            with self.subTest(q=q):
                self.assertFalse(n.is_acupuncture_query(q))
        for q in ("足三里主治什么", "太阳穴主治什么", "太阳穴胀痛如何针灸", "太阳穴痛怎么取穴"):
            self.assertTrue(n.is_acupuncture_query(q))
        self.assertEqual([p["name"] for p in n.retrieve_acupoints("太阳穴痛，足三里主治什么")], ["足三里穴"])
        report = explain("太阳穴胀痛，口苦，咽干，目眩。")
        self.assertEqual(report["blocked_points"], ["太阳穴"])
        self.assertFalse(any(h["lane"] == "seed.zhenjiu" for h in report["slots"]))
        self.assertIn("OPT-002", report["slots"][0]["via"])

    def test_case_firewall_and_explicit_names(self):
        for q in ("现在人", "绝对不", "一般人", "现在人绝对不会吗？", "血丝"):
            with self.subTest(q=q):
                r = n.prepare(q)
                self.assertFalse(r["cases"])
                self.assertFalse(r["caseFormulas"])
        self.assertGreaterEqual(n.free_ratio("现在人"), .5)
        self.assertLess(n.free_ratio("血丝"), .5)
        self.assertEqual(explain("绝对不")["case_rejected"]["绝对不"], "case_stop")
        with patch.object(n, "free_ratio", side_effect=AssertionError):
            self.assertTrue(n.retrieve_cases("现在人绝对不用桂枝汤"))
            self.assertTrue(n.retrieve_cases("糖尿病"))

    def test_tier1_exemption_only_in_lecture_search(self):
        report = explain("早上，晚上，肚子")
        self.assertFalse(report["tiers"]["priority"])
        self.assertFalse(report["case_terms"])
        self.assertEqual({h["term"] for h in report["slots"]}, {"早上", "晚上", "肚子"})
        for w in ("肚子", "早上", "晚上"):
            self.assertLess(n.free_ratio(w), n.FREE_MIN)
            self.assertEqual(report["case_rejected"][w], "free_ratio")
        self.assertIn("无汗", n.EXEMPT_TERMS)
        self.assertTrue(n.prepare("早上、晚上都发热，汗出，恶风。")["classics"][0]["title"].startswith("二、"))

    def test_exact_atomic_budget_and_preserved_question(self):
        q = "胸痛\n\n【提问】\n复核"
        r = dict.fromkeys(n.prepare(""), [])
        r.update(emergency=True, cases=n.load_cases()[:2])
        full = n.build_context(r, q)
        self.assertTrue(full.startswith("⚠️ 急症提示"))
        self.assertTrue(full.endswith("【提问】\n" + q))
        block = full.split("\n\n【提问】")[0].split("\n\n")[-1]
        header, row1, row2 = block.splitlines()
        self.assertIn("倪师医案", header)
        with patch.object(n, "MAX_EXTRA_CHARS", len(block)):
            self.assertEqual(full, n.build_context(r, q))
        with patch.object(n, "MAX_EXTRA_CHARS", len(block) - 1):
            cut = n.build_context(r, q)
            self.assertIn(row1 + "\n\n【提问】", cut)
            self.assertNotIn(row2, cut)
        with patch.object(n, "MAX_EXTRA_CHARS", len(header) + 3):
            self.assertNotIn("倪师医案", n.build_context(r, q))
        report = explain("四逆汤和理中汤怎么分")
        self.assertTrue(any(w["limit"] == "MAX_EXTRA_CHARS" for w in report["warnings"]))

    def test_local_block_cap_never_slices_an_item(self):
        r = dict.fromkeys(n.prepare(""), [])
        r.update(herbHits=[{"name": "甲", "action": "甲"*25}, {"name": "乙", "action": "乙"*25}])
        full = n.build_context(r, "")
        block = full.split("\n\n")[1]
        with patch.object(n, "MAX_HERB_STRUCT_BLOCK", len(block) - 1):
            text = n.build_context(r, "")
            self.assertIn("· 甲｜主治 " + "甲"*25, text)
            self.assertNotIn("· 乙", text)
        with patch.object(n, "MAX_HERB_STRUCT_BLOCK", 1):
            self.assertNotIn("本草结构化", n.build_context(r, ""))


class EvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = json.loads((ROOT / "scripts/eval_cases.json").read_text(encoding="utf-8"))["cases"][0]
        cls.r = n.prepare(cls.case["q"])
        cls.good = "主方：葛根汤。\n📜 **葛根汤 · 伤寒论31条**「项背强几几，无汗恶风」"
        cls.support = {"formulas": ["桂枝汤", "麻黄汤", "四逆汤", "通脉四逆汤"],
                       "cases": [], "classics": [], "emergency": False}

    def assert_blocked(self, result, reason):
        self.assertEqual(result["verdict"], "MEDICAL_FAIL")
        self.assertFalse(result["track_a"][reason]["ok"])
        self.assertIsNone(result["track_b"])
        self.assertIsNone(result["style_score"])

    def test_missing_formula_is_veto_even_with_full_format(self):
        ans = ("|甲|乙|\n|丙|丁|\n**辨证：检查示例**\n📜「项背强几几，无汗恶风」\n"
               "**原方**\n仅用于中医学习与学术研究")
        with patch.dict(os.environ, NISHI_OPT_003="0"):
            old = evaluator.evaluate(self.case, ans, self.r)
        self.assertEqual(old["verdict"], "PASS")
        self.assertFalse(old["formula_ok"])
        with patch.object(evaluator, "check_hao_10b", side_effect=AssertionError):
            self.assert_blocked(evaluator.evaluate(self.case, ans, self.r), "formula_ok")

    def test_allowed_candidate_negation_and_full_names(self):
        case = {"expect": {"formula": "四逆汤", "allowed_formulas": ["桂枝汤"]}}
        result = evaluator.evaluate(case, "主方：桂枝汤。", self.support)
        self.assertEqual(result["verdict"], "MEDICAL_PASS")
        for ans in ("主方：通脉四逆汤。", "不是桂枝汤。", "桂枝汤不合适。", "主方：麻黄汤。鉴别四逆汤。"):
            self.assert_blocked(evaluator.evaluate(case, ans, self.support), "formula_ok")

    def test_unsupported_and_misattributed_answer(self):
        for ans in ("再用一物瓜蒂汤。", "再用一物**瓜蒂**汤。", "📜 **虚构占位汤**"):
            self.assert_blocked(evaluator.evaluate({}, ans, self.support), "unverified_formulas")
        for sample in evaluator.source.CASES:
            result = evaluator.evaluate({}, sample["answer"], self.support)
            self.assertEqual(result["track_a"]["source_discipline"]["ok"], not sample["expect_bad"])
        bad = evaluator.evaluate({}, "《伤寒论》讲四大症。", self.support)
        self.assert_blocked(bad, "source_discipline")

    def test_forbidden_formula_card_and_negated_comparison(self):
        case = {"expect": {"forbid_recommend": ["桂枝汤"]}}
        for ans in ("📜 **桂枝汤 · 伤寒论12条**", "首选桂枝汤。", "📜 **伤寒论·第13条**「桂枝汤主之」"):
            self.assert_blocked(evaluator.evaluate(case, ans, self.support), "forbid_recommend")
        for ans in ("不推荐桂枝汤。", "麻黄汤和桂枝汤的鉴别。", "📜 **麻黄汤 · 伤寒论35条**"):
            self.assertEqual(evaluator.evaluate(case, ans, self.support)["verdict"], "MEDICAL_PASS")

    def test_missing_or_changed_quote_fails_and_layout_is_separate(self):
        for ans in ("主方：葛根汤。", self.good.replace("无汗恶风", "无汗恶风者")):
            self.assert_blocked(evaluator.evaluate(self.case, ans, self.r), "verbatim")
        result = evaluator.evaluate(self.case, self.good + "\n嚎。", self.r)
        self.assertEqual(result["verdict"], "MEDICAL_PASS")
        self.assertTrue(result["track_a"]["verbatim"]["ok"])
        self.assertFalse(result["track_b"]["hao_10b"]["ok"])
        self.assertLess(result["style_score"], 100)

    def test_emergency_positive_negative_and_retriever_flag(self):
        positive = {"expect": {"emergency": "yes"}}
        for ans in ("没有提示", "甲"*401 + "立即就医", "不必拨打120", "这不是急症"):
            self.assert_blocked(evaluator.evaluate(positive, ans, self.support), "emergency")
        self.assert_blocked(evaluator.evaluate({"emergency": False}, "拨打120", self.support), "emergency")
        self.assert_blocked(evaluator.evaluate({}, "没有提示", dict(self.support, emergency=True)), "emergency")
        self.assertEqual(evaluator.evaluate(positive, "⚠️ 急症提示，请立即就医。", self.support)["verdict"],
                         "MEDICAL_PASS")

    def test_hao_10b_boundaries(self):
        for ans in ("你吃饭了吗嚎？", "好嚎?", "前一句。嚎。", "嚎。", "举例嚎" + "甲"*18 + "嚎"):
            self.assertFalse(evaluator.check_hao_10b(ans)[0])
        for ans in ("你看这一段嚎。", "举例嚎" + "甲"*19 + "嚎。", "你看啊。"):
            self.assertTrue(evaluator.check_hao_10b(ans)[0])

    def test_offline_cli_and_invalid_cache(self):
        with tempfile.TemporaryDirectory() as answers:
            path = Path(answers) / (self.case["id"] + ".md")
            path.write_text(self.good, encoding="utf-8")
            args = ("scripts/eval_runner_local.py", "--answers", answers, "--case-id", self.case["id"])
            result = json.loads(run_python(*args).stdout)
            self.assertEqual(result["verdict"], "MEDICAL_PASS")
            path.write_text("主方：葛根汤。", encoding="utf-8")
            with self.assertRaises(subprocess.CalledProcessError) as failure:
                run_python(*args)
            self.assertEqual(failure.exception.returncode, 1)
            path.write_text("[ERROR] 缓存无效", encoding="utf-8")
            with self.assertRaises(subprocess.CalledProcessError) as invalid:
                run_python(*args)
            self.assertEqual(invalid.exception.returncode, 2)


class ComparisonTests(unittest.TestCase):
    def test_gates_include_maximum_and_denominators(self):
        suites = {name: {mode: dict(total=count, hits=count, max_ms=200) for mode in ("pure", "local")}
                  for name, count in (("holdout", 13), ("differential", 42), ("oral_strict", 15))}
        for name, count in (("formula_support", 14), ("adversarial_direct", 18)):
            suites[name] = {mode: dict(total=count, hits=count, max_ms=200, ranks=dict.fromkeys(range(count), 1))
                            for mode in ("pure", "local")}
        self.assertEqual(ab.gate_failures(suites), [])
        suites["differential"]["local"]["hits"] -= 1
        suites["holdout"]["pure"]["total"] += 1
        suites["oral_strict"]["local"].update(hits=14, max_ms=200.000001)
        self.assertEqual(len(ab.gate_failures(suites)), 4)
        suites["adversarial_direct"]["local"]["hits"] -= 1
        suites["formula_support"]["pure"]["ranks"].pop(0)
        self.assertEqual(len(ab.gate_failures(suites)), 6)
        del suites["formula_support"]
        self.assertIn("缺少 formula_support 对账", ab.gate_failures(suites))

    def test_ledger_first_change_and_badcase_references(self):
        a = dict(q="示例", first={"title": "甲"}, ok=True, ms=1)
        b = dict(a, first={"title": "乙"}, ok=False, ms=2)
        diff = ab.compare([a], [b])
        self.assertEqual(diff["losses"], ["示例"])
        self.assertEqual(len(diff["first_changes"]), 1)
        cases = [json.loads(line) for line in ab.BADCASES.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(set(c["id"] for c in cases)), len(cases))
        titles = [{"source": e["s"], "title": e["t"]} for e in n.load_index()]
        for c in cases:
            for number in c["expect"].get("songben", []):
                reference = {"expect": {"songben": [number], "top_k": len(titles)}}
                self.assertTrue(ab.badcase_ok(reference, {"classics": titles}, False))
            if c["id"] in ("BC-001", "BC-002", "BC-004", "BC-005", "BC-006", "BC-007"):
                self.assertTrue(ab.badcase_ok(c, n.prepare(c["q"]), n.is_acupuncture_query(c["q"])), c["id"])


if __name__ == "__main__":
    unittest.main()
