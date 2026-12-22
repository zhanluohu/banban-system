#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通达信本地数据读取层 —— 把 D:\\new_tdx 的 .day / .blk 喂给策略层。

对齐规划 P2 缺口：
  - P2-2 概念/板块成分：blocknew/*.blk + hq_cache（板块库）—— 读 .blk 板块成员。
  - P2-5 历史盘口/竞价：日线 .day 可算量价；分钟/竞价需先在通达信「下载盘后数据」，
    本模块 availability() 会明确报 minute=False（缺就报缺，绝不当 0）。

纪律（与 dataset_store 一致）：
  - 文件缺失 / 目录不存在 → 返回 None / 空，绝不当 0。
  - PIT：bars_until() 只返回 date <= target 的记录，杜绝未来函数。
  - 单位：价格 .day 存的是「分」(int/100)，成交额是「元」(float)，成交量按原样返回。

通达信 .day 记录格式（32 字节，小端）：
  <  I    I    I    I    I    f    I    I  >
     date open high low close amount vol  reserved
  date = YYYYMMDD 整数；价格字段 = 实际价 * 100。

独立自检：python3 tools/tdx_reader.py 600519
"""
import os
import json
import struct
import glob

# 通达信根目录：优先环境变量，其次探测常见路径
_CANDIDATE_ROOTS = [
    os.environ.get("TDX_ROOT", ""),
    r"D:\new_tdx",
    r"C:\new_tdx",
    r"D:\通达信",
    r"C:\Program Files\new_tdx",
]


def find_root():
    for r in _CANDIDATE_ROOTS:
        if r and os.path.isdir(os.path.join(r, "vipdoc")):
            return r
    return None


ROOT = find_root()


# ---- 市场与路径 -------------------------------------------------------------
def market_of(code):
    """6/9→sh，0/2/3→sz，4/8→bj。code 允许 6 位数字或带前缀。"""
    c = str(code).strip().lower()
    for pre in ("sh", "sz", "bj"):
        if c.startswith(pre):
            return pre
    digits = "".join(ch for ch in c if ch.isdigit())
    if not digits:
        return None
    head = digits[0]
    if head in ("6", "9"):
        return "sh"
    if head in ("0", "2", "3"):
        return "sz"
    if head in ("4", "8"):
        return "bj"
    return None


def bare_code(code):
    """去掉市场前缀/后缀，返回 6 位数字。"""
    c = str(code).strip().upper()
    if "." in c:  # 600519.SH
        c = c.split(".")[0]
    for pre in ("SH", "SZ", "BJ"):
        if c.startswith(pre):
            c = c[len(pre):]
    digits = "".join(ch for ch in c if ch.isdigit())
    return digits.zfill(6) if digits else c


def day_path(code, root=None):
    root = root or ROOT
    mkt = market_of(code)
    if not root or not mkt:
        return None
    return os.path.join(root, "vipdoc", mkt, "lday", f"{mkt}{bare_code(code)}.day")


def minute_path(code, kind="lc1", root=None):
    """kind: lc1(1分钟, minline) / lc5(5分钟, fzline)。"""
    root = root or ROOT
    mkt = market_of(code)
    if not root or not mkt:
        return None
    sub = "minline" if kind == "lc1" else "fzline"
    return os.path.join(root, "vipdoc", mkt, sub, f"{mkt}{bare_code(code)}.{kind}")


# ---- 日线读取 ---------------------------------------------------------------
_REC = struct.Struct("<IIIIIfII")


def read_day(code, root=None, max_records=None):
    """返回升序 list[dict]，每项 {date, open, high, low, close, amount, vol}。
    文件不存在/不可解析 → None（缺 ≠ 空列表）。"""
    p = day_path(code, root)
    if not p or not os.path.exists(p):
        return None
    try:
        with open(p, "rb") as f:
            blob = f.read()
    except OSError:
        return None
    n = len(blob) // _REC.size
    if n == 0:
        return []
    out = []
    start = 0 if max_records is None else max(0, n - max_records)
    for i in range(start, n):
        d, o, h, l, c, amt, vol, _res = _REC.unpack_from(blob, i * _REC.size)
        if not (19900101 <= d <= 20991231):
            continue  # 脏记录跳过
        ds = f"{d // 10000:04d}-{d // 100 % 100:02d}-{d % 100:02d}"
        out.append({"date": ds, "open": o / 100.0, "high": h / 100.0,
                    "low": l / 100.0, "close": c / 100.0,
                    "amount": float(amt), "vol": int(vol)})
    return out


def bars_until(code, target, root=None):
    """PIT 视图：只保留 date <= target 的日线（升序）。无数据 → None。"""
    bars = read_day(code, root)
    if bars is None or not target:
        return bars
    return [b for b in bars if b["date"] <= target] or []


def last_date(code, root=None):
    bars = read_day(code, root, max_records=1)
    return bars[-1]["date"] if bars else None


# ---- 板块 / 概念文件 (.blk) -------------------------------------------------
def read_blk(path, root=None):
    """读通达信 .blk 板块成员文件（每行一个 市场前缀+代码，如 1600519 / 0000001）。
    首位 1=sh、0=sz（历史约定）。返回 6 位代码 list。缺文件 → []。"""
    if not os.path.isabs(path):
        base = root or ROOT or ""
        path = os.path.join(base, "T0002", "blocknew", path)
    if not os.path.exists(path):
        return []
    codes = []
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return []
    # .blk 常为 GBK 文本，行首一位是市场标志
    for line in raw.decode("gbk", "ignore").splitlines():
        s = line.strip()
        if not s or s == "1999999":  # 首行魔数
            continue
        digits = "".join(ch for ch in s if ch.isdigit())
        if len(digits) >= 7:
            codes.append(digits[-6:])
        elif len(digits) == 6:
            codes.append(digits)
    return codes


def list_blk_files(root=None):
    root = root or ROOT
    if not root:
        return []
    return sorted(glob.glob(os.path.join(root, "T0002", "blocknew", "*.blk")))


# ---- dBASE 通用解析 (base.dbf 证券基础资料库) --------------------------------
def read_dbf(path, encoding="gbk"):
    """标准 dBASE III 解析：返回 list[dict]。缺文件/非 dbf → None。
    删除标志(*)记录跳过；字段按描述符顺序切片，C/N 均按文本去空白。"""
    if not path or not os.path.exists(path):
        return None
    try:
        b = open(path, "rb").read()
    except OSError:
        return None
    if len(b) < 33 or b[0] not in (0x03, 0x30, 0x8b, 0x83, 0x8e, 0xf5):
        return None
    nrec = struct.unpack("<I", b[4:8])[0]
    hlen = struct.unpack("<H", b[8:10])[0]
    rlen = struct.unpack("<H", b[10:12])[0]
    if rlen <= 0 or hlen <= 0:
        return None
    fields = []
    for i in range((hlen - 33) // 32):
        fo = 32 + i * 32
        if b[fo] == 0x0D:
            break
        name = b[fo:fo + 11].split(b"\x00")[0].decode(encoding, "ignore")
        typ = chr(b[fo + 11])
        ln = b[fo + 16]
        fields.append((name, typ, ln))
    out = []
    for i in range(nrec):
        ro = hlen + i * rlen
        if ro + rlen > len(b):
            break
        if b[ro:ro + 1] == b"*":
            continue
        off = ro + 1
        rec = {}
        for name, typ, ln in fields:
            rec[name] = b[off:off + ln].decode(encoding, "ignore").strip()
            off += ln
        out.append(rec)
    return out


_BASE_CACHE = {}


def load_base(root=None):
    """载入 base.dbf → {6位代码: 记录dict}。只解析一次并缓存。无库 → {}。"""
    root = root or ROOT
    if not root:
        return {}
    key = ("base", root)
    if key in _BASE_CACHE:
        return _BASE_CACHE[key]
    p = os.path.join(root, "T0002", "hq_cache", "base.dbf")
    rows = read_dbf(p) or []
    m = {}
    for r in rows:
        code = "".join(ch for ch in r.get("GPDM", "") if ch.isdigit())[-6:]
        if code:
            m[code] = r
    _BASE_CACHE[key] = m
    return m


def _fnum(rec, key):
    v = (rec or {}).get(key)
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def base_info(code, root=None):
    """单票基础资料（行业/地域/流通A股/股东人数/总股本…）；无 → None。"""
    return load_base(root).get(bare_code(code))


def industry_of(code, root=None):
    rec = base_info(code, root)
    return (rec.get("HY") or None) if rec else None   # 通达信 4 位行业码


def region_of(code, root=None):
    rec = base_info(code, root)
    return (rec.get("DY") or None) if rec else None    # 通达信 3 位地域码


def float_shares_wan(code, root=None):
    """流通A股（万股）→ 换手率分母；缺 → None（不当 0）。"""
    return _fnum(base_info(code, root), "LTAG")


# ---- code2gp.dat 板块 / 概念成分 -------------------------------------------
_C2G_CACHE = {}


def read_code2gp(root=None):
    """解析 code2gp.dat → {'code2blocks': {code:set}, 'block2codes': {blk:set}}。
    行格式 `CAT|BLOCK|MKT|CODE`（MKT 0=sz,1=sh）。缺文件 → 空表。"""
    root = root or ROOT
    if not root:
        return {"code2blocks": {}, "block2codes": {}}
    key = ("c2g", root)
    if key in _C2G_CACHE:
        return _C2G_CACHE[key]
    p = os.path.join(root, "T0002", "hq_cache", "code2gp.dat")
    code2blocks, block2codes = {}, {}
    if os.path.exists(p):
        try:
            txt = open(p, "rb").read().decode("gbk", "ignore")
        except OSError:
            txt = ""
        for line in txt.replace("\r\n", "\n").split("\n"):
            line = line.strip()
            if line.count("|") < 3:
                continue
            cat, blk, _mkt, code = line.split("|", 3)
            code = "".join(ch for ch in code if ch.isdigit())[-6:]
            if not code or not blk:
                continue
            tag = f"{cat}/{blk}"
            code2blocks.setdefault(code, set()).add(tag)
            block2codes.setdefault(tag, set()).add(code)
    res = {"code2blocks": code2blocks, "block2codes": block2codes}
    _C2G_CACHE[key] = res
    return res


def blocks_of(code, root=None):
    """该票所属题材/商品板块码（CAT/BLOCK）列表；无 → []。"""
    return sorted(read_code2gp(root)["code2blocks"].get(bare_code(code), set()))


# ---- 分钟 / 竞价 (pytdx 成熟解析，缺库/缺数据诚实报缺) -----------------------
def read_minute(code, kind="lc5", root=None):
    """读 .lc1/.lc5 分钟线，返回 list[{datetime,open,high,low,close,vol,amount}]。
    走 pytdx.TdxMinFileReader（可信解析，不手搓二进制）。
    缺文件 → None；缺 pytdx → None（并在 availability 标 hint）。绝不臆造。"""
    p = minute_path(code, kind, root)
    if not p or not os.path.exists(p):
        return None
    try:
        from pytdx.reader import TdxMinFileReader
        import io
    except Exception:
        return None
    try:
        df = TdxMinFileReader().get_df(io.BytesIO(open(p, "rb").read()))
        out = []
        for dt, row in df.iterrows():
            out.append({"datetime": str(dt), "open": float(row["open"]),
                        "high": float(row["high"]), "low": float(row["low"]),
                        "close": float(row["close"]), "vol": float(row["vol"]),
                        "amount": float(row["amount"])})
        return out
    except Exception:
        return None


def auction_bars(code, target, root=None):
    """从当日分钟线切集合竞价段（09:15~09:25）；无分钟数据 → None。"""
    mins = read_minute(code, "lc1", root)
    if not mins:
        return None
    seg = []
    for m in mins:
        if not target or m["datetime"].startswith(target):
            hm = m["datetime"][11:16]
            if "09:15" <= hm <= "09:25":
                seg.append(m)
    return seg or None


# ---- A股名称 / ST / 退市风险判定 (供各筛选层统一硬过滤) ----------------------
_NAMES_CACHE = {}


def load_names(root=None):
    """载入 .cache/names_map.json（巨潮官方 代码→名称）。缺文件 → {}。"""
    if _NAMES_CACHE:
        return _NAMES_CACHE
    root = root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(root, ".cache", "names_map.json")
    if os.path.exists(p):
        try:
            _NAMES_CACHE.update(json.load(open(p, encoding="utf-8")))
        except Exception:
            pass
    return _NAMES_CACHE


def name_of(code, root=None):
    return load_names(root).get(bare_code(code)) or None


def is_st_or_delist(code, root=None):
    """ST/*ST/退市整理/退 —— 名称含 ST 或 退。名称表缺失时返回 False（不误杀，但需知缺）。"""
    nm = name_of(code, root)
    if not nm:
        return False
    u = nm.upper()
    return ("ST" in u) or ("退" in nm)


# ---- 可用性自检 -------------------------------------------------------------
def availability(sample="600519"):
    """报告本地哪些数据集可用，缺的明确标 False（不当 0）。"""
    root = ROOT
    day_ok = bool(root) and os.path.exists(day_path(sample) or "")
    lc1_ok = bool(root) and os.path.exists(minute_path(sample, "lc1") or "")
    lc5_ok = bool(root) and os.path.exists(minute_path(sample, "lc5") or "")
    return {
        "root": root,
        "day": day_ok,
        "minute_lc1": lc1_ok,   # 竞价/分钟：False 表示需在通达信下载盘后数据
        "minute_lc5": lc5_ok,
        "blk_files": len(list_blk_files()),
        "hint": "" if lc1_ok else "分钟/竞价未下载：通达信→系统→盘后数据下载",
    }


if __name__ == "__main__":
    import sys
    import json
    code = sys.argv[1] if len(sys.argv) > 1 else "600519"
    print("ROOT:", ROOT)
    print("availability:", json.dumps(availability(code), ensure_ascii=False))
    bars = read_day(code)
    if bars:
        print(f"{code} 共 {len(bars)} 根日线, 最新 {bars[-1]['date']} "
              f"O={bars[-1]['open']} C={bars[-1]['close']} vol={bars[-1]['vol']}")
    else:
        print(f"{code} 无日线数据")
