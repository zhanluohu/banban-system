# -*- coding: utf-8 -*-
"""下行风险口径快照 (risk_metrics) + run_all 接入回归.

锁这些事:
  1. 最新报告选择: 结束日最新优先; 同结束日选起始最早 (交易日最多)
  2. 真实报告 hb_20251208_20261218.md 的 §3 + 合成段解析结果与文档口径一致
  3. 报告只覆盖 s1/s3/s5/s6/s8/s9/s10; s2/s4/s7/s11 → downside=None, 不猜
  4. 无报告 → status='unavailable', 不崩、不编数字
  5. run_all.run 接入 attach_downside_risk / out['downside_risk']
"""
import inspect
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import risk_metrics  # noqa: E402
import run_all  # noqa: E402

REAL_REPORT = os.path.join(ROOT, 'backtest_out', 'hb_20251208_20261218.md')


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    return path


def test_最新报告选择_结束日优先_同日选交易日最多(tmp_path):
    d = tmp_path / 'backtest_out'
    for name in ('hb_20241201_20250110.md', 'hb_20250101_20250110.md',
                 'hb_20250101_20250115.md', 'hb_20250105_20250115.md',
                 'selfcheck_20250101_20250115.md', 'hb_20250101_20250115.json'):
        _write(str(d / name), '# dummy')
    picked = risk_metrics.pick_latest_report(str(tmp_path))
    assert os.path.basename(picked) == 'hb_20250101_20250115.md'


def test_无目录返回None(tmp_path):
    assert risk_metrics.pick_latest_report(str(tmp_path)) is None
    assert risk_metrics.load_snapshot(str(tmp_path)) is None


def test_真实报告_选中的是250日报告():
    assert os.path.exists(REAL_REPORT)
    assert os.path.abspath(risk_metrics.pick_latest_report()) == os.path.abspath(REAL_REPORT)


def test_真实报告_逐策略合法T1统计():
    snap = risk_metrics.parse_report_stats(REAL_REPORT)
    st = snap['strategies']
    assert sorted(st) == ['s1', 's10', 's3', 's5', 's6', 's8', 's9']
    for missing in ('s2', 's4', 's7', 's11'):
        assert missing not in st
    s3 = st['s3']['legal_t1']
    assert s3['n'] == 2813
    assert s3['win_rate'] == 41.5
    assert s3['mean'] == -0.71
    assert s3['median'] == -1.36
    assert s3['p10'] == -8.16
    assert s3['down7_pct'] == 14.3
    assert s3['limit_down_pct'] == 2.8
    assert s3['avg_win'] == 5.35
    assert s3['avg_loss'] == -5.01
    assert s3['profit_factor'] == 0.76
    s1 = st['s1']['legal_t1']
    assert (s1['n'], s1['win_rate'], s1['mean'], s1['down7_pct'], s1['limit_down_pct']) == \
        (156, 37.8, -0.98, 17.3, 4.5)
    # 诊断持有期也解析
    assert st['s3']['d3']['n'] == 2807
    assert st['s3']['d3']['down7_pct'] == 20.6
    assert st['s3']['d5']['n'] == 2795
    assert st['s6']['legal_t1']['n'] == 3646


def test_真实报告_合成组合段():
    snap = risk_metrics.parse_report_stats(REAL_REPORT)
    syn = snap['synthetic']
    assert syn['n'] == 8099
    assert syn['raw_n'] == 9629
    assert syn['dedup_removed'] == 1530
    assert syn['win_rate'] == 40.8
    assert syn['mean'] == -0.72
    assert syn['median'] == -1.16
    assert syn['p10'] == -7.89
    assert syn['down7_pct'] == 12.7
    assert syn['limit_down_pct'] == 4.2
    assert syn['negative_strategies'] == '7/7'
    assert snap['window'] == {'start': '20251208', 'end': '20261218', 'trading_days': 250}


def test_attach_有报告_覆盖策略写downside_未覆盖为None():
    snap = risk_metrics.parse_report_stats(REAL_REPORT)
    sv = {
        's1': [{'code': '600000'}],
        's2': [{'code': '600001'}],
        's3': [{'code': '600002'}],
        's3_eod_buy': [{'code': '600003'}],
        's11': [{'code': '600004'}],
    }
    block = risk_metrics.attach_downside_risk(sv, snapshot=snap)
    assert block['status'] == 'ok'
    assert block['source'] == 'hb_20251208_20261218.md'
    assert block['caliber'] == 'legal_t1_net'
    assert block['synthetic']['n'] == 8099
    assert block['attached'] == 3   # s1 + s3 + s3_eod_buy(映射到 s3)
    assert 's2' in block['no_report_strategies'] and 's11' in block['no_report_strategies']

    s3_row = sv['s3'][0]['downside']
    assert s3_row['legal_t1']['down7_pct'] == 14.3
    assert s3_row['legal_t1']['n'] == 2813
    assert s3_row['d3']['n'] == 2807
    assert s3_row['d5']['n'] == 2795
    assert s3_row['source'] == 'hb_20251208_20261218.md'
    # 测试里传完整 key (s3_eod_buy) 也能映射到 s3
    assert sv['s3_eod_buy'][0]['downside']['legal_t1']['win_rate'] == 41.5
    assert sv['s2'][0]['downside'] is None
    assert sv['s11'][0]['downside'] is None


def test_attach_无报告_标unavailable不崩(tmp_path):
    sv = {'s3': [{'code': '600000'}]}
    block = risk_metrics.attach_downside_risk(sv, out_dir=str(tmp_path))
    assert block['status'] == 'unavailable'
    assert block['source'] is None
    assert block['synthetic'] is None
    assert block['strategies'] == {}
    assert sv['s3'][0]['downside'] is None


def test_run_all接入downside风险快照():
    src = inspect.getsource(run_all.run)
    assert 'risk_metrics.attach_downside_risk' in src
    assert "out['downside_risk']" in src
    assert hasattr(run_all, 'risk_metrics')
