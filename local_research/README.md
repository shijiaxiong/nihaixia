# 本地检索研究记录

维护分支为 `codex/skill-integrity`，`main` 只做上游快进镜像。变基、重打补丁和校验流程见 [维护指南](../MAINTAINERS.md)。本目录保留实验依据，不参与检索排名。

## 编号和目录

- 优化用 `OPT-XXX`，可独立退役的错误修复用 `FIX-XXX`。各自从 001 递增，编号不复用。每个编号在 [台账](INDEX.md) 占一行，在 `experiments/<编号>.md` 写问题、复现步骤、改动边界、对照结果、局限和退役条件。
- `audits/` 记录带日期和版本的基线。[首轮审计](audits/2026-12-20-baseline-audit.md) 解释了设计文档与本次代码的差异。
- [问题样本](badcases.jsonl) 每行一个对象。先给稳定的 `id`、类别、脱敏问题和可机检的 `expect`，再动代码。宋本编号按索引标题核对，医案按合并表的 `#seq` 核对。记录检索行为，不拿命中当作诊断结论。
- [对账流水](ab_ledger.jsonl) 每次运行追加一行摘要，保留失败和消融结果。避免记录凭据、患者身份与原始日志。

## 摘要与最新明细

[FIX-003](experiments/FIX-003.md) 已把第 1–21 行原位迁移为摘要，旧文档行号仍适用。每行按 UTF-8 编码计入换行，最大 3000 字节。版本与输入指纹用于关联实验，`local_switches` 记录本地开关，`baseline_55` 汇总基础题，`max_ms` 取全部组最大耗时，`metrics` 保留每组总数、两侧命中数、首条变化数和增减题数。`changed_ids` 是首条变化、其他逐题差分及增减题号的去重并集。D、H、S、G 分别按辨证、留出、严格口语和已知缺口的原顺序从 01 编号。F、ADV、BC 沿用各自原编号。

完整 `suites`、首条、前八、检查项和逐题名次每次原子替换到仓库根目录的 `runs/ab-latest-detail.json`，只保留最近一次，受现有 Git 忽略规则保护。需要独立复查时可指定 `--ledger runs/trial.jsonl --detail runs/trial-detail.json`。检查摘要与明细的时间、输入指纹及开关是否一致。历史逐题材料见对应阶段的 audits 记录。

## 离线复现

在仓库根目录执行。检索插件只在导入时安装，比较开关请使用独立进程。

```sh
NISHI_UPSTREAM_PURE=1 python3 scripts/nishi_retrieve.py '太阳穴胀痛，口苦，咽干，目眩。'
python3 scripts/nishi_retrieve.py --explain '太阳穴胀痛，口苦，咽干，目眩。'
./scripts/sync_upstream.sh --verify-only
python3 scripts/ab_compare_upstream.py
```

`NISHI_UPSTREAM_PURE=1` 在加载扩展前短路。两侧共用当前工作树语料和同一份上游函数，纯模式不切换分支、不撤销既有内容修复。默认启用本地增强。设 `NISHI_OPT_001=0` 关闭分桶和解释，`NISHI_OPT_002=0` 关闭避撞、医案过滤、降档和整条拼装。可把任一开关加在对账命令前，单独观察另一项。评测开关 `NISHI_OPT_003=0` 只影响本地离线评测器。

## 新增和退役

1. 先记基线与失败样本。不得按 holdout 结果改题或放松阈值。上游语料及评测集保持原样。
2. 在 `scripts/local_retrieve_ext.py` 接入独立开关，将词表放到 `data/local/`。若需调整技能正文，通过 `scripts/local_skill_patches.py` 语义锚点补丁接入幂等修复，再核对导航。禁止一次性手改正文。
3. 写回归和反例，检查三档、预留与轮取、针灸限源和跳转顺序。跑上述两道门禁，逐题复核首条变化，用单开关对照归因，更新实验和台账。
4. 同步后若纯模式也通过对应的失败样本，先关闭本地项重跑。核对上游实现、逐题命中、首条、延迟和边界条件。若已等价，移除重复挂接与专用数据，保留回归、编号和历史，状态改为 `UPSTREAMED` 并记录上游提交。临时停用标 `DISABLED` 并注明原因、恢复条件。仍在使用标 `ACTIVE`。

## Stage 2 和 Stage 3 的复现方法

| 设置 | 效果 |
|---|---|
| `NISHI_OPT_004=0` | 关闭字段 BM25、主治回填和条文双窗 |
| `NISHI_OPT_005=0` | 关闭本地组合口语规则 |
| `NISHI_OPT_006=0` | 关闭附加区微卡 |
| `NISHI_FIX_001=0` | 在 OPT-005 中单独移除饮水后仍渴的组合映射 |
| `NISHI_FIX_002=0` | 在 OPT-004 中关闭跨书同文消歧和单方分组计分 |
| `NISHI_FIX_003=0` | 复现原有入桶逻辑与部位切词，保留 OPT-002 的穴位意图保护。账本始终使用摘要格式 |
| `NISHI_UPSTREAM_PURE=1` | 导入前跳过整个检索扩展，不撤销工作树的技能文档补丁 |

OPT-007 是写入技能正文的幂等补丁。变基时只恢复已核对过的旧段，旧段被改写时中止并报告对应锚点。退役时对照上游新文本逐项核验，移除已吸收的替换，重新运行导航和完整性测试。动态检索开关不改写文档。

~~~sh
python3 scripts/check_local_aliases.py
python3 scripts/build_differential_cards.py --check
python3 scripts/eval_runner_local.py --judge
NISHI_OPT_006=0 python3 scripts/ab_compare_upstream.py
python3 scripts/ab_compare_upstream.py
~~~

微卡生成器只使用本地索引与合并医案表。上游语料变化时先复核[条号组合](../data/local/card_classic_sources.json)与[医案锚点](../data/local/card_case_sources.json)，再运行不带 `--check` 的生成器，审阅输出差异后执行两道门禁。维护脚本仅检查漂移，不静默覆盖已审核内容。

第 8 行起增加原评测集 14 个期望方的单独支持检查，合计 103 条输入。上游未定义 12 条缺口的金标，本地探针逐题要求目标词已展开且进入前八条文。最新明细另记仅文本命中的 `text_only`、微卡露出、医案行数和方剂提及索引行数。多种口径分别报告，不能相加当作统一正确率。离线盲评题按[对抗实验](experiments/OPT-005-adversarial.md)处理，盲评不发起模型调用。

## 直接证据门禁

第 16 行起每侧计时 121 次。只从最终上下文的讲义区按原顺序匹配完整可见的前八条片段，排除问题文本、微卡、医案和附加清单。题号、目标方与目标条号只在评测端使用。

- `formula_support` 要求 14 个指定方通过上游缺证检查，且讲义标题或展示正文中有完整方名。按最长名称优先匹配，避免加味方覆盖短方名。最新明细另列 `specified_clause` 统计指定的宋本条文，可在 `clause_ranks` 逐题查看。
- `adversarial_direct` 核验 10 道错误自诊和 8 道破例题的指定条文，来源、资源路径、索引原题及宋本条号必须一致。7 道超纲题只作拒答核查。两组 `ranks` 记录首次有效证据名次，缺失为 `null`。
- 默认和关微卡两轮均须通过。刻意关闭 FIX 做消融可能返回 1，保留失败项和同指纹全开结果。追溯单次差异可用 `--explain` 查看 `overlay`、`ranking`、槽位的 `via` 和 `rank_without`。
- [独立变体](../data/local/evidence_probes.jsonl)由 [test_local_evidence.py](../tests/test_local_evidence.py) 在关微卡状态下核验，单列记录，未改原题或扩充分母。
