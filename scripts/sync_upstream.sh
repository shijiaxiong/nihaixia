#!/usr/bin/env bash
# 一键同步上游最新代码、自动重打本地修复补丁并运行双层回归门禁。
#
# 用法：
#   ./scripts/sync_upstream.sh                # 拉取 upstream/main -> 变基当前维护分支 -> 自动修复 -> 全量校验
#   ./scripts/sync_upstream.sh --auto-theirs  # 文档及检索器冲突采用上游版本，再重打幂等修复和钩子
#   ./scripts/sync_upstream.sh --verify-only  # 不联网拉取，仅在本地执行幂等修复 + 全套双层回归校验

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

VERIFY_ONLY=0
AUTO_THEIRS=0
UPSTREAM_REMOTE="${UPSTREAM_REMOTE:-upstream}"
UPSTREAM_BRANCH="${UPSTREAM_BRANCH:-main}"
MAINT_BRANCH="${MAINT_BRANCH:-$(git rev-parse --abbrev-ref HEAD)}"

for arg in "$@"; do
  case "$arg" in
    --verify-only) VERIFY_ONLY=1 ;;
    --auto-theirs) AUTO_THEIRS=1 ;;
    -h|--help)
      sed -n '2,9p' "$0"
      exit 0
      ;;
    *)
      echo "未知参数: $arg" >&2
      exit 2
      ;;
  esac
done

run_verification_gates() {
  echo "==> [1/4] 执行幂等修复与统计/行号/死链同步 (apply_local_fixes.py)..."
  python3 scripts/apply_local_fixes.py
  python3 scripts/apply_local_fixes.py --check

  echo "==> [2/4] 运行离线内容完整性检查 (check_content_integrity.py)..."
  python3 scripts/check_content_integrity.py
  python3 scripts/build_differential_cards.py --check

  echo "==> [3/4] 运行工程治理单元测试 (unittest)..."
  python3 -m unittest discover -s tests -v

  echo "==> [4/4] 运行上游检索器自检与 5 套专项召回/考据回归..."
  python3 scripts/nishi_retrieve.py --selftest
  for suite in \
    scripts/test_differential.py \
    scripts/test_holdout.py \
    scripts/test_formula_coverage.py \
    scripts/test_source_discipline.py \
    scripts/test_oral_hints.py; do
    python3 "$suite" >/dev/null
    echo "    PASS: $suite"
  done
  echo "==> 全部校验与回归门禁通过！"
}

if [[ "$MAINT_BRANCH" == "$UPSTREAM_BRANCH" || "$(git branch --show-current)" == "$UPSTREAM_BRANCH" ]]; then
  echo "镜像分支只允许快进。请从维护分支运行，以免写入本地补丁。" >&2
  exit 1
fi

if [[ "$VERIFY_ONLY" -eq 1 ]]; then
  run_verification_gates
  exit 0
fi

if [[ -n "$(git status --porcelain)" ]]; then
  echo "错误：当前工作区存在未提交改动，请先 commit 或 stash 后再同步上游。" >&2
  exit 1
fi

if ! git remote get-url "$UPSTREAM_REMOTE" >/dev/null 2>&1; then
  echo "错误：未找到远端 '$UPSTREAM_REMOTE'。请确认已配置上游仓库地址。" >&2
  exit 1
fi

echo "==> 从 $UPSTREAM_REMOTE 拉取最新提交..."
git fetch "$UPSTREAM_REMOTE" "$UPSTREAM_BRANCH"

echo "==> 快进本地镜像分支 $UPSTREAM_BRANCH -> $UPSTREAM_REMOTE/$UPSTREAM_BRANCH..."
git checkout "$UPSTREAM_BRANCH"
git merge --ff-only "$UPSTREAM_REMOTE/$UPSTREAM_BRANCH"

if [[ "$MAINT_BRANCH" != "$UPSTREAM_BRANCH" ]]; then
  echo "==> 将维护分支 $MAINT_BRANCH 变基到最新 $UPSTREAM_BRANCH..."
  git checkout "$MAINT_BRANCH"
  if ! git rebase "$UPSTREAM_BRANCH"; then
    if [[ "$AUTO_THEIRS" -eq 1 ]]; then
      echo "==> 采用上游文档和检索器，变基完成后由 apply_local_fixes.py 恢复补丁和钩子..."
      while true; do
        if git diff --quiet --diff-filter=U; then
          echo "变基失败但没有可自动处理的冲突，请检查 Git 输出。" >&2
          exit 1
        fi
        while IFS= read -r -d '' f; do
          case "$f" in
            README*.md|README*.MD|index.html|SKILL.md|distilled_cases.md|cases/*.md|modules/*.md|release_notes/*.md|scripts/nishi_retrieve.py)
              # rebase 时 ours 是上游基底，theirs 是正在重放的本地提交。
              git checkout --ours -- "$f"
              git add -- "$f"
              ;;
            *)
              echo "存在核心脚本冲突需人工确认: $f" >&2
              exit 1
              ;;
          esac
        done < <(git diff --name-only --diff-filter=U -z)
        if GIT_EDITOR=true git rebase --continue; then
          break
        fi
      done
    else
      echo "变基存在冲突。可手工解决，或执行 git rebase --abort 后用 './scripts/sync_upstream.sh --auto-theirs' 自动接收上游文档并重打补丁。" >&2
      exit 1
    fi
  fi
fi

run_verification_gates

if [[ -n "$(git status --porcelain)" ]]; then
  echo "==> 检测到上游更新引发了需要自动对齐的统计/行号/死链修复，请复核 git diff 后提交："
  git status -s
else
  echo "==> 同步完成，工作区干净且所有回归测试全绿。"
fi

if git remote get-url origin >/dev/null 2>&1; then
  echo "提示：可将最新镜像与维护分支推送到你的 Fork："
  echo "  git push origin $UPSTREAM_BRANCH && git push --force-with-lease origin $MAINT_BRANCH"
else
  echo "提示：尚未配置个人 Fork 远端 origin，在 GitHub Fork 后可执行："
  echo "  git remote add origin git@github.com:<你的用户名>/nihaixia.git"
  echo "  git push -u origin $MAINT_BRANCH"
fi
