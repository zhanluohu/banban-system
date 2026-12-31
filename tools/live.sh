#!/bin/bash
# 打板系统 · 本机实时后端 + 免费隧道（家里电脑 7×24 方案）
#
# 干什么: 起 Flask 后端(实时数据) + Cloudflare 免费隧道(公网 https 地址),
#         两者崩溃自动拉起; 输出一条"静态站接实时"的网址, 手机存书签即可用。
#
# 用法:
#   bash tools/live.sh up            # 后台启动 (后端 + 隧道), 打印可用网址
#   bash tools/live.sh down          # 全部停止
#   bash tools/live.sh status        # 看状态 + 隧道地址 + 健康检查
#   bash tools/live.sh url           # 只打印"静态站 + ?api=&token=" 的网址
#   bash tools/live.sh logs          # tail 两个日志
#   bash tools/live.sh run           # 前台守护模式 (给 launchd/systemd 用)
#   bash tools/live.sh install-autostart   # 开机自启 (macOS launchd / Linux systemd --user)
#   bash tools/live.sh uninstall-autostart
#
# 环境变量:
#   BANBAN_PASSWORD  登录口令 (不给就读 state/login.txt; 都没有则服务端自动生成并落盘)
#   BANBAN_PORT      后端端口 (默认 5055)
#   STATIC_BASE      静态站地址 (默认当前 Trae 站点; 用别的静态托管就改这里)
#   NO_TUNNEL=1      只起后端不建隧道 (局域网内用 http://<内网IP>:5055 访问)
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
LIVE_DIR="$ROOT/.live"
LOG_FLASK="$LIVE_DIR/flask.log"
LOG_TUNNEL="$LIVE_DIR/tunnel.log"
PID_FILE="$LIVE_DIR/live.pid"
TUNNEL_URL_FILE="$LIVE_DIR/tunnel_url.txt"

PORT="${BANBAN_PORT:-5055}"
STATIC_BASE="${STATIC_BASE:-https://37nnich32djjngil31j.traesite.cn}"
mkdir -p "$LIVE_DIR"

say() { printf '%s\n' "$*"; }
die() { printf '❌ %s\n' "$*" >&2; exit 1; }

token() {
  if [ -n "${BANBAN_PASSWORD:-}" ]; then printf '%s' "$BANBAN_PASSWORD"; return; fi
  if [ -f "$ROOT/state/login.txt" ]; then tr -d '\n' < "$ROOT/state/login.txt"; return; fi
  printf ''
}

tunnel_url() {
  [ -f "$TUNNEL_URL_FILE" ] && tr -d '\n' < "$TUNNEL_URL_FILE" || true
}

print_url() {
  local base url tk
  url="$(tunnel_url)"; tk="$(token)"
  if [ -z "$url" ]; then say "（还没有隧道地址：先 bash tools/live.sh up，或 NO_TUNNEL=1 用局域网）"; return 1; fi
  if [ -z "$tk" ]; then say "⚠️ 没有口令：先设置 BANBAN_PASSWORD 或运行一次后端生成 state/login.txt"; return 1; fi
  if [ "$STATIC_BASE" = "-" ]; then
    say "后端直连:  $url/login?token=$tk"
  else
    say "静态站:    $STATIC_BASE/?api=$url&token=$tk"
    say "后端直连:  $url/login?token=$tk   (手机存这条也能用)"
  fi
}

ensure_cloudflared() {
  command -v cloudflared >/dev/null 2>&1 && return 0
  local bin="$HOME/.local/bin/cloudflared"
  if [ -x "$bin" ]; then PATH="$HOME/.local/bin:$PATH"; export PATH; return 0; fi
  say "📦 未找到 cloudflared，尝试下载到 $bin ..."
  mkdir -p "$HOME/.local/bin"
  local os arch url
  os="$(uname -s)"; arch="$(uname -m)"
  case "$os" in
    Darwin)
      if [ "$arch" = "arm64" ]; then
        url="https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-darwin-arm64.tgz"
      else
        url="https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-darwin-amd64.tgz"
      fi
      curl -fsSL "$url" -o "$LIVE_DIR/cf.tgz" && tar -xzf "$LIVE_DIR/cf.tgz" -C "$HOME/.local/bin" || true
      ;;
    *)
      case "$arch" in
        aarch64|arm64) url="https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-arm64" ;;
        *)             url="https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64" ;;
      esac
      curl -fsSL "$url" -o "$bin" || true
      chmod +x "$bin" 2>/dev/null || true
      ;;
  esac
  export PATH="$HOME/.local/bin:$PATH"
  command -v cloudflared >/dev/null 2>&1 || {
    say "⚠️ cloudflared 安装失败（网络被墙?）。两个办法："
    say "   1) 手动装: https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/"
    say "   2) 只跑后端用局域网: NO_TUNNEL=1 bash tools/live.sh up"
    return 1
  }
}

# 前台守护: 两个子进程 + 崩了 3 秒后重启（launchd/systemd 也直接跑这个）
run_foreground() {
  local child_flask child_tunnel
  cleanup() {
    [ -n "${child_flask:-}" ] && kill "$child_flask" 2>/dev/null || true
    [ -n "${child_tunnel:-}" ] && kill "$child_tunnel" 2>/dev/null || true
    exit 0
  }
  trap cleanup INT TERM
  say $$ > "$PID_FILE"

  python3 -c 'import flask' 2>/dev/null || pip3 install -q flask || die "Flask 安装失败"

  ( while :; do
      say "--- $(date '+%F %T') flask start ---" >> "$LOG_FLASK"
      python3 server.py >> "$LOG_FLASK" 2>&1
      say "--- $(date '+%F %T') flask exit($?), 3s 后重启 ---" >> "$LOG_FLASK"
      sleep 3
    done ) &
  child_flask=$!

  if [ "${NO_TUNNEL:-0}" = "1" ]; then
    say "🚫 NO_TUNNEL=1 → 只起后端，局域网用 http://<内网IP>:$PORT"
    wait "$child_flask"
    return
  fi

  if ensure_cloudflared; then
    ( while :; do
        say "--- $(date '+%F %T') tunnel start ---" >> "$LOG_TUNNEL"
        cloudflared tunnel --url "http://127.0.0.1:$PORT" --no-autoupdate >> "$LOG_TUNNEL" 2>&1
        say "--- $(date '+%F %T') tunnel exit($?), 5s 后重启 ---" >> "$LOG_TUNNEL"
        sleep 5
      done ) &
    child_tunnel=$!
  fi
  wait
}

cmd_up() {
  if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE" 2>/dev/null)" 2>/dev/null; then
    say "✅ 已在运行 (PID $(cat "$PID_FILE"))"; print_url; return 0
  fi
  : > "$LOG_FLASK"; : > "$LOG_TUNNEL"; rm -f "$TUNNEL_URL_FILE"
  BANBAN_PORT="$PORT" nohup bash "$0" run > "$LIVE_DIR/supervisor.log" 2>&1 &
  say "🚀 启动中 (PID $!) ... 等后端就绪"
  local i=0
  while [ $i -lt 40 ]; do
    if curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then break; fi
    sleep 1; i=$((i+1))
  done
  curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1 \
    && say "✅ 后端就绪 http://127.0.0.1:$PORT" \
    || say "⚠️ 后端 40s 未就绪，看日志: bash tools/live.sh logs"

  [ "${NO_TUNNEL:-0}" = "1" ] && { say "（NO_TUNNEL=1，不建隧道）"; return 0; }

  say "⏳ 等隧道地址 ..."
  i=0
  while [ $i -lt 45 ]; do
    local u
    u="$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$LOG_TUNNEL" 2>/dev/null | head -1)"
    if [ -n "$u" ]; then printf '%s' "$u" > "$TUNNEL_URL_FILE"; break; fi
    sleep 1; i=$((i+1))
  done
  echo
  print_url || true
  echo
  say "📄 日志: $LOG_FLASK | $LOG_TUNNEL"
}

cmd_down() {
  local pid
  pid="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
    sleep 1
  fi
  pkill -f "cloudflared tunnel --url http://127.0.0.1:$PORT" 2>/dev/null || true
  pkill -f "python3 server.py" 2>/dev/null || true
  rm -f "$PID_FILE"
  say "🛑 已停止"
}

cmd_status() {
  local pid ok="❌ 未运行"
  pid="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then ok="✅ 运行中 (PID $pid)"; fi
  say "守护进程: $ok"
  if curl -fsS "http://127.0.0.1:$PORT/health" 2>/dev/null; then echo; else say "后端: ❌ 不可达"; fi
  local u; u="$(tunnel_url)"
  say "隧道地址: ${u:-（无）}"
  print_url || true
}

cmd_logs() { tail -n 40 "$LOG_FLASK" "$LOG_TUNNEL" 2>/dev/null; }

PLIST="$HOME/Library/LaunchAgents/com.banban.live.plist"
UNIT_DIR="$HOME/.config/systemd/user"
UNIT="$UNIT_DIR/banban-live.service"

cmd_install_autostart() {
  if [ "$(uname -s)" = "Darwin" ]; then
    mkdir -p "$(dirname "$PLIST")"
    cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.banban.live</string>
  <key>ProgramArguments</key><array>
    <string>/bin/bash</string><string>$ROOT/tools/live.sh</string><string>run</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$LIVE_DIR/supervisor.log</string>
  <key>StandardErrorPath</key><string>$LIVE_DIR/supervisor.log</string>
</dict></plist>
EOF
    launchctl unload "$PLIST" 2>/dev/null || true
    launchctl load "$PLIST" && say "✅ 已装开机自启 (launchd): $PLIST"
  else
    mkdir -p "$UNIT_DIR"
    cat > "$UNIT" <<EOF
[Unit]
Description=banban live backend + tunnel
After=network-online.target

[Service]
Type=simple
WorkingDirectory=$ROOT
ExecStart=/bin/bash $ROOT/tools/live.sh run
Restart=always
RestartSec=5
Environment=NO_TUNNEL=${NO_TUNNEL:-0}

[Install]
WantedBy=default.target
EOF
    systemctl --user daemon-reload
    systemctl --user enable --now banban-live.service
    say "✅ 已装开机自启 (systemd --user)。注意: 需要 loginctl enable-linger \$USER 才能在未登录时也跑"
  fi
}

cmd_uninstall_autostart() {
  if [ "$(uname -s)" = "Darwin" ]; then
    launchctl unload "$PLIST" 2>/dev/null || true
    rm -f "$PLIST" && say "✅ 已移除 launchd"
  else
    systemctl --user disable --now banban-live.service 2>/dev/null || true
    rm -f "$UNIT" && say "✅ 已移除 systemd unit"
  fi
}

case "${1:-up}" in
  up)                  cmd_up ;;
  down)                cmd_down ;;
  status)              cmd_status ;;
  url)                 print_url ;;
  logs)                cmd_logs ;;
  run)                 run_foreground ;;
  install-autostart)   cmd_install_autostart ;;
  uninstall-autostart) cmd_uninstall_autostart ;;
  *) say "用法: bash tools/live.sh {up|down|status|url|logs|run|install-autostart|uninstall-autostart}"; exit 2 ;;
esac
