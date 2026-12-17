#!/bin/bash
# EchoRead（回声阅读）—— 本地启动（用法和 bpl_series 一样，一律 bash start.sh）
#
#   bash start.sh                默认 8793 端口，自动开浏览器
#   PORT=9000 bash start.sh      换端口（bash start.sh 9000 也行）
#   NO_OPEN=1 bash start.sh      不自动开浏览器
#   LAN=1 bash start.sh          顺便给同一个 Wi-Fi 下的手机 / pad 用
#   PY=python3.12 bash start.sh  指定解释器
#
# 为什么不直接双击 index.html：浏览器在 file:// 下会拦掉 fetch 数据请求，
# 页面会白屏。这个 App 必须经 http 跑，所以统一走这个脚本。

set -e
cd "$(dirname "$0")" || exit 1

PY=${PY:-python3}
PORT=${PORT:-${1:-8793}}

if [ ! -f index.html ]; then
  echo "找不到 index.html，目录不对：$(pwd)"
  exit 1
fi
if [ ! -f serve.py ]; then
  echo "找不到 serve.py"
  exit 1
fi
if ! "$PY" -c "import sys; sys.exit(0 if sys.version_info >= (3, 7) else 1)"; then
  echo "需要 Python 3.7 以上，当前：$("$PY" -V 2>&1)"
  exit 1
fi

echo "==> 杀掉旧进程 port=$PORT"
lsof -ti "tcp:$PORT" 2>/dev/null | xargs kill -9 2>/dev/null || true
sleep 0.5

echo "==> 启动本地服务"
"$PY" serve.py "$PORT" . &
SERVER_PID=$!
trap 'kill $SERVER_PID 2>/dev/null' INT TERM EXIT

# 等服务真的起来（最多 3 秒），别让浏览器撞上“连接被拒”
for _ in $(seq 1 15); do
  if curl -s -o /dev/null "http://localhost:$PORT/index.html" 2>/dev/null; then
    break
  fi
  sleep 0.2
done

if [ "${LAN:-0}" = "1" ]; then
  echo ""
  echo "  手机 / pad：连在同一个 Wi-Fi 下，用上面那个局域网地址打开。"
  echo "  第一次可能会弹「是否允许 Python 接受传入连接」，点允许。"
fi

if [ "${NO_OPEN:-0}" != "1" ]; then
  open "http://localhost:$PORT" 2>/dev/null || echo "    自动打开失败，请手动访问 http://localhost:$PORT"
fi

echo ""
echo "  服务运行中：http://localhost:$PORT"
echo "  停止：Ctrl+C（或直接关掉这个终端）"
echo ""

wait $SERVER_PID
