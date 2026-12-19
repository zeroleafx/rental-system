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
    const { default: RisksPage, MaintenanceRecordEditor, AlertCounts, UnitSteps, otherActionsLabel } = await vite.ssrLoadModule('/src/pages/RisksPage.jsx');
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
    assert.match(render(viewer), /警示嚴重程度/);
    assert.match(render(viewer), /<option value="unresolved" selected="">未解決/);
    assert.match(render(viewer), /全部嚴重程度/);
    assert.match(render(viewer), /<option value="high">高<\/option>/);
    assert.doesNotMatch(render(customer), /警示嚴重程度/);

    const cards = props => renderToStaticMarkup(React.createElement(AlertCounts, { selected: '', ...props }));
    const markup = cards({ counts: { overlap: 0, overdue: 1, damage: 2, service_due: 0 }, selected: 'damage' });
    assert.match(markup, /aria-pressed="true"><span>器材損耗<\/span><strong>2<\/strong>/);
    assert.match(markup, /aria-pressed="false"><span>逾期未還<\/span><strong>1<\/strong>/);
    assert.equal((cards({}).match(/<strong>—<\/strong>/g) || []).length, 4);
    const steps = (stage, serviced) => renderToStaticMarkup(React.createElement(UnitSteps, { stage, serviced }));
    assert.match(steps('service', false), /risk-step-done">1\. 檢查.*aria-current="step">2\. 保養/);
    assert.match(steps('release', false), /2\. 保養（不需要）.*3\. 複檢（不需要）.*aria-current="step">4\. 恢復出租/);
    assert.doesNotMatch(steps('release', true), /不需要/);
    assert.equal(otherActionsLabel('service'), '其他操作（新增檢查、恢復出租）');
    assert.equal(otherActionsLabel('release'), '其他操作（新增檢查、登記保養完成）');
    assert.match(render(viewer, 'units'), /實體器材 ID/);
    assert.doesNotMatch(render(viewer, 'units'), /全部分類/);
    assert.doesNotMatch(render(viewer, 'units'), /重新整理器材清單/);
    const owner = { status: 'authenticated', role: 'Owner', permissions: [] };
    assert.match(render(owner), /手動掃描/);
    const overview = render(owner);
    assert.match(overview, /異常總覽/);
    assert.match(overview, /器材狀況/);
    assert.match(overview, /保養門檻/);
    assert.doesNotMatch(render(owner, 'units'), /未解決警示統計/);
    assert.match(render(owner, 'policies'), /器材保養門檻/);
    assert.match(render(owner, 'units'), /重新整理器材清單/);
    assert.match(render(owner, 'units'), /全部分類/);
    assert.match(render(owner, 'units'), /器材型號（選填）<select disabled=""><option value="" selected="">請先選擇分類/);
    assert.doesNotMatch(render(owner, 'units'), /查詢器材<\/button>/);
    assert.match(render(owner, 'units', '1'), /這台器材的未解決警示/);
    assert.match(render(owner, 'units', '1'), /正在查詢器材及檢查紀錄/);
    assert.match(render(viewer, 'units', '1'), /需要庫存查看權限/);
    assert.doesNotMatch(render(viewer, 'units', '1'), /正在查詢器材及檢查紀錄/);
    const a = { unit_status: 'maintenance', maintenance_cycle: 1,
      maintenance_started_at: '2026-12-10T00:00:00Z' };
    const editor = (allowed, unit = a) => renderToStaticMarkup(React.createElement(MaintenanceRecordEditor, {
      a: unit, allowed, usable: allowed, fields: { serviced_at: '', notes: '' }, confirmed: false,
    }));
    assert.match(editor(false), /僅可查看保養歷史/);
    assert.doesNotMatch(editor(false), /<form|<input|<textarea|登記保養完成|取得最新伺服器時間並帶入/);
    assert.match(editor(true), /取得最新伺服器時間並帶入/);
    assert.match(editor(true), /<button[^>]*disabled=""[^>]*type="submit"/);
    assert.doesNotMatch(editor(true, {...a, unit_status:'available'}), /<form|登記保養完成/);
  } finally {
    await vite.close();
  }
});
