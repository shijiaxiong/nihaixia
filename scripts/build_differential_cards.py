#!/usr/bin/env python3
"""从人工核对的条号组合和医案引文锚点确定性构建微卡。仅使用仓库内的原始资料。"""

import argparse
import json
import re
from collections import Counter
from pathlib import Path

if __package__:
    from . import nishi_retrieve as n
else:
    import nishi_retrieve as n


ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / "data/local"
OUTPUT = LOCAL / "differential_cards.json"
DIGITS = str.maketrans("0123456789", "〇一二三四五六七八九")


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _read_cases():
    cases = {}
    for line in (ROOT / "cases/00_merged_table.md").read_text(encoding="utf-8").splitlines():
        if not re.match(r"^\|\s*\d+\s*\|", line):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        number = int(cells[0])
        _require(len(cells) == 12 and number not in cases, f"表结构或编号变化 #{number}")
        cases[number] = cells
    return cases


def _read_classics():
    titles = {}
    for e in n.load_index():
        match = re.fullmatch(r"assets/shanghan/clause_(\d+)\.md", e["a"] or "")
        if e["s"] == "shanghan" and match:
            num = int(match[1])
            prefix = str(num).translate(DIGITS) + "、"
            # 上游有少数非标准标题，选中条号须同时匹配标题和资源号。
            if e["t"].startswith(prefix):
                _require(num not in titles, f"重复宋本号 {num}")
                titles[num] = e["t"][len(prefix):]
    return titles


def _classic_card(titles, numbers, anchor=None):
    sources, names = [], []
    for num in numbers:
        title = titles[num]
        found = n.extract_formula_names(title)
        _require(found and (not anchor or anchor in title), f"方名或分支锚点失效 宋本 {num}")
        sources.append({"songben": num, "quote": title})
        names.extend(found)
    if not anchor:
        _require(len(set(names)) >= 2 and len(set(numbers)) == 2, f"鉴别缺少不同方证 {numbers}")
    card = {"id": "S" + "-".join(str(i) for i in numbers),
            "kind": "branch" if anchor else "contrast",
            "formulas": list(dict.fromkeys(names)), "sources": sources}
    if anchor:
        card["anchor"] = anchor
    return card


def _case_card(cases, spec):
    kind, formulas, refs = spec["kind"], spec["formulas"], spec["sources"]
    _require(kind in ("same_disease", "followup") and len(refs) == 2 and formulas, "医案分组有误")
    numbers = [ref["case"] for ref in refs]
    key = "C" + "-".join(str(i) for i in numbers)
    if kind == "same_disease":
        _require(len(set(numbers)) == len(set(formulas)) == len(formulas) == 2, key)
        _require(spec["shared"] and all(spec["shared"] in cases[k][3] for k in numbers),
                 f"对照组诊断不符 {key}")
    else:
        _require(numbers[0] == numbers[1], f"复诊不能合并不同编号 {key}")
    sources = []
    for i, ref in enumerate(refs):
        seq = ref["case"]
        cells = cases[seq]
        quote = ref["quote"]
        # 排除姓名、日期等列，不能跨列拼接或用省略号改变原义。
        field = next((col for col in range(3, 12) if quote in cells[col]), None)
        _require(field is not None and 4 <= len(quote) <= 110, f"摘录未对上原表 #{seq}")
        if kind == "same_disease":
            _require(formulas[i] in n.extract_formula_names(cells[6]), f"方剂列不符 #{seq}")
        pos = cells[field].index(quote)
        sources.append({"case": seq, "column": field + 1,
                        "quote": cells[field][pos:pos + len(quote)]})
    available = {name for seq in numbers for name in n.extract_formula_names(cases[seq][6])}
    _require(set(formulas) <= available, f"原表方名不符 {key}")
    card = {"id": key, "kind": kind, "formulas": formulas, "sources": sources}
    if kind == "same_disease":
        card["shared"] = spec["shared"]
    return card


def build():
    titles = _read_classics()
    cases = _read_cases()
    plan = json.loads((LOCAL / "card_classic_sources.json").read_text(encoding="utf-8"))
    refs = json.loads((LOCAL / "card_case_sources.json").read_text(encoding="utf-8"))
    cards = [_classic_card(titles, pair) for pair in plan["pairs"]]
    cards += [_classic_card(titles, [int(num)], cue) for num, cue in plan["branches"].items()]
    cards += [_case_card(cases, item) for item in refs]
    _require(40 <= len(cards) <= 50 and len({c["id"] for c in cards}) == len(cards), "数量或重复卡号")
    # 频次仅用于同等相关时排序。同行多次、复方内的短方名均不重复计。
    counts = Counter(f for cells in cases.values() for f in set(n.extract_formula_names(cells[6])))
    for card in cards:
        card["case_frequency"] = {f: counts[f] for f in card["formulas"]}
    return {"version": 1, "cards": cards}


def render(data):
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只复核来源与生成文件")
    args = parser.parse_args(argv)
    try:
        data = build()
        raw = render(data).encode("utf-8")
        if not OUTPUT.exists() or OUTPUT.read_bytes() != raw:
            if args.check:
                raise ValueError("微卡有漂移，核对来源后运行 scripts/build_differential_cards.py")
            tmp = OUTPUT.with_suffix(".json.tmp")
            tmp.write_bytes(raw)
            tmp.replace(OUTPUT)
    except (KeyError, ValueError, OSError) as exc:
        parser.error(str(exc))
    print(f"微卡来源校验通过，共 {len(data['cards'])} 张", dict(Counter(c["kind"] for c in data["cards"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
