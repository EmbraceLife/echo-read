#!/bin/bash
# EchoRead（回声阅读）—— 本地启动（用法和 bpl_series 一样，一律 bash start.sh）
#
#   bash start.sh                默认 8793 端口，自动开浏览器
#   PORT=9000 bash start.sh      换端口（bash start.sh 9000 也行）
#   NO_OPEN=1 bash start.sh      不自动开浏览器
#   LAN=1 bash start.sh          顺便给同一个 Wi-Fi 下的手机 / pad 用
#   PY=python3.12 bash start.sh  指定解释器
#   NO_SYNC=1 bash start.sh      跳过「同步公开仓库 + 提交 + 推送」这一步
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

# ---------- 顺手把公开仓库同步、提交、推送 ----------
# 只在 ground truth 里做：目录里必须有 sync_public.sh，而且自己不能就是公开目录。
# 任何一步失败都只警告、不拦启动——离线、没网、GitHub 挂了，也照样能听书。
sync_public_quiet() {
  local pub="${PUBLIC:-$HOME/Desktop/echo_read_public}"
  [ "${NO_SYNC:-0}" = "1" ] && return 0
  [ -f sync_public.sh ] || return 0
  [ -d "$pub" ] || return 0
  [ "$(cd "$pub" 2>/dev/null && pwd -P)" = "$(pwd -P)" ] && return 0

  echo "==> 同步公开仓库：$pub"
  if ! bash sync_public.sh >/dev/null 2>&1; then
    echo "    ! 同步失败，先不管，继续启动"
    return 0
  fi

  [ -d "$pub/.git" ] || return 0

  # 有改动就本地提交；没有改动但上次推送失败（本地领先远端）也要接着推
  local dirty ahead
  dirty="$(git -C "$pub" status --porcelain 2>/dev/null)"
  if [ -n "$dirty" ]; then
    git -C "$pub" add -A >/dev/null 2>&1 || true
    if git -C "$pub" commit -q -m "sync: $(date '+%Y-%m-%d %H:%M')" >/dev/null 2>&1; then
      echo "    已提交：$(git -C "$pub" log -1 --format='%h %s')"
    else
      echo "    ! 提交失败，跳过推送"
      return 0
    fi
  fi

  ahead="$(git -C "$pub" rev-list --count origin/main..HEAD 2>/dev/null || echo 0)"
  if [ "${ahead:-0}" = "0" ]; then
    [ -z "$dirty" ] && echo "    公开仓库没有变化"
    return 0
  fi

  # 推送放后台：启动不用等网络，慢一点也没关系
  # SSH 到 GitHub 握手要 7 秒上下，8 秒的墙会时不时正好卡住，所以放宽到 20 秒，
  # 失败一次再补一次（大多数超时是网络打了个嗝，重试就过去了）。
  SSH_OPTS="ssh -o BatchMode=yes -o ConnectTimeout=20 -o ServerAliveInterval=10 -o ServerAliveCountMax=3 -o ControlMaster=auto -o ControlPath=$HOME/.ssh/cm-%C -o ControlPersist=600"
  ( GIT_SSH_COMMAND="$SSH_OPTS" git -C "$pub" push -q origin HEAD >/tmp/echo-read-push.log 2>&1 \
    || { sleep 4; GIT_SSH_COMMAND="$SSH_OPTS" git -C "$pub" push -q origin HEAD >>/tmp/echo-read-push.log 2>&1; } \
    && echo "    已推送 GitHub（$ahead 个提交）" \
    || echo "    ! 推送没成功（离线？），本地已提交，下次 bash start.sh 自动补推" ) &
}
sync_public_quiet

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
