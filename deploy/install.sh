#!/bin/bash
# 打板系统 · 服务器一键安装 (华为云 / 腾讯云 / 阿里云 / 任何 Linux)
#
#   bash deploy/install.sh --port 5055            # 默认: 装依赖 + systemd 守护 + 开机自启
#   bash deploy/install.sh --port 80 --password xxx
#
# 做的事:
#   1) 装 python3 / pip / curl / tzdata, 时区强制 Asia/Shanghai (情绪/交易时段判断依赖它)
#   2) pip 装 flask (兼容 PEP668: 自动 --break-system-packages)
#   3) 写 /etc/systemd/system/banban.service (崩溃自启 Restart=always, 开机自启)
#   4) 打印登录地址 + 安全组/防火墙放行提示
#
# 说明: 本机不需要 Cloudflare 隧道 —— 云服务器有公网 IP, 直接 IP:端口 访问;
#       想用 80 端口就 --port 80 (需要 root, 本脚本本来就要 root)。
set -euo pipefail

PORT=5055
PASSWORD="${BANBAN_PASSWORD:-}"
DIR=""
SERVICE=banban
USER_NAME="${SUDO_USER:-root}"

while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    --password) PASSWORD="$2"; shift 2 ;;
    --dir) DIR="$2"; shift 2 ;;
    --user) USER_NAME="$2"; shift 2 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "未知参数: $1"; exit 2 ;;
  esac
done

[ "$(id -u)" = "0" ] || { echo "请用 root 运行: sudo bash deploy/install.sh"; exit 1; }
DIR="${DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
[ -f "$DIR/run_all.py" ] || { echo "❌ $DIR 里没有 run_all.py，请在项目目录内运行"; exit 1; }

say() { printf '%s\n' "$*"; }

# ---------- 1. 依赖 ----------
say "📦 安装系统依赖 ..."
if command -v apt-get >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq || true
  apt-get install -y -qq python3 python3-pip curl tzdata ca-certificates rsync >/dev/null
elif command -v yum >/dev/null 2>&1; then
  yum install -y -q python3 python3-pip curl tzdata rsync >/dev/null
elif command -v dnf >/dev/null 2>&1; then
  dnf install -y -q python3 python3-pip curl tzdata rsync >/dev/null
else
  say "⚠️ 未识别的包管理器，请自行确保 python3 / pip / curl 存在"
fi

python3 -V || { echo "❌ python3 不可用"; exit 1; }
command -v curl >/dev/null || { echo "❌ 缺 curl (行情兜底要用)"; exit 1; }

say "🐍 安装 Flask ..."
if ! python3 -c 'import flask' 2>/dev/null; then
  pip3 install -q flask 2>/dev/null || pip3 install -q --break-system-packages flask \
    || python3 -m pip install -q --break-system-packages flask
fi
python3 -c 'import flask' || { echo "❌ Flask 安装失败"; exit 1; }

# ---------- 2. 时区 ----------
say "🕒 时区 → Asia/Shanghai"
timedatectl set-timezone Asia/Shanghai 2>/dev/null || ln -sf /usr/share/zoneinfo/Asia/Shanghai /etc/localtime
date '+   现在: %F %T %Z'

# ---------- 3. 口令 ----------
if [ -z "$PASSWORD" ]; then
  if [ -f "$DIR/state/login.txt" ]; then
    PASSWORD="$(tr -d '\n' < "$DIR/state/login.txt")"
    say "🔐 沿用已有口令 (state/login.txt)"
  else
    PASSWORD="$(python3 -c 'import secrets;print(secrets.token_urlsafe(9))')"
    mkdir -p "$DIR/state"
    printf '%s\n' "$PASSWORD" > "$DIR/state/login.txt"
    chmod 600 "$DIR/state/login.txt"
    say "🔐 已生成新口令并写入 $DIR/state/login.txt"
  fi
fi

# ---------- 4. systemd ----------
say "⚙️ 写 systemd 服务 (/etc/systemd/system/$SERVICE.service) ..."
cat > "/etc/systemd/system/$SERVICE.service" <<EOF
[Unit]
Description=banban 打板决策系统 (live backend)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$USER_NAME
WorkingDirectory=$DIR
Environment=BANBAN_PORT=$PORT
Environment=BANBAN_PASSWORD=$PASSWORD
Environment=PYTHONUNBUFFERED=1
ExecStart=/usr/bin/python3 $DIR/server.py
Restart=always
RestartSec=5
StandardOutput=append:$DIR/logs/server.out
StandardError=append:$DIR/logs/server.err

[Install]
WantedBy=multi-user.target
EOF

mkdir -p "$DIR/logs"
chown -R "$USER_NAME" "$DIR/logs" "$DIR/state" 2>/dev/null || true
chown "$USER_NAME" "$DIR" 2>/dev/null || true

systemctl daemon-reload
systemctl enable "$SERVICE" >/dev/null 2>&1 || true
systemctl restart "$SERVICE"
say "✅ 已启动并设为开机自启"

# ---------- 5. 探活 + 地址 ----------
say "⏳ 等后端就绪 (首次要抓一轮全市场数据, 约 1~3 分钟) ..."
ok=0
for i in $(seq 1 90); do
  if curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then ok=1; break; fi
  sleep 2
done
IP="$(curl -fsS --max-time 5 https://ifconfig.me 2>/dev/null || true)"
[ -z "$IP" ] && IP="<你的公网IP>"

echo
if [ "$ok" = "1" ]; then
  say "✅ 后端已就绪"
else
  say "⚠️ 90 秒内未就绪 (可能还在抓数据/被限流)。看日志: journalctl -u $SERVICE -n 50 --no-pager"
fi
say ""
say "=============================================="
say "  登录地址:  http://$IP:$PORT/login?token=$PASSWORD"
say "  纯页面:    http://$IP:$PORT/"
say "  健康检查:  http://$IP:$PORT/health"
say "  口令:      $PASSWORD   (文件: $DIR/state/login.txt)"
say "=============================================="
say ""
say "⚠️ 还必须做一步: 在云控制台【安全组/防火墙】放行 TCP $PORT"
say "   · 华为云: 控制台 → 弹性云服务器 ECS → 安全组 → 入方向 添加 TCP:$PORT 0.0.0.0/0"
say "   · 本机防火墙: ufw allow $PORT/tcp  或  firewall-cmd --add-port=$PORT/tcp --permanent && firewall-cmd --reload"
say ""
say "常用命令:"
say "  systemctl status $SERVICE       # 看状态"
say "  journalctl -u $SERVICE -f       # 跟踪日志"
say "  systemctl restart $SERVICE      # 重启"
say "  改口令: vi $DIR/state/login.txt && systemctl restart $SERVICE"
