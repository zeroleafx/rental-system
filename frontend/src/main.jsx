import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';
import CustomerHome from './pages/CustomerHome.jsx';
import EquipmentDetailPage from './pages/EquipmentDetailPage.jsx';
import EquipmentListPage from './pages/EquipmentListPage.jsx';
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
import AccountControls from './pages/AccountControls.jsx';
import LocalAccountPage from './pages/LocalAccountPage.jsx';
import { getBrowserSession, managementIdentity, LOGIN_URL, PROFILE_URL } from './api/authApi.js';

function App() {
  const [hash, setHash] = useState(() => window.location.hash);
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
  const accountLink = session.mode === 'local' ? '#account'
    : session.status === 'authenticated' ? PROFILE_URL
    : session.status === 'anonymous' ? LOGIN_URL : null;
  const [filters, setFilters] = useState({ query: '', category: '' });
  const isEquipmentDetail = hash.startsWith('#equipment/');
  const equipmentId = isEquipmentDetail ? hash.slice('#equipment/'.length) : '';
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
  const isAdminAccounts = hash === '#admin/accounts';
  const isAdminSupport = hash === '#admin/support' || hash.startsWith('#admin/support/');
  const supportConversationId = hash.startsWith('#admin/support/') ? hash.slice('#admin/support/'.length) : null;
  const isAdminUnits = hash === '#admin/units' || isUnitDetail;
  const isRiskUnitDetail = hash.startsWith('#admin/risks/units/');
  const isUnresolvedAlerts = hash === '#admin/risks/unresolved';
  const isAdminRisks = hash === '#admin/risks' || isUnresolvedAlerts || hash === '#admin/risks/units'
    || hash === '#admin/risks/policies' || isRiskUnitDetail;
  const riskSection = isUnresolvedAlerts ? 'unresolved' : hash === '#admin/risks/policies' ? 'policies'
    : hash === '#admin/risks/units' || isRiskUnitDetail ? 'units' : 'alerts';
  const riskUnitId = isRiskUnitDetail ? hash.slice('#admin/risks/units/'.length) : null;
  const isAccount = ['#account', '#account/permissions', '#login', '#register'].includes(hash);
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

  useEffect(() => {
    if (hash === '#services' || hash === '#rental-information') {
      document.getElementById(hash.slice(1))?.scrollIntoView();
    } else {
      window.scrollTo({ top: 0, behavior: 'instant' });
    }
  }, [hash]);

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
  const access = routeAccess(session);
  const required = requiredAccess(hash);
  const restricted = required !== null && !access[required];
  const pending = name => setNotice(`${name}尚未開放，目前正在等待對應模組整合。`);
  return <>
    <header className="header">
      <a className="brand" href="#" onClick={() => setNotice('')} aria-label="序品首頁"><span className="brand-mark">序</span><span>序品 <small>CAMERA RENTALS</small></span></a>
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
        : <EquipmentListPage filters={filters} onFiltersChange={setFilters} identity={identity} />)}
      {restricted && <RestrictedPage session={session} accountLink={accountLink} onRetry={refreshSession} />}
      {view === 'bookings' && !restricted && <MyBookingsPage key={sessionKey + (bookingId ?? 'list')} bookingId={bookingId} />}
      {isAccount && !restricted && <LocalAccountPage key={hash} initialRegister={hash === '#register'} session={session} refreshSession={refreshSession} permissionsPage={hash === '#account/permissions'} />}
      {view === 'customer' && !restricted && <CustomerHome onPending={pending} accountLink={accountLink} />}
      {isAdminBookings && !restricted && <AdminBookingsPage key={sessionKey + hash} bookingId={adminBookingId} identity={identity} todayTask={todayTask} listHash={adminBookingListHash} />}
      {isAdminAccounts && !restricted && <AdminAccountsPage key={sessionKey} identity={identity} />}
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
  </>;
}
createRoot(document.getElementById('root')).render(<App />);
