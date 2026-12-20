# 本地增强维护与上游同步指南

本仓库采用**“双远端 + 纯镜像 `main` + 幂等补丁脚本”**架构，确保既能随时快进吸收上游 `jangviktor-web/nihaixia` 的最新语料与检索升级，又能无冲突地维护本地轻量入口、离线契约测试与资料缺陷修复。

## 一、远端与分支职责

| 名称 | 角色 | 规则 |
| :--- | :--- | :--- |
| `upstream` | 原作者只读远端（`jangviktor-web/nihaixia`） | Push 已被设为 `DISABLE`，防误推 |
| `origin` | 你的个人 GitHub Fork 远端 | Fork 后通过 `git remote add origin <你的Fork地址>` 绑定 |
| `main` | 纯上游镜像分支 | 永远不写本地提交，仅 `ff-only` 同步 `upstream/main` |
| `codex/skill-integrity` | 本地主力维护与运行分支 | 变基在 `main` 之上，承载轻量入口、幂等修复与双层单测 |
| `fix/*` | 向上游回馈纯 Bug 修复的临时分支 | 从 `main` 切出提 PR，上游合并后本地自动少背该补丁 |

## 二、日常操作命令

### 1. 同步上游最新代码并自动重打修复
```bash
# 常规同步（拉取 upstream/main -> 变基维护分支 -> 自动修复 -> 跑全套测试）
./scripts/sync_upstream.sh

# 若上游大改了 README / SKILL.md 引发文本冲突，一键接收上游文档并自动重打本地修复：
./scripts/sync_upstream.sh --auto-theirs
```

### 2. 仅在本地执行修复与双层校验（无需联网）
```bash
./scripts/sync_upstream.sh --verify-only
```

该门禁串联了以下检查：
- `python3 scripts/apply_local_fixes.py`：自动同步版本号与统计计数、清理缺失图片与 `LICENSE` 死链、校准 `SKILL.md` 中 `G`/`G2`/`G2b` 共 95 处篇目导航物理行号、替换残留行号引用、清除医案表中的 OCR 乱码控制字符。
- `python3 scripts/check_content_integrity.py` + `unittest`：校验清单契约、本地链接、连续编号、导航表行号零偏移、编码零乱码。
- `python3 scripts/nishi_retrieve.py --selftest` 及 `scripts/test_*.py`：确保上游 14 项检索器自检与 5 套召回/剂量/考据回归 100% 通过。

### 3. 本地检索扩展与离线对账

检索器只保留由 `apply_local_fixes.py` 注入的 8 行钩子。变基时 `--auto-theirs` 对检索器和列明的文档选择上游基底（Git rebase 的 `--ours`），再由校验流程恢复钩子。复核自动修复产生的工作树差异后再提交。若主入口变动或哨兵残缺，先核对上游实现。

`NISHI_UPSTREAM_PURE=1` 跳过扩展。改动检索时，先运行离线校验，再执行 `python3 scripts/ab_compare_upstream.py`。该命令核对 55 题净命中、口语严格题、14 道方名支持、18 道前八直接召回及单次延迟。研究账本只追加摘要，完整明细覆盖写到已忽略的 `runs/ab-latest-detail.json`。另用 `NISHI_OPT_006=0` 复跑可确认直接证据不依赖附加区微卡。开关、失败样本和退役流程见[本地研究记录](local_research/README.md)。

### 4. 本地 Agent 目录软链部署
使用符号链接代替复制目录，仓库同步后本地 Agent 即刻生效：
```bash
ln -sfn /Users/zyb/go/src/github/nihaixia ~/.codex/skills/nihaixia
```

### 5. 本地检索资料与问答协议

- 组合口语规则和微卡只读本地增量数据。用 `python3 scripts/check_local_aliases.py` 核对来源和 55 题逐项反事实。微卡由 `python3 scripts/build_differential_cards.py` 生成，常规门禁执行 `--check`，发现原文或输出漂移时先核实条号、医案与引文。
- 技能正文由 `scripts/local_skill_patches.py` 通过 `apply_local_fixes.py` 按锚点恢复。补丁区原文改变时先审阅语义差异，保留原有限制，再更新该段及测试。修复入口会重新校准 95 处模块导航。
- `python3 scripts/eval_runner_local.py --judge` 只打印匿名对抗题，带 `--answers DIR` 时读取本地匿名 JSON 复评。判据和样本限制见[研究台账](local_research/INDEX.md)。
