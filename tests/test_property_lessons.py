"""lessons.md 里「已修复 bug」→ 属性测试 (property-based, 只用标准库).

不引入 Hypothesis:
  - 有限空间: itertools.product / 区间遍历 **穷举** 全部输入;
  - 连续或大空间: 固定 seed 的 random **随机搜索** 找反例。
断言对象 = lessons 条目「修复」里写下的契约, 不是当前实现的行为:
实现与契约不符 → 测试失败即反例, 不许改断言迁就实现 (由回归测试工程师复现上报)。

每个用例的类 docstring 与 test_ 名称都标注 lesson 编号, 失败信息带 seed + 反例输入。
"""
import contextlib
import io
import json
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
for _p in (ROOT, TOOLS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import run_all  # noqa: E402
import backtest  # noqa: E402
import backtest_history  # noqa: E402
import validate_result  # noqa: E402


# ============================================================
# 小工具: 合成腾讯行情响应 (fetch_realtime 离线化)
# ============================================================
class _Resp:
    """urlopen 上下文管理器最小替身."""

    def __init__(self, body):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _gbk_quote(code, fields):
    """拼一条腾讯行情原文 (GBK 编码, 教训 #40)."""
    return ('v_%s="%s";' % (run_all.tc(code), '~'.join(fields))).encode("gbk")


def _quote_fields(code, n, name="测试股份", price=10.0, prev=10.0, open_=10.1,
                  high=10.6, low=9.9, turnover_wan=12345.67, turnover=3.21,
                  float_mv=45.67, total_mv=56.78, limit_up=11.0, vol_ratio=1.23):
    """构造长度 n 的腾讯 f 数组; 只在 n 覆盖到的下标写值."""
    f = ["0"] * n
    f[0], f[1], f[2] = "1", name, code
    f[3], f[4], f[5] = str(price), str(prev), str(open_)
    f[6], f[7], f[8] = "1000", "600", "400"
    f[33], f[34] = str(high), str(low)
    f[37], f[38] = str(turnover_wan), str(turnover)
    if n > 44:
        f[44] = str(float_mv)
    if n > 45:
        f[45] = str(total_mv)
    if n > 47:
        f[47] = str(limit_up)
    if n > 49:
        f[49] = str(vol_ratio)
    return f


class Lesson03SealMinuteWindowTest(unittest.TestCase):
    """lessons #3: 尾盘窗口 13:30 应该 13:00 —— 分钟换算错一位就整段误杀."""

    def test_lesson3_1300_is_780_not_810(self):
        self.assertEqual(run_all.seal_to_min("13:00"), 780, "13:00 必须是 780 分")
        self.assertEqual(run_all.seal_to_min("13:29"), 809)
        self.assertEqual(run_all.seal_to_min("13:30"), 810, "810 是 13:30, 不是 13:00")

    def test_lesson3_1300_1330_window_all_ge_780(self):
        """属性: 13:00~13:29 的任意封板时间都必须 ≥780 (旧实现按 <810 会整段误杀)."""
        bad = []
        for m in range(30):
            text = "13:%02d" % m
            got = run_all.seal_to_min(text)
            if not (780 <= got < 810):
                bad.append((text, got))
        self.assertEqual(bad, [], f"13:00~13:29 映射落出 [780,810): {bad[:5]}")


class Lesson04LimitUpRateTest(unittest.TestCase):
    """lessons #4: 涨停价不区分板块 —— 主板 10% / 创业科创 20% / 北交所 30% / 退市整理 5%."""

    BOARDS = [
        ("600000", 0.10), ("601111", 0.10), ("603001", 0.10), ("605001", 0.10),
        ("000001", 0.10), ("001001", 0.10), ("002001", 0.10), ("003001", 0.10),
        ("300001", 0.20), ("301001", 0.20), ("688001", 0.20),
        ("830001", 0.30), ("430001", 0.30),
    ]

    def test_lesson4_board_rate_exhaustive_grid(self):
        """穷举: 13 个板块代码 × 198 个昨收 (1.00~99.00 元) = 2574 例."""
        bad = []
        prices = [round(1 + 0.5 * i, 2) for i in range(198)]
        for code, rate in self.BOARDS:
            for prev in prices:
                got = run_all.limit_up_price(code, "正常股份", prev)
                expected = round(prev * (1 + rate), 2)
                if abs(got - expected) > 1e-9:
                    bad.append((code, prev, rate, got, expected))
        self.assertEqual(bad, [], f"板块涨停价反例 {len(bad)} 例: {bad[:3]}")

    def test_lesson4_delist_5pct_and_raw_override(self):
        """退/整理按 5%; 行情源真实涨停价 (raw_limit>0) 优先于任何规则计算."""
        bad = []
        for prev in (1.0, 3.33, 10.0, 88.88):
            got = run_all.limit_up_price("600001", "*ST退市", prev)
            if abs(got - round(prev * 1.05, 2)) > 1e-9:
                bad.append(("delist", prev, got))
            raw = round(prev * 1.1, 2)
            got2 = run_all.limit_up_price("300001", "创业", prev, raw)
            if abs(got2 - raw) > 1e-9:
                bad.append(("raw_override", prev, got2, raw))
        self.assertEqual(bad, [], f"反例: {bad}")

    def test_lesson4_is_positive_and_cent_precision(self):
        """属性: prev>0 时涨停价 > prev, 且只到分 (两位小数)."""
        rng = random.Random(20261230)
        bad = []
        for _ in range(2000):
            code = rng.choice([c for c, _ in self.BOARDS])
            prev = round(rng.uniform(1, 300), 2)
            got = run_all.limit_up_price(code, "正常", prev)
            cents = got * 100
            if not (got > prev) or abs(cents - round(cents)) > 1e-6:
                bad.append((code, prev, got))
        self.assertEqual(bad, [], f"反例: {bad[:5]}")


class Lesson47FbtParsingTest(unittest.TestCase):
    """lessons #47: 东财 fbt = HHmmss 整数/字符串, 不是分钟数; 必须统一解析成分钟."""

    def test_lesson47_exhaustive_all_minutes(self):
        """穷举 24×60 = 1440 个时刻 × 4 种写法 (HH:MM:SS / HH:MM / HHMMSS / HMMSS)."""
        bad = []
        for h in range(24):
            for m in range(60):
                expected = h * 60 + m
                forms = [
                    "%02d:%02d:00" % (h, m),     # 09:30:09 同族
                    "%02d:%02d" % (h, m),
                    "%02d%02d00" % (h, m),       # 整数 fbt 93009 的 6 位形态
                ]
                if h < 10:
                    forms.append("%d%02d09" % (h, m))   # 5 位: 93009
                for text in forms:
                    got = run_all.seal_to_min(text)
                    if got != expected:
                        bad.append((text, got, expected))
        self.assertEqual(bad, [], f"共 {len(bad)} 例解析错误: {bad[:5]}")

    def test_lesson47_int_and_string_equivalent(self):
        """属性: 同一时刻的整数 fbt 与补零字符串必须解析成同一分钟.

        输入域 = A 股真实封板时段 09:00~14:59 (fbt 整数形态均 ≥5 位)。
        00:00~08:59 的整数形态会丢前导零 (fbt=0 本身是"字段缺失"哨兵), 不在本契约内。
        """
        bad = []
        for h in range(9, 15):
            for m in (0, 1, 30, 59):
                base = h * 60 + m
                int_form = int("%02d%02d00" % (h, m))
                if run_all.seal_to_min(int_form) != base:
                    bad.append(("int", int_form, run_all.seal_to_min(int_form), base))
                if h < 10 and run_all.seal_to_min(int("%d%02d09" % (h, m))) != base:
                    bad.append(("int5", h, m, run_all.seal_to_min(int("%d%02d09" % (h, m)))))
        self.assertEqual(bad, [], f"反例: {bad}")

    def test_lesson47_monotonic_and_sentinel(self):
        """属性: 时刻越晚分钟数不减; 非法输入一律 9999 (不得当成 0 分)."""
        bad = []
        times = ["%02d:%02d" % (h, m) for h in range(24) for m in range(60)]
        vals = [run_all.seal_to_min(t) for t in times]
        for i in range(1, len(vals)):
            if vals[i] < vals[i - 1]:
                bad.append((times[i - 1], times[i], vals[i - 1], vals[i]))
        for bogus in ("", None, 0, "abc", "24:00", "12:60", "99:99", "  "):
            if run_all.seal_to_min(bogus) != 9999:
                bad.append(("sentinel", bogus, run_all.seal_to_min(bogus)))
        self.assertEqual(bad, [], f"反例: {bad[:5]}")


class Lesson02And08RealtimeFieldsTest(unittest.TestCase):
    """lessons #2 / #8 / #40 / #60 / #62 / #65: 腾讯字段口径 + 长度护栏 + GBK 解码.

    #2  f37=成交额(万元)、f44=总市值(亿元) 曾搞反
    #8  f 数组不满 45 位 (次新/停牌) 必须整条跳过, 不得下标越界
    #40 腾讯固定 GBK, 按 UTF-8 解会乱码
    #60 f44=流通市值 / f45=总市值
    #62 f44 是流通市值, 妖股榜才用总市值
    #65 换手=f38 / 量比=f49 (旧 #49 说"无换手/量比"只对当时字段集成立)
    """

    @contextlib.contextmanager
    def _stub(self, body):
        with mock.patch("urllib.request.urlopen", return_value=_Resp(body)):
            yield

    def test_lesson2_37_44_60_62_65_field_semantics(self):
        """随机 300 例 (长度 50~60): 每个派生字段必须来自契约规定的下标."""
        rng = random.Random(20261230)
        bad = []
        for case in range(300):
            n = rng.randint(50, 60)
            prev = round(rng.uniform(2, 100), 2)
            price = round(prev * rng.uniform(0.95, 1.10), 2)
            high = round(max(price, prev) * rng.uniform(1.0, 1.05), 2)
            low = round(min(price, prev) * rng.uniform(0.95, 1.0), 2)
            t_wan = round(rng.uniform(1, 500000), 2)
            turnover = round(rng.uniform(0.01, 40), 2)
            float_mv = round(rng.uniform(5, 500), 2)
            total_mv = round(float_mv * rng.uniform(1.0, 2.0), 2)
            limit_up = round(prev * 1.1, 2)
            vr = round(rng.uniform(0.1, 5), 2)
            code = rng.choice(["600000", "000001", "002001"])
            fields = _quote_fields(code, n, price=price, prev=prev, high=high, low=low,
                                   turnover_wan=t_wan, turnover=turnover,
                                   float_mv=float_mv, total_mv=total_mv,
                                   limit_up=limit_up, vol_ratio=vr)
            body = _gbk_quote(code, fields)
            with self._stub(body):
                got = run_all.fetch_realtime([code]).get(code)
            if got is None:
                bad.append((case, "missing"))
                continue
            checks = {
                "vol_yi": round(t_wan / 1e4, 2),          # #2: f37 是成交额(万元)
                "turnover": round(turnover, 2),           # #65: f38
                "float_mv": round(float_mv, 2),           # #60/#62: f44 流通市值
                "total_mv": round(total_mv, 2),           # #60: f45 总市值
                "vol_ratio": round(vr, 2),                # #65: f49
                "limit_up": round(limit_up, 2),           # f47 真实涨停价优先
                "name": "测试股份",                        # #40: GBK 解码
            }
            for key, expected in checks.items():
                if got.get(key) != expected:
                    bad.append((case, key, got.get(key), expected))
            if got.get("sealed") != (price >= got["limit_up"] * 0.995):
                bad.append((case, "sealed"))
            if got.get("touched_high") != (high >= got["limit_up"] * 0.995):
                bad.append((case, "touched_high"))
        self.assertEqual(bad, [], f"seed=20261230, 反例 {len(bad)}: {bad[:5]}")

    def test_lesson8_short_field_guard(self):
        """穷举长度 40~50: len<46 必须整条跳过 (不抛异常不造半条), >=46 才产出."""
        code = "600000"
        bad = []
        for n in range(40, 51):
            body = _gbk_quote(code, _quote_fields(code, n))
            with self._stub(body):
                got = run_all.fetch_realtime([code])
            present = code in got
            if present != (n >= 46):
                bad.append((n, present))
            if present and n < 50 and got[code].get("vol_ratio") is not None:
                bad.append((n, "vol_ratio_should_be_None"))
            if present and n < 48:
                # f47 不存在 → 按规则算 10% 涨停价 (昨收 10.00 → 11.00)
                expected_lu = run_all.limit_up_price(code, "测试股份", 10.0)
                if got[code].get("limit_up") != expected_lu:
                    bad.append((n, "limit_up_fallback", got[code].get("limit_up"), expected_lu))
        self.assertEqual(bad, [], f"长度护栏反例: {bad}")


class Lesson17MainboardWhitelistTest(unittest.TestCase):
    """lessons #17 / #19: 硬编码池混进 14 只创业板; 策略2/4 候选缺 is_mainboard 过滤."""

    PREFIX = ("600", "601", "603", "605", "000", "001", "002", "003")
    FORBIDDEN = ("300", "301", "688", "689", "8", "4", "920", "900", "200",
                 "110", "111", "113", "118", "120", "123", "127", "128", "5")

    def test_lesson17_exhaustive_1e6_code_space(self):
        """穷举 000000~999999 共 1,000,000 个代码: 主板判定 == 白名单前缀."""
        bad = []
        for i in range(10 ** 6):
            code = "%06d" % i
            if run_all.is_mainboard(code) != code.startswith(self.PREFIX):
                bad.append(code)
                if len(bad) >= 5:
                    break
        self.assertEqual(bad, [], f"白名单反例: {bad}")

    def test_lesson17_forbidden_boards_rejected(self):
        """属性: 创业/科创/北交所/B 股/可转债/基金 前缀一律 False."""
        bad = [p for p in self.FORBIDDEN if run_all.is_mainboard(p + "000")]
        self.assertEqual(bad, [], f"禁区板块被放行: {bad}")


class Lesson51HttpRetryTest(unittest.TestCase):
    """lessons #51: http_get 旧版 bare except 静默 return None → 全空还 exit 0.

    修复契约: 重试 max_retries 次后必须返回 None **并留日志/issue**, 不得静默;
    成功一次即返回原字节。
    """

    def _call(self, side_effect, max_retries):
        with mock.patch("urllib.request.urlopen", side_effect=side_effect) as m, \
                mock.patch("time.sleep", return_value=None):
            got = run_all.http_get_bytes("http://example.invalid/x", max_retries=max_retries)
        return got, m.call_count

    def test_lesson51_exhaustive_retry_counts(self):
        """穷举 max_retries=0~3: 全失败 → None 且尝试次数 = max_retries+1."""
        bad = []
        for max_retries in range(4):
            got, calls = self._call(OSError("boom"), max_retries)
            if got is not None or calls != max_retries + 1:
                bad.append(("all_fail", max_retries, got, calls))
            for ok_at in range(max_retries + 1):
                seq = [OSError("boom")] * ok_at + [_Resp(b"ok-body")]
                got, calls = self._call(seq, max_retries)
                if got != b"ok-body" or calls != ok_at + 1:
                    bad.append(("ok_at", max_retries, ok_at, got, calls))
        self.assertEqual(bad, [], f"重试契约反例: {bad}")

    def test_lesson51_failure_is_recorded_not_silent(self):
        """失败必须进 RUNTIME_ISSUES (record_issue), 否则又回到"静默吞异常"."""
        run_all.RUNTIME_ISSUES.clear()
        self._call(OSError("boom"), 1)
        scopes = [i.get("scope") for i in run_all.RUNTIME_ISSUES]
        self.assertTrue(run_all.RUNTIME_ISSUES, "彻底失败后 RUNTIME_ISSUES 仍为空 = 静默")
        self.assertTrue(any("http_get" in str(s) for s in scopes), run_all.RUNTIME_ISSUES)


class Lesson56ReasonsListContractTest(unittest.TestCase):
    """lessons #56: reasons 字符串让前端 .map() 崩整页 → 同名字段一律 list."""

    TYPES = [
        ("str", "单个理由"), ("int", 7), ("float", 1.5), ("bool", True),
        ("dict", {"a": 1}), ("tuple", ("a", "b")), ("set", {"a"}),
        ("bytes", b"x"), ("none", None),
    ]

    def test_lesson56_validate_result_rejects_non_list(self):
        """穷举 9 种非 list 值 + 合法 list: 只有 list 能过结构闸门."""
        bad = []
        for label, value in self.TYPES:
            item = {"code": "600000", "score": None, "reasons": value}
            try:
                validate_result._check_item("s1", 0, item)
                raised = None
            except validate_result.SchemaError as e:
                raised = str(e)
            if raised is None or ".reasons" not in raised:
                bad.append((label, raised))
        ok_item = {"code": "600000", "score": None, "reasons": ["a", "b"]}
        try:
            validate_result._check_item("s1", 0, ok_item)
        except validate_result.SchemaError as e:
            bad.append(("list_should_pass", str(e)))
        if "reasons" not in ok_item:
            bad.append(("mutated", ok_item))
        self.assertEqual(bad, [], f"reasons 契约反例: {bad}")

    def test_lesson56_archive_normalizes_any_reasons_to_list(self):
        """属性: 归档层把 str/list/tuple/None/其他 一律归一成 list, 且元素是 str."""
        cases = [
            ("str", "单个理由", ["单个理由"]),
            ("list", ["a", "b"], ["a", "b"]),
            ("tuple", ("a", None, 3), ["a", "3"]),
            ("none", None, []),
            ("int", 123, []),
            ("dict", {"a": 1}, []),
        ]
        bad = []
        for label, value, expected in cases:
            with tempfile.TemporaryDirectory() as td:
                out = Path(td) / "a.json"
                with contextlib.redirect_stdout(io.StringIO()):
                    backtest.archive_daily(
                        sent={"phase": "震荡期"},
                        strategies={"s1": [{"code": "600000", "name": "x",
                                            "score": 1, "reasons": value}]},
                        output_path=str(out))
                rows = json.loads(out.read_text(encoding="utf-8")).get("s1") or []
            got = rows[0]["reasons"] if rows else None
            if got != expected:
                bad.append((label, value, got, expected))
            if not isinstance(got, list):
                bad.append((label, "type", type(got).__name__))
        self.assertEqual(bad, [], f"归档 reasons 归一化反例: {bad}")


class Lesson66T1StockGateTest(unittest.TestCase):
    """lessons #66: 个股级 T+1 闸门 15%/15% —— 距 MA20>15% 且 (龙虎榜净卖 或 换手>15%)."""

    def test_lesson66_random_5000_matches_spec(self):
        """随机 5000 例: t1_danger 必须等于规格布尔式, 不得放宽/收紧."""
        rng = random.Random(20261230)
        rule_dev = run_all.T1_RULES["个股距MA20%"]
        rule_turn = run_all.T1_RULES["个股换手%"]
        bad = []
        for case in range(5000):
            k = rng.randint(20, 30)
            closes = [round(rng.uniform(2, 80), 2) for _ in range(k)]
            ma20 = sum(closes[-20:]) / 20
            price = round(ma20 * rng.uniform(0.70, 1.40), 2)
            turnover = None if rng.random() < 0.3 else round(rng.uniform(0, 30), 2)
            lhb = None if rng.random() < 0.3 else round(rng.uniform(-5, 5), 2)
            got = run_all.t1_stock_flags(price, closes, turnover, lhb)

            dev = round((price / ma20 - 1) * 100, 1)
            hot = turnover is not None and turnover > rule_turn
            sell = lhb is not None and lhb < 0
            known = turnover is not None or lhb is not None
            expected = bool(dev > rule_dev and known and (hot or sell))
            expected_status = "ok" if known else "missing_turnover_and_lhb"
            if got["ma20_dev"] != dev or got["t1_danger"] != expected \
                    or got["t1_status"] != expected_status:
                bad.append((case, dev, expected, got["ma20_dev"], got["t1_danger"],
                            got["t1_status"]))
            if (dev > rule_dev) != any("距MA20" in f for f in got["t1_flags"]):
                bad.append((case, "flag_dev", got["t1_flags"]))
        self.assertEqual(bad, [], f"seed=20261230, 反例 {len(bad)}: {bad[:5]}")

    def test_lesson66_unknown_when_insufficient_kline(self):
        """属性: 无实时价或日K<20根 → unknown, 不判危险 (不拿缺数据当 0)."""
        bad = []
        for price in (0, -1, None, "x"):
            for k in range(0, 20):
                got = run_all.t1_stock_flags(price, [10.0] * k, 20, -1)
                if got["t1_danger"] or got["t1_status"] != "unknown" or got["ma20"] is not None:
                    bad.append((price, k, got["t1_danger"], got["t1_status"]))
        self.assertEqual(bad, [], f"反例: {bad[:5]}")


class Lesson79WeightShrinkageTest(unittest.TestCase):
    """lessons #79: 权重不能拿 3~5 个样本说了算 —— n<30 向中性 0.5 收缩."""

    def test_lesson79_exhaustive_grid(self):
        """穷举 n=0~60 × 胜率网格 0.00~1.00 (步长 0.05) = 1281 例."""
        bad = []
        for n in range(0, 61):
            for i in range(21):
                wr = round(i * 0.05, 2)
                got = backtest.shrunk_weight(wr, n)
                conf = min(1.0, max(0.0, n / float(backtest.WEIGHT_MIN_SAMPLES)))
                sample_w = wr ** 2 if n >= 3 else 0.5
                expected = round(0.5 + (sample_w - 0.5) * conf, 2)
                if abs(got - expected) > 1e-9:
                    bad.append((n, wr, got, expected))
                if n == 0 and got != 0.5:
                    bad.append((n, wr, "n0_not_neutral", got))
                if n >= backtest.WEIGHT_MIN_SAMPLES and abs(got - round(wr ** 2, 2)) > 1e-9:
                    bad.append((n, wr, "n30_not_full", got, round(wr ** 2, 2)))
                lo, hi = min(0.5, wr ** 2), max(0.5, wr ** 2)
                # 权重按 2 位小数取整, 边界容差 = 半分
                if not (lo - 0.005 - 1e-9 <= got <= hi + 0.005 + 1e-9):
                    bad.append((n, wr, "out_of_bounds", got, lo, hi))
        self.assertEqual(bad, [], f"权重收缩反例 {len(bad)}: {bad[:5]}")

    def test_lesson79_random_monotone_confidence(self):
        """随机 3000 例: n 越大越靠近 win_rate², 且 30 样本处不跳变 (连续性)."""
        rng = random.Random(20261230)
        bad = []
        for case in range(3000):
            wr = rng.random()
            a = backtest.shrunk_weight(wr, 5)
            b = backtest.shrunk_weight(wr, 30)
            if abs(b - wr ** 2) > 0.006:
                bad.append((case, "n30", wr, b))
            # 样本越多, 权重必须越靠近 win_rate² (而不是越靠近/越远离中性 0.5)
            if abs(a - wr ** 2) < abs(b - wr ** 2) - 1e-9:
                bad.append((case, "not_converging", wr, a, b))
            if not (0.0 - 1e-9 <= a <= 1.0 + 1e-9):
                bad.append((case, "range", wr, a))
        for bogus in (None, "x", [], {}):
            if backtest.shrunk_weight(bogus, 10) != 0.5:
                bad.append(("invalid_wr", bogus, backtest.shrunk_weight(bogus, 10)))
        self.assertEqual(bad, [], f"seed=20261230, 反例: {bad[:5]}")


class Lesson90AccountDrawdownTest(unittest.TestCase):
    """lessons #90: 风控口径一处定义 + 落账可执行 (账户峰值回撤 ≥10% 归零)."""

    def _guard(self, doc_text):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "account.json"
            path.write_text(doc_text, encoding="utf-8")
            with mock.patch.dict(os.environ, {"BANBAN_ACCOUNT_JSON": ""}):
                return run_all.account_drawdown_guard(path=str(path))

    def test_lesson90_random_drawdown_formula(self):
        """随机 2000 例: drawdown=(current/peak-1)*100, 达阈值即 breached."""
        rng = random.Random(20261230)
        threshold = float(run_all.RULES["账户回撤"]["峰值回撤%"])
        bad = []
        for case in range(2000):
            peak = round(rng.uniform(1, 1000), 2)
            cur = round(rng.uniform(1, 2000), 2)
            got = self._guard(json.dumps({"peak_equity": peak, "current_equity": cur}))
            dd = round((cur / peak - 1.0) * 100.0, 2)
            expected_breached = dd <= -threshold
            if got["drawdown_pct"] != dd or got["breached"] != expected_breached:
                bad.append((case, peak, cur, got["drawdown_pct"], dd,
                            got["breached"], expected_breached))
            if expected_breached and got["status"] != "breached":
                bad.append((case, "status", got["status"]))
            if not expected_breached and got["status"] != "ok":
                bad.append((case, "status_ok", got["status"]))
        self.assertEqual(bad, [], f"seed=20261230, 反例 {len(bad)}: {bad[:5]}")

    def test_lesson90_invalid_inputs_stay_unknown(self):
        """属性: 缺键/非正/NaN/inf/bool/坏 JSON 一律 unknown, 不按 0 猜也不误拦.

        输入域 = 契约规定的 JSON 对象 (state/account.json 由 tools/account_guard.py 写入 dict)。
        非对象 JSON (如 "[]") 不在本断言域: 实测会 AttributeError 崩, 已在交付文档
        「额外发现」里单独记录, 不在此处放宽断言。
        """
        bad = []
        docs = [
            "{}", '{"peak_equity": 100}', '{"current_equity": 100}',
            '{"peak_equity": 0, "current_equity": 100}',
            '{"peak_equity": 100, "current_equity": -5}',
            '{"peak_equity": NaN, "current_equity": 100}',
            '{"peak_equity": 100, "current_equity": Infinity}',
            '{"peak_equity": true, "current_equity": 100}',
            "not-json",
        ]
        for text in docs:
            got = self._guard(text)
            if got["status"] != "unknown" or got["breached"] or got["drawdown_pct"] is not None:
                bad.append((text, got["status"], got["breached"], got["drawdown_pct"]))
        self.assertEqual(bad, [], f"反例: {bad}")


class Lesson94DatePassthroughTest(unittest.TestCase):
    """lessons #94: run() 入口 date_str 漏传 scan_today_limit_up → 跨日/盘中请求永远 stale."""

    def _run_capture(self, argv_date):
        captured = {}

        def fake_scan(date=None, with_meta=False, **kw):
            captured["date"] = date
            captured["with_meta"] = with_meta
            return [], {"status": "no_data", "requested": str(date), "qdate": "",
                        "fetch_ok": True, "raw_count": 0,
                        "reason": "empty_pool: 涨停池 0 只"}

        with tempfile.TemporaryDirectory() as td:
            fake = Path(td) / "run_all.py"
            fake.write_text("", encoding="utf-8")
            argv = ["run_all.py"] + ([argv_date] if argv_date else [])
            with mock.patch.object(run_all, "__file__", str(fake)), \
                    mock.patch.object(run_all, "scan_today_limit_up", side_effect=fake_scan), \
                    mock.patch.object(sys, "argv", argv), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    run_all.run()
        return captured

    def test_lesson94_random_dates_forwarded_verbatim(self):
        """随机 40 个交易日日期: scan_today_limit_up 收到的 date 必须原样等于 argv[1]."""
        rng = random.Random(20261230)
        bad = []
        for _ in range(40):
            y = rng.randint(2018, 2028)
            m = rng.randint(1, 12)
            d = rng.randint(1, 28)
            date = "%04d%02d%02d" % (y, m, d)
            got = self._run_capture(date)
            if got.get("date") != date or got.get("with_meta") is not True:
                bad.append((date, got))
        self.assertEqual(bad, [], f"date 未透传反例: {bad[:3]}")

    def test_lesson94_default_date_is_today(self):
        got = self._run_capture(None)
        import time as _t
        self.assertEqual(got.get("date"), _t.strftime("%Y%m%d"))


if __name__ == "__main__":
    unittest.main()
