# 2026-12-20 · 检索与评测基线

维护分支 `codex/skill-integrity`，基线提交 `b7c15e301854e08248e22b36f3955d08f92c4055`。该提交的检索器、评测器、评测题和 `data/` 与本地镜像 `main` 的 `136ee0a` 一致。以下数字来自同一维护分支、`NISHI_UPSTREAM_PURE=1` 的离线运行。行号对应基线提交。

## 先看基准覆盖范围

| 检查 | 纯上游实测 | 解释 |
|---|---|---|
| 自检与资料 | 自检通过，索引 1,728 条，方剂 314 首，穴位 401 个，病名对照 48 条 | 医案表 1,257 行，`load_cases` 剔除未公开等记录后可检索 1,089 例 |
| `test_differential.py` | 主判据 42/42，首位 38，前三 41，第二项 5/5，多症覆盖 6/6 | 统计题的 `want` 为空，主判据自动通过。方剂 9/10、穴位 3/4 单列 |
| `test_holdout.py` | 13/13 | 以前八条标题和片段中出现任一 `want` 为准，文件头早期记录不作本轮基线 |
| `test_oral_hints.py` | STRICT 15/15，KNOWN_GAPS 12 条 | 后一组只有输入和诊断输出，无通过判据 |
| 覆盖与考据 | 方剂五要素 112/112，考据判据 14/14 | 验证数据字段和人工正反例，未请求模型 |

55 题主判据已满分，仍有两项辅助指标漏检。「心下痞硬，噫气不除」未通过方名检查（参照宋本 161 条），「失眠扎什么穴」未通过穴位块检查。上游脚本中有的只打印统计，单看退出码会遗漏这些差异。

Darwin arm64、Python 3.9.6，先用第一题「太阳病」调用一次 `prepare`，首次 75.39 ms。随后顺序跑 42 + 13 题各一次，均值 37.99 ms，最大 82.80 ms，无单题超过 200 ms。计时范围仅为进程内 `prepare`，不含进程启动、输出、拼装和评分。计时随负载变化，后续双端对账以同轮台账为准。

## 一、候选词在召回前丢失，命令行缺少判定依据

- `scripts/nishi_retrieve.py:737–753` 先分段，再按 4、3、2 字滑窗去重，最后统一截取 32 项。下面的 42 字输入含标点，实得 27 个四字词、5 个三字词、0 个二字词，其中 31 项全库零命中。只剩「翻来覆去」可检索，首条为宋本 76 条，前八未见同时含「口苦、咽干、目眩」的宋本 263 条。三词单独检索各命中 28、29、50 条。

  > 最近脑袋像紧箍咒勒住两边嗡嗡作响翻来覆去夜深人静睁眼直到天亮，头痛，口苦，咽干，目眩

- `main`（1691–1712 行）只处理 `--selftest` 和 `--json`。以「咳嗽」为输入，带与不带 `--explain` 的两次标准输出逐字节相等。无法从命令行分辨词被挤掉、过滤或未排进预算。

## 二、意图、候选先后顺序和拼装相互影响

| 入口与输入 | 实测结果 | 机制 |
|---|---|---|
| `retrieve_acupoints`，太阳穴胀痛 | 无 `ACU_KEYWORDS`，仍判为针灸，前三全是 `zhenjiu` 的手少阴心经、手太阳小肠经、足太阳膀胱经 | 635–650、1076–1128 行注册长短名，任何穴名命中都可触发针灸。对照「足三里主治什么」和「太阳穴疼怎么取穴」应保留点名或显式意图 |
| `retrieve_cases`，绝对不 / 现在人 | 先后各返回 5 条医案，首例分别为 #1237、#87，引出 3、2 个二跳方名 | 1049–1073 行无病名或方名时取短词优先的 10 项，没有自由率或话语片段过滤。两词自由率为 0.633、0.700，子串「绝对」「现在」也达 0.500、0.548，单靠阈值挡不住 |
| `EXEMPT_TERMS`，肚子疼，口苦，咽干 | 首条为宋本 3 条，宋本 263 条排第 5 | 49–52、1272–1276 行将「肚子」直接置于第 0 档。它有 349 条命中、自由率 0.421。「早上」「晚上」同档，自由率为 0.258、0.300 |
| `search`，手足厥冷，发热 | 宋本 388 条是伤寒标题中唯一同时含这两项者，前八没有它，首位宋本 219 条标题只含「手足厥冷」 | 831–857 行先按索引物理顺序截取每词候选，后在已取候选内将标题提到正文之前。该题医案 #909、#273、#216、#447、#120 引出 3 个二跳方名，首轮上限 5。宋本 388 条在两词各自的物理命中序列中排 7、77，其他子串也均排在 5 之后。该例仅验证共现候选的可见性，不据此判定用方。重排留待 Stage 2 |
| `build_context`，四逆汤和理中汤怎么分 / 胃痛针哪里 / 月经来之前乳房胀痛 | 医案 #336 被截成 `#33`，#55 仅剩 `#`，#461 变成 `#4` | 1520–1522 行整体切至 2,400 字。将同一检索结果仅放宽附加预算作对照，55 题中有 18 题最后一行以 `#` 开头却不等于任何完整医案行。各旁路另有 600 字块级截断，检查时也要覆盖 |

## 三、方剂命中未参与最终判定

`scripts/eval_cases.json` 的 20 题有 14 题指定方名。`scripts/eval_runner.py:259–264` 将 `formula_ok` 另存，`fails` 却仅遍历 `checks` 中值为 `False` 的项目。离线模拟 F8-01 缓存答案，只含宋本 31 条部分原文和格式占位，无期望方名，四项机检通过，得到 `formula_ok=False`、`verdict=PASS`。另有未找到引文时 `verbatim` 返回 `None` 的情形。原评测未联动无据方名、后世概念错归、诱饵方出卡或「嚎」的 10b 规则。

## 六项回归保护

按 `docs/design-nishi-retriever.md` 第 6 节核对当前可执行行为。设计稿中的首词贪心和固定预留三槽已在现版演进，比较时沿用现版。

| 条目 | 基线约束与观测 |
|---|---|
| 6.1 首词与轮流 | `_fill_rounds` 以档位、命中总数稳定排序，单组可用完槽位，多组按轮交替。「桂枝汤和麻黄汤有什么区别」前四条为宋本 35、12、36、13 |
| 6.2 二跳预留 | `prepare` 按去重后的医案方数预留，最多 3。「糖尿病有哪些方剂」首轮 7，二跳 1，医案首例 #1108 |
| 6.3 二跳轮流 | `extend_by_formulas` 每轮每方取一项，按来源和标题去重。「胃痛针哪里」的三方依次补入宋本 66、29、67 |
| 6.4 针灸限源 | `retrieve_acu_hits` 仅搜 `zhenjiu`，通过 `seed` 先落位。「足三里主治什么」前三为该源 |
| 6.5 第三跳在前 | `prepare` 1245–1270 行先按症状补穴，再用候选医案配穴补余位。「胃痛针哪里」最终三穴顺序与 `jump_by_acupoints` 返回一致 |
| 6.6 三档分开 | `retrieve_result` 保留整句直达与种子。第 0 档和第 1 档分级轮流，第 2 档 `extra` 仅填余位。「糖尿病有哪些方剂」古名「消渴」进第 0 档，扩展词不会先占位 |

## 离线复现

从仓库根目录执行。下面只在当前进程临时放宽拼装预算，模拟缓存用内存对象，禁止调用模型接口。

```sh
NISHI_UPSTREAM_PURE=1 PYTHONPATH=scripts python3 -B - <<'PY'
from collections import Counter
from statistics import mean
from time import perf_counter
from unittest.mock import MagicMock, patch
import subprocess
import sys
import eval_runner as e
import nishi_retrieve as n
from test_differential import CASES
from test_holdout import HOLDOUT

rows = CASES + HOLDOUT
t = perf_counter()
n.prepare(rows[0]["q"])
print("first_ms", (perf_counter() - t) * 1000)
elapsed, broken = [], []
for c in rows:
    q = c["q"]
    t = perf_counter()
    r = n.prepare(q)
    elapsed.append((perf_counter() - t) * 1000)
    ctx = n.build_context(r, q)
    with patch.object(n, "MAX_EXTRA_CHARS", 100000):
        full = n.build_context(r, q).splitlines()
    last = ctx.split("\n\n【提问】")[0].splitlines()[-1]
    if last.startswith("#") and last not in full:
        broken.append(q)
print(len(rows), mean(elapsed), max(elapsed), len(broken))

q = "最近脑袋像紧箍咒勒住两边嗡嗡作响翻来覆去夜深人静睁眼直到天亮，头痛，口苦，咽干，目眩"
words = n.keywords_for(q)
print(Counter(map(len, words)), sum(n.search(w)[0] == 0 for w in words))
cmd = [sys.executable, "-B", "scripts/nishi_retrieve.py"]
print(subprocess.check_output(cmd + ["咳嗽"]) ==
      subprocess.check_output(cmd + ["--explain", "咳嗽"]))
for query in [q, "太阳穴胀痛", "绝对不", "现在人", "肚子疼，口苦，咽干", "手足厥冷，发热"]:
    r = n.prepare(query)
    print(query, n.is_acupuncture_query(query), [c["seq"] for c in r["cases"]],
          len(r["caseFormulas"]), [h["title"][:8] for h in r["classics"]])

case = e.load_json("scripts/eval_cases.json")["cases"][0]
ans = ("|甲|乙|\n|丙|丁|\n**辨证：检查示例**\n📜「项背强几几，无汗恶风」\n"
       "**原方**\n仅用于中医学习与学术研究\n" + "占位" * 20)
folder = MagicMock()
answer = folder.__truediv__.return_value
answer.exists.return_value = True
answer.stat.return_value.st_size = len(ans.encode("utf-8"))
answer.read_text.return_value = ans
with patch.object(e, "call_api", side_effect=AssertionError):
    row = e.run_one(case, "", e.load_classics(), folder)
print(row["case_id"], row["formula_ok"], row["verdict"])
PY
```
