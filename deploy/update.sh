#!/bin/bash
# 更新已部署的打板系统（服务器上运行）
#
#   bash deploy/update.sh --git                 # 从 GitHub 拉最新 main 并重启
#   bash deploy/update.sh --file /tmp/u.tgz     # 用上传的更新包覆盖代码并重启
#   bash deploy/update.sh --dir /tmp/newcode    # 用某个目录覆盖代码并重启
#
# 安全约定:
#   · 只覆盖代码; state/ (口令/持仓/成交) / history/ / logs/ 一律不动
#   · 覆盖前自动备份到 /tmp/banban-backup-<时间>.tgz, 失败可回滚
#   · 不覆盖 run_all_result.json (服务器自己会重算, 用旧的会显示过期数据)
#   · 重启后探活 /health, 失败会把备份路径打出来
set -euo pipefail

MODE=""
SRC=""
BRANCH="main"
PORT=""
NO_RESTART=0
SERVICE=banban
REPO="${BANBAN_REPO:-https://github.com/zhanluohu/banban-system.git}"

while [ $# -gt 0 ]; do
  case "$1" in
    --git) MODE=git; shift ;;
    --file) MODE=file; SRC="$2"; shift 2 ;;
    --dir) MODE=dir; SRC="$2"; shift 2 ;;
    --branch) BRANCH="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --service) SERVICE="$2"; shift 2 ;;
    --no-restart) NO_RESTART=1; shift ;;
    -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
    *) echo "未知参数: $1"; exit 2 ;;
  esac
done

[ -n "$MODE" ] || { echo "用法: bash deploy/update.sh --git | --file <tgz> | --dir <目录>"; exit 2; }
DIR="$(cd "$(dirname "$0")/.." && pwd)"
[ -f "$DIR/run_all.py" ] || { echo "❌ $DIR 不是项目目录"; exit 1; }
say() { printf '%s\n' "$*"; }

# 端口: 参数 > systemd 里的环境变量 > 5055
if [ -z "$PORT" ] && command -v systemctl >/dev/null 2>&1; then
  PORT="$(systemctl show -p Environment "$SERVICE" 2>/dev/null | tr ' ' '\n' \
          | sed -n 's/^BANBAN_PORT=//p' | head -1 || true)"
fi
PORT="${PORT:-5055}"

TS="$(date +%Y%m%d-%H%M%S)"
BK="/tmp/banban-backup-$TS.tgz"
say "💾 备份 state/ history/ → $BK"
tar czf "$BK" -C "$DIR" state history 2>/dev/null || tar czf "$BK" -C "$DIR" history
say "   大小 $(du -h "$BK" | cut -f1)"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

case "$MODE" in
  git)
    say "⬇️ 拉取 $REPO ($BRANCH) ..."
    git clone -q --depth 1 -b "$BRANCH" "$REPO" "$TMP/src" || {
      say "❌ clone 失败 (仓库私有? 用 --file 传包)"; exit 1; }
    NEW="$TMP/src"
    REV="$(git -C "$NEW" rev-parse --short HEAD)"
    say "   版本 $REV"
    ;;
  file)
    [ -f "$SRC" ] || { say "❌ 找不到 $SRC"; exit 1; }
    say "📦 解包 $SRC ..."
    mkdir -p "$TMP/x"; tar xzf "$SRC" -C "$TMP/x"
    # 兼容两种包: 根目录直接是代码, 或者包了一层目录
    if [ -f "$TMP/x/run_all.py" ]; then NEW="$TMP/x"
    else NEW="$(find "$TMP/x" -maxdepth 2 -name run_all.py -printf '%h\n' | head -1)"; fi
    [ -n "${NEW:-}" ] && [ -f "$NEW/run_all.py" ] || { say "❌ 包里没有 run_all.py"; exit 1; }
    REV="pkg-$TS"
    ;;
  dir)
    [ -f "$SRC/run_all.py" ] || { say "❌ $SRC 里没有 run_all.py"; exit 1; }
    NEW="$SRC"; REV="dir-$TS" ;;
esac

say "🔁 同步代码 (保留 state/ history/ logs/ 与快照 json) ..."
KEEP=(--exclude '.git/' --exclude 'state/' --exclude 'history/' --exclude 'logs/'
      --exclude '.cache/' --exclude '.live/' --exclude '__pycache__/' --exclude '*.pyc'
      --exclude 'secrets.local.json' --exclude 'run_all_result.json'
      --exclude 'flask.log' --exclude 'flask.pid')
if command -v rsync >/dev/null 2>&1; then
  rsync -a "${KEEP[@]}" "$NEW"/ "$DIR"/
else
  # 没装 rsync 时用 tar 管道, 排除规则同上
  tar -C "$NEW" -cf - "${KEEP[@]}" . 2>/dev/null | tar -C "$DIR" -xf -
fi

mkdir -p "$DIR/logs" "$DIR/state"
say "✅ 代码已更新 → $REV"

if [ "$NO_RESTART" = "1" ]; then
  say "⏭ 跳过重启 (--no-restart)"; exit 0
fi
if ! command -v systemctl >/dev/null 2>&1; then
  say "⚠️ 没有 systemctl: 请手动重启进程 (如 tools/live.sh down && up)"
  exit 0
fi

say "🔄 重启 $SERVICE ..."
systemctl restart "$SERVICE"
say "⏳ 探活 (最多 180 秒, 首轮抓数据较慢) ..."
ok=0
for i in $(seq 1 90); do
  if curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then ok=1; break; fi
  sleep 2
done
echo
if [ "$ok" = "1" ]; then
  say "✅ 更新成功, 版本 $REV"
  say "   打开: http://<公网IP>:$PORT/"
else
  say "❌ 180 秒内 /health 未通过。回滚命令:"
  say "   tar xzf $BK -C $DIR && systemctl restart $SERVICE"
  say "   看日志: journalctl -u $SERVICE -n 80 --no-pager"
  exit 1
fi
