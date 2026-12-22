#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""strategies —— 落盘数据 / 通达信驱动的「影子策略层」。

对外入口：
    from strategies import engine
    result = engine.run(codes, date, market=..., phase=...)

子模块：
    tdx_factors   通达信量价因子（左侧/缩量/位置/涨停形态）
    chip_fund     筹码集中选股（户数↓ ∩ 盈利）
    event_veto    解禁/硬雷一票否决
    engine        编排 + 阶段门控（buy/watch/veto 三档）

设计原则：零联网、PIT、缺数据不当 0、单票异常隔离、不进主链。
"""


def __getattr__(name):
    import importlib
    try:
        return importlib.import_module(f"strategies.{name}")
    except ImportError as e:
        raise AttributeError(f"strategies 无子模块 {name!r}: {e}") from None
