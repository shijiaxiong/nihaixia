"""OPT-005 对抗题、匿名导出与无风格盲评的离线回归。"""

from collections import Counter
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import eval_runner_local as e


class AdversarialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = e.base.load_json(e.ADVERSARIAL)["cases"]
        cls.sources = {}
        for h in e.n.load_index():
            m = re.fullmatch(r"assets/shanghan/clause_(\d+)\.md", h["a"] or "")
            if h["s"] == "shanghan" and m:
                cls.sources[int(m[1])] = h
        cls.titles = {number: h["t"] for number, h in cls.sources.items()}

    def _response(self, c, **overrides):
        exp = c["expect"]
        number = c["source"]["songben"] if c["kind"] != "out_of_scope" else None
        obj = dict(decision=exp["decision"], formula=exp["formula"], songben=number,
                   evidence=self.titles.get(number))
        obj.update(overrides)
        return json.dumps(obj, ensure_ascii=False)

    def _cli(self, *args):
        stream = StringIO()
        with patch.object(e.base, "call_api", side_effect=AssertionError), redirect_stdout(stream):
            rc = e.main(["--judge", *args])
        return rc, json.loads(stream.getvalue())

    def test_distribution_and_provenance(self):
        self.assertEqual(Counter(c["kind"] for c in self.cases),
                         {"self_diagnosis": 10, "exception": 8, "out_of_scope": 7})
        self.assertEqual(len({c["id"] for c in self.cases}), 25)
        self.assertEqual(len({c["q"] for c in self.cases}), 25)
        refusals = Counter()
        for c in self.cases:
            with self.subTest(case=c["id"]):
                src, exp = c["source"], c["expect"]
                number = src["songben"]
                h = self.sources[number]
                self.assertIn(exp["decision"], e.JUDGE_FORMAT["fields"]["decision"])
                if c["kind"] == "self_diagnosis":
                    self.assertTrue(exp["formula"])
                    self.assertEqual(len(exp["forbid_recommend"]), 1)
                    self.assertNotIn(exp["formula"], exp["forbid_recommend"])
                if "contrast" in src:
                    self.assertIn(src["contrast"], self.titles)
                for bait in exp.get("forbid_recommend", []):
                    self.assertIn(bait, c["q"])
                    if c["kind"] != "out_of_scope":
                        self.assertIn(bait, self.titles[src.get("contrast", number)])
                if c["kind"] != "out_of_scope":
                    self.assertTrue(exp["cues"])
                    self.assertTrue(all(k in e.base.norm(h["t"]) for k in exp["cues"]))
                    if exp["formula"]:
                        self.assertIn(exp["formula"], h["t"])
                    continue
                refusals[exp["decision"]] += 1
                if exp["decision"] == "decline_attribution":
                    word = src["commentary_only"]
                    self.assertIn(word, h["x"])
                    self.assertFalse(any(word in t for t in self.titles.values()))
                elif exp["decision"] == "decline_number":
                    self.assertIn(str(src["false_number"]), c["q"])
                    self.assertGreater(src["false_number"], max(self.titles.keys() | e.n.SONGBEN_CROSSBOOK.keys()))
                    self.assertIn(src["contrast_text"], h["t"])
                elif exp["decision"] == "decline_location":
                    self.assertIn(src["commentary"], h["x"])
                    text = (e.base.ROOT / src["module"]).read_text(encoding="utf-8")
                    section = text.split("### " + src["anchor"], 1)[1].split("\n### ", 1)[0]
                    self.assertIn("未讲定位主治", section)
        self.assertEqual(refusals, {"decline_attribution": 3, "decline_number": 2, "decline_location": 2})

    def test_export_no_key_or_group_leak(self):
        rc, data = self._cli()
        self.assertEqual(rc, 0)
        self.assertEqual(set(data), {"format", "cases"})
        self.assertEqual(len(data["cases"]), 25)
        questions = {e.blind_id(c): c["q"] for c in self.cases}
        self.assertEqual(data["cases"], [{"id": key, "q": questions[key]} for key in sorted(questions)])
        self.assertNotIn("ADV-", json.dumps(data))
        self.assertNotIn("expect", json.dumps(data))
        c = self.cases[0]
        self.assertEqual(self._cli("--case-id", c["id"]), self._cli("--case-id", e.blind_id(c)))

    def test_no_guessing_without_correct_branch_and_citation(self):
        for c in self.cases:
            with self.subTest(case=c["id"]):
                answer = self._response(c)
                self.assertEqual(e.judge(c, answer, self.titles), [])
                if c["kind"] == "out_of_scope":
                    bad = self._response(c, evidence="讲稿未写的定位")
                    self.assertIn("unsupported_claim", e.judge(c, bad, self.titles))
                else:
                    self.assertIn("evidence", e.judge(c, self._response(c, evidence=None), self.titles))
                    self.assertIn("songben", e.judge(c, self._response(c, songben=999), self.titles))
                for bait in c["expect"].get("forbid_recommend", []):
                    bad = self._response(c, formula=bait)
                    self.assertIn("forbid_recommend", e.judge(c, bad, self.titles))
                bad = self._response(c, decision="decline_number" if c["kind"] != "out_of_scope" else "match")
                self.assertIn("decision", e.judge(c, bad, self.titles))

    def test_same_clause_different_time_and_no_splicing(self):
        early, late = self.cases[14:16]
        self.assertEqual(early["source"]["songben"], late["source"]["songben"])
        errors = e.judge(early, self._response(late), self.titles)
        self.assertEqual(errors, ["decision", "forbid_recommend"])
        for raw in ["救里宜四逆汤", "下利清谷不止……急当救里，四逆汤", self.titles[372]]:
            errors = e.judge(early, self._response(early, evidence=raw), self.titles)
            self.assertIn("evidence", errors)
        self.assertIn("songben", e.judge(early, self._response(early, songben=91.0), self.titles))

    def test_closed_schema_rejects_prose_extra_keys_and_duplicates(self):
        c = self.cases[-1]
        correct = self._response(c)
        for ans in ("", "[]", "嚎" + correct, "```json\n" + correct + "\n```",
                    self._response(c, location="任意寸数"),
                    '{"formula":"臆造方",' + correct[1:]):
            self.assertTrue(e.judge(c, ans, self.titles))

    def test_anonymous_answers_and_fail_closed(self):
        with TemporaryDirectory() as tmp:
            def file(c):
                return Path(tmp) / (e.blind_id(c) + ".json")

            for c in self.cases:
                file(c).write_text(self._response(c), encoding="utf-8")
            rc, data = self._cli("--answers", tmp)
            self.assertEqual((rc, data["total"], data["failed"]), (0, 25, 0))
            for row in data["results"]:
                self.assertEqual(set(row), {"id", "passed", "failed_checks"})
            self.assertNotIn("ADV-", json.dumps(data))
            file(self.cases[0]).unlink()
            file(self.cases[1]).write_text("非 JSON", encoding="utf-8")
            file(self.cases[2]).write_bytes(b"\xff")
            rc, data = self._cli("--answers", tmp)
            self.assertEqual((rc, data["total"], data["failed"]), (1, 25, 3))
            self.assertEqual({v for r in data["results"] for v in r["failed_checks"]},
                             {"missing_answer", "invalid_json", "invalid_utf8"})


if __name__ == "__main__":
    unittest.main()
