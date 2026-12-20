#!/usr/bin/env python3
"""幂等修复上游资料缺陷并自动对齐本地版本、统计、导航行号与死链。

每次合并或变基上游更新后运行本脚本，可自动完成：
1. 从 SKILL.md 与语料正文提取真实版本号、模块列表与篇目/医案统计，同步至 content-manifest.json 与 SKILL.runtime.md。
2. 修复上游缺失本地文件的死链（LICENSE 外链化、未随库收录的 ./img/*.png 占位说明、release_notes 相对路径）。
3. 校准 README.md 与 index.html 中滞后的统计数字（72 篇内经、243 条分类叙事、当前版本号）。
4. 扫描 modules/04、05、08 的真实标题行号，自动校准 SKILL.md 中 G / G2 / G2b 篇目导航表的行号偏移，并替换残留的 486/490/491 失效行号引用。
5. 清理医案与模块文本中混入的 OCR 异常控制/乱码字符（U+0600–U+06FF、U+0800–U+083F、U+FFFD），恢复检索词切分准确性。
6. 在检索器 CLI 入口前恢复唯一的本地扩展钩子。
7. 按语义锚点恢复本地五步问答协议，再校准篇目导航。

用法：
    python3 scripts/apply_local_fixes.py          # 执行幂等修复
    python3 scripts/apply_local_fixes.py --check  # 仅检查是否存在待修复项（不写盘）
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

if __package__:
    from .local_skill_patches import apply_skill_patches
else:
    from local_skill_patches import apply_skill_patches

ROOT = Path(__file__).resolve().parents[1]
SPDX_MULAN_URL = "https://spdx.org/licenses/MulanPSL-2.0.html"
OCR_GARBAGE_RE = re.compile(r"[\u0600-\u06ff\u0800-\u083f\ufffd]+")
NARRATIVE_ID_RE = re.compile(r"^### (\d+)\..*\r?\n- \*\*日期", re.M)
TABLE_ID_RE = re.compile(r"^\|\s*(\d+)\s*\|", re.M)
NEIJING_HEADING_RE = re.compile(r"^## 【人纪·黄帝内经】", re.M)
STALE_RULE_REF = "强制步骤3【必须落到方】、第8条【方剂完整性铁律】及第12条【引用原文禁默写】"
RETRIEVER_HOOK = """# [LOCAL-EXT-HOOK-BEGIN]
if __import__("os").environ.get("NISHI_UPSTREAM_PURE") != "1":
    if __package__:
        from . import local_retrieve_ext
    else:
        import local_retrieve_ext
    local_retrieve_ext.install(sys.modules[__name__])
# [LOCAL-EXT-HOOK-END]
"""


def _read_raw(path: Path) -> tuple[str, str]:
    raw = path.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in raw else "\n"
    return raw, newline


def _write_if_changed(path: Path, old_raw: str, new_raw: str, check_only: bool, changed: list[str], root: Path) -> None:
    if new_raw == old_raw:
        return
    rel = path.relative_to(root).as_posix()
    changed.append(rel)
    if not check_only:
        path.write_bytes(new_raw.encode("utf-8"))


def sync_manifest_and_runtime(root: Path, check_only: bool, changed: list[str]) -> dict:
    manifest_path = root / "content-manifest.json"
    old_manifest_raw, nl = _read_raw(manifest_path)
    manifest = json.loads(old_manifest_raw)

    skill_path = root / "SKILL.md"
    if skill_path.is_file():
        skill_raw, _ = _read_raw(skill_path)
        ver_match = re.search(r'^\s*version:\s*"([^"]+)"', skill_raw, re.M)
        if ver_match:
            manifest["version"] = ver_match.group(1)

    stats = manifest.setdefault("statistics", {})
    hd_path = root / "modules/08_huangdi_detail.md"
    if hd_path.is_file():
        hd_raw, _ = _read_raw(hd_path)
        stats["neijing_chapters"] = len(NEIJING_HEADING_RE.findall(hd_raw))

    merged_cases = root / "cases/00_merged_table.md"
    if merged_cases.is_file():
        mc_raw, _ = _read_raw(merged_cases)
        ids = [int(x) for x in TABLE_ID_RE.findall(mc_raw)]
        if ids:
            stats["clinical_cases"] = len(ids)

    distilled_path = root / "distilled_cases.md"
    if distilled_path.is_file():
        dc_raw, _ = _read_raw(distilled_path)
        n_ids = [int(x) for x in NARRATIVE_ID_RE.findall(dc_raw)]
        if n_ids:
            stats["categorized_cases"] = len(n_ids)

    modules_dir = root / "modules"
    if modules_dir.is_dir():
        manifest["modules"] = sorted(
            p.relative_to(root).as_posix() for p in modules_dir.rglob("*.md")
        )

    new_manifest_raw = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    if nl == "\r\n":
        new_manifest_raw = new_manifest_raw.replace("\n", "\r\n")
    _write_if_changed(manifest_path, old_manifest_raw, new_manifest_raw, check_only, changed, root)

    runtime_path = root / "SKILL.runtime.md"
    if runtime_path.is_file():
        old_rt, rt_nl = _read_raw(runtime_path)
        new_rt = re.sub(
            r'^(\s*version:\s*)"[^"]+"',
            rf'\1"{manifest["version"]}"',
            old_rt,
            count=1,
            flags=re.M,
        )
        if rt_nl == "\n":
            new_rt = new_rt.replace("\r\n", "\n")
        _write_if_changed(runtime_path, old_rt, new_rt, check_only, changed, root)

    return manifest


def fix_dead_links(root: Path, check_only: bool, changed: list[str]) -> None:
    has_local_license = (root / "LICENSE").is_file()
    if not has_local_license:
        for name in ("README.md", "README_EN.MD", "README_JA.md", "README_KO.md", "index.html"):
            path = root / name
            if not path.is_file():
                continue
            old_raw, _ = _read_raw(path)
            new_raw = old_raw.replace("](LICENSE)", f"]({SPDX_MULAN_URL})")
            new_raw = new_raw.replace(
                "https://github.com/jangviktor-web/nihaixia/blob/main/LICENSE",
                SPDX_MULAN_URL,
            )
            _write_if_changed(path, old_raw, new_raw, check_only, changed, root)

    # 修复 release_notes/*.md 中指向根目录 README 的失效相对链接
    rn_dir = root / "release_notes"
    if rn_dir.is_dir():
        for path in sorted(rn_dir.glob("*.md")):
            old_raw, _ = _read_raw(path)
            new_raw = re.sub(
                r"\]\((README(?:_[A-Za-z]+)?\.(?:md|MD))\)",
                r"](../\1)",
                old_raw,
            )
            _write_if_changed(path, old_raw, new_raw, check_only, changed, root)

    # 修复医案与模块中缺失的 ./img/*.png 或 ../img/*.png 本地图片引用
    img_targets = [root / "distilled_cases.md"]
    if (root / "cases").is_dir():
        img_targets.extend(sorted((root / "cases").glob("*.md")))
    if (root / "modules").is_dir():
        img_targets.extend(sorted((root / "modules").rglob("*.md")))

    standalone_img_re = re.compile(r"^!\[([^\]]*)\]\(([^)]+)\)\s*$")
    inline_img_re = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")

    for path in img_targets:
        if not path.is_file():
            continue
        old_raw, nl = _read_raw(path)
        lines = old_raw.splitlines()
        modified = False
        seq_counter = 0

        for idx, line in enumerate(lines):
            m_stand = standalone_img_re.match(line)
            if m_stand:
                url = urlsplit(m_stand.group(2).strip())
                if not url.scheme and not url.netloc and url.path:
                    resolved = (path.parent / unquote(url.path)).resolve()
                    if not resolved.exists():
                        seq_counter += 1
                        lines[idx] = f"> 〔原图 {seq_counter} 未随仓库收录〕"
                        modified = True
                        continue
            seq_counter = 0

            if "![" in line:
                inline_idx = 0

                def _replace_inline(match: re.Match) -> str:
                    nonlocal inline_idx, modified
                    url = urlsplit(match.group(2).strip())
                    if url.scheme or url.netloc or not url.path:
                        return match.group(0)
                    resolved = (path.parent / unquote(url.path)).resolve()
                    if resolved.exists():
                        return match.group(0)
                    inline_idx += 1
                    modified = True
                    return f"〔原图 {inline_idx} 未随仓库收录〕"

                lines[idx] = inline_img_re.sub(_replace_inline, line)

        if modified:
            trailing = nl if old_raw.endswith(("\n", "\r\n")) else ""
            new_raw = nl.join(lines) + trailing
            _write_if_changed(path, old_raw, new_raw, check_only, changed, root)


def fix_public_stats(root: Path, manifest: dict, check_only: bool, changed: list[str]) -> None:
    version = manifest["version"]
    stats = manifest["statistics"]
    neijing = stats.get("neijing_chapters", 72)
    cat_cases = stats.get("categorized_cases", 243)
    clin_cases = stats.get("clinical_cases", 1257)

    html_path = root / "index.html"
    if html_path.is_file():
        old_raw, _ = _read_raw(html_path)
        new_raw = old_raw
        new_raw = re.sub(
            r"(<div class=\"hero-badge\">\s*<span class=\"dot\"></span>\s*)(?:v[\d.]+\s*·\s*)?Claude Code",
            rf"\1v{version} · Claude Code",
            new_raw,
        )
        new_raw = re.sub(
            r"<p>1,257 个倪海厦亲自诊治的医案，按癌症/心血管/代谢病等 6 类分类。</p>",
            f"<p>{clin_cases:,} 例结构化医案，另有 {cat_cases} 条叙事资料，按癌症、心血管、代谢病等 6 类整理。</p>",
            new_raw,
        )
        new_raw = re.sub(
            r"<p>71 篇完整蒸馏，中医基础理论核心，脏腑经络一站式查询。</p>\s*<span class=\"feat-tag\">71篇</span>",
            f"<p>{neijing} 篇讲义，涵盖中医基础理论、脏腑与经络。</p>\n        <span class=\"feat-tag\">{neijing}篇</span>",
            new_raw,
        )
        new_raw = re.sub(
            r'<span class="k-num">\d+</span><h4>黄帝内经</h4>',
            f'<span class="k-num">{neijing}</span><h4>黄帝内经</h4>',
            new_raw,
        )
        new_raw = re.sub(
            r'<span class="k-num">\d+</span><h4>分类医案</h4>',
            f'<span class="k-num">{cat_cases}</span><h4>分类医案</h4>',
            new_raw,
        )
        _write_if_changed(html_path, old_raw, new_raw, check_only, changed, root)

    readme_path = root / "README.md"
    if readme_path.is_file():
        old_raw, _ = _read_raw(readme_path)
        new_raw = old_raw
        new_raw = re.sub(
            r"`[\d,]+例结构化医案\+\d+例叙事`",
            f"`{clin_cases:,}例结构化医案+{cat_cases}例叙事`",
            new_raw,
        )
        new_raw = re.sub(
            r"`\d+篇黄帝内经`",
            f"`{neijing}篇黄帝内经`",
            new_raw,
        )
        new_raw = new_raw.replace(
            "│   ├── 05_huangdi_neijing.md   # 黄帝内经 72 篇 + 上古天真论",
            "│   ├── 05_huangdi_neijing.md   # 金匮要略第 5 至 7 篇",
        )
        _write_if_changed(readme_path, old_raw, new_raw, check_only, changed, root)


def compute_expected_navigation_lines(root: Path, skill_text: str) -> tuple[dict[tuple[str, str], int], dict[str, int], dict[str, int]]:
    """计算 SKILL.md 中 G / G2 / G2b 三张篇目导航表在模块源文件中的真实 1-indexed 标题行号。"""
    file_cache: dict[str, list[str]] = {}

    def get_lines(rel: str) -> list[str]:
        if rel not in file_cache:
            file_cache[rel] = (root / rel).read_text(encoding="utf-8").splitlines()
        return file_cache[rel]

    g_expected: dict[tuple[str, str], int] = {}
    if "## G. 金匮篇目导航" in skill_text and "## G2. 黄帝内经篇目导航" in skill_text:
        g_sec = skill_text.split("## G. 金匮篇目导航", 1)[1].split("## G2. 黄帝内经篇目导航", 1)[0]
        for m in re.finditer(
            r"^\|\s*(第[一二三四五六七八九十]+)\s*\|\s*([^|]+?)\s*\|\s*(modules/\S+?)\s*\|\s*(\d+)\s*\|",
            g_sec,
            re.M,
        ):
            num, rel = m.group(1).strip(), m.group(3).strip()
            target_path = root / rel
            if not target_path.is_file():
                continue
            matches = [
                i for i, line in enumerate(get_lines(rel), 1)
                if line.startswith("## ") and line.strip().endswith(num)
            ]
            if len(matches) == 1:
                g_expected[(num, rel)] = matches[0]

    g2_expected: dict[str, int] = {}
    g2b_expected: dict[str, int] = {}
    hd_path = root / "modules/08_huangdi_detail.md"
    if hd_path.is_file() and "## G2. 黄帝内经篇目导航" in skill_text and "## H. 医案导航" in skill_text:
        hd_headings = [
            (i, line.strip())
            for i, line in enumerate(get_lines("modules/08_huangdi_detail.md"), 1)
            if line.startswith("## 【人纪·黄帝内经】")
        ]
        pool_main = hd_headings[:54]
        pool_sub = hd_headings[54:]
        g2_sec = skill_text.split("## G2. 黄帝内经篇目导航", 1)[1].split("## H. 医案导航", 1)[0]
        parts = g2_sec.split("### G2b.", 1)
        for idx, (part_text, pool, target_map) in enumerate(
            zip(parts, (pool_main, pool_sub), (g2_expected, g2b_expected))
        ):
            for row in part_text.splitlines():
                if not row.startswith("|") or "篇名" in row or "---" in row:
                    continue
                cells = [c.strip() for c in row.strip().strip("|").split("|")]
                for j in range(0, len(cells) - 1, 2):
                    pname, lstr = cells[j], cells[j + 1]
                    if not pname or not lstr.isdigit():
                        continue
                    pat = re.compile(rf"^## 【人纪·黄帝内经】{re.escape(pname)}篇?$")
                    matches = [i for i, h in pool if pat.match(h)]
                    if len(matches) == 1:
                        target_map[pname] = matches[0]

    return g_expected, g2_expected, g2b_expected


def fix_skill_navigation_and_refs(root: Path, check_only: bool, changed: list[str]) -> None:
    skill_path = root / "SKILL.md"
    if not skill_path.is_file():
        return
    old_raw, _ = _read_raw(skill_path)
    new_raw = old_raw
    # 独立的篇目导航测试文本不含技能协议。正式仓库必须严格检查所有锚点。
    if (root / "scripts/nishi_retrieve.py").is_file() or "name: nihaixia" in old_raw:
        new_raw = apply_skill_patches(new_raw)
    g_map, g2_map, g2b_map = compute_expected_navigation_lines(root, new_raw)

    # 1. 更新 G. 金匮篇目导航行号
    if "## G. 金匮篇目导航" in new_raw and "## G2. 黄帝内经篇目导航" in new_raw:
        before, rest = new_raw.split("## G. 金匮篇目导航", 1)
        g_sec, after = rest.split("## G2. 黄帝内经篇目导航", 1)

        def _replace_g_row(m: re.Match) -> str:
            prefix, num, mid, rel, tail_sep, old_no, suffix = (
                m.group(1), m.group(2), m.group(3), m.group(4), m.group(5), m.group(6), m.group(7)
            )
            true_no = g_map.get((num.strip(), rel.strip()))
            return f"{prefix}{num}{mid}{rel}{tail_sep}{true_no if true_no else old_no}{suffix}"

        g_sec = re.sub(
            r"^(\|\s*)(第[一二三四五六七八九十]+)(\s*\|[^|]+\|\s*)(modules/\S+?)(\s*\|\s*)(\d+)(\s*\|)",
            _replace_g_row,
            g_sec,
            flags=re.M,
        )
        new_raw = before + "## G. 金匮篇目导航" + g_sec + "## G2. 黄帝内经篇目导航" + after

    # 2. 更新 G2 / G2b 黄帝内经篇目导航行号
    if "## G2. 黄帝内经篇目导航" in new_raw and "## H. 医案导航" in new_raw:
        before, rest = new_raw.split("## G2. 黄帝内经篇目导航", 1)
        g2_sec, after = rest.split("## H. 医案导航", 1)

        def _rewrite_two_col_table(block: str, mapping: dict[str, int]) -> str:
            out_lines = []
            for line in block.splitlines(keepends=True):
                stripped = line.rstrip("\r\n")
                line_end = line[len(stripped):]
                if not stripped.startswith("|") or "篇名" in stripped or "---" in stripped:
                    out_lines.append(line)
                    continue
                cells = [c.strip() for c in stripped.strip().strip("|").split("|")]
                if len(cells) == 4 and cells[1].isdigit() and cells[3].isdigit():
                    n1 = mapping.get(cells[0], int(cells[1]))
                    n2 = mapping.get(cells[2], int(cells[3]))
                    out_lines.append(f"| {cells[0]} | {n1} | {cells[2]} | {n2} |{line_end}")
                else:
                    out_lines.append(line)
            return "".join(out_lines)

        if "### G2b." in g2_sec:
            p_main, p_sub = g2_sec.split("### G2b.", 1)
            p_main = _rewrite_two_col_table(p_main, g2_map)
            p_sub = _rewrite_two_col_table(p_sub, g2b_map)
            if g2b_map:
                min_g2b = min(g2b_map.values())
                p_sub = re.sub(r"行号 ≥\d+", f"行号 ≥{min_g2b}", p_sub, count=1)
            g2_sec = p_main + "### G2b." + p_sub
        else:
            g2_sec = _rewrite_two_col_table(g2_sec, g2_map)

        new_raw = before + "## G2. 黄帝内经篇目导航" + g2_sec + "## H. 医案导航" + after

    # 3. 替换 SKILL.md 内部残留的旧版物理行号引用（486/490/491）
    new_raw = new_raw.replace(
        '不否定第486/490/491条"必须落到方"条款；执行顺序=先按486-491给完整方',
        f'不否定{STALE_RULE_REF}条款；执行顺序=先按上述强制步骤给完整方',
    )
    new_raw = new_raw.replace("执行第486/490/491条", f"执行{STALE_RULE_REF}")

    _write_if_changed(skill_path, old_raw, new_raw, check_only, changed, root)


def fix_ocr_garbage(root: Path, manifest: dict, check_only: bool, changed: list[str]) -> None:
    targets = set(manifest.get("controlled_files", [])) | set(manifest.get("modules", []))
    for rel in sorted(targets):
        path = root / rel
        if not path.is_file():
            continue
        old_raw, _ = _read_raw(path)
        new_raw = OCR_GARBAGE_RE.sub("", old_raw)
        _write_if_changed(path, old_raw, new_raw, check_only, changed, root)


def ensure_retriever_hook(root: Path, check_only: bool, changed: list[str]) -> None:
    """只替换哨兵包住的代码。锚点漂移、哨兵残缺时停止，避免覆盖上游逻辑。"""
    path = root / "scripts/nishi_retrieve.py"
    if not path.is_file():  # 允许只含内容的测试仓库
        return
    raw, nl = _read_raw(path)
    begin, *_, end = RETRIEVER_HOOK.splitlines()
    block = rf"^{re.escape(begin)}\r?\n.*?^{re.escape(end)}\r?\n"
    if raw.count(begin) != raw.count(end) or raw.count(begin) > 1:
        raise ValueError(f"{path} 扩展哨兵数量异常，请检查冲突")
    clean = re.sub(block, "", raw, flags=re.S | re.M)
    anchors = list(re.finditer(r"""^if __name__ == ["']__main__["']: *\r?$""", clean, re.M))
    if begin in clean or end in clean or len(anchors) != 1:
        raise ValueError(f"{path} 主入口或扩展哨兵已变化，未写入")
    offset = anchors[0].start()
    new = clean[:offset] + RETRIEVER_HOOK.replace("\n", nl) + clean[offset:]
    _write_if_changed(path, raw, new, check_only, changed, root)


def apply_all_fixes(root: Path = ROOT, check_only: bool = False) -> list[str]:
    changed: list[str] = []
    ensure_retriever_hook(root, check_only, changed)
    manifest = sync_manifest_and_runtime(root, check_only, changed)
    fix_dead_links(root, check_only, changed)
    fix_public_stats(root, manifest, check_only, changed)
    fix_skill_navigation_and_refs(root, check_only, changed)
    fix_ocr_garbage(root, manifest, check_only, changed)
    return sorted(dict.fromkeys(changed))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="幂等修复仓库死链、行号偏移、OCR 乱码并同步清单统计。")
    parser.add_argument("--check", action="store_true", help="仅检查是否存在未应用的修复项，不修改文件")
    args = parser.parse_args(argv)

    changed = apply_all_fixes(ROOT, check_only=args.check)
    if args.check:
        if changed:
            print("发现待修复或待同步的文件：", file=sys.stderr)
            for rel in changed:
                print(f"- {rel}", file=sys.stderr)
            return 1
        print("本地修复项检查通过（无漂移）")
        return 0

    if changed:
        print(f"已幂等修复/同步 {len(changed)} 个文件：")
        for rel in changed:
            print(f"- {rel}")
    else:
        print("所有文件均已处于最新修复状态，无需改动")
    return 0


if __name__ == "__main__":
    sys.exit(main())
