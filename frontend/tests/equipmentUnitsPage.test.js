import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

test('inspection retry notice offers explicit retry only when original actor may retry', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false, watch: null }, appType: 'custom' });
  try {
    const { InspectionRetryNotice } = await vite.ssrLoadModule('/src/pages/EquipmentUnitsPage.jsx');
    const render = retryable => renderToStaticMarkup(React.createElement(InspectionRetryNotice, { retryable }));
    assert.match(render(true), /安全重送原檢查/);
    assert.doesNotMatch(render(true), /disabled/);
    assert.match(render(false), /disabled=""/);
    assert.match(render(false), /不要建立新的重複檢查/);
  } finally { await vite.close(); }
});
