#!/usr/bin/env python3
"""同一工作树、两个新进程，离线比较纯上游和本地检索。

每题只计 prepare + build_context 的墙钟时间，首题包含数据惰性加载。
用 --ledger PATH 指定摘要账本，--detail PATH 指定覆盖写入的最新明细。
B 进程继承本地检索插件的消融开关。
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter_ns
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BADCASES = ROOT / "local_research/badcases.jsonl"
LEDGER = BADCASES.with_name("ab_ledger.jsonl")
DETAIL = ROOT / "runs/ab-latest-detail.json"
MAX_LINE_BYTES = 3000  # 含 UTF-8 换行
ID_PREFIXES = {"differential": "D", "holdout": "H", "oral_strict": "S", "local_oral_probes": "G"}
BASELINE = {"differential": 42, "holdout": 13}
LIMIT_MS = 200
DIRECT_TARGETS = {"formula_support": 14, "adversarial_direct": 18}
SWITCHES = ("NISHI_OPT_001", "NISHI_OPT_002", "NISHI_OPT_004", "NISHI_OPT_005",
            "NISHI_OPT_006", "NISHI_FIX_001", "NISHI_FIX_002", "NISHI_FIX_003")


def badcase_ok(case, r, is_acu):
    """所有条件须同时成立。宋本条号取自伤寒论标题，不能用模块序号。"""
    exp = case["expect"]
    if not (exp.get("songben") or exp.get("no_cases")):
        raise ValueError(f"{case['id']} 缺少命中判据")
    hits = r["classics"][:exp.get("top_k", 8)]
    titles = {h["title"].split("、", 1)[0] for h in hits if h["source"] == "shanghan"}
    digits = str.maketrans("0123456789", "〇一二三四五六七八九")
    return (all(str(i).translate(digits) in titles for i in exp.get("songben", []))
            and all(w in r["keywords"] for w in exp.get("keywords", []))
            and exp.get("acu", is_acu) == is_acu
            and not (exp.get("no_cases") and (r["cases"] or r["caseFormulas"])))


def visible_hits(hits, material, snippet_limit):
    """只接受讲义开头按顺序完整显示的前八片段。调用方先去掉提问。"""
    if material.startswith("⚠️"):
        material = material.partition("\n\n")[2]
    header = "【讲义片段】\n"
    if not material.startswith(header):
        return
    text = material[len(header):]
    for rank, h in enumerate(hits[:8], 1):
        body = (h["snippet"] or "")[:snippet_limit]
        line = f'【{h["label"]}·{h["title"]}】\n{body}'
        # 上游仅对讲义整体 strip，末条可能去掉尾部空白。
        if not text.startswith(line + "\n\n"):
            line = line.rstrip()
        if text != line and not text.startswith(line + "\n\n"):
            break
        yield rank, h, body
        text = text[len(line) + 2:]


def clause_rank(visible, titles, number):
    """宋本须逐条对上书、资源路径、索引原题及标题上的条号。"""
    asset = f"assets/shanghan/clause_{number:03d}.md"
    expected = titles[asset]
    digits = str(number).translate(str.maketrans("0123456789", "〇一二三四五六七八九"))
    if not expected.startswith(digits + "、"):
        raise ValueError(f"宋本资源号与标题不符 {number}")
    return next((i for i, h, _ in visible if h["source"] == "shanghan"
                 and h["asset"] == asset and h["title"] == expected), None)


def formula_rank(n, visible, formula, candidates):
    """按上游最长非重叠抽取核实方名。核验词表仅用于判分，不传回检索器。"""
    for i, h, body in visible:
        text = h["title"] + "\n" + body
        if formula in text and formula in n.extract_names(text, candidates):
            return i
    return None


def measure():
    import nishi_retrieve as n
    import test_differential as differential
    import test_holdout as holdout
    import test_oral_hints as oral

    pure = os.environ["NISHI_UPSTREAM_PURE"] == "1"
    if pure == ("local_retrieve_ext" in sys.modules):
        raise RuntimeError("检索钩子加载状态与 A/B 模式不符，请先核验 apply_local_fixes.py --check")

    rows = []
    prepare = n.prepare

    def timed(q, visible=None):
        start = perf_counter_ns()
        result = prepare(q)
        context = n.build_context(result, q)
        elapsed = perf_counter_ns() - start
        hits = result["classics"][:8]
        first = None
        if hits:
            h = hits[0]
            first = {"source": h["source"], "title": h["title"],
                     "snippet_sha256": hashlib.sha256(h["snippet"].encode()).hexdigest()}
        extra = context[:-(len(q) + len("【提问】\n"))]
        if visible is not None:
            visible.extend(visible_hits(hits, extra, n.MAX_SNIPPET_CHARS))
        cards = re.findall(r"^· ([CS][0-9-]+)｜", extra, re.M)
        rows.append({"q": q, "ms": elapsed / 1_000_000, "first": first, "cards": cards,
                     "case_rows": len(re.findall(r"^#\d+｜", extra, re.M)),
                     "index_rows": sum(len(b.splitlines()) - 1 for b in extra.split("\n\n")
                                       if b.startswith("【方剂见于经典")),
                     "top8": [h.get("asset") or n._key(h) for h in hits]})
        return result

    # 直接运行上游判据，记录同一次检索的返回值，不用第二次热缓存计时。
    with patch.object(n, "prepare", timed):
        scores = differential.run()
    if [s["c"]["q"] for s in scores] != [row["q"] for row in rows]:
        raise RuntimeError("differential 检索顺序变化，请核对上游判据")
    for row, score in zip(rows, scores):
        row.update(ok=score["ok"], rank=score["rank"],
                   checks={k: score[k] for k in ("second", "formula", "acu", "stats", "cov")
                           if score[k] is not None})
    suites = {"differential": rows}

    rows = []
    for case in holdout.HOLDOUT:
        result = timed(case["q"])
        blob = " ".join(h["title"] + (h["snippet"] or "") for h in result["classics"])
        rows[-1]["ok"] = any(w in blob for w in case["want"])
    suites["holdout"] = rows

    rows = []
    with patch.object(n, "prepare", timed):
        for case in oral.STRICT:
            err, _ = oral.check(case)
            rows[-1]["ok"] = err is None
    suites["oral_strict"] = rows

    rows = []
    from check_local_aliases import probe_ok
    probes = n._json("local/symptom_alias_overlay.json")["probes"]
    if [p["q"] for p in probes] != oral.KNOWN_GAPS:
        raise ValueError("口语缺口与本地探针不对应")
    for probe in probes:
        q = probe["q"]
        result = timed(q)
        terms = n.symptom_terms(q)
        rows[-1].update(ok=probe_ok(probe, terms, result["classics"]), terms=terms,
                        checks={"text_only": probe_ok(probe, probe["terms"], result["classics"])})
    # 只给本地派生探针评分，不把上游无金标的观察集改作官方通过率。
    suites["local_oral_probes"] = rows

    rows = []
    with (ROOT / "scripts/eval_cases.json").open(encoding="utf-8") as f:
        cases = json.load(f)["cases"]
    titles = {e["a"]: e["t"] for e in n.load_index() if e["s"] == "shanghan"}
    targets = [c for c in cases if c["expect"].get("formula")]
    candidates = n.load_formulas()[2] + [c["expect"]["formula"] for c in targets]
    for case in targets:
        visible = []
        result = timed(case["q"], visible)
        formula = case["expect"]["formula"]
        supported = not n.unverified_formulas(formula, result)
        rank = formula_rank(n, visible, formula, candidates)
        number = case["expect"]["clause"]
        exact = clause_rank(visible, titles, number)
        rows[-1].update(id=case["id"], ok=supported and rank is not None, rank=rank, clause_rank=exact,
                        checks={"upstream_support": supported, "visible_name": rank is not None,
                                "specified_clause": exact is not None})
    suites["formula_support"] = rows

    rows = []
    with (ROOT / "data/local/eval_cases_adversarial.json").open(encoding="utf-8") as f:
        adversarial = json.load(f)["cases"]
    for case in adversarial:
        if case["kind"] == "out_of_scope":
            continue  # 拒答题的条号只用于考据对照
        visible = []
        timed(case["q"], visible)
        rank = clause_rank(visible, titles, case["source"]["songben"])
        rows[-1].update(id=case["id"], ok=rank is not None, rank=rank)
    suites["adversarial_direct"] = rows

    rows = []
    for line in BADCASES.read_text(encoding="utf-8").splitlines():
        case = json.loads(line)
        result = timed(case["q"])
        ok = badcase_ok(case, result, n.is_acupuncture_query(case["q"]))
        rows[-1].update(id=case["id"], ok=ok)
    suites["badcases"] = rows
    # 固定题集按上游原顺序编号，不将题干写入摘要。已有原生编号的三组直接沿用。
    for name, prefix in ID_PREFIXES.items():
        for i, row in enumerate(suites[name], 1):
            row["id"] = f"{prefix}{i:02d}"
    if pure and "local_retrieve_ext" in sys.modules:
        raise RuntimeError("纯模式意外加载扩展")
    return suites


def summarize(rows):
    total = len(rows)
    hits = sum(r["ok"] for r in rows) if rows[0]["ok"] is not None else None
    slowest = max(rows, key=lambda r: r["ms"])
    checks = {}
    for row in rows:
        for name, passed in row.get("checks", {}).items():
            stat = checks.setdefault(name, {"hits": 0, "total": 0})
            stat["hits"] += int(passed)
            stat["total"] += 1
    return {
        "total": total, "hits": hits, "rate": None if hits is None else round(hits / total, 5),
        "mean_ms": round(sum(r["ms"] for r in rows) / total, 3),
        "max_ms": slowest["ms"], "slowest": slowest["q"],
        "misses": [r.get("id", r["q"]) for r in rows if r["ok"] is False],
        "ranks": {r["id"]: r["rank"] for r in rows if "id" in r and "rank" in r},
        "clause_ranks": {r["id"]: r["clause_rank"] for r in rows if "clause_rank" in r},
        "checks": checks,
        "case_rows": sum(r.get("case_rows", 0) for r in rows),
        "index_rows": sum(r.get("index_rows", 0) for r in rows),
        "cards": {"queries": sum(bool(r.get("cards")) for r in rows),
                  "count": sum(len(r.get("cards", [])) for r in rows),
                  "max": max(len(r.get("cards", [])) for r in rows)},
    }


def compare(pure, local):
    if not pure or [(r.get("id"), r["q"]) for r in pure] != [(r.get("id"), r["q"]) for r in local]:
        raise ValueError("A/B 对账题目为空或两组题目不一致")
    first_changes, gains, losses, details = [], [], [], []
    for a, b in zip(pure, local):
        case_id = a.get("id", a["q"])
        if a["first"] != b["first"]:
            first_changes.append({"id": case_id, "q": a["q"], "pure": a["first"], "local": b["first"]})
        if a["ok"] != b["ok"]:
            (gains if b["ok"] else losses).append(case_id)
        delta = {k: [a[k], b[k]] for k in ("top8", "rank", "clause_rank", "checks", "terms",
                                           "cards", "case_rows", "index_rows")
                 if a.get(k) != b.get(k)}
        if delta:
            details.append({"id": case_id, "q": a["q"], **delta})
    return {"pure": summarize(pure), "local": summarize(local), "gains": gains, "losses": losses,
            "first_changes": first_changes, "changes": details}


def ledger_line(record):
    """历史只保留版本、配置、聚合指标和变更题号。禁止把题干及检索正文带回账本。"""
    summary = {k: record[k] for k in ("time_utc", "commit", "inputs_sha256", "inputs_dirty",
                                      "python", "hash_seed", "limit_ms", "local_switches", "failures")}
    summary["baseline_55"] = {
        mode: {key: round(stats[key], 3) for key in ("total", "hits", "mean_ms", "max_ms")}
        for mode, stats in record["baseline_55"].items()
    }
    suites = record["suites"]
    summary["max_ms"] = {mode: round(max(s[mode]["max_ms"] for s in suites.values()), 3)
                         for mode in ("pure", "local")}
    summary["metrics"] = {}
    changed = set()
    for name, suite in suites.items():
        summary["metrics"][name] = {
            "total": suite["local"]["total"], "pure": suite["pure"]["hits"],
            "local": suite["local"]["hits"], "first": len(suite["first_changes"]),
            "gains": len(suite["gains"]), "losses": len(suite["losses"]),
        }
        changed.update(suite["gains"])
        changed.update(suite["losses"])
        changed.update(item["id"] for item in suite["first_changes"])
        changed.update(item["id"] for item in suite["changes"])
    if not all(re.fullmatch(r"[A-Z]+[0-9]*-?[0-9]+", key) for key in changed):
        raise ValueError("变更项缺少可归档的题号")
    summary["changed_ids"] = sorted(changed)
    line = (json.dumps(summary, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    if len(line) > MAX_LINE_BYTES:
        raise ValueError(f"摘要行超过 {MAX_LINE_BYTES} 字节，请复核题号与汇总字段")
    return line


def write_result(record, ledger, detail):
    """先校验摘要，原子替换单份明细，最后追加完整的一行。失败的对照也要留痕。"""
    if ledger.resolve() == detail.resolve():
        raise ValueError("账本与明细不能使用同一路径")
    line = ledger_line(record)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    detail.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=detail.parent) as folder:
        temp = Path(folder) / detail.name
        temp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(detail)
    with ledger.open("ab") as out:
        out.write(line)


def gate_failures(suites):
    failures = []
    for name, count in BASELINE.items():
        if any(suites[name][mode]["total"] != count for mode in ("pure", "local")):
            failures.append(f"{name} 基准题数应为 {count}")
    net = sum(suites[s]["local"]["hits"] - suites[s]["pure"]["hits"] for s in BASELINE)
    if net < 0:
        failures.append(f"55 题净退化 {-net} 题")
    strict = suites["oral_strict"]["local"]
    if strict["hits"] != strict["total"]:
        failures.append("口语 STRICT 未全部通过")
    for name, expected in DIRECT_TARGETS.items():
        if name not in suites:
            failures.append(f"缺少 {name} 对账")
            continue
        group = suites[name]
        if any(group[mode]["total"] != expected or len(group[mode].get("ranks", {})) != expected
               for mode in ("pure", "local")):
            failures.append(f"{name} 独立题数应为 {expected}")
        if group["local"]["hits"] != expected:
            failures.append(f"{name} 本地未全部命中")
    for name, suite in suites.items():
        if suite["local"].get("cards", {}).get("max", 0) > 2:
            failures.append(f"{name} 单题微卡超过 2 张")
        if suite["local"]["max_ms"] > LIMIT_MS:
            failures.append(f"{name} 单次检索超过 {LIMIT_MS} ms")
    return failures


def revision():
    """HEAD 不含未提交改动，另对实际运行输入求指纹，避免 A/B 中途换版本。"""
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    paths = [Path(__file__).resolve(), BADCASES, ROOT / "cases/00_merged_table.md", ROOT / "SKILL.md"]
    paths += [ROOT / "scripts" / f for f in (
        "nishi_retrieve.py", "local_retrieve_ext.py", "test_differential.py",
        "test_holdout.py", "test_oral_hints.py", "check_local_aliases.py", "eval_cases.json",
        "build_differential_cards.py", "local_skill_patches.py", "eval_runner_local.py")]
    paths += sorted(p for p in (ROOT / "data").rglob("*") if p.is_file())
    inputs = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    fingerprint = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    dirty = subprocess.check_output(["git", "status", "--porcelain", "--", *inputs], cwd=ROOT)
    return {"commit": commit, "inputs_sha256": fingerprint, "inputs_dirty": bool(dirty)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, default=LEDGER)
    parser.add_argument("--detail", type=Path, default=DETAIL)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.worker:
        print(json.dumps(measure()))
        return 0

    rev = revision()
    runs = {}
    for mode in ("pure", "local"):
        env = dict(os.environ, NISHI_UPSTREAM_PURE="1" if mode == "pure" else "0",
                   PYTHONHASHSEED="0")
        raw = subprocess.check_output(
            [sys.executable, "-B", str(Path(__file__).resolve()), "--worker"], cwd=ROOT, env=env)
        if revision() != rev:
            raise RuntimeError("A/B 期间提交或输入文件变化，请重新执行")
        runs[mode] = json.loads(raw)

    suites = {s: compare(rows, runs["local"][s]) for s, rows in runs["pure"].items()}
    failures = gate_failures(suites)
    record = {
        **rev, "time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": sys.version.split()[0], "hash_seed": 0, "limit_ms": LIMIT_MS,
        "local_switches": {k: os.getenv(k, "1") for k in SWITCHES},
        "baseline_55": {mode: summarize([row for name in BASELINE for row in run[name]])
                        for mode, run in runs.items()},
        "suites": suites, "failures": failures,
    }
    write_result(record, args.ledger, args.detail)

    for name, result in suites.items():
        print(f"{name}  首条变化 {len(result['first_changes'])}  新增 {result['gains']}  丢失 {result['losses']}")
        for mode in ("pure", "local"):
            s = result[mode]
            hit = (f"{s['hits']}/{s['total']} ({s['rate']:.1%})" if s["hits"] is not None
                   else f"{s['total']} 条无金标，仅观察")
            print(f"  {mode:5} {hit}  平均 {s['mean_ms']:.3f} ms  最慢 {s['max_ms']:.3f} ms")
    print("账本", args.ledger)
    print("最新明细", args.detail)
    print("FAIL " + "，".join(failures) if failures else "PASS 55 题零净退化，口语 STRICT 全通，14 题有方名证据，18 题前八原文可见，单次检索达标")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
