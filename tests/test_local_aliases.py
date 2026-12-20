"""本地组合口语。冻结上游题，附加判据独立检查术语和前八证据。"""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import check_local_aliases as check
from scripts import local_retrieve_ext as ext
from scripts import nishi_retrieve as n
from scripts import test_differential, test_holdout, test_oral_hints


class AliasTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = n._json("local/symptom_alias_overlay.json")
        cls.rules = data["rules"]
        cls.probes = data["probes"]

    def matched(self, q):
        return {r["id"] for r in ext.overlay_matches(n.normalize(q), self.rules)}

    def test_sources_and_frequency(self):
        self.assertEqual(len(self.rules), len({r["id"] for r in self.rules}))
        for rule in self.rules:
            with self.subTest(rule=rule["id"]):
                check.verify_rule(rule)

    def test_reject_missing_or_unsubstantiated_targets(self):
        for target, why in (("汗", "过短"), ("查无此术语XYZ", "总命中"),
                            ("一个", "总命中"), ("面皰", "缺少伤寒或金匮")):
            with self.subTest(word=target), self.assertRaisesRegex(ValueError, why):
                check.verify_rule(dict(self.rules[0], target=target))
        for r in self.rules:
            with self.subTest(rule=r["id"]), self.assertRaises(ValueError):
                check.verify_rule(dict(r, evidence=dict(r["evidence"], quote="伪造的来源")))

    def test_all_probes_hit_real_clauses(self):
        self.assertEqual([p["q"] for p in self.probes], test_oral_hints.KNOWN_GAPS)
        seen = set()
        for probe in self.probes:
            q = probe["q"]
            with self.subTest(q=q):
                terms = n.symptom_terms(q)
                self.assertEqual(terms, list(dict.fromkeys(terms)))
                self.assertTrue(check.probe_ok(probe, terms, n.prepare(q)["classics"]))
                seen.update(self.matched(q))
        seen.update(self.matched("排尿时疼还带着血"))
        seen.update(self.matched("小便带血，很痛"))
        seen.update(self.matched("喝完水还很渴"))
        self.assertEqual(seen, {r["id"] for r in self.rules})

    def test_quoted_source_and_formula_for_f10_01(self):
        path = Path(n.__file__).with_name("eval_cases.json")
        cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
        case = next(c for c in cases if c["id"] == "F10-01")
        q = case["q"]
        self.assertIn("小便痛", n.symptom_terms(q))
        result = n.prepare(q)
        self.assertTrue(any(h["source"] == "shanghan" and h["title"].startswith("二二三、")
                            for h in result["classics"][:8]))
        self.assertEqual(n.unverified_formulas(case["expect"]["formula"], result), [])

    def test_variants_boundaries_negation_and_exclusions(self):
        self.assertIn("O10", self.matched("胸口發悶，好像壓著重物。"))
        self.assertIn("O10", self.matched("没有胸口闷。后来胸口发闷像压了石块。"))
        self.assertIn("O10", self.matched("胸口闷" + "啊" * 12 + "压着"))
        for q in ("胸口闷" + "啊" * 13 + "压着", "胸口闷。书本压着纸", "压着以后胸口闷",
                  "胸口闷但是没有像压了一块大石头", "没有胸口闷，像压了东西", "像压了一块大石头",
                  "小便正常，大便痛还带血", "排尿不痛却带血", "小便痛，不带血", "身上发烫但不怕冷",
                  "水鸡叫", "肚子并非胀满", "皮肤干；蛇皮像蛇皮"):
            with self.subTest(q=q):
                self.assertFalse(self.matched(q))

    def test_per_rule_counterfactual(self):
        check.counterfactual(self.rules, test_differential.CASES + test_holdout.HOLDOUT)

    def test_counterfactual_rejects_regression_when_rule_fires(self):
        # 人工模拟 1 题被组合词挤掉。其余 54 题无触发，不必重复检索。
        cases = [{"q": "胸口闷，像压着石块", "want": ["测试词"]}]
        cases += [{"q": "无关", "want": ["测试词"]}] * 54

        def prepare(q):
            word = "" if "胸满" in n.symptom_terms(q) else "测试词"
            return {"classics": [{"title": word, "snippet": ""}]}

        with patch.object(n, "prepare", prepare), self.assertRaisesRegex(ValueError, "O10 引入净退化"):
            check.counterfactual(self.rules, cases)
