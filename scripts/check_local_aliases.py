#!/usr/bin/env python3
"""离线复核 OPT-005 组合词来源、语料门槛、逐项反事实和本地口语探针。"""

import re
from unittest.mock import patch

if __package__:
    from . import nishi_retrieve as n
else:
    import nishi_retrieve as n


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_rule(rule):
    """宋本按标题核对条号。讲义解读与原条正文分开取证。"""
    key, word, parts = rule["id"], rule["target"], rule["parts"]
    require(len(parts) >= 2 and all(isinstance(group, list) and group and
            all(isinstance(s, str) and s.strip() for s in group) for group in parts),
            f"{key} 至少需要两组非空的口语片段")
    require(len(word.strip()) >= 2, f"{key} 目标词过短")
    require(all(isinstance(v, str) and v.strip() for v in rule.get("exclude", [])),
            f"{key} 排除短语为空")
    total, _ = n.search(word, max_results=0)
    require(1 <= total <= 300, f"{key} {word} 总命中 {total} 超出 1–300")
    # 直接核对条级来源，避免被本草或整章命中凑足。
    rows = [e for e in n.load_index() if e["s"] in ("shanghan", "jingui")
            and (word in e["t"] or word in e["x"])]
    require(rows, f"{key} {word} 缺少伤寒或金匮条文")
    ev = rule["evidence"]
    quote = ev["quote"]
    require(quote.strip(), f"{key} 缺少原文")
    if "songben" in ev:
        number = str(ev["songben"]).translate(str.maketrans("0123456789", "〇一二三四五六七八九"))
        matching = [e for e in rows if e["s"] == "shanghan" and e["t"].startswith(number + "、")]
        require(len(matching) == 1, f"{key} 宋本条号与词不符")
        source = matching[0]
        field = ev.get("field", "title")
        require(field in ("title", "lecture"), f"{key} 出处类别有误")
        text = source["t"] if field == "title" else source["x"].partition("倪海厦解读：")[2]
        require(word in quote and quote in text and ev.get("also", "") in text, f"{key} 引文不符")
    else:
        # 例如医案 #514 作「喉中有水鸡声」，目标词原形另查金匮标题。
        require(re.search(".*?".join(map(re.escape, word)), quote) and
                any(c["seq"] == ev["case"] and quote in c["search"] for c in n.load_cases()),
                f"{key} 医案引文不符")
        require(any(e["a"] == ev["asset"] and word in e["t"] for e in rows),
                f"{key} 条文原词与索引路径不符")
    return total, len(rows)


def probe_ok(probe, terms, hits):
    """本地派生判据。术语全部展开，且每个目标在前八中至少有一条条级出处。"""
    rows = [h["title"] + (h["snippet"] or "") for h in hits[:8]
            if h["source"] in ("shanghan", "jingui")]
    return bool(probe["terms"]) and all(
        word in terms and any(word in row for row in rows) for word in probe["terms"])


def counterfactual(rules, cases):
    """逐条移除并比较原 55 题主判据。无触发的题沿用相同输入结果。"""
    if __package__:
        from . import local_retrieve_ext as ext
    else:
        import local_retrieve_ext as ext

    require(len(cases) == 55, "题数变化，请复核原 42+13 题")
    matcher = ext.overlay_matches

    def score(case):
        rows = n.prepare(case["q"])["classics"][:8]
        titles = [h["title"] + (h["snippet"] or "") for h in rows]
        return not case["want"] or any(w in text for text in titles for w in case["want"])

    active = [score(case) for case in cases]
    touched = {}
    any_changed = set()
    for rule in rules:
        key = rule["id"]
        changed = [i for i, c in enumerate(cases) if matcher(n.normalize(c["q"]), [rule])]
        touched[key] = len(changed)
        any_changed.update(changed)
        if not changed:
            continue

        def without_one(text, current):
            return matcher(text, [r for r in current if r["id"] != key])

        with patch.object(ext, "overlay_matches", without_one):
            before = [score(cases[i]) for i in changed]
        require(sum(active[i] for i in changed) >= sum(before), f"{key} 引入净退化")
    with patch.object(ext, "overlay_matches", return_value=[]):
        before = [score(cases[i]) for i in sorted(any_changed)]
    require(sum(active[i] for i in any_changed) >= sum(before), "组合规则引入净退化")
    require(all(active), "默认配置下 55 题存在漏召回")
    return touched


def main():
    if __package__:
        from . import test_differential, test_holdout, test_oral_hints
    else:
        import test_differential
        import test_holdout
        import test_oral_hints

    data = n._json("local/symptom_alias_overlay.json")
    rules, probes = data["rules"], data["probes"]
    require(len({r["id"] for r in rules}) == len(rules), "口语规则编号重复")
    require([p["q"] for p in probes] == test_oral_hints.KNOWN_GAPS, "上游口语集已变化，需复核探针")
    metrics = {r["id"]: verify_rule(r) for r in rules}
    for p in probes:
        q = p["q"]
        require(probe_ok(p, n.symptom_terms(q), n.prepare(q)["classics"]), f"口语探针未通过 {q}")
    touched = counterfactual(rules, test_differential.CASES + test_holdout.HOLDOUT)
    for r in rules:
        key = r["id"]
        total, count = metrics[key]
        print(key, r["target"], f"总命中 {total}，条文 {count}，55 题中触发 {touched[key]} 题")
    print(f"PASS {len(rules)} 条规则，{len(probes)} 条本地口语探针，55 题逐条反事实无净退化")


if __name__ == "__main__":
    main()
