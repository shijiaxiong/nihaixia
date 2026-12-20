# 本地优化台账

| 编号 | 状态(ACTIVE/UPSTREAMED/DISABLED) | 标题 | 代码/数据落点 | A/B 量化收益 | 退役触发条件 |
|---|---|---|---|---|---|
| [OPT-001](experiments/OPT-001.md) | ACTIVE | 长句按词长分桶与检索解释 | [local_retrieve_ext.py](../scripts/local_retrieve_ext.py) | 单开时复现样本 1/7 → 2/7，55 题均值 41.310 → 22.109 ms，首条无变化 | 上游保住首尾短词、可追溯各槽，关闭后召回和延迟达标 |
| [OPT-002](experiments/OPT-002.md) | ACTIVE | 穴位避撞、医案过滤、泛词降档和整条预算 | [扩展](../scripts/local_retrieve_ext.py)、[避撞表](../data/local/collision_guard.json) | 单开时复现样本 1/7 → 5/7，双开时 55 题医案残行 18 → 0 | 上游逐项等价后分项移除，保留误触发和预算测试 |
| [OPT-003](experiments/OPT-003.md) | ACTIVE | 先查医理和出处，再评风格 | [eval_runner_local.py](../scripts/eval_runner_local.py) | 14 份合成漏方答案的误放 14 → 0，考据判据 14/14 | 上游可离线复评、同等硬门禁和分轨判分通过相同正反例 |
| [OPT-004](experiments/OPT-004.md) | ACTIVE | 字段 BM25、双窗和方剂主治反查 | [检索扩展](../scripts/local_retrieve_ext.py) | 相对 Stage 1 单开，跨章恢复，复现 6/7 → 7/7，指定方名 10/14 → 13/14 | 上游分组重排及预算等价，关停后跨章、反查和基准达标 |
| [OPT-005](experiments/OPT-005.md) | ACTIVE | 组合口语和结构化盲评 | [词表](../data/local/symptom_alias_overlay.json)、[题库](../data/local/eval_cases_adversarial.json)、[评测器](../scripts/eval_runner_local.py) | 词证 6/12 → 12/12，25 个错误判定全拦截 | 按上游覆盖逐条退役，独立复验匿名正反例 |
| [OPT-006](experiments/OPT-006.md) | ACTIVE | 方证鉴别与服后观察 | [生成器](../scripts/build_differential_cards.py)、[48 张微卡](../data/local/differential_cards.json)、[扩展](../scripts/local_retrieve_ext.py) | 开关对照，18 道指定条文可见 16 → 18，103 次医案原行 214 → 214 | 上游等价微卡保住出处、医案与预算 |
| [OPT-007](experiments/OPT-007.md) | ACTIVE | 缺证分界、五步权衡与八查去重 | [锚点补丁](../scripts/local_skill_patches.py)、[修复入口](../scripts/apply_local_fixes.py) | 静态对照，八查 3 → 1，正文净减 5 行，95 处导航复验通过 | 上游等价分支与安全边界通过漂移、恢复和导航检查 |
| [FIX-001](experiments/FIX-001.md) | ACTIVE | 饮水后仍渴的组合映射 | [口语词表 O18](../data/local/symptom_alias_overlay.json)、[扩展](../scripts/local_retrieve_ext.py) | 关闭微卡，指定方名 13/14 → 14/14，宋本 26 升至首位 | 上游映射和否定边界等价，移除后原题、变体和 55 题通过 |
| [FIX-002](experiments/FIX-002.md) | ACTIVE | 跨书同文消歧与单方分组计分 | [扩展](../scripts/local_retrieve_ext.py)、[书名标记](../data/local/collision_guard.json) | 关闭微卡，指定条文前八 16/18 → 18/18，宋本 223、154 均排第 2 | 上游等价排序，关停后两书、诱饵、限制和基准复验通过 |
| [FIX-003](experiments/FIX-003.md) | ACTIVE | 入桶前过滤、部位遮蔽和账本精简 | [扩展](../scripts/local_retrieve_ext.py)、[避撞表](../data/local/collision_guard.json)、[A/B 对账](../scripts/ab_compare_upstream.py) | 4 个无标点长句均恢复合格尾词，原账本缩减 97.79%，55/55 | 上游等价过滤、部位边界和低频证据复验通过后退役检索项，摘要格式保留 |

## 2026-12-20 FIX-003 入库前复验

[实验与提交清单](experiments/FIX-003.md) · [摘要账本](ab_ledger.jsonl) · [新增测试](../tests/test_local_fix003.py) · [明细读取说明](README.md)

第 22–24 行分别关闭 FIX-003、关闭微卡、默认全开，三轮均 55/55、方名 14/14、对抗前八 18/18。88 项单测和所有验收门禁通过。默认 55 题平均 22.529 ms，121 次最慢 94.092 ms。24 行摘要最长 1,965 字节，最新完整明细在 Git 忽略的 `runs/ab-latest-detail.json`。受原始总命中门槛限制，「扶阳」仅参与候选共现评分。

## 2026-12-20 三处缺证复验

[验收明细](audits/2026-12-20-direct-evidence.md) · [32 道直接证据名次](audits/2026-12-20-direct-evidence.jsonl) · [16 道变体与反例](audits/2026-12-20-direct-variants.jsonl) · [对账流水](ab_ledger.jsonl)

第 17–21 行为同指纹对照。第 20 行关闭微卡、第 21 行全开，均通过 14/14 方名支持与 18/18 前八直接召回。81 项单测和全部验收门禁通过。默认 55/55，平均 23.192 ms，121 次最慢 84.729 ms。16 个新增变体与反例 9/16 → 16/16。14 道方名题另核指定条文为 12/14，未测真实模型回答。名次和附加预算变化见验收明细。

## Stage 3 阶段结果（修复前）

[验收明细](audits/2026-12-20-stage3-verification.md) · [逐次 A/B 对账](ab_ledger.jsonl) · [对抗题条文可见性](audits/2026-12-20-stage3-adversarial.jsonl)

第 15 行为全开结果。74 项单测及两道门禁通过。55 题平均耗时 41.217 → 23.633 ms，103 次本地最大值 85.173 ms。复现 7/7、严格口语 15/15、本地口语探针 12/12。独立方名支持 13/14，F10-02 仍缺证。未测真实模型回答。

## 2026-12-20 Stage 1 验收

[基线审计](audits/2026-12-20-baseline-audit.md) · [复现样本](badcases.jsonl) · [验收明细](audits/2026-12-20-stage1-verification.md) · [A/B 流水](ab_ledger.jsonl)

| 口径 | 纯上游 | 两项检索增强全开 | 首条变化 |
|---|---:|---:|---:|
| 辨证 | 42/42 | 42/42 | 1 |
| 留出 | 13/13 | 13/13 | 1 |
| 口语严格题 | 15/15 | 15/15 | 0 |
| 已知口语缺口 | 12 条观察 | 12 条观察 | 3 |
| 复现问题 | 1/7 | 6/7 | 4 |

最终对账见第 7 行，55 题平均检索耗时 39.451 → 20.013 ms，全部 89 条输入的本地单次最大值 71.326 ms。55 题的主判据无丢失，附带的方名 9/10、穴位 3/4 两侧一致。原评测集另有 14 道指定方名题，过滤掉拼接词后 F10-01 丢失辅助证据。跨章 BC-003 未通，12 条口语缺口未给出通过判据。本轮不改变这些题的判法。

## Stage 2

[完整验收](audits/2026-12-20-stage2-verification.md)记录第 8–11 行的四种组合，60 项测试通过，三处遗留问题均有实测。
