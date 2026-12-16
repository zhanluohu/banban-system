"""生产池分页: pagesize=500 + 按 data.tc 翻页 (Pageindex 递增直到取满).

背景: 单页 200 条会把 11-27(tc=417)/11-30(tc=226) 这类日子截断.
本用例用 mock 造两页, 证明第二页确实会被请求并合并.
"""
import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402


def _row(code, name):
    return {"c": code, "n": name, "ltsz": 20e8, "amount": 3e8, "hs": 8.0,
            "fbt": 100000, "zbc": 0, "lbc": 1, "zdp": 10.0,
            "p": 10.0, "fund": 1e7, "hybk": "测试"}


PAGE0 = [_row("600001", "甲"), _row("600002", "乙"), _row("000001", "丙")]
PAGE1 = [_row("002001", "丁"), _row("603001", "戊")]


def fake_http(url, *a, **kw):
    page = int(re.search(r"Pageindex=(\d+)", url).group(1))
    rows = PAGE0 if page == 0 else (PAGE1 if page == 1 else [])
    return json.dumps({"rc": 0, "data": {"qdate": "20261216", "tc": 5, "pool": rows}})


class PoolPaginationTest(unittest.TestCase):
    def test_helper_fetches_second_page(self):
        calls = []

        def spy(url, *a, **kw):
            calls.append(int(re.search(r"Pageindex=(\d+)", url).group(1)))
            return fake_http(url)

        with mock.patch.object(run_all, "http_get", side_effect=spy):
            pool, qdate = run_all.fetch_push2ex_pool("ZT", "20261216")
        self.assertEqual(calls, [0, 1], "tc=5 > 第一页 3 只时必须请求第二页")
        self.assertEqual(qdate, "20261216")
        self.assertEqual([p["c"] for p in pool],
                         ["600001", "600002", "000001", "002001", "603001"])

    def test_scan_today_limit_up_uses_both_pages(self):
        with mock.patch.object(run_all, "http_get", side_effect=fake_http):
            rows = run_all.scan_today_limit_up("20261216")
        self.assertEqual(len(rows), 5)
        self.assertEqual([r["代码"] for r in rows],
                         ["600001", "600002", "000001", "002001", "603001"])

    def test_stop_when_tc_reached(self):
        """第二页拿满 tc 后不再请求第三页 (无谓请求要停)."""
        calls = []

        def spy(url, *a, **kw):
            calls.append(int(re.search(r"Pageindex=(\d+)", url).group(1)))
            return fake_http(url)

        with mock.patch.object(run_all, "http_get", side_effect=spy):
            run_all.fetch_push2ex_pool("ZT", "20261216")
        self.assertEqual(calls, [0, 1])
        self.assertNotIn(2, calls)


if __name__ == "__main__":
    unittest.main()
