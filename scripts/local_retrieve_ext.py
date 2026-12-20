"""本地检索增强。只在导入时装配，不改动上游数据或排名循环。"""

import json
import math
import os
import re
import sys
from functools import lru_cache
from types import FunctionType, ModuleType


BUCKETS = {4: 8, 3: 10, 2: 16}
SEGMENT = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]+")


def enabled(number):
    return os.environ.get("NISHI_OPT_{:03d}".format(number), "1") != "0"


def _using(fn, **overrides):
    """复用原函数，仅给该调用提供局部依赖，不在查询中临时篡改模块全局量。"""
    return FunctionType(fn.__code__, dict(fn.__globals__, **overrides),
                        fn.__name__, fn.__defaults__, fn.__closure__)


def _tokenizer(n, mask_parts=None):
    # OPT-001。缓存命中行而非片段，保持物理顺序。长词只需在前缀的命中行中找。
    # 上游仍负责标题优先、限源、采样、片段和每次调用的 cap。
    @lru_cache(maxsize=1024)
    def matches(word):
        rows = matches(word[:-1]) if len(word) > 2 else n.load_index()
        return tuple(e for e in rows if word in e["tl"] or word in e["xl"])

    n._local_rows = matches
    search, ratio = n.search, n.free_ratio

    def cached_search(query, *args, **kwargs):
        key = n.normalize((query or "").strip()).lower()
        if not 2 <= len(key) <= 4:
            return search(query, *args, **kwargs)
        return _using(search, load_index=lambda: matches(key))(query, *args, **kwargs)

    def cached_ratio(needle, sample=30):
        key = n.normalize(needle).lower()
        if not 2 <= len(key) <= 4:
            return ratio(needle, sample)
        return _using(ratio, load_index=lambda: matches(key))(needle, sample)

    n.search, n.free_ratio = cached_search, cached_ratio

    def split(q, dropped=None, *, rank_only=None):
        if mask_parts and n._local_filter:
            q = mask_parts(q)
        segments = SEGMENT.findall(q)
        kept = []
        for size, limit in BUCKETS.items():
            words = dict.fromkeys(seg[i:i + size] for seg in segments
                                  for i in range(len(seg) - size + 1))
            # 过长时先给标点分开的完整短语留位，最终仍按原句顺序输出。
            whole = {seg for seg in segments if len(seg) == size}
            bucket = set()
            for w in sorted(words, key=lambda w: w not in whole):
                if not n.is_content_word(w):
                    continue
                key = n.normalize(w).lower()
                if len(bucket) >= limit:
                    reason = "bucket_full"
                elif not (rows := matches(key)):
                    reason = "total=0"
                elif n._local_filter and len(rows) < 3:
                    reason = "total<3"
                    # 低频原文可与已有取片词共现，但不能发起检索或占用桶配额。
                    if rank_only is not None and n.free_ratio(w) > 0:
                        rank_only.append(w)
                elif n._local_filter and key not in n._local_soft and n.free_ratio(w) < n.FREE_MIN:
                    reason = f"free_ratio<{n.FREE_MIN}"
                else:
                    bucket.add(w)
                    continue
                if dropped is not None:
                    dropped[w] = reason
            kept.extend(w for w in words if w in bucket)
        return kept
    return split


def _guard_points(n, guard):
    original = n.retrieve_acupoints
    # 屏蔽具体出现的位置，避免删去「太阳穴」后短名「太阳」再命中。
    names = [re.escape(name.rstrip("穴")) + "穴?" for name in guard["anatomy"]]
    point = "(?:" + "|".join(names) + ")"
    pain = "(?:" + "|".join(map(re.escape, guard["pain"])) + ")"
    bridge = r"\s*(?:" + "|".join(map(re.escape, guard["modifiers"])) + r"){0,2}\s*"
    adjacent = re.compile("(" + point + ")" + bridge + pain + "|" + pain + bridge + "(" + point + ")")
    diseases = re.compile("(?:" + "|".join(map(re.escape, guard["disease_contexts"])) + ")(?!穴)")

    def mask(q, *, points_only=True, spans=None):
        text = n.normalize(q)
        if any(w in text for w in n.ACU_KEYWORDS):
            return q
        if points_only:
            # 归一化逐字等长。仅遮住命中的部位，不拼接两侧词、不丢痛感或异处同名词。
            chars = list(q)
            for m in adjacent.finditer(text):
                start, end = m.span(m.lastindex)
                chars[start:end] = " " * (end - start)
                if spans is not None:
                    spans.append({"start": start, "end": end, "text": q[start:end]})
            return "".join(chars)
        masked = adjacent.sub(" ", text)
        if masked != text:
            # 症状句中另有「太阳病」「消渴」时，短穴名也不能重新触发。
            masked = diseases.sub(" ", masked)
        return masked

    def retrieve_acupoints(q, maximum=n.MAX_ACUPOINTS):
        return original(mask(q, points_only=False), maximum)
    return retrieve_acupoints, mask


def _guard_cases(n, guard):
    original = n.retrieve_cases
    blocked = set(guard["case_stop"])

    def fallback(q, rejected=None):
        kept = []
        for w in n.keywords_for(q):
            word = n.normalize(w)
            if any(stop in word or word in stop for stop in blocked):
                reason = "case_stop"
            elif n.free_ratio(w) < n.FREE_MIN:
                reason = "free_ratio"
            else:
                kept.append(w)
                continue
            if rejected is not None:
                rejected[w] = reason
        return kept

    def retrieve_cases(q, maximum=n.MAX_CASES):
        # 病名/方名路径、评分、排序与前十词均由原函数执行。仅替换回退入口。
        return _using(original, keywords_for=fallback)(q, maximum)
    return retrieve_cases, fallback


# 上游 build_context 中有独立子预算的块。保留原来的字段白名单、单字段省略号和顺序。
BLOCK_LIMITS = {
    "【针灸处方": "MAX_ACU_STRUCT_BLOCK", "【耳穴": "MAX_ACU_STRUCT_BLOCK",
    "【本草结构化": "MAX_HERB_STRUCT_BLOCK", "【重症讲义": "MAX_CRITICAL_BLOCK",
    "【方剂见于经典": "MAX_FORMULA_HIT_BLOCK", "【宋本跨书": "MAX_FORMULA_HIT_BLOCK",
}


def _pack(n, blocks, warnings):
    """按条计入标题、换行与分隔符。首条放不下时不留下孤立标题。"""
    packed = []
    used = 0
    for block in blocks:
        header, *rows = re.split(r"\n(?=· |#\d+｜)", block)
        key = next((key for name, key in BLOCK_LIMITS.items() if header.startswith(name)), None)
        budget = getattr(n, key) if key else sys.maxsize
        remaining = n.MAX_EXTRA_CHARS - used - (2 if packed else 0)
        section = header
        # 方剂清单是无项目符号的整行，须与标题同时进出。
        if not rows and "\n" not in header:
            continue
        for row in rows:
            candidate = section + "\n" + row
            if len(candidate) > min(budget, remaining):
                warnings.append({"limit": key if budget < remaining else "MAX_EXTRA_CHARS",
                                 "block": header.split("】")[0] + "】", "item": row.split("｜")[0][:14]})
                continue
            section = candidate
        if rows and section == header:
            continue
        if len(section) > remaining:
            warnings.append({"limit": "MAX_EXTRA_CHARS", "block": header.splitlines()[0]})
            continue
        used += len(section) + (2 if packed else 0)
        packed.append(section)
    return "\n\n".join(packed)


CARD_HEADER = "【方证鉴别与复诊摘录（仅供核对原文）】"
CARD_KIND = {"contrast": "条文对照", "branch": "条件与进退",
             "same_disease": "医案对照", "followup": "服后观察"}


def _cards_for(n, r, question):
    """依原片段和医案已有方名选卡。卡内提及不反向计入命中方剂或二跳。"""
    supported = set(r.get("formulas") or []) | set(r.get("caseFormulas") or [])
    if not supported or r.get("emergency"):
        return []
    q = n.normalize(question)
    named = set(n.extract_formula_names(q))
    primary = named & supported
    if named and not primary:
        return []
    compare = any(w in q for w in ("鉴别", "怎么分", "区别", "对比", "同病", "权衡"))
    follow = any(w in q for w in ("复诊", "服后", "服药", "吃了", "转方", "停药", "药后", "二诊"))
    cases = any(w in q for w in ("医案", "复诊", "回诊", "二诊", "同病"))
    caution = any(w in q for w in ("禁忌", "不可", "不能", "不宜", "注意", "停", "勿", "慎"))
    terms = list(dict.fromkeys(n.symptom_terms(q) + list(r.get("keywords") or [])))
    assets = {h.get("asset") for h in r["classics"][:4]}
    seqs = {c["seq"] for c in r["cases"]}
    pool = []
    for card in n._json("local/differential_cards.json")["cards"]:
        names = set(card["formulas"])
        overlap = (primary or supported) & names
        if not overlap:
            continue
        kind = card["kind"]
        is_case = kind in ("same_disease", "followup")
        if is_case and not (cases or follow):
            continue
        if kind == "same_disease" and follow and not compare:
            continue
        if kind == "followup" and compare and not follow:
            continue
        refs = card["sources"]
        cited = sum((e["case"] in seqs if is_case else
                     f'assets/shanghan/clause_{e["songben"]:03d}.md' in assets) for e in refs)
        text = " ".join(e["quote"] for e in refs)
        matched = [w for w in terms if w in text and not any(w in name for name in names)]
        distinct = [w for w in matched if not any(w != v and w in v for v in matched)]
        if not primary:
            if is_case:
                if not (cited and cases and distinct):
                    continue
            else:
                # 不能把甲条中的病程与乙条中的泛词相加，当成命中两个主症。
                strong = False
                for e in refs:
                    if f'assets/shanghan/clause_{e["songben"]:03d}.md' not in assets:
                        continue
                    cues = [w for w in distinct if w in e["quote"] and
                            not re.fullmatch(r"[一二三四五六七八九十0-9]+[日天月年]?", w)]
                    if len(cues) >= 3 or len(cues) >= 2 and max(map(len, cues)) >= 3:
                        strong = True
                        break
                if not strong:
                    continue
        if len(named) > 1 and len(overlap) < 2 and not (caution and kind == "branch"):
            continue
        if primary and not (compare or follow or cases or caution or distinct or len(overlap) >= 2):
            continue
        # 转归、禁忌和同病分歧分别看相应来源，避免一次堆出无关旁方。
        intent = 0
        if is_case:
            intent = 6 if (kind == "followup" and follow) or (kind == "same_disease" and compare) else 3
        elif kind == "branch":
            intent = 6 if caution and any(w in text for w in ("不可", "勿", "莫复服")) else 3 if follow else 0
        elif compare:
            intent = 4
        if not (intent or distinct or len(overlap) >= 2):
            continue
        score = (len(overlap) if primary else 0, intent, len(distinct), cited,
                 sum(card["case_frequency"].values()))
        pool.append((score, card))
    pool.sort(key=lambda item: item[0], reverse=True)
    chosen, seen = [], set()
    for _, card in pool:
        keys = {("S", e["songben"]) if "songben" in e else ("C", e["case"]) for e in card["sources"]}
        if keys & seen:
            continue
        chosen.append(card)
        seen.update(keys)
        if len(chosen) == 2:
            break
    return chosen


def _card_line(c):
    entries = []
    for i, e in enumerate(c["sources"]):
        if "songben" in e:
            label = f'宋本{e["songben"]}条'
        else:
            names = c["formulas"][i:i + 1] if c["kind"] == "same_disease" else c["formulas"]
            label = f'医案 #{e["case"]}（方剂栏索引 {"、".join(names)}）'
        entries.append(label + "「" + e["quote"] + "」")
    shared = "（" + c["shared"] + "）" if "shared" in c else ""
    return f'· {c["id"]}｜{CARD_KIND[c["kind"]]}{shared}｜' + " / ".join(entries)


def _card_block(cards):
    if not cards:
        return ""
    note = " 医案仅为个例，勿将复方或前方的反应归因于单方。" if any(
        "case" in c["sources"][0] for c in cards) else ""
    return "\n".join([CARD_HEADER + note] + [_card_line(c) for c in cards])


def _context(n, original, r, question, warnings, report=None):
    cards = _cards_for(n, r, question) if n._local_cards else []
    if not n._local_atomic and not cards:
        text = original(r, question)
        if report is not None and text != _using(original, MAX_EXTRA_CHARS=sys.maxsize)(r, question):
            warnings.append({"limit": "MAX_EXTRA_CHARS"})
        return text
    # 让上游独立渲染讲义和不截断的附加块。问题原文最终才拼回，避免被当成块边界。
    core = dict.fromkeys(r, [])
    core.update(classics=r["classics"], emergency=r["emergency"])
    prefix, suffix = original(core, "").rsplit("\n\n", 1)
    unlimited = dict.fromkeys(BLOCK_LIMITS.values(), sys.maxsize)
    render = _using(original, MAX_EXTRA_CHARS=sys.maxsize, **unlimited)
    body = render(dict(r, classics=[], emergency=False), "")
    blocks = body.split("\n\n")[1:-1]
    if n._local_atomic:
        extra = _pack(n, blocks, warnings)
        if cards:
            # 先保住原可见的整条医案、禁忌及统计。仅让方剂提及索引为微卡让位。
            visible = extra.split("\n\n") if extra else []
            hints = [b for b in visible if b.startswith("【方剂见于经典")]
            fixed = [b for b in visible if b not in hints]
            trial = _pack(n, fixed + [_card_block(cards)] + hints, warnings)
            if CARD_HEADER in trial:
                extra = trial
    else:
        # 单独关闭 OPT-002 保持上游的原截断结果，仅用剩余预算追加完整卡。
        plain = original(r, "")
        extra = plain[len(prefix):-len(suffix)-2].strip()
        for count in range(len(cards), 0, -1):
            candidate = "\n\n".join(filter(None, (extra, _card_block(cards[:count]))))
            if len(candidate) <= n.MAX_EXTRA_CHARS:
                extra = candidate
                break
            warnings.append({"limit": "MAX_EXTRA_CHARS", "block": CARD_HEADER, "item": cards[count-1]["id"]})
    if report is not None:
        report["cards"] = [{"id": c["id"], "rendered": _card_line(c) in extra} for c in cards]
    return prefix + ("\n\n" + extra if extra else "") + "\n\n" + suffix + question


def overlay_matches(text, rules):
    """按同一句内有序短语的组合触发，各片段间至多 12 字，跳过否定。"""
    sentences = re.split(r"[。；！？;!?\n]", text)

    def match(sentence, parts):
        ends = [None]
        for options in parts:
            found = set()
            for word in options:
                start = sentence.find(word)
                while start >= 0:
                    if (not sentence[:start].rstrip().endswith(("不", "没", "没有", "并非", "不是", "无"))
                            and any(end is None or 0 <= start - end <= 12 for end in ends)):
                        found.add(start + len(word))
                    start = sentence.find(word, start + 1)
            if not found:
                return False
            ends = found
        return True

    return [rule for rule in rules if any(
        not any(w in s for w in rule.get("exclude", [])) and match(s, rule["parts"])
        for s in sentences)]


def _install_aliases(n, rules):
    base = n.symptom_terms

    def symptom_terms(q):
        additions = overlay_matches(n.normalize(q), rules)
        return list(dict.fromkeys(base(q) + [m["target"] for m in additions]))
    n.symptom_terms = symptom_terms


# OPT-004。调整各词候选的深度与片段预算，不缩小上游的八槽或二跳预留。
BUDGETS = {"L1": (8, 200, 1), "L2": (48, 180, 8), "L3": (96, 200, 12)}
LONG_SOURCES = {"neijing", "zhenjiu", "bencao"}


def _bm25(tf, length, avg):
    return tf * 2.2 / (tf + 1.2 * (.25 + .75 * length / avg))


def _body_window(row, weights, avg):
    """长讲稿只计最佳窗口，尾窗按实际长度归一。分数相同时保留最早窗口。"""
    text = row["xl"]
    sliding = row["s"] in LONG_SOURCES and len(text) > 2000
    best = (-1, 0, 0)
    for offset in range(0, max(1, len(text)), 300):
        block = text[offset:offset + 600] if sliding else text
        count, score = 0, 0
        for word, weight in weights:
            tf = block.count(word)
            if tf:
                count += 1
                score += weight * _bm25(tf, len(block), 600 if sliding else avg)
        value = score + 2 * max(0, count - 1)
        if value > best[0]:
            best = (value, offset, count)
        if not sliding or offset + 600 >= len(text):
            break
    return best


def _dual_snippet(text, idx, size, span):
    """保留条文原文与尾段，若正文独有命中在中部，首窗改为围绕该词。"""
    text = text.replace("\n", " ").strip()
    if len(text) <= 2 * span:
        return text
    tail = span * 2 // 3
    head = span * 2 - tail - 1
    if idx >= 0 and head < idx + size and idx < len(text) - tail:
        start = max(0, idx - (head - size) // 2)
        if start + head >= len(text) - tail:
            return "…" + text[-(2 * span - 1):]
        return "…" + text[start:start + head - 1] + "…" + text[-tail:]
    return text[:head] + "…" + text[-tail:]


def _formula_support(n, terms):
    """仅检索至少两个独立词对应的真实方剂原文。索引 s 为零基序号，j 按金匮原序。"""
    support = {}
    if len(terms) < 2:
        return support
    ix = n.load_formula_index()
    for f in n.load_formulas()[0]:
        key = f["name"]
        if key not in ix:
            continue
        hints = f.get("keywords") or []
        indication = f.get("indication") or ""
        matched = []
        for w in sorted(terms, key=len, reverse=True):
            if w in hints or w in indication:
                matched.append(w)
                # 两个重叠的四字切片不能构成两份主治依据。
                indication = indication.replace(w, " ")
        if len(matched) < 2:
            continue
        gain = min(.8, sum(.2 if w in hints else .1 for w in matched))
        for src in ("s", "j"):
            for pos in ix[key].get(src) or []:
                row = n._local_classics.get((src, pos))
                if row and (key in row["t"] or key in row["x"]):
                    previous = support.get(id(row))
                    if not previous or gain > previous[0]:
                        support[id(row)] = (gain, key, matched, row)
    return support


def _install_ranker(n):
    base = n.retrieve_result

    def retrieve_result(q, priority=(), extra=(), seed=(), cap=n.MAX_HITS):
        return _first_round(n, base, q, priority, extra, seed, cap)
    n.retrieve_result = retrieve_result
    n._local_ranking = True


def _rank_index(n):
    if hasattr(n, "_local_classics"):
        return
    rows = n.load_index()
    n._local_avg = tuple(sum(len(e[k]) for e in rows) / len(rows) for k in ("t", "x"))
    refs = {("j", i): e for i, e in enumerate(r for r in rows if r["s"] == "jingui")}
    for row in rows:
        m = re.search(r"clause_(\d+)\.md$", row["a"] or "")
        if row["s"] == "shanghan" and m:
            refs["s", int(m[1]) - 1] = row
    if not hasattr(n, "_local_rows"):
        @lru_cache(maxsize=1024)
        def matching(word):
            return tuple(e for e in rows if word in e["tl"] or word in e["xl"])
        n._local_rows = matching
    n._local_assets = {row["a"]: row for row in refs.values() if row["a"]}
    n._local_classics = refs


def _source_scope(n, text):
    """仅明确指出书或六经篇名时消歧，跨书比较和单个病名均不推断。"""
    books = {book for book, markers in n._local_books.items() if any(w in text for w in markers)}
    if any(k + "篇" in text or k.removesuffix("病") + "篇" in text for k in n.SUTRA_OUTLINE):
        books.add("shanghan")
    return next(iter(books)) if len(books) == 1 else None


class _CandidatePool:
    """一组词共享局部计分缓存，单次请求后释放。"""

    def __init__(self, n, q, terms, scope, rank, rare=()):
        self.n = n
        self.scores = {}
        self.scope = scope
        distinct = [w for w in terms if not any(w in v and w != v for v in terms)]
        # 低频切片只补当前候选的共现证据，不替换合格词或驱动方剂反查。
        primary = set(distinct)
        for w in rare:
            if not any(w in v or v in w for v in distinct):
                distinct.append(w)
        self.level = "L3" if len(distinct) >= 4 or len(q) > 28 else "L2" if len(distinct) >= 2 else "L1"
        self.depth, self.span, limit = BUDGETS[self.level]
        self.terms = distinct[:limit]
        self.weights = []
        self.support = {}
        if not rank or len(self.terms) < 2:
            return
        for w in self.terms:
            df = len(n._local_rows(w))
            if df:
                weight = math.log((len(n.load_index()) + 1) / (df + .5))
                self.weights.append((w, weight if w in primary else weight * n.free_ratio(w)))
        self.support = _formula_support(n, [w for w in self.terms if w in primary and w not in n.SUTRA_OUTLINE])

    def score(self, row):
        if id(row) not in self.scores:
            title_avg, body_avg = self.n._local_avg
            weights = [(w, wt) for w, wt in self.weights if w in row["tl"] or w in row["xl"]]
            title = sum(3 * wt * _bm25(row["tl"].count(w), len(row["tl"]), title_avg)
                        for w, wt in weights)
            body, offset, coverage = _body_window(row, weights, body_avg)
            bonus = self.support.get(id(row), (0,))[0]
            self.scores[id(row)] = (title + body + bonus, offset, coverage)
        return self.scores[id(row)]

    def hit(self, row, word):
        n = self.n
        _, offset, _ = self.score(row)
        pos = -1 if word in row["tl"] else row["xl"].find(word)
        if row["s"] in ("shanghan", "jingui"):
            snippet = _dual_snippet(row["x"], pos, len(word), self.span)
        else:
            if row["s"] in LONG_SOURCES and len(row["x"]) > 2000:
                loc = row["xl"].find(word, offset, offset + 600)
                pos = loc if loc >= 0 else offset + min(300, (len(row["x"]) - offset) // 2)
            snippet = n._snippet(row["x"], pos, len(word), self.span)
        return {"source": row["s"], "title": row["t"], "asset": row["a"],
                "label": n.label_of(row["s"], row["b"]), "snippet": snippet}

    def plain(self, word, span, cap):
        # 整句和单词仍按物理顺序。仅条文标题命中时以双窗保留条末。
        n = self.n
        key = n.normalize(word).strip().lower()
        total, hits = n.search(word, span, cap)
        for h in hits:
            row = n._local_assets.get(h["asset"])
            if row and key in row["tl"]:
                h["snippet"] = _dual_snippet(row["x"], -1, len(key), min(span, self.span))
        return total, hits

    def search(self, word, span, cap):
        n = self.n
        key = n.normalize(word).lower()
        if len(self.weights) < 2 or key not in self.terms:
            return self.plain(word, span, cap)
        rows = n._local_rows(key)
        # 先按标题和多词交集缩小打分池，召回不受原始 max_results 截断。
        others = [w for w, _ in self.weights if w != key]
        candidates = [e for e in rows if any(w in e["tl"] or w in e["xl"] for w in others)]
        if not candidates:
            return self.plain(word, span, cap)
        candidates.sort(key=lambda e: (sum(w in e["tl"] for w in self.terms),
                                       sum(w in e["xl"] for w in self.terms)), reverse=True)
        selected = {id(e) for e in candidates[:self.depth]}
        pool = [e for e in rows if id(e) in selected or key in e["tl"]]
        # 同章异窗不算共现。不能让一个无关的长章凭单词频次替换原首条。
        def relevant(e):
            if key in e["tl"]:
                return True
            _, offset, count = self.score(e)
            sliding = e["s"] in LONG_SOURCES and len(e["x"]) > 2000
            return count >= 2 and (not sliding or key in e["xl"][offset:offset + 600])

        pool = list(filter(relevant, pool))
        if not any(self.score(e)[2] >= 2 for e in pool):
            return self.plain(word, span, cap)
        pool.sort(key=lambda e: self.score(e)[0], reverse=True)
        # 保留原有同句交集。若 BM25 首位在同书同句覆盖严格超集，
        # 不能让较弱交集盖掉它，否则新增短词组可能耗尽其余轮次。
        first = next((e for e in rows[:cap] if key in e["tl"]), None)
        if first and first is not pool[0]:
            def longest_intersection(row):
                return max(({w for w in self.terms if w in line} for line in row["tl"].split("。")),
                           key=len)

            prior = longest_intersection(first)
            stronger = (n._local_filter and first["s"] == pool[0]["s"]
                        and key in prior and prior < longest_intersection(pool[0]))
            if len(prior) >= 2 and not stronger:
                pool.remove(first)
                pool.insert(0, first)
        if self.scope:
            # 两书标题覆盖相同且最多的一组词时，优先给出点名书的原文。
            coverage = {id(e): tuple(w for w in self.terms if w in e["tl"])
                        for e in pool if key in e["tl"]}
            best = max(map(len, coverage.values()), default=0)
            if best >= 2:
                other = {coverage[id(e)] for e in pool if id(e) in coverage
                         and e["s"] in n._local_books and e["s"] != self.scope
                         and len(coverage[id(e)]) == best}
                pool.sort(key=lambda e: e["s"] == self.scope and coverage.get(id(e)) in other,
                          reverse=True)
        used = {id(e) for e in pool}
        if len(pool) < cap:
            pool.extend(e for e in rows if id(e) not in used)
        return len(rows), [self.hit(row, key) for row in pool[:cap]]


class _Ranker(_CandidatePool):
    """方名组保留完整问句排序，其余组只按独立证据排序。"""

    def __init__(self, n, q, priority):
        soft = n._local_soft
        explicit = [n.normalize(w).lower() for w in priority if w]
        rare = []
        keywords = n.keywords_for(q, rank_only=rare) if n._local_filter else n.keywords_for(q)
        words = dict.fromkeys(n.normalize(w).lower() for w in keywords)
        # 同一个古今病名的两种写法不能充当两个症状。
        synonyms = {v for e in n.match_aliases(q) if e["a"] in explicit
                    for v in (e.get("m") or []) + (e.get("al") or [])}
        usable = [w for w in words if w not in soft and w not in synonyms and n.free_ratio(w) >= n.FREE_MIN]
        terms = list(dict.fromkeys(explicit + usable))
        rare = [n.normalize(w).lower() for w in rare if w not in synonyms]
        names = n.extract_formula_names(q)
        rank = len(names) < 2 and not n.is_acupuncture_query(q)
        self.masked = []
        self.named = {}
        scope = None
        if n._local_books and rank:
            text = n.normalize(q).lower()
            if names:
                name = n.normalize(names[0]).lower()
                # 仅移除方名及其跨界切片，保留句内另有出现的同词和独立别名。
                rest = re.sub(re.escape(name) + "证?", " ", text)
                self.masked = [w for w in terms if w in text and w not in rest]
                if self.masked:
                    self.named[name] = _CandidatePool(n, q, terms, None, rank, rare)
                terms = [w for w in terms if w not in self.masked]
                rare = [w for w in rare if w in rest]
                text = rest
            scope = _source_scope(n, text)
        super().__init__(n, q, terms, scope, rank, rare)

    def search(self, word, span, cap):
        named = self.named.get(self.n.normalize(word).lower())
        if named:
            return named.search(word, span, cap)
        return super().search(word, span, cap)

    def fill(self, result, cap, origins):
        """仅在原三档完成后补空槽，不占二跳预算、无依据方不入清单。"""
        hits = result["hits"]
        seen = {self.n._key(h) for h in hits}
        if len(hits) >= cap:
            return
        added = set()
        for _, name, _, row in sorted(self.support.values(), key=lambda s: -self.score(s[3])[0]):
            if name in added:
                continue
            h = self.hit(row, name)
            key = self.n._key(h)
            if key in seen or name not in h["snippet"] or not any(w in row["tl"] + row["xl"] for w in self.terms):
                continue
            hits.append(h)
            added.add(name)
            seen.add(key)
            if origins is not None:
                origins[id(h)] = ("formula_backfill", name)
            if len(hits) >= cap or len(added) >= 2:
                break


def _first_round(n, base, q, priority, extra, seed, cap, observe=None, report=None, origins=None):
    priority = list(priority)
    ranker = None
    if getattr(n, "_local_ranking", False):
        _rank_index(n)
        # 跨经比较时，显式点名的多个古病名各进入原 priority 轮取，保留提纲 seed。
        named = [w for w in n.SUTRA_OUTLINE if w in n.normalize(q)]
        if len(named) > 1:
            priority.extend(w for w in named if w not in priority)
        ranker = _Ranker(n, q, priority)
    search = ranker.search if ranker else n.search
    direct = ranker.plain if ranker else n.search
    if observe:
        report["tiers"] = {"priority": priority, "keyword": n.keywords_for(q), "extra": extra}
        left = iter(["priority" for w in priority if w.strip()])
        search = observe(lambda w: next(left, "keyword"), search)
        first = iter(["direct"])
        direct = observe(lambda w: next(first, "extra"), direct)
    rounds = _using(n._fill_rounds, search=search)
    retrieve = _using(base, _fill_rounds=rounds, search=direct)
    result = retrieve(q, priority, extra, seed, cap)
    if ranker:
        ranker.fill(result, cap, origins)
        if report is not None:
            report["ranking"] = {"level": ranker.level, "depth": ranker.depth, "span": ranker.span,
                                 "source_scope": ranker.scope, "masked_terms": ranker.masked,
                                 "terms": ranker.terms, "scored": len(ranker.scores),
                                 "named_terms": {k: v.terms for k, v in ranker.named.items()},
                                 "named_scored": {k: len(v.scores) for k, v in ranker.named.items()},
                                 "formula_support": {v[1]: v[2] for v in ranker.support.values()}}
    return result


def _configure(n, use_buckets, guard, ranking, rules, *, skip_filter=False):
    n._local_atomic = bool(guard)
    fix = not skip_filter and os.getenv("NISHI_FIX_003", "1") != "0"
    n._local_filter = use_buckets and fix
    n._local_books = (n._json("local/collision_guard.json")["book_markers"]
                      if ranking and os.getenv("NISHI_FIX_002", "1") != "0" else {})
    n._local_soft = set((guard or {}).get("tier1_exempt", []))
    if guard and not n._local_filter:
        n._local_soft.difference_update(guard.get("tier1_evidence", {}))
    if rules:
        _install_aliases(n, rules)
    original_context = n.build_context
    fallback = None
    n._local_mask = None
    if guard:
        n.retrieve_acupoints, n._local_mask = _guard_points(n, guard)
    if use_buckets:
        n.keywords_for = _tokenizer(n, n._local_mask)
    elif guard and fix:
        original_keywords = n.keywords_for
        n.keywords_for = lambda q: original_keywords(n._local_mask(q))
    if guard:
        n.free_ratio = lru_cache(maxsize=1024)(n.free_ratio)
        n.retrieve_cases, fallback = _guard_cases(n, guard)
        soft = n._local_soft
        n.EXEMPT_TERMS = tuple(w for w in n.EXEMPT_TERMS if w not in soft)

        def intent_ratio(w):
            # 仅 _fill_rounds 的 tier=1 可豁免；对外及医案仍拿真实自由率。
            return 1.0 if n.normalize(w) in soft else n.free_ratio(w)

        n._fill_rounds = _using(n._fill_rounds, free_ratio=intent_ratio)

    if guard or getattr(n, "_local_cards", False):
        def build_context(r, question):
            return _context(n, original_context, r, question, [])
        n.build_context = build_context

    if ranking:
        _install_ranker(n)
    return fallback


def install(n):
    """纯上游模式不导入本模块。检索插件可以单独关闭。"""
    original = vars(n).copy()
    n._local_cards = enabled(6)
    guard = n._json("local/collision_guard.json") if enabled(2) else None
    rules = n._json("local/symptom_alias_overlay.json")["rules"] if enabled(5) else []
    if os.getenv("NISHI_FIX_001", "1") == "0":
        rules = [r for r in rules if r.get("fix") != "FIX-001"]
    ranking = enabled(4)
    fallback = _configure(n, enabled(1), guard, ranking, rules)
    if enabled(1):
        def main(argv):
            if "--explain" not in argv[1:] or "--selftest" in argv[1:]:
                return original["main"](argv)
            return _explain(n, argv, original, guard, fallback, ranking, rules)
        n.main = main


def _ranks_without(q, original, use_buckets, guard, ranking, rules, *, skip_evidence=False, skip_filter=False):
    """解释模式单独关掉一项复跑。不重新导入、不改进程开关，共享同一语料。"""
    shadow = ModuleType(original["__name__"])
    scope = vars(shadow)
    scope.update(original)
    for key, fn in original.items():
        if isinstance(fn, FunctionType) and fn.__module__ == shadow.__name__:
            scope[key] = FunctionType(fn.__code__, scope, fn.__name__, fn.__defaults__, fn.__closure__)
    _configure(shadow, use_buckets, guard, ranking, rules, skip_filter=skip_filter)
    if skip_evidence:
        shadow._local_books = {}
    return {shadow._key(h): i for i, h in enumerate(shadow.prepare(q)["classics"], 1)}


def _explain(n, argv, original, guard, fallback, ranking, rules):
    """诊断只写 stderr。记录实际入池的对象，重名条目或跨档重复命中也可追溯。"""
    report = {"enabled": ["OPT-001"] + (["OPT-002"] if guard else []),
              "tiers": {}, "warnings": []}
    origins = {}
    original_context = original["build_context"]

    def observe(lane, fn=n.search):
        def search(word, *args, **kwargs):
            source = lane(word)
            total, hits = fn(word, *args, **kwargs)
            for h in hits:
                origins[id(h)] = (source, word)
            return total, hits
        return search

    def first_pass(q, priority, extra, seed, cap):
        report["cap"] = cap
        report["reserve"] = n.MAX_HITS - cap
        for h in seed:
            if h["source"] == "zhenjiu":
                continue  # 已记录限源词
            origins[id(h)] = ("seed.crossbook" if "songben" in h else "seed.outline", None)

        return _first_round(n, original["retrieve_result"], q, priority, extra, seed, cap,
                            observe, report, origins)

    def prepare(q):
        retrieve = _using(n.prepare, retrieve_result=first_pass,
                          retrieve_acu_hits=_using(n.retrieve_acu_hits,
                                                  search=observe(lambda w: "seed.zhenjiu")),
                          extend_by_formulas=_using(n.extend_by_formulas,
                                                   search=observe(lambda w: "second_hop")))
        r = retrieve(q)
        old = set(original["keywords_for"](q))
        dropped = {}
        report["masked_anatomy"] = []
        if n._local_filter and n._local_mask:
            n._local_mask(q, spans=report["masked_anatomy"])
        report["rank_only"] = []
        words = n.keywords_for(q, dropped, rank_only=report["rank_only"])
        report["buckets"] = {size: [w for w in words if len(w) == size] for size in BUCKETS}
        report["dropped"] = dropped
        report["diseases"] = [e["a"] for e in r["diseases"]]
        report["formulas"] = n.extract_formula_names(q)
        normalized = n.normalize(q)
        report["aliases"] = {k: v for k, v in n.SYMPTOM_ALIAS.items() if k in normalized}
        report["acupuncture"] = n.is_acupuncture_query(q)
        points = [p["name"] for p in n.retrieve_acupoints(q)]
        report["blocked_points"] = [p["name"] for p in original["retrieve_acupoints"](q) if p["name"] not in points]
        report["case_ids"] = [c["seq"] for c in r["cases"]]
        report["second_hop"] = r["caseFormulas"]
        explicit = n.extract_disease_names(q) + report["formulas"]
        rejected = {}
        if explicit:
            report["case_terms"] = explicit
        else:
            usable = fallback(q, rejected) if fallback else words
            report["case_terms"] = sorted(usable, key=len)[:10]
        report["case_rejected"] = rejected
        soft = n._local_soft
        report["keyword_checks"] = {}
        for w in words + [w for w, reason in dropped.items() if reason not in ("total=0", "bucket_full")]:
            count = n.search(w, max_results=0)[0]
            ratio = n.free_ratio(w)
            if count < 3:
                decision = "total<3"
            elif n.normalize(w) in soft:
                decision = "OPT-002 仅豁免自由率"
            elif ratio < n.FREE_MIN:
                decision = "free_ratio<{}".format(n.FREE_MIN)
            else:
                decision = "保留"
            report["keyword_checks"][w] = {"total": count, "free_ratio": round(ratio, 4),
                                            "decision": decision, "new": w not in old}
        matches = overlay_matches(normalized, rules)
        report["overlay"] = [m["id"] for m in matches]
        without = {"OPT-001": _ranks_without(q, original, False, guard, ranking, rules)}
        if ranking:
            without["OPT-004"] = _ranks_without(q, original, True, guard, False, rules)
        if rules:
            without["OPT-005"] = _ranks_without(q, original, True, guard, ranking, [])
        if guard:
            without["OPT-002"] = _ranks_without(q, original, True, None, ranking, rules)
        report["enabled"] = sorted(without)
        if n._local_filter:
            report["enabled"].append("FIX-003")
            without["FIX-003"] = _ranks_without(q, original, True, guard, ranking, rules,
                                               skip_filter=True)
        if any(r.get("fix") == "FIX-001" for r in rules):
            report["enabled"].append("FIX-001")
            if any(m.get("fix") == "FIX-001" for m in matches):
                rest = [r for r in rules if r.get("fix") != "FIX-001"]
                without["FIX-001"] = _ranks_without(q, original, True, guard, ranking, rest)
        if n._local_books:
            report["enabled"].append("FIX-002")
            scoring = report.get("ranking", {})
            if scoring.get("source_scope") or scoring.get("masked_terms"):
                without["FIX-002"] = _ranks_without(q, original, True, guard, ranking, rules,
                                                   skip_evidence=True)
        slots = []
        for i, h in enumerate(r["classics"], 1):
            lane, w = origins[id(h)]
            # 原排位为 null 表示关掉该项后，此条不再出现在前八。
            ranks = {opt: positions.get(n._key(h)) for opt, positions in without.items()}
            via = [opt for opt, rank in ranks.items() if rank is None or rank > i]
            slots.append({"rank": i, "lane": lane, "term": w, "source": h["source"],
                          "title": h["title"], "via": via, "rank_without": ranks})
        report["slots"] = slots
        return r

    def context(r, q):
        warnings = report["warnings"]
        if n._local_cards:
            report["enabled"].append("OPT-006")
            report["cards"] = []
        if guard or n._local_cards:
            text = _context(n, original_context, r, q, warnings, report)
        else:
            text = original_context(r, q)
            if text != _using(original_context, MAX_EXTRA_CHARS=sys.maxsize)(r, q):
                warnings.append({"limit": "MAX_EXTRA_CHARS"})
        used = 0
        for i, h in enumerate(r["classics"], 1):
            body = h["snippet"] or ""
            if len(body) > n.MAX_SNIPPET_CHARS:
                warnings.append({"limit": "MAX_SNIPPET_CHARS", "rank": i})
            used += len("【{}·{}】\n{}\n".format(h["label"], h["title"], body[:n.MAX_SNIPPET_CHARS]))
            if used > n.MAX_CONTEXT_CHARS:
                warnings.append({"limit": "MAX_CONTEXT_CHARS", "from_rank": i})
                break
        print(json.dumps(report, ensure_ascii=False, indent=2), file=sys.stderr)
        return text

    return _using(original["main"], prepare=prepare, build_context=context)(argv)
