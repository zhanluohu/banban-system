#!/bin/bash
# 🚀 banban-system 一键启动
# 用法: bash /workspace/banban-system/start.sh
# 等价: run_all.py + 部署 + 打印核心结论

cd /workspace/banban-system
set -e

echo ""
echo "════════════════════════════════════════════════════════════"
echo " 🎯 打板系统 v3.1 — 一键启动"
echo "════════════════════════════════════════════════════════════"
echo ""

# 1. 跑系统
echo "📡 Step 1/4: 跑策略引擎..."
START=$(date +%s)
python3 run_all.py
DONE=$(date +%s)
echo "✅ 策略引擎跑完 ($((DONE-START))秒)"

# 1.1 归档今日推荐到回测闭环
echo "📦 Step 1.1/4: 归档今日快照..."
python3 backtest.py --archive 2>&1 | tail -3
echo ""

# 1.2 回填昨日结果 (T+1)
python3 backtest.py --backfill 2>&1 | tail -1
echo ""

# 1.3 信号健康度统计
echo "📊 Step 1.3/4: 信号健康度..."
python3 backtest.py --stats 2>&1 | tail -10
echo ""

# 1.4 策略权重导出 (三层记忆: 策略×phase×持有期胜率 → strategy_weights.json, run_all 启动时自动读)
echo "⚖️ Step 1.4/4: 策略权重导出..."
python3 backtest.py --weight 2>&1 | tail -5
echo ""
echo ""

# 1.5 数据新鲜度闸门 — 不是今天的就直接报错, 不允许上线旧数据
TODAY=$(date +%Y%m%d)
JDATE=$(python3 -c "import json;print(json.load(open('run_all_result.json'))['date'])")
if [ "$JDATE" != "$TODAY" ]; then
    echo "❌ 数据日期是 $JDATE, 不是今天 $TODAY — 拒绝部署"
    exit 1
fi
echo "✅ 数据新鲜度校验通过: $JDATE"
echo ""

# 2. 核心结论 (快速摘要)
python3 -c "
import json
with open('run_all_result.json') as f: d = json.load(f)
s = d['sentiment']
print(f'════════════════════════════════════════════════════════════')
print(f' 📊 情绪: {s[\"phase\"]} | 真实炸板率: {s[\"blow_up_true_rate\"]}% | 最高板: {s[\"max_lianban\"]}')
print(f' ⚙️ 追板: {\"✅启用\" if s[\"strategies_on\"] else \"❌暂停 → 空仓!\"}')
print(f'════════════════════════════════════════════════════════════')
keys = ['s1_chase_next_day','s3_eod_buy','s5_two_board_relay','s2_intraday_predict','s4_eod_predict_next','s6_dragon_pullback','s7_charge_alert','s8_prev_day_setup','s_weak_turn','s10_dragon_tiger']
labels = ['①竞价追板','③尾盘买入','⑤2板接力','②盘中预判','④尾盘预判','⑥龙回头','⑦冲板预警','⑧T-1埋伏','⑨弱转强','⑩龙虎榜']
for k,l in zip(keys,labels):
    lst = d.get(k,[])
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
rm -rf /tmp/banban-deploy && mkdir -p /tmp/banban-deploy/public
cp pages/index.html pages/run_all_result.json /tmp/banban-deploy/public/
# 部署前自检: 页面内不得残留任何硬编码股票代码
if grep -qE '"cd">[0-9]{6}<' pages/index.html; then
    echo "❌ pages/index.html 残留硬编码股票行 — 拒绝部署"
    exit 1
fi
echo "✅ 页面自检通过 (无硬编码股票)"
CLI="/data/user/plugins/trae-remote-official/deployment/0.0.58/skills/deployment/scripts/trae-deploy"
echo '{}' > /tmp/exec_cfg.json
if bash "$CLI" deployments create --site-id 37nnich32djjngil31j --type static-web --source-dir /tmp/banban-deploy --execution-config /tmp/exec_cfg.json --app-tags "234,156,134,301" 2>&1 | grep -q '"ok":true'; then
    echo "✅ 部署成功"
else
    echo "⚠️ 部署跳过 (CLI 不可用)"
fi

# 4. 完成
echo ""
echo "════════════════════════════════════════════════════════════"
echo " 🎉 完成!"
echo " 📱 线上: https://37nnich32djjngil31j.traesite.cn/"
echo " 📁 结果: /workspace/banban-system/run_all_result.json"
echo " 📖 手册: /workspace/banban-system/agents/PROMPT.md"
echo " 🧠 教训: /workspace/banban-system/memory/lessons.md"
echo "════════════════════════════════════════════════════════════"
echo ""
