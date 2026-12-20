import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

test('account initial rendering distinguishes anonymous, inactive, unavailable and owner', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false, ws: false, watch: null }, appType: 'custom' });
  try {
    const { default: Page } = await vite.ssrLoadModule('/src/pages/LocalAccountPage.jsx');
    const { default: Controls } = await vite.ssrLoadModule('/src/pages/AccountControls.jsx');
    const page = session => renderToStaticMarkup(React.createElement(Page, {
      session, refreshSession: () => {},
    }));
    const controls = session => renderToStaticMarkup(React.createElement(Controls, { session }));
    const anonymous = { mode: 'local', status: 'anonymous' };
    assert.match(page(anonymous), /type="password"/);
    assert.match(page(anonymous), /type="email"/);
    assert.match(page(anonymous), />註冊<\/button>/);
    assert.match(page(anonymous), /href="#forgot-password"/);
    assert.match(controls(anonymous), /href="#account"/);
    assert.match(controls(anonymous), /href="#register">註冊/);
    assert.doesNotMatch(controls({ mode: 'local', status: 'authenticated', role: 'Customer', username: 'c', permissions: [] }), /#register/);
    assert.match(controls({ mode: "local", status: "inactive" }), /<button[^>]*aria-expanded="false"[^>]*>登出<\/button>/);
    assert.doesNotMatch(page({ mode: 'local', status: 'unavailable' }), /type="password"/);
    const owner = { mode: 'local', status: 'authenticated', role: 'Owner', username: 'owner', permissions: [] };
    const customer = { ...owner, role: 'Customer' };
    assert.match(page({ ...owner, email: 'owner@example.com' }), /owner@example\.com/);
    const admin = { ...owner, role: 'Admin', permissions: ['handle_support'] };
    assert.match(page(admin), /回覆客服對話/);
    assert.doesNotMatch(page(customer), /目前權限/);
    assert.match(page({ mode: 'local', status: 'inactive' }), /帳號已停用/);
  } finally { await vite.close(); }
});
