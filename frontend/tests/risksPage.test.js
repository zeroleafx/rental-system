import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

test('risk page initial rendering gates management and shows the correct routes', async () => {
  const vite = await createServer({
    server: { middlewareMode: true, hmr: false, watch: null },
    appType: 'custom',
  });
  try {
    const { default: RisksPage } = await vite.ssrLoadModule('/src/pages/RisksPage.jsx');
    const render = (session, section = 'alerts', unitId = null) => renderToStaticMarkup(
      React.createElement(RisksPage, { session, section, unitId }),
    );
    assert.match(render({ status: 'anonymous' }), /請先登入/);
    assert.match(render({ status: 'unavailable' }), /帳號驗證服務暫時無法使用/);
    const customer = { status: 'authenticated', role: 'Customer', permissions: [] };
    assert.match(render(customer), /沒有風險查看權限/);
    assert.doesNotMatch(render(customer), /手動掃描|保養門檻/);
    const viewer = { status: 'authenticated', role: 'Admin', permissions: ['view_risks'] };
    assert.match(render(viewer), /目前僅有查看權限/);
    assert.doesNotMatch(render(viewer), /手動掃描/);
    assert.match(render(viewer, 'units'), /實體器材 ID/);
    assert.doesNotMatch(render(viewer, 'units'), /重新查詢器材清單/);
    const owner = { status: 'authenticated', role: 'Owner', permissions: [] };
    assert.match(render(owner), /手動掃描/);
    assert.match(render(owner, 'policies'), /分類保養門檻/);
    assert.match(render(owner, 'units'), /重新查詢器材清單/);
    assert.match(render(owner, 'units', '1'), /器材風險評估與保養紀錄/);
  } finally {
    await vite.close();
  }
});
