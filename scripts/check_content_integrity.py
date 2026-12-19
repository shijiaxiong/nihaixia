#!/usr/bin/env python3
"""离线核对内容清单、运行入口、资料链接、篇目导航行号、编码洁净度和可从正文复算的统计。"""

import json
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
# 从 ]( 开始，嵌套徽章的图像和外层链接均可被匹配。
MARKDOWN_LINK = re.compile(r"""\]\(\s*<?([^\s<>)]+)>?(?:\s+["'][^"']*["'])?\s*\)""")
HTML_LINK = re.compile(r"""<(?:a|img|source|link|script)\b[^>]*?\s(?:href|src)=["']([^"']+)["']""", re.I)
# 06_other.md 内有两个编号为 1 的小标题。只有带日期字段的标题才是独立条目。
NARRATIVE_ID = re.compile(r"^### (\d+)\..*\r?\n- \*\*日期", re.M)
TABLE_ID = re.compile(r"^\|\s*(\d+)\s*\|", re.M)
OCR_GARBAGE = re.compile(r"[\u0600-\u06ff\u0800-\u083f\ufffd]")
STALE_SKILL_LINE_REF = re.compile(r"第486/490/491条|按486-491")


def validate_local_links(root: Path, name: str, content: str) -> list[str]:
    errors = []
    for pattern in (MARKDOWN_LINK, HTML_LINK):
        for match in pattern.finditer(content):
            url = urlsplit(match[1])
            if url.scheme or url.netloc or not url.path:
                continue
            target = unquote(url.path)
            path = ((root / name).parent / target).resolve()
            if not path.is_relative_to(root.resolve()) or not path.exists():
                line = content.count("\n", 0, match.start()) + 1
                errors.append(f"{name}:{line} 缺少仓库内的链接目标 {target}")
    return errors


def validate_counts(contents: dict[str, str], stats: dict) -> list[str]:
    errors = []
    chapters = "modules/08_huangdi_detail.md"
    if chapters in contents:
        count = len(re.findall(r"^## 【人纪·黄帝内经】", contents[chapters], re.M))
        if count != stats["neijing_chapters"]:
            errors.append(f"{chapters} 实际 {count} 篇，清单为 {stats['neijing_chapters']} 篇")

    def check_sequence(label, ids, key):
        total = stats[key]
        if sorted(map(int, ids)) != list(range(1, total + 1)):
            errors.append(f"{label} 编号应从 1 到 {total}，无重复或缺项")

    table = "cases/00_merged_table.md"
    if table in contents:
        check_sequence(table, TABLE_ID.findall(contents[table]), "clinical_cases")
    if "distilled_cases.md" in contents:
        check_sequence("distilled_cases.md", NARRATIVE_ID.findall(contents["distilled_cases.md"]),
                       "categorized_cases")
    categories = [text for name, text in contents.items() if re.match(r"cases/0[1-6]_", name)]
    if categories:
        ids = [i for text in categories for i in NARRATIVE_ID.findall(text)]
        check_sequence("cases/01–06", ids, "categorized_cases")
    return errors


def validate_skill_navigation(contents: dict[str, str]) -> list[str]:
    errors = []
    skill = contents.get("SKILL.md")
    if not skill:
        return errors

    for match in STALE_SKILL_LINE_REF.finditer(skill):
        line = skill.count("\n", 0, match.start()) + 1
        errors.append(f"SKILL.md:{line} 存在失效的旧版物理行号引用 {match.group(0)}")

    line_cache: dict[str, list[str]] = {}

    def lines_of(rel: str) -> list[str]:
        if rel not in line_cache:
            line_cache[rel] = contents[rel].splitlines() if rel in contents else []
        return line_cache[rel]

    if "## G. 金匮篇目导航" in skill and "## G2. 黄帝内经篇目导航" in skill:
        g_sec = skill.split("## G. 金匮篇目导航", 1)[1].split("## G2. 黄帝内经篇目导航", 1)[0]
        for m in re.finditer(
            r"^\|\s*(第[一二三四五六七八九十]+)\s*\|\s*([^|]+?)\s*\|\s*(modules/\S+?)\s*\|\s*(\d+)\s*\|",
            g_sec,
            re.M,
        ):
            num, title, rel, lno = m.group(1).strip(), m.group(2).strip(), m.group(3).strip(), int(m.group(4))
            if rel not in contents:
                continue
            target_lines = lines_of(rel)
            actual = target_lines[lno - 1].strip() if 1 <= lno <= len(target_lines) else ""
            if not (actual.startswith("## ") and actual.endswith(num)):
                errors.append(f"SKILL.md 金匮导航 {num}（{title}）指向 {rel}:{lno} 已偏移（实际为 {actual!r}）")

    hd_rel = "modules/08_huangdi_detail.md"
    if hd_rel in contents and "## G2. 黄帝内经篇目导航" in skill and "## H. 医案导航" in skill:
        hd_lines = lines_of(hd_rel)
        g2_sec = skill.split("## G2. 黄帝内经篇目导航", 1)[1].split("## H. 医案导航", 1)[0]
        for row in g2_sec.splitlines():
            if not row.startswith("|") or "篇名" in row or "---" in row:
                continue
            cells = [c.strip() for c in row.strip().strip("|").split("|")]
            for j in range(0, len(cells) - 1, 2):
                pname, lstr = cells[j], cells[j + 1]
                if not pname or not lstr.isdigit():
                    continue
                lno = int(lstr)
                actual = hd_lines[lno - 1].strip() if 1 <= lno <= len(hd_lines) else ""
                pat = re.compile(rf"^## 【人纪·黄帝内经】{re.escape(pname)}篇?$")
                if not pat.match(actual):
                    errors.append(f"SKILL.md 内经导航「{pname}」指向 {hd_rel}:{lno} 已偏移（实际为 {actual!r}）")

    return errors


def validate_clean_encoding(contents: dict[str, str]) -> list[str]:
    errors = []
    for name, text in contents.items():
        match = OCR_GARBAGE.search(text)
        if match:
            line = text.count("\n", 0, match.start()) + 1
            code = f"U+{ord(match.group(0)):04X}"
            errors.append(f"{name}:{line} 含 OCR 异常乱码字符 {code}")
    return errors


def validate_repository(root: Path) -> list[str]:
    manifest = json.loads((root / "content-manifest.json").read_text(encoding="utf-8"))
    stats = manifest["statistics"]
    modules = manifest["modules"]
    errors = []
    contents = {}
    for name in manifest["retriever_files"]:
        path = root / name
        if not path.is_file() or not path.stat().st_size:
            errors.append(f"检索依赖缺失或为空 {name}")

    for name in manifest["controlled_files"] + modules:
        path = root / name
        if not path.is_file():
            errors.append(f"清单文件缺失 {name}")
            continue
        text = path.read_text(encoding="utf-8")
        contents[name] = text
        errors.extend(validate_local_links(root, name, text))
        for value in manifest["forbidden_strings"]:
            if value in text:
                errors.append(f"{name} 仍引用已移除文件 {value}")

    rn_dir = root / "release_notes"
    if rn_dir.is_dir():
        for path in sorted(rn_dir.glob("*.md")):
            rel = path.relative_to(root).as_posix()
            if rel not in contents:
                errors.extend(validate_local_links(root, rel, path.read_text(encoding="utf-8")))

    for path in sorted((root / "modules").rglob("*.md")):
        name = path.relative_to(root).as_posix()
        if name not in modules:
            errors.append(f"模块未登记 {name}")
    runtime = contents.get("SKILL.runtime.md", "")
    for name in modules:
        if Path(name).parent == Path("modules") and f"({name})" not in runtime:
            errors.append(f"轻量入口缺少模块链接 {name}")

    for name, templates in manifest["expected_strings"].items():
        if name not in contents:
            errors.append(f"无法核对声明 {name}")
            continue
        for template in templates:
            expected = template.format(version=manifest["version"], **stats)
            if expected not in contents[name]:
                errors.append(f"{name} 缺少声明 {expected}")
    errors.extend(validate_counts(contents, stats))
    errors.extend(validate_skill_navigation(contents))
    errors.extend(validate_clean_encoding(contents))
    return errors


def main() -> int:
    try:
        errors = validate_repository(ROOT)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        errors = [f"读取内容清单或资料失败 {exc}"]
    if errors:
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print("内容完整性检查通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
