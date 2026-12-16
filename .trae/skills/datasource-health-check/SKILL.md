---
name: "datasource-health-check"
description: "Checks banban-system data source (EastMoney/Tencent/Sina) health and data freshness. Invoke when the dashboard shows stale or empty candidates, or someone asks why today's picks are missing."
---

# Datasource Health Check

排查「今天没票 / 数据不新鲜」时的固定顺序，避免先改策略。

## 触发场景

- 看板候选股为空或票数骤降
- 页面数据日期不是今天，新鲜度闸门拦下结果
- server.py `/api/datasources` 报告某源不可用

## 检查步骤

1. 看日期：`python3 -c "import json;d=json.load(open('run_all_result.json'));print(d.get('date'))"`，非当天先修环境，不放宽闸门。
2. 看源健康度：`curl -s localhost:5055/api/datasources`，区分 ZT/QSPool 与实时行情。
3. 腾讯源单独验证：`curl -s "https://qt.gtimg.cn/q=sh000001" | iconv -f GBK -t UTF-8`，确认 GBK 解码链路没断。
4. 新浪历史 K 线：确认 `hq.sinajs.cn` 可返回，ifzq 已 WAF 501 不可用，不要回退到 ifzq。
5. 涨停池字段：ZTPool 应有 `ltsz/amount/hs/fbt/hybk`；QSPool 只有 `lb`，缺 `zbc/lbc` 时按既有口径处理，不要补算。

## 结论写法

按「哪个源、哪个字段、什么值」上报，附上命令原始输出，不写「大概」「可能」。
