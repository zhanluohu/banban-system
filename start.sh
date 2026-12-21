#!/bin/bash
# 🚀 banban-system 一键启动
# 用法:
#   bash start.sh                        # 收盘后完整链路: 引擎 + 归档/回填/统计/权重 + 闸门 + 部署
#   bash start.sh --intraday             # 盘中发布: 引擎 + 闸门 + 部署 (跳过 archive/backfill/stats/weight, 不写 history/)
#   bash start.sh --no-deploy            # 同默认链路, 但跳过部署 CLI (CI/离线校验: 无 trae-deploy 的环境)
#   BANBAN_SKIP_DEPLOY=1 bash start.sh   # 同 --no-deploy, 环境变量开关 (两者等价, 可与 --intraday 组合)
# 部署退出码语义 (两种模式一致):
#   主动跳过 (--no-deploy / BANBAN_SKIP_DEPLOY=1 / 找不到部署 CLI) → exit 0
#   真实部署失败 (CLI 非 0 退出 或 返回缺 "ok":true)              → exit 1, 并打印实际原因
# 等价: run_all.py + 部署 + 打印核心结论

set -e
# 固定在脚本所在目录执行: 从任意 cwd 调用都不会跑错目录; cd 失败由 set -e 直接退出
cd "$(dirname "$0")"

# 模式: 默认 full (收盘后完整链路, 行为与旧版一致); --intraday = 盘中发布
# --no-deploy 可与两者组合: 保留全部闸门, 只跳过部署 CLI 调用 (CI runner 无 trae-deploy)
MODE="full"
NO_DEPLOY=0
for arg in "$@"; do
    case "$arg" in
        --intraday) MODE="intraday" ;;
        --no-deploy) NO_DEPLOY=1 ;;
        *)
            echo "❌ 未知参数: $arg"
            echo "   用法: bash start.sh [--intraday] [--no-deploy]"
            exit 2
            ;;
    esac
done
# 环境变量开关与 --no-deploy 等价: BANBAN_SKIP_DEPLOY=1
if [ "${BANBAN_SKIP_DEPLOY:-0}" = "1" ]; then
    NO_DEPLOY=1
fi

echo ""
echo "════════════════════════════════════════════════════════════"
if [ "$MODE" = "intraday" ]; then
    echo " 🎯 打板系统 v3.3 — 盘中发布 (--intraday)"
    echo "    只跑 引擎 → 闸门 → 部署; 跳过 archive/backfill/stats/weight, 不改 history/"
else
    echo " 🎯 打板系统 v3.3 — 一键启动"
fi
echo "════════════════════════════════════════════════════════════"
echo ""

# 1. 跑系统
echo "📡 Step 1: 跑策略引擎..."
START=$(date +%s)
python3 run_all.py
DONE=$(date +%s)
echo "✅ 策略引擎跑完 ($((DONE-START))秒)"

# 1.0 旁路自检 (tools/cross_check.py): 规则核对结果写回 JSON 顶层 cross_check
#     只报不拦 — `|| true` 是硬要求: 自检自身失败绝不允许阻断部署
#     (历史上部署假成功与闸门误拦两头都出过, 这里只做展示不做闸门)
python3 tools/cross_check.py audit --write || true
echo ""
# 1.1 数据新鲜度闸门 — 逐字段显式取值; 缺失/为空一律拒绝; 必须先于归档/回测
TODAY=$(date +%Y%m%d)
JDATE=$(python3 -c "import json;print(json.load(open('run_all_result.json')).get('date',''))" 2>/dev/null || true)
RSTATUS=$(python3 -c "import json;print(json.load(open('run_all_result.json')).get('status',''))" 2>/dev/null || true)
FSTATUS=$(python3 -c "import json;f=json.load(open('run_all_result.json')).get('data_freshness') or {};print(f.get('status',''))" 2>/dev/null || true)
JREASON=$(python3 -c "import json;f=json.load(open('run_all_result.json')).get('data_freshness') or {};print(f.get('reason',''))" 2>/dev/null || true)
if [ -z "$JDATE" ] || [ -z "$RSTATUS" ] || [ "$JDATE" != "$TODAY" ] || [ "$RSTATUS" != "ok" ] || [ "$FSTATUS" != "ok" ]; then
    echo "❌ 数据新鲜度闸门未通过: date=${JDATE:-空}(今天 $TODAY) status=${RSTATUS:-空} data_freshness=${FSTATUS:-空} reason=${JREASON:-空} — 拒绝部署"
    exit 1
fi
echo "✅ 数据新鲜度校验通过: $JDATE / status=$RSTATUS / data_freshness=$FSTATUS"
echo ""
# 1.2~1.5 回测闭环 — 仅收盘后完整链路执行, 且必须已通过新鲜度闸门
# 盘中发布模式整段跳过: 归档会覆盖 history/ 当日主档 (旧版转 _re 备份), 盘中不能改主档
if [ "$MODE" = "full" ]; then
    # 1.2 归档今日推荐到回测闭环
    # 顺序约束: 归档必须在最终一次 run_all.py 之后 (同日重跑覆盖主档, 旧版转 _re 备份)
    echo "📦 Step 1.2/5: 归档今日快照..."
    python3 backtest.py --archive 2>&1 | tail -3
    echo ""

    # 1.3 回填昨日结果 (T+1)
    python3 backtest.py --backfill 2>&1 | tail -1
    echo ""

    # 1.4 信号健康度统计
    echo "📊 Step 1.4/5: 信号健康度..."
    python3 backtest.py --stats 2>&1 | tail -10
    echo ""
    echo ""

    # 1.5 策略权重导出 (三层记忆: 策略 × phase × 持有期)
    echo "⚖️  Step 1.5/5: 权重导出..."
    python3 backtest.py --weight 2>&1 | tail -3
    echo ""
    echo ""

    # 1.6 组合净值曲线 (MDD / 夏普 / 卡玛) — 只读 history/, 不联网, 秒级
    #     只报不拦: 这是报告产物, 失败不能挡住部署 (与 cross_check 同一哲学)
    echo "📉 Step 1.6/5: 组合净值曲线..."
    python3 tools/equity_from_history.py || echo "⚠️ 净值曲线生成失败 (只报不拦)"
    echo ""
    echo ""
fi
# 2. 核心结论 (快速摘要) — keys/labels 由 strategy_manifest.json 派生 (顺序 = console_order)
if ! MANIFEST_ROWS=$(python3 - <<'PY'
import json, sys
try:
    with open('strategy_manifest.json', encoding='utf-8') as f:
        m = json.load(f)
    by = {s['short']: s for s in m['strategies']}
    order = m.get('console_order') or [s['short'] for s in sorted(m['strategies'], key=lambda s: s['order'])]
    rows = [by[short] for short in order]
    if not rows:
        raise ValueError('console_order / strategies 为空')
except Exception as e:
    print(f'manifest 读取失败: {e}', file=sys.stderr)
    sys.exit(1)
for s in rows:
    print(f"{s['key']}\t{s['summary_label']}")
PY
); then
    echo "❌ strategy_manifest.json 缺失或解析失败 — 拒绝继续"
    exit 1
fi
export MANIFEST_ROWS
python3 -c "
import json, os
with open('run_all_result.json') as f: d = json.load(f)
s = d['sentiment']
print(f'════════════════════════════════════════════════════════════')
print(f' 📊 情绪: {s[\"phase\"]} | 炸板率: {s[\"blow_up_true_rate\"]}% | 最高板: {s[\"max_lianban\"]}')
print(f' ⚙️ 追板: {\"✅启用\" if s[\"strategies_on\"] else \"❌暂停 → 空仓!\"}')
print(f'════════════════════════════════════════════════════════════')
rows = [ln.split('\t') for ln in os.environ.get('MANIFEST_ROWS','').splitlines() if ln.strip()]
if not rows:
    raise SystemExit('❌ manifest 行数据为空 — 拒绝继续')
for k, l in rows:
    lst = d.get(k, [])
    if lst:
        top = lst[0]
        extra = top.get('name','') + (f' 分{top.get(\"score\",\"\")}' if 'score' in top else '')
        print(f'  {l:8s} → {len(lst)}只 🏆 {extra}')
    else:
        print(f'  {l:8s} → 空')
print()
" 2>&1

# 3. 部署线上
echo "📤 Step 2/3: 部署线上..."
cp run_all_result.json pages/
# 策略清单随页面部署: 前端卡片/图例的名称/说明/定位只读 strategy_manifest.json
cp strategy_manifest.json pages/
rm -rf /tmp/banban-deploy && mkdir -p /tmp/banban-deploy/public
cp pages/index.html pages/run_all_result.json pages/strategy_manifest.json /tmp/banban-deploy/public/
# 部署前自检: 页面内不得残留任何硬编码股票代码
if grep -qE '"cd">[0-9]{6}<' pages/index.html; then
    echo "❌ pages/index.html 残留硬编码股票行 — 拒绝部署"
    exit 1
fi
echo "✅ 页面自检通过 (无硬编码股票)"
# 部署前自检 2: 页面 STRATS 顺序必须与 manifest 的 front.order 一致
if ! python3 - <<'PY'
import json, re, sys
try:
    with open('strategy_manifest.json', encoding='utf-8') as f:
        m = json.load(f)
    with open('pages/index.html', encoding='utf-8') as f:
        src = f.read()
    block = src.split('const STRATS = [', 1)[1].split('];', 1)[0]
    keys = re.findall(r"\{key:'([^']+)'", block)
    want = [s['key'] for s in sorted(m['strategies'], key=lambda s: s['front']['order'])]
except Exception as e:
    print(f'❌ 页面/清单解析失败: {e}')
    sys.exit(1)
if keys != want:
    print('❌ pages/index.html 的 STRATS 顺序与 manifest front.order 不一致 — 拒绝部署')
    print(f'   页面: {keys}')
    print(f'   清单: {want}')
    sys.exit(1)
print('✅ 页面 STRATS 顺序与 manifest front.order 一致')
PY
then
    exit 1
fi
# 部署前自检 3: JSON 结构闸门 (tools/validate_result.py, 只报第一处错误; 契约见 INDEX.md §防幻觉工具)
if ! python3 tools/validate_result.py; then
    echo "❌ run_all_result.json 结构校验失败 — 拒绝部署"
    exit 1
fi
# 部署 CLI 解析顺序: ① BANBAN_DEPLOY_CLI ② 插件写死路径 ③ 共享目录副本
# 站点 ID 可用环境变量覆盖: BANBAN_SITE_ID=<id> bash start.sh (放在部署判定外: 完成横幅也要用)
SITE_ID="${BANBAN_SITE_ID:-37nnich32djjngil31j}"
CLI_BUILTIN="/data/user/plugins/trae-remote-official/deployment/0.0.58/skills/deployment/scripts/trae-deploy"
CLI_SHARED="/trae/shared/agv2_76509a2ee9a212b8fcd11224db7cff728708c19c/consolidate/deploy-plugin/0.0.58/skills/deployment/scripts/trae-deploy"
if [ -n "${BANBAN_DEPLOY_CLI:-}" ]; then
    CLI="$BANBAN_DEPLOY_CLI"; CLI_SRC="env (BANBAN_DEPLOY_CLI)"
elif [ -f "$CLI_BUILTIN" ]; then
    chmod +x "$CLI_BUILTIN" 2>/dev/null || true
    CLI="$CLI_BUILTIN"; CLI_SRC="builtin"
elif [ -f "$CLI_SHARED" ]; then
    CLI="$CLI_SHARED"; CLI_SRC="shared"
else
    CLI=""; CLI_SRC="none"
fi
# 部署状态三态: ok=已发布 / skipped=主动跳过(exit 0) / failed=真实失败(exit 1, 两种模式一致)
DEPLOY_STATUS="skipped"
SKIP_REASON=""
DEPLOY_LOG=/tmp/banban_deploy.log
if [ "$NO_DEPLOY" = "1" ]; then
    # 主动跳过①: 显式开关 --no-deploy / BANBAN_SKIP_DEPLOY=1, 不是失败 (CI runner 没有 trae-deploy)
    SKIP_REASON="显式开关 (--no-deploy 或 BANBAN_SKIP_DEPLOY=1)"
elif [ -z "$CLI" ] || [ ! -f "$CLI" ]; then
    # 主动跳过②: 没有可用部署 CLI (BANBAN_DEPLOY_CLI 指向不存在的文件也归此类), 不是失败
    SKIP_REASON="未找到部署 CLI (来源: $CLI_SRC${CLI:+, 路径不存在: $CLI})"
else
    echo "🔗 站点: $SITE_ID"
    echo "🧰 部署 CLI: $CLI (来源: $CLI_SRC)"
    echo '{}' > /tmp/exec_cfg.json
    CLI_EXIT=0
    # 不能吞掉退出码: 有 CLI 且真的失败必须走 failed 分支, 否则就是「部署假成功」
    bash "$CLI" deployments create --site-id "$SITE_ID" --type static-web --source-dir /tmp/banban-deploy --execution-config /tmp/exec_cfg.json --app-tags "234,156,134,301" > "$DEPLOY_LOG" 2>&1 || CLI_EXIT=$?
    if [ "$CLI_EXIT" -eq 0 ] && grep -q '"ok":true' "$DEPLOY_LOG"; then
        DEPLOY_STATUS="ok"
        echo "✅ 部署成功"
    else
        # 真实失败: 两种模式都 exit 1, 文案给出实际原因; 该分支不出现任何成功字样
        DEPLOY_STATUS="failed"
        if [ "$CLI_EXIT" -ne 0 ]; then
            echo "❌ 部署失败 — 原因: 部署 CLI 退出码 $CLI_EXIT (来源: $CLI_SRC)"
        else
            echo "❌ 部署失败 — 原因: 部署 CLI 退出码 0, 但输出缺少 \"ok\":true (来源: $CLI_SRC)"
        fi
        # 摘出 CLI 返回里的 error 对象, 没有就跳过
        if grep -q '"error"' "$DEPLOY_LOG"; then
            echo "   error: $(grep -o '"error"[[:space:]]*:[[:space:]]*{[^}]*}' "$DEPLOY_LOG" | head -1 | sed 's/^"error"[[:space:]]*:[[:space:]]*//')"
        fi
        echo "   CLI: $CLI"
        echo "   站点: $SITE_ID"
        echo "   日志: $DEPLOY_LOG (尾 5 行)"
        tail -5 "$DEPLOY_LOG" 2>/dev/null || true
        echo "   只跑闸门不部署: bash start.sh --no-deploy"
    fi
fi
if [ "$DEPLOY_STATUS" = "skipped" ]; then
    echo "⏭️  部署跳过 — 原因: $SKIP_REASON (未上线; 页面副本已生成在 pages/)"
    if [ "$NO_DEPLOY" = "1" ]; then
        echo "   要发布: 去掉 --no-deploy / BANBAN_SKIP_DEPLOY=0 后重跑 bash start.sh"
    else
        echo "   来源顺序: ① BANBAN_DEPLOY_CLI ② $CLI_BUILTIN ③ $CLI_SHARED"
        echo "   指定方式: BANBAN_DEPLOY_CLI=/path/to/trae-deploy bash start.sh"
    fi
    echo "   站点覆盖: BANBAN_SITE_ID=<site-id> bash start.sh (当前 $SITE_ID)"
fi
if [ "$DEPLOY_STATUS" = "failed" ]; then
    exit 1
fi

# 4. 完成
echo ""
echo "════════════════════════════════════════════════════════════"
echo " 🎉 完成!"
echo " 🧭 模式: $MODE (intraday=盘中只发布, full=收盘完整链路)"
echo " 📤 部署: $DEPLOY_STATUS (ok=已发布, skipped=主动跳过)"
if [ "$DEPLOY_STATUS" = "skipped" ]; then
    echo " 📱 线上: 本次未发布; 页面副本: $(pwd)/pages/"
else
    echo " 📱 线上: https://$SITE_ID.traesite.cn/"
fi
echo " 📁 结果: $(pwd)/run_all_result.json"
echo " 📖 手册: $(pwd)/agents/PROMPT.md"
echo " 🧠 教训: $(pwd)/memory/lessons.md"
echo "════════════════════════════════════════════════════════════"
echo ""
