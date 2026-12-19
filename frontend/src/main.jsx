import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';
import CustomerHome from './pages/CustomerHome.jsx';
import EquipmentDetailPage from './pages/EquipmentDetailPage.jsx';
import EquipmentListPage from './pages/EquipmentListPage.jsx';
import MyBookingsPage from './pages/MyBookingsPage.jsx';
import AdminBookingsPage from './pages/AdminBookingsPage.jsx';
import EquipmentUnitsPage from './pages/EquipmentUnitsPage.jsx';
import RisksPage from './pages/RisksPage.jsx';
import { routeAccess, requiredAccess } from './api/routeAccess.js';
import { Navigation, ManagementEntries, RestrictedPage } from './pages/RouteAccess.jsx';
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
  const isAdminBookingDetail = hash.startsWith('#admin/bookings/');
  const adminBookingId = isAdminBookingDetail ? hash.slice('#admin/bookings/'.length) : null;
  const isAdminBookings = hash === '#admin/bookings' || isAdminBookingDetail;
  const isUnitDetail = hash.startsWith('#admin/units/');
  const unitId = isUnitDetail ? hash.slice('#admin/units/'.length) : null;
  const isAdminUnits = hash === '#admin/units' || isUnitDetail;
  const isRiskUnitDetail = hash.startsWith('#admin/risks/units/');
  const isAdminRisks = hash === '#admin/risks' || hash === '#admin/risks/units'
    || hash === '#admin/risks/policies' || isRiskUnitDetail;
  const riskSection = hash === '#admin/risks/policies' ? 'policies'
    : hash === '#admin/risks/units' || isRiskUnitDetail ? 'units' : 'alerts';
  const riskUnitId = isRiskUnitDetail ? hash.slice('#admin/risks/units/'.length) : null;
  const isAccount = ['#account', '#account/permissions', '#login', '#register'].includes(hash);
  const view = isAccount ? 'account' : hash === '#equipment' || isEquipmentDetail
    ? 'equipment'
    : hash === '#bookings' || isBookingDetail ? 'bookings'
      : hash === '#admin' || isAdminBookings || isAdminUnits || isAdminRisks ? 'admin' : 'customer';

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
      <div className="topline"><span className={`connection ${connection}`} role="status"><i />{connection === 'ok' ? '系統與資料庫已連線' : connection === 'loading' ? '正在檢查連線…' : '暫時無法連線'}{connection === 'error' && <button onClick={() => setAttempt(n => n + 1)}>重試</button>}</span></div>
      {view === 'equipment' && (equipmentId
        ? <EquipmentDetailPage key={equipmentId} equipmentId={equipmentId} />
        : <EquipmentListPage filters={filters} onFiltersChange={setFilters} identity={identity} />)}
      {restricted && <RestrictedPage session={session} accountLink={accountLink} onRetry={refreshSession} />}
      {view === 'bookings' && !restricted && <MyBookingsPage key={sessionKey + (bookingId ?? 'list')} bookingId={bookingId} />}
      {isAccount && !restricted && <LocalAccountPage key={hash} initialRegister={hash === '#register'} session={session} refreshSession={refreshSession} permissionsPage={hash === '#account/permissions'} />}
      {view === 'customer' && !restricted && <CustomerHome onPending={pending} accountLink={accountLink} />}
      {isAdminBookings && !restricted && <AdminBookingsPage key={sessionKey + (adminBookingId ?? 'list')} bookingId={adminBookingId} identity={identity} />}
      {isAdminUnits && !restricted && <EquipmentUnitsPage key={sessionKey + (unitId ?? 'list')} unitId={unitId} identity={identity} />}
      {isAdminRisks && !restricted && <RisksPage key={sessionKey + hash} session={session} section={riskSection} unitId={riskUnitId}
        onRetry={refreshSession} />}
      {hash === '#admin' && !restricted && <section className="dashboard"><div className="section-heading"><div><p className="eyebrow">WORKSPACE OVERVIEW</p><h1>營運概覽</h1></div><span className="draft">版面預覽</span></div><p className="admin-note">此頁僅供已驗證的管理角色使用。統計 API 尚待整合，未載入任何管理統計資料。各項功能依帳號授權開放，所有操作仍由後端驗證權限。</p><ManagementEntries access={access} /><div className="metrics">{['訂單總數', '器材型號', '庫存概況', '待處理異常'].map(label => <article key={label}><span>{label}</span><strong>—</strong><small>等待資料介面</small></article>)}</div><div className="dashboard-panels"><section className="chart-panel"><div className="section-heading"><h2>訂單趨勢</h2><span>Plotly · 規劃中</span></div><div className="chart-empty"><span aria-hidden="true">▥</span><h3>讓數據說明每一天</h3><p>接上 Python 統計 API 後，將在此呈現訂單趨勢。</p><small>目前未提供示範數字或真實統計。</small></div></section><section className="integration"><h2>模組整合進度</h2>{['登入與權限', '器材與庫存', '訂單管理', '異常檢核'].map(name => <div key={name}><span>{name}</span><span className="tag">待整合</span></div>)}<p>首頁介面已建立，將隨各模組完成逐步串接。</p></section></div></section>}
      {notice && <div className="notice" role="status"><span>{notice}</span><button onClick={() => setNotice('')} aria-label="關閉提示">×</button></div>}
    </main>
    <footer><a className="footer-brand" href="#" onClick={() => setNotice('')}>序品 <span>攝影器材租借</span></a><span>專題開發預覽</span></footer>
  </>;
}
createRoot(document.getElementById('root')).render(<App />);
