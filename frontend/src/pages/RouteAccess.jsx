import React from 'react';

export function Navigation({ view, access }) {
  const current = name => view === name ? 'page' : undefined;
  return <nav aria-label="首頁導覽">
    <a href="#" aria-current={current('customer')}>顧客首頁</a>
    <a href="#equipment" aria-current={current('equipment')}>瀏覽器材</a>
    {access.bookings && !access.overview && <a href="#bookings" aria-current={current('bookings')}>我的預約</a>}
    {access.overview && <a href="#admin" aria-current={current('admin')}>管理概覽</a>}
  </nav>;
}

export function ManagementEntries({ access }) {
  return <p className="admin-bookings-entry">
    {access.adminBookings && <a className="primary" href="#admin/bookings">進入租借管理</a>}
    {access.units && <a className="primary" href="#admin/units">{'\u9032\u5165\u5668\u6750\u7ba1\u7406'}</a>}
    {access.accounts && <a className="primary" href="#admin/accounts">帳號管理</a>}
    {access.permissions && <a className="primary" href="#account/permissions">管理員權限</a>}
    {access.risks && <a className="primary" href="#admin/risks">進入風險管理</a>}
    {access.support && <a className="primary" href="#admin/support">客服對話</a>}
    {!access.adminBookings && !access.units && !access.permissions && !access.risks && !access.accounts && !access.support
      && <span role="status">目前尚未獲授權使用管理功能，請聯絡系統擁有者。</span>}
  </p>;
}

export function RestrictedPage({ session, accountLink, onRetry }) {
  const [heading, message] = ({
    loading: ['帳號驗證', '正在確認登入狀態…'],
    anonymous: ['請先登入', '登入後才可使用此功能。'],
    inactive: ['帳號已停用', '此帳號無法存取受保護的功能，請聯絡系統管理人員。'],
    authenticated: ['沒有存取權限', '您已登入，但目前的帳號未獲授權使用此功能。'],
  })[session.status] ?? ['帳號服務暫時無法使用', '目前無法確認您的存取權限，請稍後再試。'];
  return <section className="local-account">
    <h1>{heading}</h1><p role="status">{message}</p>
    {session.status === 'anonymous' && accountLink && <a className="primary" href={accountLink}>前往登入</a>}
    {session.status === 'unavailable' && <button className="login" onClick={onRetry}>重新驗證</button>}
    {session.status !== 'loading' && <p><a className="booking-link" href="#">返回顧客首頁</a></p>}
  </section>;
}
