import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';
import CustomerHome from './pages/CustomerHome.jsx';
import EquipmentDetailPage from './pages/EquipmentDetailPage.jsx';
import EquipmentListPage from './pages/EquipmentListPage.jsx';
// 引入顧客首頁、器材詳情和器材列表三個頁面。
// 主程式會依網址的選擇渲染對應的器材頁面。
import MyBookingsPage from './pages/MyBookingsPage.jsx';
import AdminAccountsPage from './pages/AdminAccountsPage.jsx';
import AdminOverviewPage from './pages/AdminOverviewPage.jsx';
import AdminBookingsPage from './pages/AdminBookingsPage.jsx';
import EquipmentUnitsPage from './pages/EquipmentUnitsPage.jsx';
import RisksPage from './pages/RisksPage.jsx';
import AdminSupportPage from './pages/AdminSupportPage.jsx';
import SupportWidget from './pages/SupportWidget.jsx';
import { routeAccess, requiredAccess } from './api/routeAccess.js';
import { Navigation, RestrictedPage } from './pages/RouteAccess.jsx';
import './rental-theme.css';
import './styles/select.css';
// 載入器材租借頁使用的共用主題。
// 首頁和器材頁會一起使用其中的顏色、間距和篩選樣式。
import AccountControls from './pages/AccountControls.jsx';
import LocalAccountPage from './pages/LocalAccountPage.jsx';
import PasswordRecoveryPage from './pages/PasswordRecoveryPage.jsx';
import { requestJson } from './api/apiClient.js';
import { getBrowserSession, managementIdentity } from './api/authApi.js';

function App() {
  const [hash, setHash] = useState(() => window.location.hash);
  // 先讀取網址中的 hash，讓重新整理後仍停在目前頁面。
  // 例如從器材詳情網址進來時，可以直接用網址中的器材編號。
  const [connection, setConnection] = useState('loading');
  const [attempt, setAttempt] = useState(0);
  const [notice, setNotice] = useState('');
  const [session, setSession] = useState({ status: 'loading' });
  const [sessionAttempt, setSessionAttempt] = useState(0);
  const sessionEpoch = useRef(0);
  function refreshSession() {
    sessionEpoch.current += 1;
    setSession(previous => ({ status: 'loading', mode: previous.mode }));
    setSessionAttempt(n => n + 1);
  }
  const sessionKey = JSON.stringify(session);
  const identity = managementIdentity(session);
  const accountLink = '#account';
  const [filters, setFilters] = useState({ query: '', category: '' });
  const isEquipmentDetail = hash.startsWith('#equipment/');
  const equipmentId = isEquipmentDetail ? hash.slice('#equipment/'.length) : '';
  // 搜尋字和分類由主程式保存，從詳情返回列表時可以繼續用。
  // 有 #equipment/ 前綴時，取出後面的器材編號供詳情頁查詢。
  const isBookingDetail = hash.startsWith('#bookings/');
  const bookingId = isBookingDetail ? hash.slice('#bookings/'.length) : null;
  const todayBookingRoute = hash.match(/^#admin\/bookings\/(today-pickups|today-returns)(?:\/(.*))?$/);
  const todayTask = todayBookingRoute?.[1] === 'today-pickups' ? 'pickup'
    : todayBookingRoute ? 'return' : undefined;
  const adminBookingListHash = todayBookingRoute ? `#admin/bookings/${todayBookingRoute[1]}` : '#admin/bookings';
  const adminBookingId = todayBookingRoute ? todayBookingRoute[2] ?? null
    : hash.startsWith('#admin/bookings/') ? hash.slice('#admin/bookings/'.length) : null;
  const isAdminBookings = hash === '#admin/bookings' || Boolean(todayBookingRoute) || adminBookingId !== null;
  const isUnitDetail = hash.startsWith('#admin/units/');
  const unitId = isUnitDetail ? hash.slice('#admin/units/'.length) : null;
  // The former permission page is now the admin category of account management.
  const isAdminPermissions = hash === '#account/permissions';
  const isAdminAccounts = hash === '#admin/accounts' || isAdminPermissions;
  const isAdminSupport = hash === '#admin/support' || hash.startsWith('#admin/support/');
  const supportConversationId = hash.startsWith('#admin/support/') ? hash.slice('#admin/support/'.length) : null;
  const isAdminUnits = hash === '#admin/units' || isUnitDetail;
  // Earlier inspection links now open the same unit workflow.
  const riskInspectionPath = '#admin/risks/inspection';
  const isRiskInspection = hash === riskInspectionPath || hash.startsWith(riskInspectionPath + '/');
  const isRiskUnitDetail = hash.startsWith('#admin/risks/units/');
  const isAdminRisks = hash === '#admin/risks' || hash === '#admin/risks/unresolved' || hash === '#admin/risks/units'
    || hash === '#admin/risks/policies' || isRiskUnitDetail || isRiskInspection;
  const riskSection = hash === '#admin/risks/policies' ? 'policies'
    : hash === '#admin/risks/units' || isRiskUnitDetail || isRiskInspection ? 'units' : 'alerts';
  const riskUnitId = isRiskUnitDetail ? hash.slice('#admin/risks/units/'.length)
    : isRiskInspection && hash !== riskInspectionPath ? hash.slice(riskInspectionPath.length + 1) : null;
  const isAccount = ['#account', '#login', '#register', '#forgot-password'].includes(hash)
    || hash.startsWith('#reset-password');
  const view = isAccount ? 'account' : hash === '#equipment' || isEquipmentDetail
    ? 'equipment'
    : hash === '#bookings' || isBookingDetail ? 'bookings'
      : hash === '#admin' || isAdminBookings || isAdminAccounts || isAdminUnits || isAdminRisks || isAdminSupport ? 'admin' : 'customer';

  useEffect(() => {
    function updateHash() {
      setHash(window.location.hash);
      setNotice('');
    }
    window.addEventListener('hashchange', updateHash);
    return () => window.removeEventListener('hashchange', updateHash);
  }, []);
  // 監聽網址 hash 改變，以便同步畫面和瀏覽器路徑。
  // 切換時清掉上一頁的提示，元件卸載時也會解除監聽。

  useEffect(() => {
    if (hash === '#services' || hash === '#rental-information') {
      document.getElementById(hash.slice(1))?.scrollIntoView();
    } else {
      window.scrollTo({ top: 0, behavior: 'instant' });
    }
  }, [hash]);
  // 要去首頁的服務或門市資訊時，直接捲到指定段落。
  // 切到其他頁面時則回到頁頂，方便從新頁開頭閱讀。

  useEffect(() => {
    const controller = new AbortController();
    let timedOut = false;
    const timeout = setTimeout(() => { timedOut = true; controller.abort(); }, 8000);
    setConnection('loading');
    fetch('/api/health', { signal: controller.signal })
      .then(response => { if (!response.ok) throw new Error(); return response.json(); })
      .then(data => setConnection(data.status === 'ok' && data.database === 'connected' ? 'ok' : 'error'))
      .catch(error => { if (error.name !== 'AbortError' || timedOut) setConnection('error'); })
      .finally(() => clearTimeout(timeout));
    return () => { clearTimeout(timeout); controller.abort(); };
  }, [attempt]);
  useEffect(() => {
    let active = true;
    let controller;
    async function refresh() {
      controller?.abort();
      const current = new AbortController();
      controller = current;
      const epoch = sessionEpoch.current;
      try {
        const result = await getBrowserSession({ signal: current.signal });
        if (active && !current.signal.aborted && epoch === sessionEpoch.current) setSession(result);
      } catch {
        if (active && !current.signal.aborted && epoch === sessionEpoch.current) setSession({ status: 'unavailable' });
      }
    }
    refresh();
    window.addEventListener('focus', refresh);
    return () => {
      active = false;
      controller?.abort();
      window.removeEventListener('focus', refresh);
    };
  }, [sessionAttempt]);
  useEffect(() => {
    if (session.status !== 'authenticated') return;
    const controller = new AbortController();
    let lastSent = 0;
    let pending;
    let expiry;
    function checkSession() {
      if (!controller.signal.aborted) refreshSession();
    }
    function sendActivity() {
      pending = undefined;
      lastSent = Date.now();
      requestJson('/api/v1/auth/activity', {
        method: 'POST', authRequest: true, allowNoContent: true, signal: controller.signal,
      }).catch(error => {
        if (error.status === 401) checkSession();
      });
    }
    function onActivity(event) {
      if (!event.isTrusted || document.hidden) return;
      clearTimeout(expiry);
      expiry = setTimeout(checkSession, 30 * 60 * 1000 + 1000);
      if (pending === undefined) {
        const delay = Math.max(0, 15000 - (Date.now() - lastSent));
        if (delay) pending = setTimeout(sendActivity, delay);
        else sendActivity();
      }
    }
    // A page reload or a second tab may start midway through the idle window.
    const poll = setInterval(async () => {
      if (document.hidden || Date.now() - lastSent < 60000) return;
      try {
        const current = await getBrowserSession({ signal: controller.signal });
        if (current.status === 'anonymous' || current.status === 'inactive') checkSession();
      } catch {
        if (!controller.signal.aborted) checkSession();
      }
    }, 60000);
    const events = ['pointerdown', 'keydown', 'wheel', 'touchstart'];
    for (const event of events) window.addEventListener(event, onActivity, { passive: true });
    expiry = setTimeout(checkSession, 30 * 60 * 1000 + 1000);
    return () => {
      controller.abort();
      clearTimeout(expiry);
      clearInterval(poll);
      clearTimeout(pending);
      for (const event of events) window.removeEventListener(event, onActivity);
    };
  }, [session.status, session.username]);
  const access = routeAccess(session);
  const required = requiredAccess(hash);
  const restricted = required !== null && !access[required];
  const pending = name => setNotice(`${name}尚未開放，目前正在等待對應模組整合。`);
  return <>
    <header className="header">
      <a className="brand" href="#" onClick={() => setNotice('')} aria-label="序品首頁"><span className="brand-mark">序</span><span>序品 <small>CAMERA RENTALS</small></span></a>
      {/* 品牌連結提供回到顧客首頁的入口。
        點選時順便清除當前通知，避免把先前的提示留在首頁。 */}
      <Navigation view={view} access={access} />
      <AccountControls session={session} onRetry={refreshSession} />
    </header>
    <main>
      {connection === 'error' && <div className="topline">
        <span className="connection error" role="status"><i />暫時無法連線
          <button onClick={() => setAttempt(n => n + 1)}>重試</button>
        </span>
      </div>}
      {view === 'equipment' && (equipmentId
        ? <EquipmentDetailPage key={equipmentId} equipmentId={equipmentId} />
        : <EquipmentListPage filters={filters} onFiltersChange={setFilters} />)}
      {restricted && <RestrictedPage session={session} accountLink={accountLink} onRetry={refreshSession} />}
      {view === 'bookings' && !restricted && <MyBookingsPage key={sessionKey + (bookingId ?? 'list')} bookingId={bookingId} />}
      {isAccount && !restricted && (hash === '#forgot-password' || hash.startsWith('#reset-password')
        ? <PasswordRecoveryPage key={hash} />
        : <LocalAccountPage key={hash} initialRegister={hash === '#register'} session={session} refreshSession={refreshSession} />)}
      {view === 'customer' && !restricted && <CustomerHome onPending={pending} accountLink={accountLink} access={access} />}
      {isAdminBookings && !restricted && <AdminBookingsPage key={sessionKey + hash} bookingId={adminBookingId} identity={identity} todayTask={todayTask} listHash={adminBookingListHash} />}
      {isAdminAccounts && !restricted && <AdminAccountsPage key={sessionKey + hash} identity={identity} initialRole={isAdminPermissions ? 'Admin' : ''} />}
      {isAdminUnits && !restricted && <EquipmentUnitsPage key={sessionKey + (unitId ?? 'list')} unitId={unitId} identity={identity} />}
      {isAdminRisks && !restricted && <RisksPage key={sessionKey + hash} session={session} section={riskSection} unitId={riskUnitId}
        onRetry={refreshSession} />}
      {isAdminSupport && !restricted && <AdminSupportPage key={sessionKey} conversationId={supportConversationId} />}
      {hash === '#admin' && !restricted && <AdminOverviewPage key={sessionKey} access={access} />}
      {notice && <div className="notice" role="status"><span>{notice}</span><button onClick={() => setNotice('')} aria-label="關閉提示">×</button></div>}
    </main>
    {session.status === 'authenticated' && session.role === 'Customer'
      && <SupportWidget key={session.username} />}
    <footer><a className="footer-brand" href="#" onClick={() => setNotice('')}>序品 <span>攝影器材租借</span></a><span>專題開發預覽</span></footer>
    {/* 頁尾連結也提供回到首頁的方式。
      和頁首相同，點選時會一起清除暫時的通知。 */}
  </>;
}
createRoot(document.getElementById('root')).render(<App />);
