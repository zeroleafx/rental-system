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
    const { default: RisksPage, MaintenanceRecordEditor, AlertPageSummary, InspectionEntry } = await vite.ssrLoadModule('/src/pages/RisksPage.jsx');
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
    assert.ok(render(viewer, 'unresolved').includes('<h1>待處理異常</h1>'));
    assert.doesNotMatch(render(viewer, 'unresolved'), /警示篩選/);
    assert.match(render(viewer), /全部嚴重程度/);
    assert.match(render(viewer), /<option value="high">高<\/option>/);
    assert.doesNotMatch(render(customer), /警示嚴重程度/);

    const summary = items => renderToStaticMarkup(React.createElement(AlertPageSummary, { items }));
    const markup = summary([
      { status: 'open', alert_type: 'damage' },
      { status: 'open', alert_type: 'damage' },
      { status: 'resolved', alert_type: 'overdue' },
    ]);
    assert.doesNotMatch(markup, /本頁共|全系統總數/);
    assert.match(markup, /器材損耗<\/span><strong>2<\/strong>/);
    assert.match(markup, /逾期未還<\/span><strong>1<\/strong>/);
    assert.match(markup, /租借時段重疊<\/span><strong>0<\/strong>/);
    const empty = summary([]);
    assert.equal((empty.match(/<strong>0<\/strong>/g) || []).length, 4);
    assert.match(render(viewer, 'units'), /實體器材 ID/);
    assert.doesNotMatch(render(viewer, 'units'), /全部分類/);
    assert.doesNotMatch(render(viewer, 'units'), /重新整理器材清單/);
    const owner = { status: 'authenticated', role: 'Owner', permissions: [] };
    assert.match(render(owner), /手動掃描/);
    const overview = render(owner);
    assert.match(overview, /異常總覽/);
    assert.match(overview, /損耗檢查/);
    assert.match(overview, /保養提醒/);
    assert.match(render(owner, 'inspection'), /各器材的檢查紀錄/);
    assert.doesNotMatch(render(viewer, 'inspection'), /各器材的檢查紀錄/);
    const entry = units => renderToStaticMarkup(React.createElement(InspectionEntry, {
      units, models: new Map([[1, { name: '相機' }]]), session: owner,
    }));
    const unitRow = (unit_id, unit_status) => ({ unit_id, equipment_id: 1, asset_tag: 'EQ-' + unit_id, unit_status });
    const picker = entry([unitRow(1, 'available'), unitRow(2, 'maintenance'), unitRow(3, 'retired')]);
    assert.match(picker, /<option value="2"[^>]*>相機 · EQ-2<\/option>/);
    assert.match(picker, /<option value="" selected="">請選擇器材/);
    assert.doesNotMatch(picker, /EQ-1|EQ-3|重新查詢|<form/);
    assert.match(entry([unitRow(1, 'available')]), /目前沒有維護中的器材/);
    assert.match(render(owner, 'policies'), /器材保養門檻/);
    assert.match(render(owner, 'units'), /重新整理器材清單/);
    assert.match(render(owner, 'units'), /全部分類/);
    assert.match(render(owner, 'units'), /器材型號（選填）<select disabled=""><option value="" selected="">請先選擇分類/);
    assert.doesNotMatch(render(owner, 'units'), /查詢器材<\/button>/);
    assert.match(render(owner, 'units', '1'), /器材風險評估與保養紀錄/);
    const a = { unit_status: 'maintenance', maintenance_cycle: 1,
      maintenance_started_at: '2026-12-10T00:00:00Z', as_of: '2026-12-10T00:00:05Z' };
    const editor = (allowed, unit = a) => renderToStaticMarkup(React.createElement(MaintenanceRecordEditor, {
      a: unit, allowed, usable: allowed, fields: { serviced_at: '', notes: '' }, confirmed: false,
    }));
    assert.match(editor(false), /僅可查看保養歷史/);
    assert.doesNotMatch(editor(false), /<form|<input|<textarea|登記保養完成|取得最新伺服器時間並帶入/);
    assert.match(editor(true), /取得最新伺服器時間並帶入/);
    assert.match(editor(true), /2026-12-10 08:00:05/);
    assert.match(editor(true), /<button[^>]*disabled=""[^>]*type="submit"/);
    assert.doesNotMatch(editor(true, {...a, unit_status:'available'}), /<form|登記保養完成/);
  } finally {
    await vite.close();
  }
});
