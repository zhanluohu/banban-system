#!/bin/bash
# Flask 后端 nohup 启动脚本
# 用法: bash start_flask.sh
# 日志: flask.log | PID: flask.pid | 停止: kill $(cat flask.pid)
# 验证: curl http://localhost:5055/api/dashboard 2>/dev/null | grep -q '"phase"'

set -e
cd "$(dirname "$0")"

# 依赖检查: Flask 没装就自动装 (lessons #55, 环境换了不崩)
if ! python3 -c "import flask" 2>/dev/null; then
    echo "📦 Flask 未安装, 自动安装中..."
    pip3 install flask 2>&1 | tail -2
fi

# 停旧进程
if [ -f flask.pid ] && kill -0 "$(cat flask.pid)" 2>/dev/null; then
    echo "🛑 停旧 Flask PID=$(cat flask.pid)"
    kill "$(cat flask.pid)" 2>/dev/null || true
    sleep 1
fi

# 起新进程
nohup python3 server.py > flask.log 2>&1 &
echo $! > flask.pid
sleep 3

# 健康检查
if curl -s http://localhost:5055/api/dashboard 2>/dev/null | grep -q '"phase"'; then
    echo "✅ Flask v3.3 启动成功 PID=$(cat flask.pid) port=5055"
else
    echo "❌ Flask 启动失败, 看 flask.log:" && tail -10 flask.log
    exit 1
fi
