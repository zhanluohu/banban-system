"""分页回归: 东财生产池按 data.tc 翻页 + 新浪全市场 hs_a 翻页.

东财: 单页 200 条会把 11-27(tc=417)/11-30(tc=226) 这类日子截断 → pagesize=500 按 tc 翻页.
新浪: 空数组既可能是真末页也可能是中途抽风, 必须先取总数算应收页数, 空页不得当末页.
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


class SinaMarketPaginationTest(unittest.TestCase):
    """新浪全市场 hs_a 翻页: 空 data 不是末页 (末页与中途抽风同形).

    背景: `[]` 既可能是真末页 (第 57 页), 也可能是中途抽风. 旧实现见空页就 break,
    会把 5581 只截断成半份池且无任何信号 → 妖股榜静默漏票.
    """

    TOTAL = 250          # 3 页: 100 + 100 + 50

    @staticmethod
    def _rows(start, n):
        return [{'code': f'{600000 + start + i}', 'name': f'测试{start + i}',
                 'trade': '10.00', 'changepercent': '1.0', 'amount': '100000000',
                 'turnoverratio': '5.0', 'mktcap': '500000'} for i in range(n)]

    def _patch(self, page_rows, total=TOTAL, calls=None):
        """page_rows(page, attempt) → list | None(请求失败)."""
        state = {}

        def fake(url, *a, **kw):
            if 'getHQNodeStockCount' in url:
                return None if total is None else str(total).encode('gbk')
            page = int(re.search(r'page=(\d+)', url).group(1))
            attempt = state.get(page, 0)
            state[page] = attempt + 1
            if calls is not None:
                calls.append(page)
            return json.dumps(page_rows(page, attempt)).encode('gbk')

        return mock.patch.object(run_all, 'http_get_bytes', side_effect=fake), state

    def test_stops_at_expected_page_count(self):
        calls = []
        pages = {1: self._rows(0, 100), 2: self._rows(100, 100), 3: self._rows(200, 50)}
        patcher, _ = self._patch(lambda p, a: pages.get(p, []), calls=calls)
        with patcher, mock.patch.object(run_all.time, 'sleep'):
            out = run_all.fetch_sina_market_list(max_pages=80)
        self.assertEqual(len(out), self.TOTAL, "应收 3 页, 一个都不能漏")
        self.assertEqual(calls, [1, 2, 3], "按总数算出的页数到了就停, 不多发请求")

    def test_empty_page_midway_is_retried(self):
        """中途空页 ≠ 末页: 重试一次拿到数据, 不许就地截断."""
        pages = {1: self._rows(0, 100), 2: self._rows(100, 100), 3: self._rows(200, 50)}
        patcher, state = self._patch(
            lambda p, a: [] if (p == 2 and a == 0) else pages.get(p, []))
        with patcher, mock.patch.object(run_all.time, 'sleep'):
            out = run_all.fetch_sina_market_list(max_pages=80)
        self.assertEqual(state[2], 2, "第 2 页空了一次必须重试")
        self.assertEqual(len(out), self.TOTAL)

    def test_permanent_empty_page_voids_whole_list(self):
        """应收页内始终空 → 整份作废, 不拿半份池出榜 (宁可空榜也不漏票)."""
        pages = {1: self._rows(0, 100), 3: self._rows(200, 50)}
        patcher, _ = self._patch(lambda p, a: pages.get(p, []))
        with patcher, mock.patch.object(run_all.time, 'sleep'), \
                self.assertLogs('banban', level='WARNING') as cm:
            out = run_all.fetch_sina_market_list(max_pages=80)
        self.assertEqual(out, {}, "第 2 页一直空 → 半份数据不可用")
        self.assertTrue(any('整份列表作废' in line for line in cm.output))

    def test_count_unavailable_falls_back_to_short_page(self):
        """总数接口不可用 → 退回「短页即末页」, 只降级不误报空."""
        pages = {1: self._rows(0, 100), 2: self._rows(100, 30)}
        patcher, _ = self._patch(lambda p, a: pages.get(p, []), total=None)
        with patcher, mock.patch.object(run_all.time, 'sleep'):
            out = run_all.fetch_sina_market_list(max_pages=80)
        self.assertEqual(len(out), 130)


if __name__ == "__main__":
    unittest.main()

