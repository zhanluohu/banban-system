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
def fetch_sina(codes, max_retries=2, timeout=8):
    """codes=['sh000001','sz399006','sh600519'] → dict[code]
    max_retries/timeout 供调用方收紧: hq.sinajs.cn 偶发 403/挂起，默认 2 重试 × 8s 会把
    /api/refresh-light 拖到 10s+；轻量刷新与健康探测传更小的值，行情抓取仍用默认。"""
    if not codes: return {}
    results = {}
    for i in range(0, len(codes), 50):
        batch = codes[i:i+50]
        url = f'https://hq.sinajs.cn/list={",".join(batch)}'
        raw = http_get(url, headers={'Referer':'https://finance.sina.com.cn/','User-Agent':'Mozilla/5.0'},
                       timeout=timeout, max_retries=max_retries)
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
def check_data_sources(sina_ok=None):
    """sina_ok=None → 现场探测新浪(给 /api/datasources); light_refresh 传入本次拉取结果, 省掉重复请求。
    降级语义: 上次新浪拉取失败 → 指数保留旧值, sina_hq 标 down + degraded=true + last_success_at,
    不让过期值冒充实时值。"""
    if sina_ok is None:
        # 新浪探测收紧: 0 重试 + 3s 超时。hq.sinajs.cn 偶发 403/挂起时默认 2 重试会累加到 10s+，
        # 拖垮 /api/refresh-light；失败只把条目标成 down（降级），不影响整次轻量刷新
        sina_ok = bool(fetch_sina(['sh000001','sz399006'], max_retries=0, timeout=3))
    with _LOCK:
        sina_state = dict(_SINA_STATE)
    sina_ok = bool(sina_ok) and not sina_state['degraded']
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
            'status': 'ok' if sina_ok else 'down',
            'note': '大盘指数 + 个股实时（东财 push2 不通时的唯一指数源；探测 3s/0 重试，失败保留上次成功值并标降级）',
            'lessons': '新接',
            'degraded': sina_state['degraded'],
            'last_success_at': sina_state['last_success_at'] or None,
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
    'light_errors': [], 'full_errors': [],
}
# 新浪指数降级状态: 拉取失败时保留上次成功值, 用 degraded/last_success_at 标明"不是新鲜数据"
_SINA_STATE = {'last_success_at': 0, 'degraded': False}
_LOCK = threading.Lock()       # 只保护 _MEM 读写（持锁时间极短，不跑网络/子进程）
_JOB_LOCK = threading.Lock()   # 刷新任务互斥: 同一时刻只允许一个刷新任务
_LIGHT_INTERVAL = 300   # 盘中轻量刷新间隔 5 分钟
_FULL_TIME = (15, 5)     # 收盘完整刷新时间 15:05
_LAST_FULL_DATE = None

# 启动预载标记: 冷启动时 _MEM.result 来自上次 JSON, 与"本轮 full_refresh 跑出来的"区分开
# (放在 _LAST_FULL_DATE 之后, 与 _SINA_STATE 隔开, 便于两个提交各自独立 revert)
_PRELOAD = {'preloaded': False, 'date': None, 'at': None}

def _json_time_to_epoch(s):
    """run_all_result.json 的 'time' ('2026-12-16 12:12:58') → epoch 秒; 解析失败返回 None"""
    try:
        return int(time.mktime(time.strptime(s, '%Y-%m-%d %H:%M:%S')))
    except (TypeError, ValueError) as e:
        log.warning(f'📦 预载生成时间解析失败: {s!r} ({e})')
        return None

def preload_result():
    """启动预载: 读上次的 run_all_result.json 作为 _MEM['result'] 初始缓存，
    冷启动（full_refresh 还没跑完）时 /api/dashboard 也能出数。
    路径按脚本所在目录解析（ROOT），不写死 /workspace/banban-system。
    full_refreshed_at 用 JSON 内生成时间填充, 并单独标记 preloaded/preloaded_date/preloaded_at,
    避免把上次数据当成"刚刷新出来的"。
    文件缺失或解析失败 → 保持空缓存 + 错误日志，服务照常启动。
    情绪三字段仍由 /api/dashboard 从 result.sentiment 派生，这里不重算。"""
    fp = os.path.join(ROOT, 'run_all_result.json')
    if not os.path.exists(fp):
        log.error(f'📦 启动预载跳过: {fp} 不存在 → _MEM.result 保持空缓存, preloaded=false')
        return
    try:
        with open(fp, encoding='utf-8') as f:
            d = json.load(f)
    except Exception as e:
        log.error(f'📦 启动预载失败: {fp} 解析异常 {e} → _MEM.result 保持空缓存, preloaded=false')
        return
    gen_at = _json_time_to_epoch(d.get('time'))
    if gen_at is None:
        gen_at = int(os.path.getmtime(fp))
        log.warning(f'📦 JSON 无可用生成时间 → full_refreshed_at 回退文件 mtime={gen_at}')
    with _LOCK:
        _MEM['result'] = d
        _MEM['full_refreshed_at'] = gen_at
        _PRELOAD['preloaded'] = True
        _PRELOAD['date'] = d.get('date')
        _PRELOAD['at'] = d.get('time')
    sent = d.get('sentiment') or {}
    log.info(f'📦 启动预载 OK: 数据日期={d.get("date")} 生成时间={d.get("time")} '
             f'full_refreshed_at={gen_at} 情绪={sent.get("phase")} 炸板={sent.get("blow_up_rate")}% '
             f'最高板={sent.get("max_lianban")} (preloaded=true)')
    today = time.strftime('%Y%m%d')
    if str(d.get('date')) != today:
        log.warning(f'📦 预载数据日期 {d.get("date")} != 今天 {today} → 可能是过期数据, 等 full_refresh 覆盖')

preload_result()

def _is_trading_now():
    n = datetime.datetime.now()
    if n.weekday() >= 5: return False  # 周末
    t = n.time()
    return ((t >= datetime.time(9, 15) and t <= datetime.time(11, 30)) or
            (t >= datetime.time(13, 0) and t <= datetime.time(15, 0)))

def light_refresh():
    """盘中轻量刷新: ZT/QSPool + 新浪大盘 + 腾讯实时 + 数据源健康（缓存 + 转发）
    情绪规则不在这里算: run_all.analyze_sentiment 是唯一规则源, /api/dashboard 从 result.sentiment 派生。
    入口持有 _JOB_LOCK（同一时刻只跑一个刷新任务）；写 _MEM 才用 _LOCK。
    返回 True=本次已执行, False=已有刷新任务在跑, 本次跳过"""
    if not _JOB_LOCK.acquire(blocking=False):
        log.info('⏭️ 轻量刷新跳过: 已有刷新任务在跑')
        return False
    try:
        zt = fetch_eastmoney_pool('zt')
        qs = fetch_eastmoney_pool('qs')
        # 新浪偶发 403/挂起: 限额 0 重试 + 4s 超时; 失败保留上次成功值 + 标降级, 不拖垮整次刷新
        sina = fetch_sina(['sh000001', 'sz399001', 'sz399006'], max_retries=0, timeout=4)
        now_ts = int(time.time())
        # 腾讯只拉今日涨停前 20 只（代表性行情）
        tencent = fetch_tencent_realtime([str(p.get('c','')) for p in zt[:20] if p.get('c')])
        with _LOCK:
            if sina:
                _MEM['sina_indexes'] = sina
                _SINA_STATE['last_success_at'] = now_ts
            _SINA_STATE['degraded'] = not sina
            idx_count = len(_MEM['sina_indexes'])  # 降级时为上一次成功值的条数
        if not sina:
            log.warning(f'📉 新浪指数拉取失败 → 保留上次成功值({idx_count}条, '
                        f'last_success_at={_SINA_STATE["last_success_at"] or "无"}), sina_hq 标降级')
        ds = check_data_sources(sina_ok=bool(sina))

        with _LOCK:
            _MEM['zt_pool'] = zt
            _MEM['qs_pool'] = qs
            _MEM['tencent_realtime'] = tencent
            _MEM['datasources'] = ds
            _MEM['light_refreshed_at'] = int(time.time())
            _MEM['light_errors'] = []
        log.info(f'🔄 轻量刷新 OK | ZT:{len(zt)} QS:{len(qs)} 指数:{idx_count}'
                 f'{"(降级,沿用上次)" if not sina else ""} 实时:{len(tencent)}')
        return True
    except Exception as e:
        log.error(f'🔄 轻量刷新失败: {e}')
        with _LOCK:
            _MEM['light_errors'] = _MEM.get('light_errors', [])[-4:] + [str(e)]
        return False
    finally:
        _JOB_LOCK.release()

def full_refresh():
    """完整刷新: 调 run_all.run() 生成新 JSON → 读入内存
    入口持有 _JOB_LOCK（同一时刻只跑一个刷新任务）；subprocess 期间不持 _LOCK，
    因此刷新中 /api/dashboard 仍能读缓存。返回 True=本次已执行, False=任务在跑跳过"""
    global _LAST_FULL_DATE
    if not _JOB_LOCK.acquire(blocking=False):
        log.info('⏭️ 完整刷新跳过: 已有刷新任务在跑')
        return False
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
            _PRELOAD.update({'preloaded': False, 'date': None, 'at': None})  # 本轮已是新数据
        _LAST_FULL_DATE = datetime.date.today()
        log.info(f'🧠 完整刷新 OK | 日期:{d.get("date")} 情绪:{d.get("sentiment",{}).get("phase")}')
        return True
    except Exception as e:
        log.error(f'🧠 完整刷新失败: {e}')
        with _LOCK:
            _MEM['full_errors'] = _MEM.get('full_errors', [])[-4:] + [str(e)]
        return False
    finally:
        _JOB_LOCK.release()

def refresh_loop():
    """后台线程: 启动时完整刷新一次 + 盘中轻量刷新 + 15:05 收盘完整刷新
    双重检查只读 _MEM 普通字段，不持锁调用刷新（刷新函数自己拿 _JOB_LOCK）"""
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
            if now - _MEM['light_refreshed_at'] >= _LIGHT_INTERVAL:
                if light_refresh():
                    last_light = _MEM['light_refreshed_at']

        # 收盘完整刷新（每天 15:05）
        if datetime.date.today() != _LAST_FULL_DATE:
            now_min = datetime.datetime.now()
            if (now_min.hour, now_min.minute) >= _FULL_TIME:
                if full_refresh():
                    last_light = _MEM['light_refreshed_at']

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
    """手动触发完整刷新（刷新任务互斥由 full_refresh 内的 _JOB_LOCK 负责）"""
    started = full_refresh()
    with _LOCK:
        result = _MEM['result']
        full_at = _MEM['full_refreshed_at']
    body = {'ok': True, 'result': result, 'full_refreshed_at': full_at}
    if not started:
        body['skipped'] = 'job_busy'
    return jsonify(body)

@app.post('/api/refresh-light')
@handle_err
def api_refresh_light():
    """手动触发轻量刷新（刷新任务互斥由 light_refresh 内的 _JOB_LOCK 负责）"""
    started = light_refresh()
    with _LOCK:
        light_at = _MEM['light_refreshed_at']
    body = {'ok': True, 'light_refreshed_at': light_at}
    if not started:
        body['skipped'] = 'job_busy'
    return jsonify(body)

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
        last_light = _MEM['light_refreshed_at']
    stale = (now - last_light > 60)  # 超过 60 秒自动触发轻量刷新
    if stale and not _is_trading_now():
        # 非交易时段超过 10 分钟也刷一次（盘前盘后准备）
        if now - last_light > 600:
            threading.Thread(target=light_refresh, daemon=True).start()
    elif stale and _is_trading_now():
        threading.Thread(target=light_refresh, daemon=True).start()

    with _LOCK:
        result = _MEM['result']
        tencent = _MEM['tencent_realtime']
        sina = _MEM['sina_indexes']
        datasources = _MEM['datasources']
        zt_count = len(_MEM['zt_pool'])
        qs_count = len(_MEM['qs_pool'])
        light_at = _MEM['light_refreshed_at']
        full_at = _MEM['full_refreshed_at']
        preloaded = _PRELOAD['preloaded']
        preloaded_date = _PRELOAD['date']
        preloaded_at = _PRELOAD['at']
    # 情绪三字段唯一规则源 = run_all.analyze_sentiment（server 只做缓存 + 转发，不重算）
    sent = (result or {}).get('sentiment') or {}
    out = {
        'result': result,
        'realtime': {'tencent': tencent, 'sina': sina},
        'datasources': datasources,
        'ztpool_count': zt_count,
        'qspool_count': qs_count,
        'phase': sent.get('phase'),
        'blow_up_rate': sent.get('blow_up_rate'),
        'max_lb': sent.get('max_lianban'),
        'light_refreshed_at': light_at,
        'full_refreshed_at': full_at,
        'preloaded': preloaded,
        'preloaded_date': preloaded_date,
        'preloaded_at': preloaded_at,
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
