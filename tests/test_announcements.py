"""公告利空扫描回归（announcements）—— 不联网，用夹具 + 打桩.

锁三件事:
  1. 标题分类命中正确（减持/解禁/业绩预警/监管问询/立案调查），且不误伤普通公告
  2. 接口失败 → status=unknown，**不把「取不到」当「没利空」**
  3. attach_news_risk 只打标记：命中写 news_risk/news_items，失败写 news_status=unknown
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import announcements as ann  # noqa: E402


def _payload(rows):
    return {"data": {"list": rows}}


def _row(code, date, title, art="A1"):
    return {"art_code": art, "notice_date": f"{date} 00:00:00", "title": title,
            "codes": [{"stock_code": code}], "columns": [{"column_name": "其他"}]}


class ClassifyTest(unittest.TestCase):
    def test_jianchi(self):
        self.assertEqual(ann.classify("某某股份:关于控股股东减持计划的预披露公告"), ["减持"])

    def test_jieJin(self):
        self.assertEqual(ann.classify("某某股份:首次公开发行限售股上市流通公告"), ["解禁"])

    def test_yujing(self):
        self.assertIn("业绩预警", ann.classify("某某股份:2026年度业绩预亏公告"))

    def test_wenxun(self):
        self.assertIn("监管问询", ann.classify("某某股份:关于收到深圳证券交易所问询函的公告"))

    def test_lian(self):
        self.assertIn("立案调查", ann.classify("某某股份:关于收到中国证监会立案告知书的公告"))

    def test_ordinary_not_flagged(self):
        self.assertEqual(ann.classify("某某股份:关于召开2026年第二次临时股东大会的通知"), [])
        self.assertEqual(ann.classify("某某股份:关于变更会计师事务所的公告"), [])


class ScanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._orig_cache = ann.CACHE_DIR
        ann.CACHE_DIR = str(self.tmp)
        self._orig_urlopen = ann.urllib.request.urlopen

    def tearDown(self):
        ann.CACHE_DIR = self._orig_cache
        ann.urllib.request.urlopen = self._orig_urlopen

    def _seed(self, code, day, rows):
        p = Path(ann._cache_path(code, day))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(_payload(rows), ensure_ascii=False), encoding="utf-8")

    def test_scan_hits_and_sorts(self):
        self._seed("600000", "20261221", [
            _row("600000", "2026-12-10", "关于股东减持股份的进展公告", "A1"),
            _row("600000", "2026-12-20", "关于限售股解禁的提示性公告", "A2"),
            _row("600000", "2026-12-19", "关于召开股东大会的通知", "A3"),
        ])
        res = ann.scan("600000", days=30, today="20261221")
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["tags"], ["减持", "解禁"])
        self.assertTrue(res["high_risk"])
        self.assertEqual(res["items"][0]["date"], "2026-12-20")   # 日期降序
        self.assertTrue(res["items"][0]["url"].startswith("https://data.eastmoney.com/"))

    def test_days_filter(self):
        self._seed("600000", "20261221", [
            _row("600000", "2026-01-05", "关于股东减持股份的公告", "A1"),
            _row("600000", "2026-12-20", "关于召开股东大会的通知", "A2"),
        ])
        res = ann.scan("600000", days=7, today="20261221")
        self.assertEqual(len(res["items"]), 1)
        self.assertEqual(res["tags"], [])

    def test_network_failure_is_unknown(self):
        def _boom(*a, **kw):
            raise OSError("network down")

        ann.urllib.request.urlopen = _boom
        res = ann.scan("600000", days=7, today="20261221", use_cache=False)
        self.assertEqual(res["status"], "unknown")
        self.assertIn("network down", res["error"] or "")

    def test_attach_marks_but_never_removes(self):
        self._seed("600000", "20261221", [
            _row("600000", "2026-12-20", "关于股东减持计划的公告", "A1")])
        self._seed("000001", "20261221", [])            # 无公告：缓存空列表，不走网络
        rows = [{"code": "600000"}, {"code": "000001"}]
        n = ann.attach_news_risk(rows, days=30, today="20261221")
        self.assertEqual(n, 1)
        self.assertEqual(rows[0]["news_risk"], ["减持"])
        self.assertEqual(rows[0]["news_status"], "ok")
        self.assertNotIn("news_risk", rows[1])          # 无记录 ≠ 有利空
        self.assertEqual(len(rows), 2)                  # 一只都没被删

    def test_attach_marks_unknown_on_failure(self):
        def _boom(*a, **kw):
            raise OSError("boom")

        ann.urllib.request.urlopen = _boom
        rows = [{"code": "600001"}]
        n = ann.attach_news_risk(rows, days=7, today="20261221", use_cache=False)
        self.assertEqual(n, 0)
        self.assertEqual(rows[0]["news_status"], "unknown")
        self.assertNotIn("news_risk", rows[0])


if __name__ == "__main__":
    unittest.main()
