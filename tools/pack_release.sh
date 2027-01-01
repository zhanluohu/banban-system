#!/bin/bash
# 在本地(Trae 沙箱/你的电脑)打出「只含代码」的更新包, 传到服务器用 deploy/update.sh --file 安装
#
#   bash tools/pack_release.sh                 # 输出 ../banban-update-<时间>.tar.gz
#   bash tools/pack_release.sh /tmp/u.tgz      # 指定输出路径
#
# 包里不含: .git / state(口令持仓) / history / logs / .cache / 密钥 / 快照 json
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${1:-$(dirname "$ROOT")/banban-update-$(date +%Y%m%d-%H%M).tar.gz}"
mkdir -p "$(dirname "$OUT")"
tar czf "$OUT" -C "$ROOT" \
  --exclude='.git' --exclude='.cache' --exclude='.live' --exclude='logs' \
  --exclude='__pycache__' --exclude='*.pyc' --exclude='secrets.local.json' \
  --exclude='state/login.txt' --exclude='state/holdings.json' \
  --exclude='state/trades.json' --exclude='state/account.json' \
  --exclude='flask.log' --exclude='flask.pid' --exclude='run_all_result.json' \
  --exclude='pages/run_all_result.json' .
REV="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)"
SUM="$(sha256sum "$OUT" 2>/dev/null | cut -d' ' -f1 || shasum -a 256 "$OUT" | cut -d' ' -f1)"
echo "✅ 更新包: $OUT"
echo "   大小: $(du -h "$OUT" | cut -f1) · 版本: $REV"
echo "   sha256: $SUM"
echo ""
echo "上传并更新:"
echo "  scp \"$OUT\" root@<公网IP>:/tmp/u.tgz"
echo "  ssh root@<公网IP> 'cd /opt/banban-system && bash deploy/update.sh --file /tmp/u.tgz'"
