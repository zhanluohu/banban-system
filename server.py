#!/usr/bin/env python3
"""banban-system Flask 后端 — 统一多数据源网关
前端 → server.py → 东财 push2ex / 腾讯 qt / 新浪 hq / 通达信 / GitHub history
端口: 5055  |  启动: python3 server.py
"""
import os, sys, json, time, urllib.request, ssl, logging, re, traceback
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
# Flask 路由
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
    """返回最新 run_all_result.json（本地文件）"""
    fp = os.path.join(ROOT, 'run_all_result.json')
    if not os.path.exists(fp):
        return jsonify({'error': 'run_all_result.json 不存在，请先跑 python3 run_all.py'}), 404
    with open(fp) as f:
        d = json.load(f)
    # 附加数据源健康度
    d['_datasources'] = check_data_sources()
    d['_served_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    return jsonify(d)

@app.post('/api/run')
@handle_err
def api_run():
    """手动触发跑 run_all.py（同步跑，返回 JSON）"""
    import subprocess
    log.info('收到 /api/run，同步执行 run_all.py')
    result = subprocess.run(['python3', os.path.join(ROOT, 'run_all.py')],
                           capture_output=True, text=True, timeout=180, cwd=ROOT)
    fp = os.path.join(ROOT, 'run_all_result.json')
    if result.returncode != 0 or not os.path.exists(fp):
        return jsonify({'error': 'run_all.py 执行失败',
                        'returncode': result.returncode,
                        'stderr': result.stderr[-2000:]}), 500
    with open(fp) as f: d = json.load(f)
    d['_stdout'] = result.stdout[-2000:]
    return jsonify(d)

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
    前端初次加载 / 定时刷新 一次搞定"""
    out = {'result': None, 'realtime': {'tencent': {}, 'sina': {}}, 'datasources': {}}
    # 1. 本地 run_all_result
    fp = os.path.join(ROOT, 'run_all_result.json')
    if os.path.exists(fp):
        with open(fp) as f: out['result'] = json.load(f)
    # 2. 今日涨停池/强势股池（轻量）
    out['ztpool_count'] = len(fetch_eastmoney_pool('zt'))
    out['qspool_count'] = len(fetch_eastmoney_pool('qs'))
    # 3. 大盘指数（新浪，关键）
    out['realtime']['sina'] = fetch_sina(['sh000001','sz399001','sz399006'])
    # 4. 数据源健康
    out['datasources'] = check_data_sources()
    out['served_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    return jsonify(out)

# ───────────────────────────────────────────────
# 启动
# ───────────────────────────────────────────────
if __name__ == '__main__':
    port = int(os.environ.get('BANBAN_PORT', 5055))
    log.info(f'🎯 banban-system Flask 后端启动 → http://0.0.0.0:{port}')
    log.info(f'   /api/result     ← 本地最新 JSON')
    log.info(f'   /api/run        ← 手动触发跑策略')
    log.info(f'   /api/realtime   ← ?codes=600519,002594&indexes=sh000001')
    log.info(f'   /api/ztpool     ← 涨停池/强势股池')
    log.info(f'   /api/history    ← ?date=2026-12-15')
    log.info(f'   /api/datasources← 数据源健康度')
    log.info(f'   /api/dashboard  ← 一次聚合全量')
    app.run(host='0.0.0.0', port=port, debug=False, threaded=True)
