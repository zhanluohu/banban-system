"""归档收盘闸门: 盘中只出预览, 不覆盖 history/<today>.json.

背景: `bash start.sh` / `python3 backtest.py --archive` 在盘中运行时会把未定稿候选
写进当日主档 (旧主档转 _reN), 导致收盘后统计口径被盘中数据污染。
闸门只约束「默认当日主档」; 显式 output_path 不受限 (测试/回溯)。
"""
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import backtest  # noqa: E402


class ArchiveCloseGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'history').mkdir()
        patcher = mock.patch.object(backtest, '_HERE', str(self.root))
        patcher.start()
        self.addCleanup(patcher.stop)
        with (self.root / 'run_all_result.json').open('w', encoding='utf-8') as f:
            json.dump({'date': '20261217', 'sentiment': {'phase': '震荡期'}}, f)

    def _history_files(self):
        return sorted(p.name for p in (self.root / 'history').iterdir())

    def test_intraday_does_not_write_today_archive(self):
        out = backtest.archive_daily(now=datetime(2026, 12, 17, 10, 30))
        self.assertIsNone(out, '盘中归档必须被拒绝并返回 None')
        self.assertEqual(self._history_files(), [], '盘中不得写 history/ 主档, 也不得产生 _re 备份')

    def test_boundary_before_close_still_refused(self):
        out = backtest.archive_daily(now=datetime(2026, 12, 17, 15, 4))
        self.assertIsNone(out)
        self.assertEqual(self._history_files(), [])

    def test_after_close_archives(self):
        out = backtest.archive_daily(now=datetime(2026, 12, 17, 15, 5))
        self.assertIsNotNone(out)
        self.assertTrue(Path(out).is_file(), '15:05 起允许归档')
        self.assertEqual(len(self._history_files()), 1)

    def test_explicit_output_path_is_not_gated(self):
        target = self.root / 'manual.json'
        out = backtest.archive_daily(now=datetime(2026, 12, 17, 10, 30),
                                     output_path=str(target))
        self.assertEqual(out, str(target))
        self.assertTrue(target.is_file(), '显式 output_path 用于测试/回溯, 不受收盘闸门限制')


if __name__ == '__main__':
    unittest.main()
