"""s7 单一来源回归: 页面只展示后端名单, 不再用 JSONP 自算覆盖 (P0-3).

背景: pages/index.html 曾有一份 calcCharge()/fetchLive7() 自算实现, 与后端
run_all.scan_charge_watch 口径不同 (量比取 QSPool 的 lb、不过 r20、不过 T+1),
且只要拿到结果就直接替换 s7 卡片名单 (listOf 里的 STATE.live7 分支).
P0-3 选择「前端只展示后端名单」: 自算整段删除, 名单唯一来源 = JSON 的 s7_charge_alert.

这些用例只读静态文本, 不需要浏览器/联网; 语义比对见交付里的 headless DOM 断言.
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class S7SingleSourceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / 'pages' / 'index.html').read_text(encoding='utf-8')

    def test_no_frontend_recompute_left(self):
        """自算实现必须整段消失: 不能留函数体、不能留 JSONP 请求、不能留覆盖用的状态位."""
        for banned in ('function calcCharge', 'function fetchLive7',
                       'function isMainboard', 'function isST',
                       'push2ex', 'cbLive7_', 'STATE.live7', 'live7_at'):
            self.assertNotIn(banned, self.html, f'前端自算残留: {banned}')

    def test_live_flag_is_declarative_only(self):
        """live:true 仍与 manifest 对齐 (run_all.py --check-registry 会校验), 但页面不得再读它切换名单."""
        m = re.search(r"\{key:'s7_charge_alert'([^}]*)\}", self.html)
        self.assertIsNotNone(m, 'STRATS 必须保留 s7_charge_alert 卡片')
        self.assertEqual(re.sub(r'\s+', '', m.group(1)), ',live:true',
                         's7 的 live 必须与 manifest 一致 (注册表自检项), 不再带别的字段')
        for read in ('st.live', 'x.live'):
            self.assertNotIn(read, self.html, f'live 只作声明, 不得有渲染分支读取: {read}')

    def test_list_comes_from_json_only(self):
        """listOf 只读 JSON 字段, 不再有任何「实时名单优先」的分支."""
        self.assertIn('const listOf = st => (d[st.key] || [])', self.html)
        list_of = re.search(r'const listOf = ([^\n]+)', self.html).group(1)
        self.assertNotIn('live', list_of)

    def test_no_60s_live_polling_timer(self):
        """60 秒 fetchLive7 定时器已删除; 快照轮询保留, 交易时段 60s / 盘后 5 分钟.

        2027-01-01 用户体系要求"雷达 60 秒刷一次", 所以改成 refreshInterval() 动态节奏:
        9:10~15:05 每 60s, 其余每 300s; 仍然只轮询后端快照 (loadStatic), 不做 live 直连。
        """
        self.assertNotIn('fetchLive7(), 60000', self.html)
        self.assertIn('function refreshInterval()', self.html)
        self.assertIn('trading ? 60000 : 300000', self.html)
        self.assertIn('loadStatic().finally(loop)', self.html)

    def test_s7_card_states_backend_source(self):
        """卡片上显式写明名单来自后端 (含门槛/闸门), 避免用户以为页面自算过."""
        self.assertIn('只展示后端 s7 名单', self.html)
        self.assertIn('T+1 闸门', self.html)


if __name__ == '__main__':
    unittest.main()
