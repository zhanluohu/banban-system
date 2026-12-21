"""tools/equity_from_history.py: 归档 d1_gain → 组合净值 / MDD / 夏普 (不联网)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import equity_from_history as efh  # noqa: E402


def _arch(date, rows_by_key):
    d = {"date": date}
    d.update(rows_by_key)
    return d


def _write(tmp_path, name, payload):
    (tmp_path / name).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


ORDER = ["s1", "s3", "s5"]
KEYMAP = {"s1": "s1_chase_next_day", "s3": "s3_eod_buy", "s5": "s5_two_board_relay"}
SHADOW = {"s11"}


def test_collect_pairs_dedupes_same_day_same_code(tmp_path):
    _write(tmp_path, "2026-12-16.json", _arch("20261216", {
        "s1_chase_next_day": [{"code": "600001", "d1_gain": 5.0}],
        "s3_eod_buy": [{"code": "600001", "d1_gain": 5.0},   # 同票: 只留 s1 那笔
                       {"code": "600002", "d1_gain": -2.0}],
    }))
    files = efh.iter_archives(str(tmp_path))
    pairs, n, skipped = efh.collect_pairs(files, ORDER, KEYMAP, SHADOW, cost_pct=0.3)
    assert n == 2 and skipped == 1
    assert pairs == [("2026-12-16", 4.7), ("2026-12-16", -2.3)]


def test_cost_is_deducted_and_gain_missing_is_skipped(tmp_path):
    _write(tmp_path, "2026-12-17.json", _arch("20261217", {
        "s3_eod_buy": [{"code": "600003", "d1_gain": 1.0},
                       {"code": "600004"},                      # 缺 d1_gain → 跳过
                       {"code": "600005", "d1_gain": None}],
    }))
    pairs, n, _ = efh.collect_pairs(efh.iter_archives(str(tmp_path)), ORDER, KEYMAP, SHADOW, cost_pct=0.5)
    assert n == 1 and pairs[0][1] == 0.5


def test_shadow_and_backup_files_ignored(tmp_path):
    _write(tmp_path, "2026-12-18.json", _arch("20261218", {
        "s11_pre_ambush": [{"code": "600001", "d1_gain": 9.0}],
    }))
    _write(tmp_path, "2026-12-18_re1.json", _arch("20261218", {
        "s3_eod_buy": [{"code": "600001", "d1_gain": 9.0}],
    }))
    files = efh.iter_archives(str(tmp_path))
    assert [Path(f).name for f in files] == ["2026-12-18.json"]
    pairs, n, _ = efh.collect_pairs(files, ORDER, KEYMAP, SHADOW | {"s11"}, cost_pct=0.0)
    assert n == 0, "影子策略不进组合曲线"


def test_md_marks_ratio_as_insufficient_when_few_days(tmp_path):
    stats = {"daily_n": 4, "daily_days": 2, "equity_end": 1.01, "total_return_pct": 1.0,
             "mdd_pct": -0.5, "mdd_peak_date": "2026-12-16", "mdd_trough_date": "2026-12-17",
             "mdd_days": 1, "mdd_recovered": True, "worst_day_pct": -1.0,
             "best_day_pct": 2.0, "loss_streak": 1, "sharpe": 5.5, "calmar": 3.0,
             "annual_return_pct": 900.0}
    md = efh.build_markdown(stats, [("2026-12-16", 1.0, 2), ("2026-12-17", 0.0, 2)], 0.3, 2)
    assert "样本不足" in md
    assert "900.0%" not in md
    assert "最大回撤" in md


def test_main_returns_zero_without_enough_samples(tmp_path, capsys):
    _write(tmp_path, "2026-12-16.json", _arch("20261216", {
        "s3_eod_buy": [{"code": "600001", "d1_gain": 3.0}],
    }))
    rc = efh.main(["--history", str(tmp_path), "--out", str(tmp_path / "out.md")])
    assert rc == 0
    assert not (tmp_path / "out.md").exists(), "只有 1 个交易日 → 不产报告"
