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

### 3. 本地 Agent 目录软链部署
使用符号链接代替复制目录，仓库同步后本地 Agent 即刻生效：
```bash
ln -sfn /Users/zyb/go/src/github/nihaixia ~/.codex/skills/nihaixia
```
