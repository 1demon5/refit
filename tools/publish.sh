#!/usr/bin/env bash
# 把仓库里的产物一次性同步到 GitHub Pages 工作区。
#
# 为什么要有这个脚本：以前是手敲三行 cp，漏一行线上就比仓库旧 —— 而线上旧了
# 没人会知道（页面照样打开、数字照样有，只是不是这次的）。这里把「导出 → 校验 →
# 同步」串起来，任何一步不对就停，不把半份产物推上去。
#
# 用法：
#   bash tools/publish.sh                # 导出 + 同步（默认同步到 /d/refit-gh）
#   bash tools/publish.sh /path/to/gh    # 换一个 Pages 工作区
#   bash tools/publish.sh --no-export    # 跳过导出，只做同步（产物已经在 build/ 里）
#   bash tools/publish.sh --commit "msg" # 同步后顺带在 Pages 仓库提交（不 push）
#
# 故意不做 git push：网络不稳时 push 会连挂（本机代理常 TLS EOF），
# 而「同步」和「推上去」是两件不同的事，不该绑在一个命令里。

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GH="${GH_DIR:-/d/refit-gh}"
DO_EXPORT=1
COMMIT_MSG=""

while [ $# -gt 0 ]; do
  case "$1" in
    --no-export) DO_EXPORT=0; shift ;;
    --commit)    COMMIT_MSG="${2:-}"; shift 2 ;;
    -*)          echo "不认识的参数：$1" >&2; exit 2 ;;
    *)           GH="$1"; shift ;;
  esac
done

PY="${PYTHON:-python}"
OUT="$ROOT/build/static-site"
FAIL=0
say()  { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
bad()  { printf '  \033[31m✗\033[0m %s\n' "$*"; FAIL=1; }

say "1/4　导出静态站"
if [ "$DO_EXPORT" = "1" ]; then
  ( cd "$ROOT" && "$PY" tools/export-static.py --out "$OUT" 2>&1 | tail -4 )
  [ "${PIPESTATUS[0]}" = "0" ] || bad "导出失败"
else
  ok "跳过（用现有 build/static-site）"
fi

say "2/4　校验产物（不合格就不往下走）"
[ -f "$OUT/index.html" ] || bad "缺 index.html"
[ -f "$OUT/stats.json" ] || bad "缺 stats.json —— 展示页数字会显示「—」"

# 用例数与体检明细：这两样最容易「导出成功了但内容是旧的」
n_cases=$(ls "$OUT/run"/*.json 2>/dev/null | wc -l | tr -d ' ')
[ "$n_cases" -ge 20 ] && ok "用例 $n_cases 个" || bad "用例只有 $n_cases 个"

if "$PY" - "$OUT" <<'PY' 2>/dev/null
import json, sys, pathlib
out = pathlib.Path(sys.argv[1])
d = json.loads((out / "stats.json").read_text(encoding="utf-8"))
# 判项失败数不为 0 就别上线 —— 页面上会写「48+2 / 0」，那是拿错误当卖点
assert d["criteria"]["failed"] == 0, f"判项失败 {d['criteria']['failed']} 个"
assert d["tests"]["count"] > 100, "单测数可疑"
print(f"  统计　判项 {d['criteria']['judged']}+{d['criteria']['unjudged']}　"
      f"单测 {d['tests']['count']}　验收 {d['acceptance']['pass']}/{d['acceptance']['total']}")
PY
then :; else bad "stats.json 内容不合格"; fi

if grep -q "guard wrap" "$OUT/index.html"; then ok "体检明细样式在"; else bad "index.html 缺 guard wrap"; fi

say "3/4　同步到 $GH"
if [ ! -d "$GH" ]; then
  bad "目标目录不存在：$GH （Pages 仓库还没 clone？）"
else
  # 同步失败必须计数：以前写成 `rm && cp && ok`，cp 挂了只少打一行 ✓，
  # FAIL 还是 0，脚本照样往下 commit —— 线上就停在上一版而且看不出来（实测：磁盘满时 app/ 没换成）。
  if rm -rf "$GH/app" && cp -r "$OUT" "$GH/app"; then
    ok "app/（$n_cases 个用例）"
  else
    bad "同步 app/ 失败（磁盘满 / 权限）—— 不能提交"
  fi
  if cp "$ROOT/site/index.html" "$GH/index.html"; then ok "index.html"; else bad "同步 index.html 失败"; fi
  if cp "$OUT/stats.json" "$GH/stats.json"; then ok "stats.json"; else bad "同步 stats.json 失败"; fi
fi

say "4/4　同步结果"
if [ "$FAIL" != "0" ]; then
  bad "有步骤没过，别提交"
  exit 1
fi
# .git 可能是目录（普通 clone），也可能是文件（worktree 的 gitdir 指针）—— 用 -e 都认
if [ -e "$GH/.git" ]; then
  changed=$(cd "$GH" && git status --short | wc -l | tr -d ' ')
  echo "  待提交变更：$changed 个文件"
  if [ -n "$COMMIT_MSG" ]; then
    ( cd "$GH" && git add -A && git commit -q -m "$COMMIT_MSG" && git log --oneline -1 ) \
      && ok "已提交（未 push：cd $GH && git -c http.version=HTTP/1.1 push origin gh-pages）"
  else
    echo "  提交：cd \"$GH\" && git add -A && git commit -m \"app: 重新导出\""
  fi
  echo "  推送：cd \"$GH\" && git -c http.version=HTTP/1.1 push origin gh-pages"
else
  echo "  $GH 不是 git 仓库，只做了文件同步"
fi
echo
