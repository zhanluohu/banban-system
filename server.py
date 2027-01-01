#!/usr/bin/env python3
"""banban-system Flask 后端 — 统一多数据源网关
前端 → server.py → 东财 push2ex / 腾讯 qt / 新浪 hq / GitHub history
端口: 5055  |  启动: python3 server.py
"""
import os, sys, json, time, urllib.request, ssl, logging, re, traceback, threading, datetime
from functools import wraps

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('banban-server')

# 启动预载标记: 冷启动时 _MEM.result 来自上次 JSON, 与"本轮 full_refresh 跑出来的"区分开
# (EXPOSED 到 /api/dashboard: preloaded / preloaded_date / preloaded_at)
_PRELOAD = {'preloaded': False, 'date': None, 'at': None}

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

# Flask 是唯一第三方依赖 (start_flask.sh 负责安装), 缺依赖直接 ImportError 退出
from flask import (Flask, jsonify, request, send_from_directory, abort,
                   redirect, url_for, make_response)

app = Flask(__name__, static_folder=os.path.join(ROOT, 'pages'), static_url_path='/static')

# ═══════════════════════════════════════════════
# 🔐 快速登录 (单口令 + HMAC 签名 Cookie)
#   · 本机直连 (127.0.0.1 / ::1) 免登录 → CLI、健康检查、集成测试照旧
#   · 公网访问必须登录; 手机存一条 /login?token=<口令> 的书签 = 一键进
#   · 口令来源优先级: 环境变量 BANBAN_PASSWORD → state/login.txt → 自动生成并落盘
#   · Cookie 30 天有效, 值 = ts.HMAC(secret, ts), secret 由口令派生; 改口令 = 全体强制重登
# ═══════════════════════════════════════════════
import hmac as _hmac
import hashlib as _hl
import secrets as _secrets

COOKIE_NAME = 'bb_auth'
COOKIE_DAYS = 30
OPEN_PATHS = ('/login', '/health', '/favicon.ico')
LOGIN_FILE = os.path.join(ROOT, 'state', 'login.txt')


def _load_password():
    pwd = (os.environ.get('BANBAN_PASSWORD') or '').strip()
    if pwd:
        return pwd, 'env:BANBAN_PASSWORD'
    try:
        # utf-8-sig: Windows 记事本/PowerShell 写出的文件常带 BOM, 否则口令会多一个 \ufeff
        with open(LOGIN_FILE, encoding='utf-8-sig') as f:
            pwd = f.read().strip()
        if pwd:
            return pwd, 'state/login.txt'
    except OSError:
        pass
    pwd = _secrets.token_urlsafe(9)
    try:
        os.makedirs(os.path.dirname(LOGIN_FILE), exist_ok=True)
        with open(LOGIN_FILE, 'w', encoding='utf-8') as f:
            f.write(pwd + '\n')
        os.chmod(LOGIN_FILE, 0o600)
    except OSError:
        log.warning('口令无法落盘 (state/login.txt), 仅本次进程有效')
    return pwd, 'generated'


AUTH_PASSWORD, AUTH_SOURCE = _load_password()
AUTH_SECRET = _hl.sha256(('banban:' + AUTH_PASSWORD).encode()).digest()


def _sign(ts):
    return _hmac.new(AUTH_SECRET, str(ts).encode(), _hl.sha256).hexdigest()[:40]


def _cookie_value():
    ts = int(time.time())
    return f'{ts}.{_sign(ts)}'


def _cookie_ok(v):
    try:
        ts_s, sig = str(v or '').split('.', 1)
        ts = int(ts_s)
    except (TypeError, ValueError):
        return False
    if time.time() - ts > COOKIE_DAYS * 86400:
        return False
    return _hmac.compare_digest(sig, _sign(ts))


def _is_local():
    return (request.remote_addr or '') in ('127.0.0.1', '::1', 'localhost')


def _authed():
    if _is_local() or _cookie_ok(request.cookies.get(COOKIE_NAME)):
        return True
    # 静态站（Trae 托管）跨域取数时带不了同站 Cookie → 允许 ?token= / X-BB-Token 直连
    tok = (request.args.get('token') or request.headers.get('X-BB-Token') or '').strip()
    return bool(tok) and _hmac.compare_digest(tok, AUTH_PASSWORD)


LOGIN_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>打板系统 · 登录</title>
<style>
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
background:#0b1220;color:#e2e8f0;font:15px/1.6 -apple-system,"PingFang SC",sans-serif}
.box{width:min(92vw,360px);padding:26px;border-radius:14px;background:#111c31;
border:1px solid #1e293b;box-shadow:0 12px 40px rgba(0,0,0,.4)}
h1{margin:0 0 4px;font-size:17px}p.sub{margin:0 0 18px;color:#94a3b8;font-size:12px}
input{width:100%;box-sizing:border-box;padding:11px 13px;border-radius:9px;
border:1px solid #334155;background:#0b1220;color:#e2e8f0;font-size:15px}
button{width:100%;margin-top:12px;padding:11px;border:0;border-radius:9px;
background:#dc2626;color:#fff;font-size:15px;font-weight:600;cursor:pointer}
button:active{transform:scale(.99)}.err{margin-top:10px;color:#fca5a5;font-size:12px}
.tip{margin-top:14px;color:#64748b;font-size:11px}
</style></head><body>
<form class="box" method="post" action="/login">
  <h1>🔴 打板系统</h1>
  <p class="sub">输入口令进入 · 登录后 30 天免输</p>
  <input type="password" name="password" placeholder="口令" autofocus autocomplete="current-password">
  <button type="submit">进入</button>
  {ERR}
  <div class="tip">手机可存快速登录链接：/login?token=口令</div>
</form></body></html>"""


@app.route('/login', methods=['GET', 'POST'])
def login_page():
    """一键登录: GET ?token=<口令> 直接进; 否则给表单。"""
    token = (request.args.get('token') or request.form.get('password') or '').strip()
    if token and _hmac.compare_digest(token, AUTH_PASSWORD):
        resp = make_response(redirect('/'))
        resp.set_cookie(COOKIE_NAME, _cookie_value(), max_age=COOKIE_DAYS * 86400,
                        httponly=True, samesite='Lax', secure=request.is_secure)
        return resp
    err = '<div class="err">口令不对</div>' if token else ''
    return LOGIN_HTML.replace('{ERR}', err), (401 if token else 200)


@app.get('/health')
def health_page():
    """免登录健康检查: 只回状态, 不泄露数据。"""
    with _LOCK:
        return jsonify({'ok': True, 'served_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                        'phase': (_MEM.get('result') or {}).get('sentiment', {}).get('phase'),
                        'auth': 'on' if AUTH_PASSWORD else 'off'})


@app.before_request
def _require_login():
    p = request.path or '/'
    if _authed() or p in OPEN_PATHS or p.startswith('/static/'):
        return None
    if p.startswith('/api/'):
        return jsonify({'ok': False, 'error': 'unauthorized',
                        'login': '/login?token=<口令>'}), 401
    return redirect(url_for('login_page'))


@app.after_request
def _cors(resp):
    """允许"静态站 + 自建后端"跨域取数 (静态站域名无法白名单, 用 token 做鉴权).
    只对 /api/* 放开, 并要求带 token 参数/头; 不放开任意来源读页面。"""
    if (request.path or '').startswith('/api/'):
        origin = request.headers.get('Origin') or '*'
        resp.headers['Access-Control-Allow-Origin'] = origin
        resp.headers['Access-Control-Allow-Headers'] = 'X-BB-Token, Content-Type'
        resp.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
        resp.headers['Vary'] = 'Origin'
    return resp


# ───────────────────────────────────────────────
# 统一 HTTP 工具 — 重试/日志复用 run_all.http_get_bytes, server 只保留
# 自己的默认值 (返回原始 bytes 供腾讯/新浪 GBK 解码, 默认超时 8s)
# ───────────────────────────────────────────────
from run_all import http_get_bytes, fetch_zb_pool

def http_get(url, headers=None, max_retries=2, timeout=8):
    return http_get_bytes(url, headers=headers, max_retries=max_retries, timeout=timeout)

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
                        # 腾讯 qt: f44=流通市值, f45=总市值 (亿元, lessons #60)
                        'total_mv_yi': float(parts[45]) if len(parts)>45 and parts[45] else 0,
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
    max_retries/timeout 供调用方收紧: 新浪偶发 403/读超时, 默认 2 重试 × 8s 会把
    /api/refresh-light 拖到 10s+; 轻量刷新与健康探测传更小的值, 行情抓取仍用默认。"""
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
# 数据源 4: GitHub 历史数据
# ───────────────────────────────────────────────
def fetch_github_history(date):
    """拉 GitHub 上 history/YYYY-MM-DD.json 或 _reN.json"""
    url = f'https://raw.githubusercontent.com/zhanluohu/banban-system/main/history/{date}.json'
    raw = http_get(url, headers={'User-Agent':'Mozilla/5.0'}, timeout=10)
    if not raw: return None
    try: return json.loads(raw.decode('utf-8','ignore'))
    except Exception: return None

# 健康探测缓存: 不要每次 /api/dashboard 都打 5 次 GitHub raw
_HIST_PROBE_CACHE = {'at': 0.0, 'date': None, 'ok': False}

def probe_github_history(days=5, ttl=600, today=None):
    """探测 GitHub raw 历史归档是否可用 → (命中的日期 or None, ok: bool).

    从最近的工作日往前试 days 个 (跳过周末); 命中即 ok。
    不写死日期: 写死某一天, 过了那天就会长期误报 down (2026-12-15 那次)。
    结果缓存 ttl 秒, 避免健康检查把 raw.githubusercontent.com 打爆。
    """
    now = time.time()
    if now - _HIST_PROBE_CACHE['at'] < ttl:
        return _HIST_PROBE_CACHE['date'], _HIST_PROBE_CACHE['ok']
    d = today or datetime.date.today()
    tried = 0
    while tried < days:
        if d.weekday() < 5:
            tried += 1
            ds = d.strftime('%Y-%m-%d')
            if fetch_github_history(ds):
                _HIST_PROBE_CACHE.update({'at': now, 'date': ds, 'ok': True})
                return ds, True
        d -= datetime.timedelta(days=1)
    _HIST_PROBE_CACHE.update({'at': now, 'date': None, 'ok': False})
    return None, False

# ───────────────────────────────────────────────
# 数据源 5: 东财龙虎榜 datacenter (s10 用, lessons #52/#53)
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
        # 新浪探测收紧: 0 重试 + 3s 超时 (403/挂起时默认 2 重试会累加到 10s+)
        sina_ok = bool(fetch_sina(['sh000001','sz399006'], max_retries=0, timeout=3))
    with _LOCK:
        sina_state = dict(_SINA_STATE)
    sina_ok = bool(sina_ok) and not sina_state['degraded']
    # GitHub 历史归档探测: 从最近工作日往前试, 不写死日期 (写死的日期过期后会长期误报 down)
    _hist_date, _hist_ok = probe_github_history()
    return {
        'eastmoney_push2ex': {
            'status': 'ok' if fetch_eastmoney_pool('zt') else 'down',
            'note': 'ZTPool/QSPool（涨停/强势股池；⑦冲板预警与 s11 提前埋伏均取 QSPool）',
            'lessons': '#47 fbt=HHmmss整数, #48 QSPool覆盖-10~+20%, #50 真实炸板率',
        },
        'eastmoney_push2ex_zb': {
            'status': 'ok' if fetch_zb_pool() else 'down',
            'note': 'ZBPool（炸板池，主板非ST，qdate 校验）',
            'lessons': '#50 真实炸板率 = (涨停池炸 + 炸板池新增) / (涨停池 + 新增)',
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
        'github_history': {
            'status': 'ok' if _hist_ok else 'down',
            'note': f'GitHub raw 历史归档（探测最近工作日: {_hist_date or "近 5 个工作日均无归档"}）',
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
    'degraded': False, 'degraded_reason': None,
    'light_errors': [], 'full_errors': [],
}
# RLock: refresh_loop / api_run / api_refresh_light 会在持锁状态下调用内部还会
# 再取同一个锁的 light_refresh() / full_refresh(), 普通 Lock 会自死锁 (同线程不可重入)
_LOCK = threading.RLock()
_LIGHT_INTERVAL = 300   # 盘中轻量刷新间隔 5 分钟
_FULL_TIME = (15, 5)     # 收盘完整刷新时间 15:05
_FULL_RETRY = 600        # 全量失败后的重试间隔 (否则每 30 秒撞一次 180 秒超时)
_LAST_FULL_DATE = None
_LAST_FULL_TRY = 0

def preload_result():
    """启动预载: 读上次的 run_all_result.json 作为 _MEM['result'] 初始缓存,
    冷启动(full_refresh 还没跑完)时 /api/dashboard 也能出数。
    路径按脚本所在目录(ROOT)解析, 不写死 /workspace/banban-system。
    文件缺失或解析失败 → 保持空缓存 + ERROR 日志(含实际路径与原因), 服务照常启动。
    情绪仍以 result.sentiment 为唯一来源, 本函数不参与任何情绪计算。"""
    fp = os.path.join(ROOT, 'run_all_result.json')
    if not os.path.exists(fp):
        log.error(f'📦 启动预载跳过: {fp} 不存在 → _MEM.result 保持空缓存')
        return
    try:
        with open(fp, encoding='utf-8') as f:
            d = json.load(f)
    except Exception as e:
        log.error(f'📦 启动预载失败: {fp} 解析异常 {type(e).__name__}: {e} → _MEM.result 保持空缓存')
        return
    gen_at = 0
    try:
        gen_at = int(time.mktime(time.strptime(d.get('time'), '%Y-%m-%d %H:%M:%S')))
    except (TypeError, ValueError) as e:
        gen_at = int(os.path.getmtime(fp))
        log.warning(f'📦 预载生成时间解析失败: {d.get("time")!r} ({e}) → full_refreshed_at 回退文件 mtime={gen_at}')
    with _LOCK:
        _MEM['result'] = d
        _MEM['full_refreshed_at'] = gen_at      # 用 JSON 生成时间, 不把旧数据当成刚刷新
        _PRELOAD['preloaded'] = True
        _PRELOAD['date'] = d.get('date')
        _PRELOAD['at'] = d.get('time')
    sent = d.get('sentiment') or {}
    log.info(f'📦 启动预载 OK: 数据日期={d.get("date")} 生成时间={d.get("time")} full_refreshed_at={gen_at} '
             f'情绪={sent.get("phase")} 炸板(真值)={sent.get("blow_up_true_rate")}% '
             f'炸板(池内)={sent.get("blow_up_rate")}% 最高板={sent.get("max_lianban")} (preloaded=true)')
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

# 阶段棘轮/盘中跳水/冻结情绪等第二套 phase 计算已删除:
# 情绪唯一来源 = full_refresh 读入的 run_all_result.json['sentiment']

# 新浪指数降级状态: 拉取失败时保留上次成功值, 用 degraded/last_success_at 标明"不是新鲜数据"
_SINA_STATE = {'last_success_at': 0, 'degraded': False}

def light_refresh():
    """盘中轻量刷新: 只更新原始池/实时行情/数据源健康 + 时间戳.
    phase / blow_up_rate / max_lb 只在 full_refresh 里由 run_all 产出, 这里不再计算."""
    global _MEM
    try:
        zt = fetch_eastmoney_pool('zt')
        qs = fetch_eastmoney_pool('qs')
        # 新浪偶发 403/读超时: 0 重试 + 4s 超时; 失败保留上次成功值并标降级, 不拖垮整次刷新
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
                 f'{"(降级,沿用上次)" if not sina else ""} (情绪以 full_refresh 为准)')
    except Exception as e:
        log.error(f'🔄 轻量刷新失败: {e}')
        _MEM['light_errors'] = _MEM.get('light_errors', [])[-4:] + [str(e)]

def full_refresh():
    """完整刷新: 调 run_all.run() 生成新 JSON → 读入内存"""
    global _MEM, _LAST_FULL_DATE, _LAST_FULL_TRY
    _LAST_FULL_TRY = int(time.time())
    try:
        import subprocess
        log.info('🧠 完整刷新 run_all.py 开始...')
        # sys.executable 而不是 'python3': Windows 只有 python.exe, 硬编码 python3 会让
        # 全量刷新永远失败 (表现为 degraded=true / 数据冻在打包快照), 且日志只有一句 exit 9009
        result = subprocess.run(
            [sys.executable, os.path.join(ROOT, 'run_all.py')],
            capture_output=True, text=True, timeout=180, cwd=ROOT,
            encoding='utf-8', errors='replace',   # Windows 默认 cp936 会 UnicodeDecodeError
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
            _MEM['degraded'] = False
            _MEM['degraded_reason'] = None
            _PRELOAD.update({'preloaded': False, 'date': None, 'at': None})  # 本轮已是新数据
        _LAST_FULL_DATE = datetime.date.today()
        log.info(f'🧠 完整刷新 OK | 日期:{d.get("date")} 情绪:{d.get("sentiment",{}).get("phase")}')
    except Exception as e:
        log.error(f'🧠 完整刷新失败: {e}')
        _MEM['full_errors'] = _MEM.get('full_errors', [])[-4:] + [str(e)]
        with _LOCK:
            _MEM['degraded'] = True
            _MEM['degraded_reason'] = 'full_refresh_failed'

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

        # 收盘完整刷新（每天 15:05; 失败后最多每 _FULL_RETRY 秒重试一次）
        if datetime.date.today() != _LAST_FULL_DATE:
            now_min = datetime.datetime.now()
            if (now_min.hour, now_min.minute) >= _FULL_TIME and now - _LAST_FULL_TRY >= _FULL_RETRY:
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
    rows = fetch_eastmoney_pool(pool, date)   # 只请求一次: count 与 data 用同一份
    return jsonify({'date': date or time.strftime('%Y%m%d'),
                    'pool': pool,
                    'count': len(rows),
                    'data': rows})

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
        result = _MEM['result'] or {}
        sent = result.get('sentiment') or {}
        if not sent.get('phase'):
            degraded, degraded_reason = True, 'no_full_result'
        elif result.get('date') != time.strftime('%Y%m%d'):
            degraded, degraded_reason = True, 'full_result_stale'
        else:
            degraded, degraded_reason = _MEM['degraded'], _MEM['degraded_reason']
        out = {
            'result': _MEM['result'],
            'realtime': {'tencent': _MEM['tencent_realtime'], 'sina': _MEM['sina_indexes']},
            'datasources': _MEM['datasources'],
            'ztpool_count': len(_MEM['zt_pool']),
            'qspool_count': len(_MEM['qs_pool']),
            # 情绪唯一真值: 最近一次 full_refresh 读入的 run_all_result.json['sentiment']
            'phase': sent.get('phase'),
            # 顶层炸板率与 phase 同口径 → 用全市场真值; 池内旧值保留给排障对比
            'blow_up_rate': sent.get('blow_up_true_rate'),
            'blow_up_rate_pool': sent.get('blow_up_rate'),
            'rate_caliber': sent.get('rate_caliber'),
            'max_lb': sent.get('max_lianban'),
            'degraded': degraded,
            'degraded_reason': degraded_reason,
            'light_refreshed_at': _MEM['light_refreshed_at'],
            'full_refreshed_at': _MEM['full_refreshed_at'],
            # 冷启动预载: result 来自上次 JSON 时 preloaded=true, 完整刷新后置 false
            'preloaded': _PRELOAD['preloaded'],
            'preloaded_date': _PRELOAD['date'],
            'preloaded_at': _PRELOAD['at'],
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
    log.info(f'🔐 登录已启用 (口令来源: {AUTH_SOURCE})')
    log.info(f'   快速登录: http://<本机IP>:{port}/login?token={AUTH_PASSWORD}')
    log.info(f'   换口令: 改环境变量 BANBAN_PASSWORD 或 state/login.txt 后重启')
    # 启动刷新线程（daemon=True 随 Flask 退出）
    threading.Thread(target=refresh_loop, daemon=True).start()
    app.run(host='0.0.0.0', port=port, debug=False, threaded=True)
