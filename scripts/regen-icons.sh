#!/usr/bin/env bash
# 重新生成站点图标（R2-D2 这一套的固定参数，改图时替换 assets/icon-source.jpg 再跑本脚本）
#
# 参数含义见 scripts/make-icons.py 顶部的说明；这套值是 2026-11-29 逐版调出来的：
#   --crop      源图 1329×1689，取满宽顶部方形（头+身+上段腿），32px 下最认得出
#   --key-white 卡通主体有闭合黑描边，四角泛洪去白底不会吃掉白色机身
#   --gradient  站点品牌蓝渐变做底（maskable 需要满幅底）
#   --pad 0.07  常规图标留白；maskable 由脚本固定 0.14
#   --shift-y   半身裁切会让构图偏下，上移 2%
#   --favicon-crop  标签页 16/32px 用「头+肩」特写（全身图在 16px 下糊成方块）
set -euo pipefail
cd "$(dirname "$0")/.."
PY="$(command -v python3)"
[ -x /root/.hermes/hermes-agent/venv/bin/python ] && PY=/root/.hermes/hermes-agent/venv/bin/python
"$PY" scripts/make-icons.py assets/icon-source.jpg \
  --crop 8,5,1323,1320 \
  --key-white \
  --gradient "#3498db,#2c3e50" \
  --pad 0.07 \
  --shift-y -0.02 \
  --favicon-crop 300,5,1030,735 \
  --display browser
echo "图标已更新；记得 npm run build 验证。"
