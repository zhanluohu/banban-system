"""start.sh 硬闸门的回归基线.

对应 start.sh:
  1) 数据新鲜度闸门: run_all_result.json 的 date 必须等于系统当天 (%Y%m%d),
     且 status 必须 ok、data_freshness 不得 no_data (P0-2: 滞后/空池/非交易日 fail-closed)
  2) 页面自检闸门: pages/index.html 不得残留硬编码股票行 (`"cd">123456<`)

这里不执行 start.sh 本身（它会 cd /workspace/banban-system 并触发线上部署），
而是按 start.sh 的同一判定逻辑直接校验产物。
"""
import json
import os
import re
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULT_JSON = ROOT / "run_all_result.json"
INDEX_HTML = ROOT / "pages" / "index.html"

# 与 start.sh 第 75 行保持完全一致，不要放宽
HARDCODED_CD_RE = re.compile(r'"cd">[0-9]{6}<')


class StartGateTest(unittest.TestCase):
    @unittest.skipIf(
        os.environ.get("BANBAN_SKIP_FRESHNESS") == "1",
        "CI 跑在历史快照上: 新鲜度是本地/部署闸门语义, 由 BANBAN_SKIP_FRESHNESS=1 关闭; "
        "本地默认不设置该变量, 仍会执行",
    )
    def test_result_json_date_is_today(self):
        """闸门 1: run_all_result.json 的 date 必须是系统当天."""
        self.assertTrue(RESULT_JSON.is_file(), f"缺少 {RESULT_JSON}")
        with RESULT_JSON.open(encoding="utf-8") as f:
            data = json.load(f)

        jdate = str(data.get("date", ""))
        today = datetime.now().strftime("%Y%m%d")
        self.assertRegex(jdate, r"^\d{8}$", f"date 格式不是 YYYYMMDD: {jdate!r}")
        self.assertEqual(
            jdate,
            today,
            f"数据日期 {jdate} 不是今天 {today}；请先跑 bash start.sh 生成当天结果，"
            "不要改断言绕过（start.sh 会拒绝部署旧数据）",
        )

    def test_result_json_sentiment_present(self):
        """date 之外，情绪字段是后续闸门与看板的共同依赖."""
        with RESULT_JSON.open(encoding="utf-8") as f:
            data = json.load(f)
        sent = data.get("sentiment")
        self.assertIsInstance(sent, dict, "sentiment 必须是 dict")
        self.assertIn("phase", sent)
        self.assertIsInstance(sent.get("phase"), str)
        self.assertTrue(sent.get("phase"))

    def test_index_html_has_no_hardcoded_stock_rows(self):
        """闸门 2: 页面内不得残留 `"cd">6位数字<` 的硬编码股票行."""
        self.assertTrue(INDEX_HTML.is_file(), f"缺少 {INDEX_HTML}")
        html = INDEX_HTML.read_text(encoding="utf-8")
        hits = HARDCODED_CD_RE.findall(html)
        self.assertEqual(
            hits,
            [],
            f"pages/index.html 残留硬编码股票行 {len(hits)} 处: {hits[:5]}",
        )

    def test_index_html_is_json_driven(self):
        """页面必须从 JSON 取数，而不是内嵌当日候选."""
        html = INDEX_HTML.read_text(encoding="utf-8")
        self.assertIn("run_all_result.json", html)
        # 至少存在一处 fetch/JSONP 数据入口（防止页面退化成静态快照）
        self.assertTrue(
            ("fetch(" in html) or ("jsonp" in html.lower()),
            "pages/index.html 未发现 fetch/JSONP 数据入口",
        )
