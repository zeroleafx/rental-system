import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';
import { routeAccess, requiredAccess } from '../src/api/routeAccess.js';

const session = (role, permissions = [], mode = 'local') => ({ status: 'authenticated', mode, role, permissions, username: 'demo' });
const options = ['overview', 'adminBookings', 'units', 'risks', 'permissions', 'accounts'];
test('all management routes require their corresponding grants', () => {
  for (const mode of ['local']) {
    for (const status of ['anonymous', 'loading', 'inactive', 'unavailable']) {
      const access = routeAccess({ mode, status, role: 'Owner', permissions: [] });
      for (const key of [...options, 'bookings']) assert.equal(access[key], false);
    }
    const customer = routeAccess(session('Customer', ['view_rentals', 'view_products_inventory', 'view_risks'], mode));
    assert.equal(customer.bookings, true);
    for (const key of options) assert.equal(customer[key], false);
    const admin = routeAccess(session('Admin', [], mode));
    assert.equal(admin.overview, true);
    assert.equal(admin.bookings, false);
    for (const key of options.slice(1)) assert.equal(admin[key], false);
    for (const [grant, key] of [['view_users','accounts'],['view_rentals','adminBookings'],['view_products_inventory','units'],['view_risks','risks']]) {
      const limited = routeAccess(session('Admin', [grant], mode));
      for (const other of options.slice(1)) assert.equal(limited[other], other === key);
    }
    const owner = routeAccess(session('Owner', [], mode));
    assert.equal(owner.bookings, false);
    assert.deepEqual([customer.owner, admin.owner, owner.owner], [false, false, true]);
    for (const key of options) assert.equal(owner[key], !['permissions', 'accounts'].includes(key) || mode === 'local');
    const orphan = routeAccess(session('Admin', ['checkout_rentals','update_equipment','manage_risks','force_logout'], mode));
    for (const key of options.slice(1)) assert.equal(orphan[key], false);
  }
  for (const [hash,key] of [
    ['#admin','overview'],['#admin/bookings','adminBookings'],['#admin/bookings/1','adminBookings'],
    ['#admin/bookings/today-pickups','adminBookings'],['#admin/bookings/today-returns','adminBookings'],
    ['#admin/accounts','accounts'],['#admin/units','units'],['#admin/units/1','units'],['#admin/risks','risks'],
    ['#admin/risks/units','risks'],['#admin/risks/units/1','risks'],['#admin/risks/policies','risks'],
    ['#account/permissions','permissions'],['#bookings/1','bookings'],['#admin/unknown','overview'],
    ['#equipment/1',null],['#account',null],['#',null],
  ]) assert.equal(requiredAccess(hash),key);
});

test('rendered navigation, management links, and denial messages match verified permissions', async () => {
  const vite = await createServer({ server: { middlewareMode: true, hmr: false, ws: false, watch: null }, appType: 'custom' });
  try {
    const { Navigation, ManagementEntries, RestrictedPage } = await vite.ssrLoadModule('/src/pages/RouteAccess.jsx');
    const { default: AdminBookingsPage } = await vite.ssrLoadModule('/src/pages/AdminBookingsPage.jsx');
    const render = (C, props) => renderToStaticMarkup(React.createElement(C, props));
    for (const s of [session('Customer'), { status:'anonymous', mode:'local' }, {status:'loading'}, {status:'inactive'}, {status:'unavailable'}]) {
      const nav = render(Navigation, {view:'admin',access:routeAccess(s)});
      assert.doesNotMatch(nav, /href="#admin"/);
      assert.match(nav, /瀏覽器材/);
    }
    const admin = routeAccess(session('Admin',['view_rentals']));
    assert.match(render(Navigation,{view:'admin',access:admin}), /管理概覽/);
    for (const role of ['Admin', 'Owner']) {
      assert.doesNotMatch(render(Navigation, {view:'admin', access:routeAccess(session(role))}), /href="#bookings"/);
    }
    assert.match(render(Navigation, {view:'bookings', access:routeAccess(session('Customer'))}), /href="#bookings"/);
    const entries = render(ManagementEntries,{access:admin});
    assert.match(entries,/href="#admin\/bookings"/);
    assert.doesNotMatch(entries, /#admin\/units|#admin\/risks|#account\/permissions/);
    assert.ok(render(ManagementEntries,{access:routeAccess(session('Admin', ['view_users']))}).includes('href="#admin/accounts"'));
    assert.match(render(ManagementEntries,{access:routeAccess(session('Admin'))}),/尚未獲授權/);
    for (const href of ['#admin/bookings','#admin/units','#admin/risks','#admin/accounts'])
      assert.ok(render(ManagementEntries,{access:routeAccess(session('Owner'))}).includes(href));
    const { default: AdminAccountsPage } = await vite.ssrLoadModule('/src/pages/AdminAccountsPage.jsx');
    const accounts = (role, initialRole) => render(AdminAccountsPage, { identity: { role, permissions: ['view_users'] }, initialRole });
    assert.match(accounts('Owner', 'Admin'), /aria-pressed="true">管理員</);
    assert.match(accounts('Owner'), /aria-pressed="true">全部</);
    assert.doesNotMatch(accounts('Admin'), /帳號分類/);
    for (const [todayTask, route, label] of [
      ['pickup', 'today-pickups', '今日待取件'], ['return', 'today-returns', '今日待歸還'],
    ]) {
      const listHash = `#admin/bookings/${route}`;
      const detail = render(AdminBookingsPage, { bookingId: '1', todayTask, listHash });
      assert.ok(detail.includes(`href="${listHash}">← 返回${label}`));
      assert.equal(requiredAccess(`${listHash}/1`), 'adminBookings');
    }
    const { default: CustomerHome } = await vite.ssrLoadModule('/src/pages/CustomerHome.jsx');
    const home = s => render(CustomerHome, { accountLink: '#account', access: routeAccess(s) });
    for (const s of [session('Customer'), { status: 'anonymous', mode: 'local' }, { status: 'loading' }]) {
      assert.match(home(s), /href="#bookings">前往我的預約/);
      assert.doesNotMatch(home(s), /準備中|#admin/);
    }
    for (const s of [session('Owner'), session('Admin', ['view_rentals'])]) {
      assert.match(home(s), /href="#admin\/bookings">前往租借管理/);
      assert.doesNotMatch(home(s), /#bookings/);
    }
    assert.match(home(session('Admin')), /href="#admin">前往管理概覽/);
    assert.doesNotMatch(home(session('Admin')), /#bookings|#admin\/bookings/);
    const denied = render(RestrictedPage,{session:session('Customer'),accountLink:'#account'});
    assert.match(denied,/沒有存取權限/);
    assert.doesNotMatch(denied,/前往登入|href="#account"/);
    assert.match(render(RestrictedPage,{session:{status:'anonymous'},accountLink:'#account'}),/前往登入/);
    assert.match(render(RestrictedPage,{session:{status:'inactive'}}),/帳號已停用/);
    assert.match(render(RestrictedPage,{session:{status:'unavailable'}}),/重新驗證/);
    assert.match(render(RestrictedPage,{session:{status:'loading'}}),/正在確認登入/);
  } finally { await vite.close(); }
});
