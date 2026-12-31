#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""服务端快速登录回归 (server.py) —— 不联网, 用 Flask test_client 模拟公网/本机。

守住的边界:
  · 公网未登录 → 页面 302 到 /login, /api/* 返回 401 (不泄露数据)
  · /login?token=<口令> → 种 HttpOnly Cookie → 之后可访问
  · 本机 (127.0.0.1) 免登录 (CLI / 健康检查 / 集成测试照旧)
  · /health 免登录但只回状态, 不回数据
"""
import importlib
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

pytest.importorskip('flask')

REMOTE = {'REMOTE_ADDR': '8.8.8.8'}
LOCAL = {'REMOTE_ADDR': '127.0.0.1'}
PWD = 'test-pwd-123'


@pytest.fixture(scope='module')
def srv():
    os.environ['BANBAN_PASSWORD'] = PWD
    import server
    importlib.reload(server)          # 让 BANBAN_PASSWORD 生效
    yield server
    os.environ.pop('BANBAN_PASSWORD', None)


def test_公网未登录被挡(srv):
    c = srv.app.test_client()
    r = c.get('/', environ_base=REMOTE)
    assert r.status_code == 302 and '/login' in r.headers['Location']
    assert c.get('/api/dashboard', environ_base=REMOTE).status_code == 401
    assert c.get('/api/result', environ_base=REMOTE).status_code == 401


def test_一键登录后放行(srv):
    c = srv.app.test_client()
    r = c.get(f'/login?token={PWD}', environ_base=REMOTE)
    assert r.status_code == 302
    assert any('bb_auth' in v for v in r.headers.getlist('Set-Cookie'))
    assert c.get('/api/dashboard', environ_base=REMOTE).status_code == 200


def test_口令错误不放行(srv):
    c = srv.app.test_client()
    assert c.get('/login?token=wrong', environ_base=REMOTE).status_code == 401
    assert c.get('/api/dashboard', environ_base=REMOTE).status_code == 401


def test_本机免登录(srv):
    c = srv.app.test_client()
    assert c.get('/api/dashboard', environ_base=LOCAL).status_code == 200
    assert c.get('/', environ_base=LOCAL).status_code == 200


def test_健康检查免登录且不含数据(srv):
    c = srv.app.test_client()
    r = c.get('/health', environ_base=REMOTE)
    assert r.status_code == 200
    body = r.get_json()
    assert body['ok'] is True
    assert 'result' not in body and 'daily_picks' not in body


def test_cookie_签名不可伪造(srv):
    assert srv._cookie_ok('9999999999.deadbeef') is False
    assert srv._cookie_ok('') is False
    assert srv._cookie_ok(srv._cookie_value()) is True
