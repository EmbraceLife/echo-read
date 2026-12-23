#!/bin/bash
# 把视频（mp4 等 ffmpeg 能读的格式）抽出成 mp3；原文件原样保留，不删不改。
#
# 用法：
#   bash tools/mp4_to_mp3.sh 视频.mp4                 # 同目录出同名 .mp3
#   bash tools/mp4_to_mp3.sh 视频.mp4 ch01.mp3         # 指定输出路径
#   bash tools/mp4_to_mp3.sh a.mp4 b.mp4 ...           # 批量，逐个出同名 mp3
#
# 网站章节音频约定：audio/<来源>/<书>/chNN.mp3，把第二个参数指到这个名字即可。

set -euo pipefail

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "! 没找到 ffmpeg，先装：brew install ffmpeg" >&2
  exit 1
fi

convert_one() {
  local src="$1"
  local out="${2:-}"

  if [ ! -f "$src" ]; then
    echo "! 找不到文件：$src" >&2
    return 1
  fi
  if [ -z "$out" ]; then
    out="${src%.*}.mp3"
  fi

  echo "→ $src  →  $out"
  # -vn 不要视频流；libmp3lame VBR q5（约 130–175 kbps）；44.1k 立体声
  ffmpeg -y -i "$src" \
    -vn -acodec libmp3lame -qscale:a 5 -ar 44100 -ac 2 \
    "$out"
}

if [ "$#" -lt 1 ]; then
  echo "用法：bash tools/mp4_to_mp3.sh <视频.mp4> [输出.mp3]（可传多个视频）" >&2
  exit 1
fi

if [ "$#" -eq 2 ]; then
  convert_one "$1" "$2"
else
  for f in "$@"; do
    convert_one "$f"
  done
fi
