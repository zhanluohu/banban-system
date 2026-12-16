#!/usr/bin/env python3
"""banban-system Flask 后端 — 统一多数据源网关
前端 → server.py → 东财 push2ex / 腾讯 qt / 新浪 hq / 通达信 / GitHub history
端口: 5055  |  启动: python3 server.py
"""
import os, sys, json, time, urllib.request, ssl, logging, re, traceback, threading, datetime
from functools import wraps

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('banban-server')

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

# 情绪判定单一来源: 复用 run_all 的主板过滤 + 情绪闸门 + 实时封板判定 (不在此文件维护副本)
from run_all import analyze_sentiment, is_mainboard, is_st_or_delist, fetch_realtime

# 可选: Flask 没装就用内置 http.server
try:
    from flask import Flask, jsonify, request, send_from_directory, abort
    HAS_FLASK = True
except ImportError:
    HAS_FLASK = False

app = Flask(__name__, static_folder=os.path.join(ROOT, 'pages'), static_url_path='/static')

# ───────────────────────────────────────────────
# 统一 HTTP 工具（复用 run_all.py http_get 的 retry 逻辑）
# ───────────────────────────────────────────────
def http_get(url, headers=None, max_retries=2, timeout=8):
    h = headers or {'User-Agent':'Mozilla/5.0','Referer':'https://quote.eastmoney.com/'}
    ctx = ssl.create_default_context(); ctx.check_hostname=False; ctx.verify_mode=ssl.CERT_NONE
    for attempt in range(max_retries + 1):
        try:
            req = urllib.request.Request(url, headers=h)
            return urllib.request.urlopen(req, context=ctx, timeout=timeout).read()
        except Exception as e:
            if attempt < max_retries:
                time.sleep(0.5 * (attempt + 1))
            else:
                log.warning(f'http_get 最终失败: {url[:80]} → {e}')
                return None

# ───────────────────────────────────────────────
# 数据源 1: 东财 push2ex（ZT/QSPool，涨停/强势股池）
# ───────────────────────────────────────────────
def fetch_eastmoney_pool(pool='zt', date=None):
    """pool=zt(涨停)/qs(强势股) → list[dict]"""
    date = date or time.strftime('%Y%m%d')
    url = (f'https://push2ex.eastmoney.com/getTopic{"ZT" if pool=="zt" else "QS"}Pool'
           f'?ut=7eea3edcaed734bea9cbfc24409ed989'
           f'&dpt=wz.ztzt&Pageindex=0&pagesize=500&sort=zdp%3Adesc&date={date}')
    raw = http_get(url)
    if not raw:
        return []
    try:
        d = json.loads(raw.decode('utf-8','ignore'))
        return d.get('data', {}).get('pool', []) or []
    except Exception:
        return []

# ───────────────────────────────────────────────
# 数据源 2: 腾讯 qt.gtimg.cn（GBK，个股实时）
# ───────────────────────────────────────────────
def fetch_tencent_realtime(codes):
    """codes=['600519','000001',...] → dict[code] → {name,price,pct,open,prev,high,low,vol,amt,...}"""
    if not codes: return {}
    # 去重 + 加 sz/sh 前缀
    prefixed = []
    for c in codes:
        c = str(c).strip()
        if not c: continue
        if c.startswith('6'): prefixed.append('sh' + c)
        else: prefixed.append('sz' + c)
    results = {}
    for i in range(0, len(prefixed), 80):  # 分批 ≤80
        batch = prefixed[i:i+80]
        url = f'https://qt.gtimg.cn/q={",".join(batch)}'
        raw = http_get(url, headers={'Referer':'https://finance.qq.com/','User-Agent':'Mozilla/5.0'}, timeout=8)
        if not raw: continue
        try:
            text = raw.decode('gbk', 'ignore')
            for m in re.finditer(r'v_(\w+)="([^"]+)"', text):
                full_code, fields = m.group(1), m.group(2)
                parts = fields.split('~')
                if len(parts) < 50: continue
                code = full_code[2:]  # 去掉 sh/sz
                try:
                    results[code] = {
                        'name': parts[1], 'code': code,
                        'price': float(parts[3]) if parts[3] else 0,
                        'prev': float(parts[4]) if parts[4] else 0,
                        'open': float(parts[5]) if parts[5] else 0,
                        'high': float(parts[33]) if len(parts)>33 and parts[33] else 0,
                        'low': float(parts[34]) if len(parts)>34 and parts[34] else 0,
                        'pct': float(parts[32]) if parts[32] else 0,
                        'vol_wan': float(parts[36])/1e4 if len(parts)>36 and parts[36] else 0,
                        'amt_yi': float(parts[37])/1e4 if len(parts)>37 and parts[37] else 0,
                        'total_mv_yi': float(parts[44]) if len(parts)>44 and parts[44] else 0,
                    }
                except (ValueError, IndexError): continue
        except Exception as e:
            log.warning(f'腾讯解析失败: {e}')
    return results

# ───────────────────────────────────────────────
# 数据源 3: 新浪 hq.sinajs.cn（大盘指数 + 个股，GBK）
# ───────────────────────────────────────────────
def fetch_sina(codes):
    """codes=['sh000001','sz399006','sh600519'] → dict[code]"""
    if not codes: return {}
    results = {}
    for i in range(0, len(codes), 50):
        batch = codes[i:i+50]
        url = f'https://hq.sinajs.cn/list={",".join(batch)}'
        raw = http_get(url, headers={'Referer':'https://finance.sina.com.cn/','User-Agent':'Mozilla/5.0'}, timeout=8)
        if not raw: continue
        try:
            text = raw.decode('gbk', 'ignore')
            for line in text.strip().split('\n'):
                if '="' not in line: continue
                raw_code = line.split('"')[0].split('_')[-1]  # e.g. sh000001
                fields = line.split('"')[1].split(',')
                if len(fields) < 30: continue
                try:
                    cur = float(fields[3])
                    prev = float(fields[2])
                    results[raw_code] = {
                        'code': raw_code, 'name': fields[0],
                        'open': float(fields[1]), 'prev': prev, 'price': cur,
                        'high': float(fields[4]), 'low': float(fields[5]),
                        'pct': (cur/prev-1)*100 if prev>0 else 0,
                        'vol_yi': float(fields[8])/1e8,  # 手→亿
                        'amt_yi': float(fields[9])/1e8,  # 元→亿
                    }
                except ValueError: continue
        except Exception as e:
            log.warning(f'新浪解析失败: {e}')
    return results

# ───────────────────────────────────────────────
# 数据源 4: 通达信（走独立 HTTP 接口，uv 可封装）
# ───────────────────────────────────────────────
def fetch_tdx(codes):
    """通达信独立 HTTP（非 MCP，靠 uv run 本地 Python 脚本）。
    如果 tdx_scripts/tdx_fetch.py 存在则调用，否则返回 {available:false}"""
    tdx_script = os.path.join(ROOT, 'tdx_scripts', 'tdx_fetch.py')
    if not os.path.exists(tdx_script):
        return {'available': False, 'reason': f'{tdx_script} 不存在'}
    try:
        import subprocess
        codes_str = ','.join(codes)
        out = subprocess.run(
            ['uv','run',tdx_script,codes_str],
            capture_output=True, text=True, timeout=30,
            cwd=ROOT
        )
        if out.returncode == 0:
            return json.loads(out.stdout)
        return {'available': True, 'error': out.stderr[:200]}
    except Exception as e:
        return {'available': False, 'reason': str(e)}

# ───────────────────────────────────────────────
# 数据源 5: GitHub 历史数据
# ───────────────────────────────────────────────
def fetch_github_history(date):
    """拉 GitHub 上 history/YYYY-MM-DD.json 或 _reN.json"""
    url = f'https://raw.githubusercontent.com/zhanluohu/banban-system/main/history/{date}.json'
    raw = http_get(url, headers={'User-Agent':'Mozilla/5.0'}, timeout=10)
    if not raw: return None
    try: return json.loads(raw.decode('utf-8','ignore'))
    except Exception: return None

# ───────────────────────────────────────────────
# 数据源 6: 东财龙虎榜 datacenter (s10 用, lessons #52/#53)
# ───────────────────────────────────────────────
def fetch_dragon_tiger(date_str=None):
    """东财龙虎榜上榜数据 (健康检查 + s10 实时). 盘中自动回退 D-1 (今日 ~15:30 才出).
    返回: {'date':..., 'count':上榜只数, 'data':[{code,name,net_buy,...}], 'ok':bool}"""
    import datetime as _dt
    date_str = date_str or datetime.date.today().strftime('%Y%m%d')
    now_hour = _dt.datetime.now().hour
    query_date = date_str
    if now_hour < 16:
        query_date = (_dt.datetime.strptime(date_str, '%Y%m%d') - _dt.timedelta(days=1)).strftime('%Y%m%d')
    url = ('https://datacenter-web.eastmoney.com/api/data/v1/get'
           '?sortColumns=TRADE_DATE&sortTypes=-1&pageSize=80&pageNumber=1'
           '&reportName=RPT_DAILYBILLBOARD_DETAILSNEW&columns=ALL'
           '&filter=(TRADE_DATE%3D%27{}%27)').format(
               query_date[:4]+'-'+query_date[4:6]+'-'+query_date[6:8])
    raw = http_get(url, headers={'Referer':'https://data.eastmoney.com/'}, timeout=10)
    if not raw: return {'date': query_date, 'count': 0, 'data': [], 'ok': False}
    try:
        j = json.loads(raw.decode('utf-8','ignore'))
        items = ((j.get('result') or {}).get('data')) or []
        return {'date': query_date, 'count': len(items), 'data': items, 'ok': True}
    except Exception:
        return {'date': query_date, 'count': 0, 'data': [], 'ok': False}

# ───────────────────────────────────────────────
# 数据源健康检查
# ───────────────────────────────────────────────
def check_data_sources():
    return {
        'eastmoney_push2ex': {
            'status': 'ok' if fetch_eastmoney_pool('zt') else 'down',
            'note': 'ZTPool/QSPool（涨停/强势股池）',
            'lessons': '#47 fbt=HHmmss整数, #48 QSPool覆盖-10~+20%, #50 真实炸板率',
        },
        'eastmoney_push2': {
            'status': 'down',
            'note': '板块概念/行业涨幅榜（沙箱 RemoteDisconnected，降级 hybk_stats）',
            'lessons': '#50',
        },
        'tencent_qt': {
            'status': 'ok' if fetch_tencent_realtime(['600519']) else 'down',
            'note': '个股实时行情（GBK 编码，无换手/量比）',
            'lessons': '#40 GBK, #49 无换手, #51 retry 3次',
        },
        'sina_hq': {
            'status': 'ok' if fetch_sina(['sh000001','sz399006']) else 'down',
            'note': '大盘指数 + 个股实时（东财 push2 不通时的唯一指数源）',
            'lessons': '新接',
        },
        'tdx': {
            'status': 'ok' if fetch_tdx(['600519']).get('available') else 'unconfigured',
            'note': '通达信（需 tdx_scripts/tdx_fetch.py）',
            'lessons': '新接',
        },
        'github_history': {
            'status': 'ok' if fetch_github_history('2026-12-15') else 'down',
            'note': 'GitHub raw 历史归档',
            'lessons': '新接',
        },
        'eastmoney_datacenter_lhb': {
            'status': (lambda r: 'ok' if r['ok'] and r['count'] > 0 else ('empty' if r['ok'] else 'down'))(fetch_dragon_tiger()),
            'note': '东财龙虎榜 datacenter（s10 龙虎榜异动，盘中回退 D-1）',
            'lessons': '#52/#53 SECURITY_CODE纯code, BUY_AMT or 0, 盘中回退D-1',
        },
    }

# ───────────────────────────────────────────────
# 装饰器: 统一错误处理
# ───────────────────────────────────────────────
def handle_err(f):
    @wraps(f)
    def wrapper(*a, **kw):
        try: return f(*a, **kw)
        except Exception as e:
            log.error(f'{f.__name__} 崩溃: {e}\n{traceback.format_exc()}')
            return jsonify({'error': str(e), 'traceback': traceback.format_exc()}), 500
    return wrapper

# ═══════════════════════════════════════════════
# 定时刷新模块（内存态 + 后台线程 + 互斥锁）
# ═══════════════════════════════════════════════

_MEM = {
    'result': None, 'zt_pool': [], 'qs_pool': [],
    'tencent_realtime': {}, 'sina_indexes': {}, 'datasources': {},
    'light_refreshed_at': 0, 'full_refreshed_at': 0,
    'phase': None, 'blow_up_rate': None, 'max_lb': None,
    'degraded': False, 'degraded_reason': None,
    'zbd_max': 0, 'zbd_date': None,
    'light_errors': [], 'full_errors': [],
}
# RLock: refresh_loop / api_run / api_refresh_light 会在持锁状态下调用内部还会
# 再取同一个锁的 light_refresh() / full_refresh(), 普通 Lock 会自死锁 (同线程不可重入)
_LOCK = threading.RLock()
_LIGHT_INTERVAL = 300   # 盘中轻量刷新间隔 5 分钟
_FULL_TIME = (15, 5)     # 收盘完整刷新时间 15:05
_LAST_FULL_DATE = None

def _is_trading_now():
    n = datetime.datetime.now()
    if n.weekday() >= 5: return False  # 周末
    t = n.time()
    return ((t >= datetime.time(9, 15) and t <= datetime.time(11, 30)) or
            (t >= datetime.time(13, 0) and t <= datetime.time(15, 0)))

# 阶段棘轮: 越靠后越保守, 候选比已发布更宽松时保留已发布档, 绝不放宽
_PHASE_RANK = {'主升期': 0, '回暖期': 1, '震荡期': 2, '分歧期': 3, '冰点/退潮': 4}

def _more_conservative(a, b):
    """两个 phase 取更保守档; 无法识别的 phase 返回另一个"""
    ra, rb = _PHASE_RANK.get(a), _PHASE_RANK.get(b)
    if ra is None: return b
    if rb is None: return a
    return a if ra >= rb else b

def _ratchet_phase(candidate, published):
    """候选 phase 不得比已发布 phase 更宽松"""
    if candidate not in _PHASE_RANK: return published
    if published not in _PHASE_RANK: return candidate
    return _more_conservative(candidate, published)

def _count_intraday_zbd(zt, qs):
    """盘中跳水数: 主板候选 (今日 ZT ∪ QS) 中触板但未封住的数量 (lessons #50).
    封板判定复用 run_all.fetch_realtime 的 touched_high/sealed;
    取不到数据返回 None, 由调用方按降级路径处理."""
    codes = {str(p.get('c', '')) for p in zt if is_mainboard(str(p.get('c', '')))}
    codes |= {str(p.get('c', '')) for p in qs
              if is_mainboard(str(p.get('c', ''))) and not is_st_or_delist(p.get('n', ''))}
    codes = [c for c in codes if c]
    if not codes:
        return None
    touched = 0
    for i in range(0, len(codes), 80):   # 腾讯批量 ≤80 (lessons #51)
        rt = fetch_realtime(codes[i:i + 80])
        if not rt:
            return None
        touched += sum(1 for q in rt.values() if q.get('touched_high') and not q.get('sealed'))
    return touched

def _freeze_sentiment(reason):
    """降级: 冻结最近一次 full_refresh 的 sentiment, 不回退「未知 + strategies_on=True」(lessons #51)"""
    with _LOCK:
        s = ((_MEM.get('result') or {}).get('sentiment') or {})
        if s.get('phase') not in _PHASE_RANK:
            _MEM['degraded'] = True
            _MEM['degraded_reason'] = reason + '_no_full_sentiment'
            log.warning(f'🔄 轻量刷新降级: {reason}, 但无可用 full_refresh sentiment')
            return
        _MEM['phase'] = s['phase']
        _MEM['blow_up_rate'] = s.get('blow_up_true_rate', s.get('blow_up_rate'))
        _MEM['max_lb'] = s.get('max_lianban')
        _MEM['degraded'] = True
        _MEM['degraded_reason'] = reason
        log.warning(f'🔄 轻量刷新降级: {reason} → 冻结 full_refresh 情绪 {s["phase"]}')

def light_refresh():
    """盘中轻量刷新: ZT/QSPool + 新浪大盘 + 腾讯实时 + 数据源健康 → 更新情绪"""
    global _MEM
    try:
        today = time.strftime('%Y%m%d')
        with _LOCK:
            if _MEM.get('zbd_date') != today:
                # 跨日重置: 当日累计跳水数与阶段棘轮基线都从新的一天重新开始
                _MEM['zbd_max'] = 0
                _MEM['zbd_date'] = today
                _MEM['phase'] = None

        zt = fetch_eastmoney_pool('zt')
        qs = fetch_eastmoney_pool('qs')
        sina = fetch_sina(['sh000001', 'sz399001', 'sz399006'])
        # 腾讯只拉今日涨停前 20 只（代表性行情）
        tencent = fetch_tencent_realtime([str(p.get('c','')) for p in zt[:20] if p.get('c')])
        ds = check_data_sources()

        with _LOCK:
            _MEM['zt_pool'] = zt
            _MEM['qs_pool'] = qs
            _MEM['sina_indexes'] = sina
            _MEM['tencent_realtime'] = tencent
            _MEM['datasources'] = ds
            _MEM['light_refreshed_at'] = int(time.time())
            _MEM['light_errors'] = []

        # 涨停池为空 / 接口失败: 冻结最近一次 full_refresh 的 sentiment, 不退回「未知」
        if not zt:
            _freeze_sentiment('zt_pool_empty')
            return

        # 盘中跳水数: 当日累计最大 zbd; 拿不到则 zbd_now=None → 降级 (只收紧不放宽)
        try:
            zbd_now = _count_intraday_zbd(zt, qs)
        except Exception as e:
            log.warning(f'🔄 盘中跳水数统计失败: {e}')
            zbd_now = None
        with _LOCK:
            zbd_max = max(_MEM.get('zbd_max') or 0, zbd_now or 0)
            _MEM['zbd_max'] = zbd_max
        degraded = zbd_now is None
        degraded_reason = 'zbd_unavailable' if degraded else None

        # 情绪闸门: 复用 run_all.analyze_sentiment() (单一来源, 含真实炸板率口径)
        # 主板过滤复用 run_all.is_mainboard() (硬过滤 300/301/688/8xx/4xx)
        zt_mainboard = [p for p in zt if is_mainboard(str(p.get('c', '')))]
        sent = analyze_sentiment(
            [{'炸板次数': p.get('zbc', 0) or 0, '连板数': p.get('lbc', 1) or 1}
             for p in zt_mainboard],
            zbd_count=zbd_max,
        )
        if sent['phase'] not in _PHASE_RANK:
            _freeze_sentiment('zt_mainboard_empty')
            return

        # 阶段棘轮: 候选不得比当前已发布 phase 更宽松; 已发布口径 = 本进程上次发布
        # ∪ 当日 full_refresh 的 sentiment.phase (run_all 收盘含全量跳水数)
        with _LOCK:
            published = _MEM.get('phase')
            full = _MEM.get('result') or {}
        if full.get('date') == today:
            published = _more_conservative(published, (full.get('sentiment') or {}).get('phase'))
        phase = _ratchet_phase(sent['phase'], published)

        with _LOCK:
            _MEM['blow_up_rate'] = round(sent['blow_up_true_rate'], 1)
            _MEM['max_lb'] = sent['max_lianban']
            _MEM['phase'] = phase
            _MEM['degraded'] = degraded
            _MEM['degraded_reason'] = degraded_reason
        log.info(f'🔄 轻量刷新 OK | 情绪:{phase}(候选:{sent["phase"]}) 炸板:{sent["blow_up_true_rate"]:.0f}% '
                 f'最高板:{sent["max_lianban"]} 当日最大跳水:{zbd_max}'
                 f'{" [degraded:" + degraded_reason + "]" if degraded else ""} ZT:{len(zt)} QS:{len(qs)}')
    except Exception as e:
        log.error(f'🔄 轻量刷新失败: {e}')
        _MEM['light_errors'] = _MEM.get('light_errors', [])[-4:] + [str(e)]
        _freeze_sentiment('light_refresh_error')

def full_refresh():
    """完整刷新: 调 run_all.run() 生成新 JSON → 读入内存"""
    global _MEM, _LAST_FULL_DATE
    try:
        import subprocess
        log.info('🧠 完整刷新 run_all.py 开始...')
        result = subprocess.run(
            ['python3', os.path.join(ROOT, 'run_all.py')],
            capture_output=True, text=True, timeout=180, cwd=ROOT
        )
        if result.returncode != 0:
            raise RuntimeError(f'run_all.py exit {result.returncode}: {result.stderr[-500:]}')
        fp = os.path.join(ROOT, 'run_all_result.json')
        if not os.path.exists(fp):
            raise RuntimeError('run_all_result.json 不存在')
        with open(fp) as f:
            d = json.load(f)
        with _LOCK:
            _MEM['result'] = d
            _MEM['full_refreshed_at'] = int(time.time())
            _MEM['full_errors'] = []
        _LAST_FULL_DATE = datetime.date.today()
        log.info(f'🧠 完整刷新 OK | 日期:{d.get("date")} 情绪:{d.get("sentiment",{}).get("phase")}')
    except Exception as e:
        log.error(f'🧠 完整刷新失败: {e}')
        _MEM['full_errors'] = _MEM.get('full_errors', [])[-4:] + [str(e)]

def refresh_loop():
    """后台线程: 启动时完整刷新一次 + 盘中轻量刷新 + 15:05 收盘完整刷新"""
    log.info('🚦 定时刷新线程启动')
    # 1. 启动立即完整刷新（同步等一次）
    full_refresh()
    # 2. 立即轻量刷新一次
    light_refresh()

    last_light = _MEM['light_refreshed_at']
    while True:
        time.sleep(30)  # 每 30 秒检查一次
        now = int(time.time())

        # 轻量刷新（交易时段每 5 分钟）
        if _is_trading_now() and (now - last_light >= _LIGHT_INTERVAL):
            with _LOCK:
                if now - _MEM['light_refreshed_at'] >= _LIGHT_INTERVAL:
                    light_refresh()
                    last_light = now

        # 收盘完整刷新（每天 15:05）
        if datetime.date.today() != _LAST_FULL_DATE:
            now_min = datetime.datetime.now()
            if (now_min.hour, now_min.minute) >= _FULL_TIME:
                with _LOCK:
                    full_refresh()
                    last_light = int(time.time())

# ═══════════════════════════════════════════════
# Flask 路由（全部读内存态 _MEM，数据准 + 实时）
# ═══════════════════════════════════════════════

@app.route('/')
def index():
    return send_from_directory(app.static_folder, 'index.html')

@app.route('/<path:path>')
def static_files(path):
    return send_from_directory(app.static_folder, path)

@app.get('/api/result')
@handle_err
def api_result():
    """最新 result（内存态 + 数据源健康 + 时间戳）"""
    with _LOCK:
        d = dict(_MEM['result']) if _MEM['result'] else {}
        d['_light_refreshed_at'] = _MEM['light_refreshed_at']
        d['_full_refreshed_at'] = _MEM['full_refreshed_at']
        d['_datasources'] = _MEM['datasources']
        d['_served_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    return jsonify(d)

@app.post('/api/run')
@handle_err
def api_run():
    """手动触发完整刷新"""
    with _LOCK:
        full_refresh()
    return jsonify({'ok': True, 'result': _MEM.get('result'),
                    'full_refreshed_at': _MEM['full_refreshed_at']})

@app.post('/api/refresh-light')
@handle_err
def api_refresh_light():
    """手动触发轻量刷新（盘中）"""
    with _LOCK:
        light_refresh()
    return jsonify({'ok': True, 'light_refreshed_at': _MEM['light_refreshed_at']})

@app.get('/api/realtime')
@handle_err
def api_realtime():
    """
    ?codes=600519,002594,603080,... → 腾讯实时个股
    ?indexes=sh000001,sz399006  → 新浪大盘指数（东财 push2 不通）
    """
    codes = request.args.get('codes', '').split(',')
    indexes = request.args.get('indexes', '').split(',')
    result = {'tencent': {}, 'sina': {}}
    if codes and codes[0]:
        result['tencent'] = fetch_tencent_realtime([c.strip() for c in codes if c.strip()])
    if indexes and indexes[0]:
        result['sina'] = fetch_sina([i.strip() for i in indexes if i.strip()])
    return jsonify(result)

@app.get('/api/ztpool')
@handle_err
def api_ztpool():
    """今日涨停池（东财 push2ex）"""
    date = request.args.get('date', None)
    pool = request.args.get('pool', 'zt')  # zt=涨停 / qs=强势股
    return jsonify({'date': date or time.strftime('%Y%m%d'),
                    'pool': pool,
                    'count': fetch_eastmoney_pool(pool, date).__len__(),
                    'data': fetch_eastmoney_pool(pool, date)})

@app.get('/api/history')
@handle_err
def api_history():
    """?date=2026-12-15 → GitHub 历史 JSON
       ?dates=2026-12-15,2026-12-16 → 批量"""
    date = request.args.get('date')
    dates = request.args.get('dates')
    if date:
        d = fetch_github_history(date)
        return jsonify({'date': date, 'found': d is not None, 'data': d})
    if dates:
        out = {}
        for d in dates.split(','):
            d = d.strip()
            if d: out[d] = fetch_github_history(d)
        return jsonify(out)
    return jsonify({'error': '需要 date= 或 dates='}), 400

@app.get('/api/datasources')
@handle_err
def api_datasources():
    """各数据源健康度（前端数据刷新状态徽章）"""
    return jsonify(check_data_sources())

@app.get('/api/dashboard')
@handle_err
def api_dashboard():
    """聚合接口：一次返回 result + 实时 + 数据源健康
    前端初次加载 / 定时刷新 一次搞定。
    内存态自动刷新，确保数据准 + 实时。"""
    now = int(time.time())
    with _LOCK:
        stale = (now - _MEM['light_refreshed_at'] > 60)  # 超过 60 秒自动触发轻量刷新
    if stale and not _is_trading_now():
        # 非交易时段超过 10 分钟也刷一次（盘前盘后准备）
        if now - _MEM['light_refreshed_at'] > 600:
            threading.Thread(target=light_refresh, daemon=True).start()
    elif stale and _is_trading_now():
        threading.Thread(target=light_refresh, daemon=True).start()

    with _LOCK:
        out = {
            'result': _MEM['result'],
            'realtime': {'tencent': _MEM['tencent_realtime'], 'sina': _MEM['sina_indexes']},
            'datasources': _MEM['datasources'],
            'ztpool_count': len(_MEM['zt_pool']),
            'qspool_count': len(_MEM['qs_pool']),
            'phase': _MEM['phase'],
            'blow_up_rate': _MEM['blow_up_rate'],
            'max_lb': _MEM['max_lb'],
            'degraded': _MEM['degraded'],
            'degraded_reason': _MEM['degraded_reason'],
            'zbd_max': _MEM['zbd_max'],
            'light_refreshed_at': _MEM['light_refreshed_at'],
            'full_refreshed_at': _MEM['full_refreshed_at'],
            'served_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        }
    return jsonify(out)

# ───────────────────────────────────────────────
# 启动
# ───────────────────────────────────────────────
if __name__ == '__main__':
    port = int(os.environ.get('BANBAN_PORT', 5055))
    log.info(f'🎯 banban-system Flask 后端启动 → http://0.0.0.0:{port}')
    log.info(f'   /api/dashboard  ← 一次聚合全量（内存态，实时自动刷新）')
    log.info(f'   /api/result     ← result + 时间戳 + 数据源')
    log.info(f'   /api/run        ← 手动触发完整刷新 run_all.py')
    log.info(f'   /api/refresh-light ← 手动触发轻量刷新')
    log.info(f'   /api/realtime   ← ?codes=600519,002594&indexes=sh000001')
    log.info(f'   /api/ztpool     ← 涨停池/强势股池')
    log.info(f'   /api/history    ← ?date=2026-12-15')
    log.info(f'   /api/datasources← 数据源健康度')
    log.info(f'   定时刷新: 启动完整刷新 + 盘中每5min轻量 + 15:05收盘完整')
    # 启动刷新线程（daemon=True 随 Flask 退出）
    threading.Thread(target=refresh_loop, daemon=True).start()
    app.run(host='0.0.0.0', port=port, debug=False, threaded=True)
