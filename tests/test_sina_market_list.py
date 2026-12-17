"""新浪全市场列表翻页回归 (fetch_sina_market_list).

规则: 空页才是终止条件。服务端 num 封顶偶有波动 (返回 <100 行但后面还有数据),
旧实现 len(rows)<100 会提前退出 → 漏票。
"""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_all  # noqa: E402


def _rows(start, count):
    return [{'code': f'{start + i:06d}', 'name': f'测试{i}', 'trade': '10.00',
             'changepercent': '1.00', 'amount': '1e8', 'turnoverratio': '5.0',
             'mktcap': '500000', 'nmc': '300000'}
            for i in range(count)]


PAGES = {
    1: _rows(600000, 100),   # 满页
    2: _rows(600100, 99),    # 不足 100 行, 但后面还有数据 → 不能停
    3: _rows(600200, 1),
    4: [],                   # 空页 = 终止
}


def _fake(url, *a, **kw):
    page = int(url.split('page=')[1].split('&')[0])
    if page not in PAGES:
        raise AssertionError(f'空页后不应继续请求 page={page}')
    return json.dumps(PAGES[page]).encode('gbk')


class SinaMarketPaginationTest(unittest.TestCase):
    def test_empty_page_is_the_only_stop_condition(self):
        calls = []

        def spy(url, *a, **kw):
            page = int(url.split('page=')[1].split('&')[0])
            calls.append(page)
            return _fake(url)

        with mock.patch.object(run_all, 'http_get_bytes', side_effect=spy):
            out = run_all.fetch_sina_market_list()
        self.assertEqual(calls, [1, 2, 3, 4], '不足 100 行的页不能当末页, 必须翻到空页')
        self.assertEqual(len(out), 200, '第 2 页 99 行之后的数据不能漏')

    def test_page_failure_invalidates_whole_list(self):
        def spy(url, *a, **kw):
            page = int(url.split('page=')[1].split('&')[0])
            return None if page == 2 else _fake(url)

        with mock.patch.object(run_all, 'http_get_bytes', side_effect=spy):
            self.assertEqual(run_all.fetch_sina_market_list(), {},
                             '任一页失败整份作废, 不拿半份数据')

    def test_max_pages_cap_still_applies(self):
        with mock.patch.object(run_all, 'http_get_bytes', side_effect=_fake):
            out = run_all.fetch_sina_market_list(max_pages=2)
        self.assertEqual(len(out), 199, 'max_pages 仍要兜底, 防止无限翻页')


if __name__ == '__main__':
    unittest.main()
