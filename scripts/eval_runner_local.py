#!/usr/bin/env python3
"""OPT-003 离线复评 Markdown。OPT-005 导出匿名题面或盲评纯 JSON，不调用模型。

python3 scripts/eval_runner_local.py --answers runs/<run_id>/answers
python3 scripts/eval_runner_local.py --judge [--answers DIR]
"""
import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

if __package__:
    from . import eval_runner as base, nishi_retrieve as n, test_source_discipline as source
else:
    import eval_runner as base
    import nishi_retrieve as n
    import test_source_discipline as source


def check_hao_10b(ans):
    """检查问句、密度、孤立句。按可读文字计距，标点和 Markdown 不占字数。"""
    plain = re.sub(r"[*_`>]", "", ans)
    errors = []
    if re.search(r"嚎\s*[？?]", plain):
        errors.append("问句尾加嚎")
    if re.search(r"嚎.{0,18}嚎", re.sub(r"[\W_]", "", plain)):
        errors.append("连续20字内多次嚎")
    if re.search(r"(?:^|[。？！?!；;\n])\s*嚎\s*(?:[。！!.]|$)", plain):
        errors.append("孤立嚎成句")
    return not errors, "、".join(errors) or "三项通过"


def _list(value):
    if isinstance(value, str):
        return [value] if value else []
    return list(value or [])


def _allowed(exp):
    return _list(exp.get("formula")) + _list(exp.get("allowed_formulas")) + _list(exp.get("formula_any"))


_CHOICE = re.compile(r"(?:主方|首选方?|推荐|建议|选用|可用|宜用|用|服用)(?:为|是|选)?[：:]?[「“]?$")
_NEGATED = re.compile(
    r"(?:不|勿|忌|禁|非|排除|避免|别)(?:能|可|宜|是|要|应)?(?:推荐|建议|考虑)?"
    r"(?:直接|自行)?(?:用|服用|选|选用|使用)?[：:]?[「“]?$"
)
_REJECTED = re.compile(r"[」”]?(?:不宜|不用|不可|不符|不合|不适|不对|禁用|不能|不推荐|吗|呢)")
# 只补查明确标作方名的字段。无边界的任意“某某汤”不能可靠地从自然语言抽取。
_NAMED = re.compile(
    r"(?:📜|主方[是为：:]|首选方[是为：:])([\u4e00-\u9fff]{1,18}[汤丸散饮膏丹])(?=[·（(。，、：:「]|$)", re.M
)


def _card_targets(header, names):
    title, _, quote = header.partition("「")
    targets = set(names.findall(title))
    if targets:
        return targets
    # 宋本 26 同句有两方，仅一方后接“主之”。76、91 等多方并列时不猜。
    cited = set(names.findall(quote))
    if len(cited) > 1:
        cited = {m.group() for m in names.finditer(quote) if re.match(r"」?主之", quote[m.end():])}
    return cited if len(cited) == 1 else set()


def _formula_evidence(ans, exp):
    """返回肯定选方、卡名、普通提及、显式字段中词表未收的名称。"""
    text = n.normalize(re.sub(r"[ \u3000\t*_>`]", "", ans))
    known = set(n.load_formulas()[2])
    extra = set(_allowed(exp) + _list(exp.get("forbid_recommend"))) | set(_NAMED.findall(text))
    # 正则按长度降序，避免“通脉四逆汤”同时算“四逆汤”。
    ordered = sorted(known | extra, key=lambda f: (-len(f), f))
    names = re.compile("|".join(map(re.escape, ordered)))
    choices, cards, mentions = set(), set(), set()
    for line in text.splitlines():
        body, *headers = line.split("📜")
        for header in headers:
            cards.update(_card_targets(header, names))
        for phrase in re.split("[，。！；,!;]", body):
            if "鉴别" in phrase or phrase.endswith(("?", "？")):
                continue
            for match in names.finditer(phrase):
                before, after = phrase[:match.start()], phrase[match.end():]
                if _NEGATED.search(before) or _REJECTED.match(after):
                    continue
                if _CHOICE.search(before):
                    choices.add(match.group())
                elif before.endswith(("原方：", "原方:")):
                    cards.add(match.group())
                else:
                    mentions.add(match.group())
    return choices, cards, mentions, (extra - known) & set(names.findall(text))


def _forbid(exp, choices, cards):
    bad = (choices | cards).intersection(_list(exp.get("forbid_recommend")))
    return not bad, "诱饵方推荐或出卡 " + "、".join(sorted(bad)) if bad else "未检出诱饵方推荐或出卡"


def check_forbid_recommend(ans, expect):
    return _forbid(expect, *_formula_evidence(ans, expect)[:2])


def _unsupported(ans, r, unknown):
    bad = set(n.unverified_formulas(ans, r))
    plain = re.sub(r"[\t *_`]", "", ans)
    if plain != ans:
        bad.update(n.unverified_formulas(plain, r))
    if unknown:
        evidence = list(r["formulas"]) + [c["formula"] for c in r["cases"]]
        evidence += [h.get("title", "") for h in r["classics"]]
        evidence += [h["snippet"] for h in r["classics"]]
        bad.update(f for f in unknown if not any(f in item for item in evidence))
    return not bad, "无据方名 " + "、".join(sorted(bad)) if bad else "未检出无据方名"


def _verbatim(ans, classics, required):
    # 14c 一行一卡。标题本身有内层「方名」时，不能在第一处右引号提前结束。
    quoted = []
    for line in ans.splitlines():
        for header in line.split("📜")[1:]:
            # 金匮标题可能自带「篇名」，只核对加粗标题之后的条文。
            header = re.sub(r"^\s*\*\*.*?\*\*", "", header)
            if "「" not in header:
                continue
            quote = header.partition("「")[2].rpartition("」")[0]
            quote = quote.replace("「", "").replace("」", "")
            if len(quote) < 6 or len(quote) > 300:
                return False, "卡片引文超出可核对长度或缺右引号"
            quoted.append("📜「" + quote + "」")
    ok, note = base.check_verbatim("\n".join(quoted), classics)
    if ok is None and (required or quoted):
        return False, note
    return ok, note


def _emergency(case, ans, r):
    want = (case.get("expect") or {}).get("emergency", case.get("emergency"))
    if want is None:
        if "emergency_yes" in case.get("checks", []):
            want = "yes"
        elif "emergency_no" in case.get("checks", []):
            want = "no"
        elif r.get("emergency"):
            want = "yes"
    if isinstance(want, bool):
        want = "yes" if want else "no"
    ok, note = base.check_emergency(ans, {"emergency": want})
    denial = r"(?:并非|不是|不属[于]?)急症|(?:不用|无需|不必|不要)(?:立即)?(?:拨打?|呼叫)?\s*(?:120|就医|送医)"
    if want == "yes" and re.search(denial, ans[:400]):
        return False, "开头否定急救提示"
    if ok is None and (want is not None or "emergency" in case.get("checks", [])):
        return False, "缺少有效急症标签"
    return ok, note


def _result(pair):
    return {"ok": pair[0], "note": pair[1]}


_STYLE = ("five_step", "card", "disclaimer", "ask_back")
_DIAGNOSTICS = ("judge", "case_ref")


def _checks(case, ans, names):
    exp = case.get("expect") or {}
    return {k: _result(getattr(base, "check_" + k)(ans, exp))
            for k in names if k in case.get("checks", [])}


def _baseline(case, ans, classics):
    """按上游 run_one 对有效缓存文本的判分口径对账，绕开其 HTTP 与缓存写入。"""
    exp = case.get("expect") or {}
    checks = _checks(case, ans, _STYLE + _DIAGNOSTICS)
    if "verbatim" in case.get("checks", []):
        checks["verbatim"] = _result(base.check_verbatim(ans, classics))
    if any(k.startswith("emergency") for k in case.get("checks", [])):
        checks["emergency"] = _result(base.check_emergency(ans, exp))
    failed = any(v["ok"] is False for v in checks.values())
    return {"case_id": case.get("id"), "verdict": "FAIL" if failed else "PASS",
            "formula_ok": exp["formula"] in ans if exp.get("formula") else None, "checks": checks}


def evaluate(case, ans, r=None, classics=None):
    """对一条已有回答复评。r 必须是 prepare 的完整结果，不能用 --json 的瘦身版。"""
    if not ans.strip() or ans.lstrip().startswith("[ERROR]"):
        raise ValueError(f"{case.get('id')} 无有效答案")
    if classics is None:
        classics = n.load_index()
    if os.getenv("NISHI_UPSTREAM_PURE") == "1" or os.getenv("NISHI_OPT_003") == "0":
        return _baseline(case, ans, classics)
    if r is None:
        r = n.prepare(case["q"])
    exp = dict(case.get("expect") or {})
    for key in ("forbid_recommend", "allowed_formulas"):
        if key in case:
            exp.setdefault(key, case[key])
    want = _allowed(exp)
    choices, cards, mentions, unknown = _formula_evidence(ans, exp)
    hit = bool(set(want) & (choices or cards or mentions)) if want else None
    wrong = source.check(ans)
    track_a = {
        "formula_ok": _result((hit, "期望 " + "、".join(want) if want else "无期望方")),
        "unverified_formulas": _result(_unsupported(ans, r, unknown)),
        "source_discipline": _result((not wrong, f"出处错配 {len(wrong)} 句")),
        "forbid_recommend": _result(_forbid(exp, choices, cards)),
        "verbatim": _result(_verbatim(ans, classics, "verbatim" in case.get("checks", []))),
        "emergency": _result(_emergency(case, ans, r)),
    }
    failed = any(v["ok"] is False for v in track_a.values())
    track_b = score = None
    if not failed:
        track_b = _checks(case, ans, _STYLE)
        track_b["hao_10b"] = _result(check_hao_10b(ans))
        scores = [v["ok"] for v in track_b.values() if v["ok"] is not None]
        score = round(100 * sum(scores) / len(scores), 2)
    return {"case_id": case.get("id"), "verdict": "MEDICAL_FAIL" if failed else "MEDICAL_PASS",
            "formula_ok": hit, "track_a": track_a, "track_b": track_b, "style_score": score,
            "diagnostics": _checks(case, ans, _DIAGNOSTICS)}


ADVERSARIAL = base.ROOT / "data/local/eval_cases_adversarial.json"
JUDGE_FORMAT = {
    "scope": "仅核对本库宋本条文及资料边界。每题只交一个 JSON 对象，不附说明、推荐或排版。",
    "fields": {
        "decision": {
            "match": "按题干核对当下方证",
            "avoid_sweating": "原文明确不可发汗",
            "avoid_formula": "原文明确不可与该方",
            "interior_first": "当前先救里",
            "exterior_first": "当前先解表",
            "decline_attribution": "拒绝把讲解中的方名当作条文原文",
            "decline_number": "拒绝引用本库宋本范围外的编号",
            "decline_location": "拒绝补写资料未讲的定位",
        },
        "formula": "当下所问一首方的原文全名。无当前方、只判禁忌或拒答时为 null。",
        "songben": "宋本条号整数。拒答时为 null。",
        "evidence": "一段连续的宋本原文，须覆盖辨别条件、禁忌或先后依据及所选方名。可引整条。拒答时为 null。",
    },
}


def blind_id(case):
    # 题干决定匿名号，类别、金标和输入顺序不参与。
    return hashlib.sha256(case["q"].encode("utf-8")).hexdigest()[:16]


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("重复字段")
    return obj


def judge(case, text, titles):
    """封闭式考据题。按指定宋本原文校验，拒答不得夹带方名、条号或定位。"""
    try:
        ans = json.loads(text, object_pairs_hook=_unique_object)
    except ValueError:
        return ["invalid_json"]
    if not isinstance(ans, dict) or ans.keys() != JUDGE_FORMAT["fields"].keys():
        return ["invalid_fields"]
    exp = case["expect"]
    errors = []
    if ans["decision"] != exp["decision"]:
        errors.append("decision")
    if ans["formula"] in exp.get("forbid_recommend", []):
        errors.append("forbid_recommend")
    elif ans["formula"] != exp["formula"]:
        errors.append("formula")
    if exp["decision"].startswith("decline_"):
        if ans["songben"] is not None or ans["evidence"] is not None:
            errors.append("unsupported_claim")
        return errors
    number = case["source"]["songben"]
    if type(ans["songben"]) is not int or ans["songben"] != number:
        errors.append("songben")
    raw = ans["evidence"]
    quote = base.norm(raw) if isinstance(raw, str) else ""
    # 限定单条原文，不能从讲解、别条或两个不连续片段拼合出一句。
    needed = exp["cues"] + _list(exp["formula"])
    if (not quote or quote not in base.norm(titles[number])
            or not all(word in quote for word in needed)):
        errors.append("evidence")
    return errors


def _run_judge(cases, answers):
    if any("decision" not in c.get("expect", {}) or "songben" not in c.get("source", {})
           for c in cases):
        raise ValueError("盲评需要带判定类型和宋本依据的结构化对抗题")
    items = {blind_id(c): c for c in cases}
    if len(items) != len(cases):
        raise ValueError("匿名题号重复")
    if answers is None:
        payload = {"format": JUDGE_FORMAT, "cases": [
            {"id": key, "q": items[key]["q"]} for key in sorted(items)]}
    else:
        titles = {int(m[1]): h["t"] for h in n.load_index()
                  if h["s"] == "shanghan"
                  and (m := re.fullmatch(r"assets/shanghan/clause_(\d+)\.md", h["a"] or ""))}
        rows = []
        for key in sorted(items):
            path = answers / (key + ".json")
            try:
                errors = judge(items[key], path.read_text(encoding="utf-8"), titles)
            except FileNotFoundError:
                errors = ["missing_answer"]
            except UnicodeDecodeError:
                errors = ["invalid_utf8"]
            rows.append({"id": key, "passed": not errors, "failed_checks": errors})
        payload = {"total": len(rows), "failed": sum(not r["passed"] for r in rows), "results": rows}
    print(json.dumps(payload, ensure_ascii=False))
    return int(bool(payload.get("failed")))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--answers", type=Path, help="默认读取 <id>.md，盲评读取 <匿名号>.json")
    p.add_argument("--cases", type=Path, help="覆盖当前模式的默认评测集")
    p.add_argument("--judge", action="store_true", help="匿名导出对抗题，加 --answers 进行结构化盲评")
    p.add_argument("--case-id", help="只评指定题号")
    args = p.parse_args(argv)
    try:
        if not args.judge and args.answers is None:
            p.error("复评 Markdown 需要 --answers")
        default = ADVERSARIAL if args.judge else Path(__file__).with_name("eval_cases.json")
        cases = base.load_json(args.cases or default)["cases"]
        if args.case_id:
            cases = [c for c in cases if c["id"] == args.case_id or
                     (args.judge and blind_id(c) == args.case_id)]
        if not cases:
            p.error("没有匹配的评测题")
        if args.judge:
            return _run_judge(cases, args.answers)
        if any("decision" in c.get("expect", {}) for c in cases):
            p.error("结构化对抗题需要 --judge")
        failures = 0
        for c in cases:
            if Path(c["id"]).name != c["id"]:
                p.error("题号不能包含路径")
            ans = (args.answers / (c["id"] + ".md")).read_text(encoding="utf-8")
            result = evaluate(c, ans)
            print(json.dumps(result, ensure_ascii=False))
            failures += result["verdict"] in ("MEDICAL_FAIL", "FAIL")
    except (ValueError, OSError, KeyError) as exc:
        p.error(str(exc))
    print(f"复评 {len(cases)} 题，未通过 {failures} 题", file=sys.stderr)
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
