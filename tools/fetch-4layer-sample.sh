#!/usr/bin/env bash
# 取官方「用 AI 调 CLI 设计 PCB」教程的四层参考板（294 器件 / 4 层）。
#
#    bash tools/fetch-4layer-sample.sh
#
# 为什么不下进仓库：那份工程没有 LICENSE，vendoring 到本项目里许可不清。
# 这里只下载到 samples/（已 gitignore），并记录来源与大小；跑完可以随时删掉。
#
# 作用：它是目前唯一一块真实四层板样本，用来验证
#   1) 铜层数能从 LAYER_PHYS / POUR / LINE 推出来
#   2) 内层铜皮（Inner1=GND / Inner2=5V）能算进连通性
#   3) 换芯时晶振脚能按功能角色对上（OSC_IN/PD0 → PF0-OSCIN）
set -euo pipefail

DEST="${1:-samples/official-4layer}"
URL="https://codeload.github.com/easyeda/using-easyeda-cli-to-design-pcb-with-ai/tar.gz/refs/heads/main"

mkdir -p "$DEST"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "下载 $URL"
curl -fsSL --max-time 300 -o "$TMP/repo.tar.gz" "$URL"
tar xzf "$TMP/repo.tar.gz" -C "$TMP"
SRC="$(find "$TMP" -maxdepth 1 -type d -name 'using-easyeda-cli-*' | head -1)"
if [ -z "$SRC" ] || [ ! -d "$SRC/board/rev3-4layer" ]; then
  echo "包里没找到 board/rev3-4layer" >&2
  exit 1
fi

rm -rf "$DEST/board"
mkdir -p "$DEST/board"
cp -r "$SRC/board/rev3-4layer" "$DEST/board/"

echo "已就位：$DEST/board/rev3-4layer"
du -sh "$DEST/board/rev3-4layer" 2>/dev/null || true
echo "验证： python -m src.verify.connectivity \"$DEST/board/rev3-4layer\""
