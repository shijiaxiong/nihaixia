"""OPT-007 只在临时目录写入，覆盖协议恢复、失败保护和真实篇目偏移。"""

import re
import tempfile
import unittest
from pathlib import Path

from scripts.apply_local_fixes import (
    ROOT, compute_expected_navigation_lines, fix_skill_navigation_and_refs,
)
from scripts.check_content_integrity import validate_skill_navigation
from scripts.local_skill_patches import apply_skill_patches


class SkillPatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = (ROOT / "SKILL.md").read_text(encoding="utf-8")

    def test_protocol_and_safety_boundaries(self):
        text = self.text
        self.assertEqual(apply_skill_patches(text), text)
        steps = text.split("- 症状提问按固定五步走", 1)[1].split("- 针灸提问", 1)[0]
        self.assertEqual(re.findall(r"^  ([①-⑤])", steps, re.M), list("①②③④⑤"))
        for phrase in ("立主证", "排反证、查破例", "表里缓急", "瞑眩、停药或转方信号", "不硬定唯一方"):
            self.assertIn(phrase, steps)
        for phrase in ("未提及不等于明确否认", "按本轮讲义标题核宋本条号", "按医案 #序号核原案",
                       "不复述剂量", "急症红线清单", "不得滥加 120 提示", "全对话最多 2 轮/4 问",
                       "文末固定免责框是否已输出", "禁止凭记忆默写剂量", "不能怂恿用户自行抓药服用"):
            self.assertIn(phrase, text)
        self.assertNotIn("即降级到基础方", text)
        self.assertNotIn("勿停药、勿怪", text)
        self.assertNotIn("禁止只给方向不给方", text)
        self.assertNotIn("正文照常给方", text)
        self.assertNotIn("仍三层全给", text)
        self.assertIn("急症提示按急症红线独立置顶", text)
        self.assertIn("缺证、禁忌或超纲时", text)
        self.assertEqual(text.count("八查（"), 1)
        self.assertEqual(text.count("速查卡⑦"), 2)

    def test_independent_restore_with_unrelated_insertions_and_newlines(self):
        for nl in ("\n", "\r\n"):
            with self.subTest(nl=repr(nl)):
                current = ("上游新增段落\n\n" + self.text).replace("\n", nl)
                old = re.sub(r"(?m)^- 给了【倪师医案】[^\r\n]+",
                             "- 给了【倪师医案】就要用；没有医案片段时不得凭空描述病案。", current)
                self.assertNotEqual(current, old)
                self.assertEqual(apply_skill_patches(old), current)
                self.assertEqual(apply_skill_patches(current), current)

    def test_ambiguous_or_edited_section_is_not_overwritten(self):
        for changed in (self.text.replace("**问答纪律", "**改名"),
                        self.text + "\n- 症状提问按固定五步走\n",
                        self.text.replace("按五步第③、④项", "上游新规则"),
                        self.text.replace("\n", "\r\n", 1)):
            with self.assertRaises(ValueError):
                apply_skill_patches(changed)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "SKILL.md"
            broken = self.text.replace("核服后进退", "上游新增安全限制")
            path.write_bytes(broken.encode())
            with self.assertRaises(ValueError):
                fix_skill_navigation_and_refs(path.parent, False, [])
            self.assertEqual(path.read_bytes(), broken.encode())

    def test_realign_all_95_entries_and_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "modules").mkdir()
            path = root / "SKILL.md"
            path.write_bytes(self.text.encode())
            files = {"SKILL.md": self.text}
            for module in ("04_jingui", "05_huangdi_neijing", "08_huangdi_detail"):
                rel = "modules/" + module + ".md"
                files[rel] = "模拟插入两行\n\n" + (ROOT / rel).read_text(encoding="utf-8")
                (root / rel).write_bytes(files[rel].encode())
            self.assertEqual(len(validate_skill_navigation(files)), 95)
            pending = []
            fix_skill_navigation_and_refs(root, True, pending)
            self.assertEqual(pending, ["SKILL.md"])
            self.assertEqual(path.read_bytes(), self.text.encode())
            fix_skill_navigation_and_refs(root, False, [])
            files["SKILL.md"] = path.read_text(encoding="utf-8")
            self.assertEqual(validate_skill_navigation(files), [])
            maps = compute_expected_navigation_lines(root, files["SKILL.md"])
            self.assertEqual([len(m) for m in maps], [23, 54, 18])
            self.assertIn(f"行号 ≥{min(maps[2].values())}", files["SKILL.md"])
            pending = []
            fix_skill_navigation_and_refs(root, True, pending)
            self.assertFalse(pending)


if __name__ == "__main__":
    unittest.main()
