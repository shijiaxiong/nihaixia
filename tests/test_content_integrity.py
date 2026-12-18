import json
import tempfile
import unittest
from pathlib import Path

from scripts.check_content_integrity import (
    ROOT,
    validate_counts,
    validate_local_links,
    validate_repository,
)


class IntegrityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manifest = {
            "version": "2.3.4",
            "statistics": {"clinical_cases": 1257},
            "modules": [],
            "controlled_files": ["README.md"],
            "retriever_files": [],
            "expected_strings": {},
            "forbidden_strings": [],
        }
        (self.root / "README.md").write_text("# Test", encoding="utf-8")

    def check(self):
        (self.root / "content-manifest.json").write_text(
            json.dumps(self.manifest), encoding="utf-8"
        )
        return validate_repository(self.root)

    def test_repository(self):
        self.assertEqual(validate_repository(ROOT), [])

    def test_runtime_uses_current_rules_and_routes(self):
        runtime = (ROOT / "SKILL.runtime.md").read_text(encoding="utf-8")
        full = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        for section in ("倪师表达速查卡", "检索协议", "角色扮演规则", "回答工作流", "诚实边界"):
            self.assertIn(f"「{section}」", runtime)
            self.assertIn(f"# {section}", full)
        self.assertRegex(runtime, r"\| 黄帝内经 \| .*?\(modules/08_huangdi_detail.md\)")
        self.assertRegex(runtime, r"\| 金匮要略 \| .*?\(modules/05_huangdi_neijing.md\)")
        self.assertLess(len(runtime), len(full))

    def test_relative_links_anchors_and_external_urls(self):
        (self.root / "doc 1.md").touch()
        content = '[Doc](../doc%201.md?lang=zh#intro) [Here](#section) ![Img](https://example.org/x)'
        self.assertEqual(validate_local_links(self.root, "sub/file.md", content), [])

    def test_missing_images_and_wrapped_badge_report_line_numbers(self):
        content = '[![Badge](https://example.org/b)](LICENSE)\n![图](./img/x.png)\n<img src="y.png">'
        errors = validate_local_links(self.root, "README.md", content)
        self.assertEqual(len(errors), 3)
        for line, target in enumerate(("LICENSE", "./img/x.png", "y.png"), 1):
            self.assertTrue(any(f"README.md:{line} " in e and target in e for e in errors))

    def test_required_text_follows_manifest_and_obsolete_links_are_rejected(self):
        self.manifest["expected_strings"] = {"README.md": ["v{version}", "{clinical_cases:,}"]}
        self.manifest["forbidden_strings"] = ["SKILL.full.md"]
        readme = self.root / "README.md"
        readme.write_text("v2.3.4 1,257", encoding="utf-8")
        self.assertEqual(self.check(), [])
        self.manifest["version"] = "2.4.0"
        readme.write_text("v2.3.4 1,257 SKILL.full.md", encoding="utf-8")
        errors = self.check()
        self.assertEqual(len(errors), 2)
        self.assertIn("v2.4.0", str(errors))
        self.assertIn("SKILL.full.md", str(errors))

    def test_missing_module_and_retriever_data(self):
        self.manifest["modules"] = ["modules/missing.md"]
        self.manifest["retriever_files"] = ["index.json.gz"]
        errors = self.check()
        self.assertIn("清单文件缺失 modules/missing.md", errors)
        self.assertIn("检索依赖缺失或为空 index.json.gz", errors)

    def test_new_module_needs_manifest_and_runtime_link(self):
        (self.root / "modules").mkdir()
        (self.root / "modules/new.md").touch()
        self.assertIn("模块未登记 modules/new.md", self.check())
        self.manifest["modules"] = ["modules/new.md"]
        self.assertIn("轻量入口缺少模块链接 modules/new.md", self.check())

    def test_duplicate_and_missing_table_ids_do_not_cancel_out(self):
        table = {"cases/00_merged_table.md": "| 1 | A |\n| 1 | B |"}
        self.assertTrue(validate_counts(table, {"clinical_cases": 2}))

    def test_inner_headings_are_not_cases(self):
        text = "### 1. A\n- **日期**：未知\n### 1. 小标题\n### 2. B\n- **日期**：未知"
        data = {"cases/06_other.md": text, "distilled_cases.md": text}
        self.assertEqual(validate_counts(data, {"categorized_cases": 2}), [])
        self.assertEqual(len(validate_counts(data, {"categorized_cases": 3})), 2)

    def test_chapter_count_uses_actual_headings(self):
        text = "## 【人纪·黄帝内经】示例\n### 子标题\n"
        data = {"modules/08_huangdi_detail.md": text}
        self.assertEqual(validate_counts(data, {"neijing_chapters": 1}), [])
        self.assertTrue(validate_counts(data, {"neijing_chapters": 2}))


if __name__ == "__main__":
    unittest.main()
