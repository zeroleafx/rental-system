"""RiskWorkspace DOM regressions against Vite and installed React, with controlled transport.
Run from frontend after npm ci and `python -m playwright install chromium`.
No real user, token, DB, API calls or production route.
"""
import subprocess
import time
from pathlib import Path
from urllib.request import urlopen

import pytest
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
PORT = 5179
URL = f'http://127.0.0.1:{PORT}/tests/risk_workspace_browser.html'


@pytest.fixture(scope='module')
def browser():
    server = subprocess.Popen(['node', 'node_modules/vite/bin/vite.js', '--host', '127.0.0.1',
                               '--port', str(PORT), '--strictPort'], cwd=ROOT,
                              stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        for _ in range(100):
            if server.poll() is not None:
                pytest.fail('Vite test server exited')
            try:
                with urlopen(URL, timeout=1):
                    break
            except OSError:
                time.sleep(.1)
        else:
            pytest.fail('Vite test server did not start')
        with sync_playwright() as playwright:
            chromium = playwright.chromium.launch(headless=True)
            try:
                yield chromium
            finally:
                chromium.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()


@pytest.fixture
def page(browser):
    p = browser.new_page()
    p.set_default_timeout(5000)
    p.goto(URL)
    yield p
    p.close()


def call(p, index):
    p.wait_for_function('(i) => window.riskTest?.calls().length > i', arg=index)
    return p.evaluate('(i) => window.riskTest.calls()[i]', index)


def reply(p, i, status=200, data=None, stall=False):
    call(p, i)
    p.evaluate('([i,s,d,stall]) => window.riskTest.respond(i,s,d,stall)', [i,status,data,stall])


def row(id):
    return dict(alert_id=id, unit_id=1, rental_id=None, alert_type='damage', severity='medium',
                status='open', message=f'fixture-{id}', created_at='2026-12-10T00:00:00Z')


def alerts(p, i, rows=(), cursor=None):
    reply(p, i, data={'items': list(rows), 'next_before_id': cursor})


def inspection_tab(p):
    p.get_by_role('button', name='損耗檢查').click()


def fill(p):
    p.locator('#rk-unit_id').fill('1')
    p.locator('#rk-inspected_at').fill('2026-12-10T10:30')
    p.locator('#rk-damage_level').select_option('2')
    p.locator('#rk-usage_days_since_service').fill('4')
    p.locator('#rk-notes').fill('private-test-note')


def test_authorization_headers_block_and_cancel_pending_write(page):
    alerts(page, 0, [row(5)])
    expect(page.get_by_text('fixture-5')).to_be_visible()
    inspection_tab(page)
    call(page, 1)  # leave list request unresolved while submitting
    fill(page)
    page.get_by_role('button', name='送出檢查紀錄').click()
    assert call(page, 2)['method'] == 'POST'
    reply(page, 1, 401, stall=True)
    expect(page.get_by_text('尚未登入或登入已失效。', exact=False)).to_be_visible()
    expect(page.locator('form')).to_have_count(0)
    expect(page.get_by_text('fixture-5')).to_have_count(0)
    assert call(page, 2)['aborted']
    # Ignore an obsolete successful write even if the transport ignores abort.
    reply(page, 2, 201, {'inspection_id': 8})
    page.get_by_role('button', name='重試查詢').click()
    alerts(page, 3)
    expect(page.locator('#rk-notes')).to_have_value('')
    expect(page.get_by_role('button', name='送出檢查紀錄')).to_be_enabled()


def test_list_failure_and_lost_write_replay_then_reload(page):
    alerts(page, 0)
    inspection_tab(page)
    reply(page, 1, 503, {'error_code':'risks_schema_unavailable'})
    expect(page.get_by_text('異常模組資料表尚未完成整合。')).to_be_visible()
    fill(page)
    page.get_by_role('button', name='送出檢查紀錄').click()
    first=call(page, 2)
    page.evaluate('window.riskTest.lose(2)')
    expect(page.get_by_role('button', name='安全重送原檢查')).to_be_enabled()
    expect(page.get_by_text('尚未確認寫入結果。', exact=False)).to_be_visible()
    expect(page.locator('#rk-notes')).to_be_disabled()
    page.get_by_role('button', name='安全重送原檢查').click()
    retry=call(page, 3)
    assert (first['key'],first['body']) == (retry['key'],retry['body'])
    # Subsequent known rejection must not unlock an earlier ambiguous write.
    reply(page, 3, 404, {'error_code':'unit_not_found'})
    expect(page.get_by_role('button', name='安全重送原檢查')).to_be_enabled()
    expect(page.locator('#rk-unit_id')).to_be_disabled()
    page.get_by_role('button', name='安全重送原檢查').click()
    again=call(page, 4)
    assert (first['key'],first['body']) == (again['key'],again['body'])
    # Simulate commit but lost response, then reload and verify manual guidance.
    page.evaluate('window.riskTest.lose(4)')
    expect(page.get_by_role('button', name='安全重送原檢查')).to_be_enabled()
    page.on('dialog', lambda d: d.accept())
    page.reload()
    alerts(page, 0)
    inspection_tab(page)
    alerts(page, 1)
    expect(page.get_by_text('若先前送出檢查後未收到確認', exact=False)).to_be_visible()
    expect(page.locator('#rk-notes')).to_have_value('')
    assert page.evaluate('localStorage.length + sessionStorage.length') == 0


def test_pagination_timeout_and_account_change(page):
    alerts(page, 0, [row(5)], 5)
    expect(page.get_by_text('fixture-5')).to_be_visible()
    page.get_by_role('button', name='下一頁').click()
    assert 'before_id=5' in call(page, 1)['url']
    alerts(page, 1, [row(4)])
    expect(page.get_by_text('fixture-4')).to_be_visible()
    page.get_by_role('button', name='上一頁').click()
    alerts(page, 2, [row(5)], 5)
    expect(page.get_by_text('fixture-5')).to_be_visible()
    inspection_tab(page)
    reply(page, 3, 200, stall=True)
    expect(page.get_by_text('請求逾時，請重試。')).to_be_visible(timeout=7000)
    fill(page)
    page.get_by_role('button', name='送出檢查紀錄').click()
    first=call(page, 4)
    page.evaluate('window.riskTest.setAccount(null)')
    expect(page.get_by_text('登出測試')).to_be_visible()
    assert call(page, 4)['aborted']
    page.evaluate('window.riskTest.setAccount(2)')
    alerts(page, 5)
    reply(page, 4, 201, {'inspection_id':9})
    inspection_tab(page)
    alerts(page, 6)
    expect(page.get_by_text('若先前送出檢查後未收到確認', exact=False)).to_be_visible()
    expect(page.locator('#rk-notes')).to_have_value('')
    fill(page)  # independent legitimate inspection after manual verification
    page.get_by_role('button', name='送出檢查紀錄').click()
    new=call(page, 7)
    assert new['key'] != first['key']
    import json
    reply(page, 7, 201, dict(json.loads(new['body']), inspection_id=10))
    alerts(page, 8)
    expect(page.get_by_text('檢查紀錄 #10 已建立或已確認', exact=False)).to_be_visible()
