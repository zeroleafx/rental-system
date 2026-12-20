import React, { useEffect, useRef, useState } from 'react';
import { accountRoles, changeAccountRole, deleteAccount, forceLogoutAccount, listAccounts, setAccountStatus } from '../api/adminAccountsApi.js';
import { accountError } from '../api/authApi.js';
import { PAGE_SIZE } from '../api/myBookingsApi.js';
import AdminPermissionEditor from './AdminPermissionEditor.jsx';
import './my-bookings.css';
import './admin-bookings.css';

const initialQuery = { keyword: '', role: '', active: '', offset: 0 };

export default function AdminAccountsPage({ identity, initialRole = '' }) {
  const [query, setQuery] = useState({ ...initialQuery, role: initialRole });
  const [state, setState] = useState({ loading: true });
  const [confirmation, setConfirmation] = useState(null);
  const [permissionsId, setPermissionsId] = useState(null);
  const [feedback, setFeedback] = useState(null);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const mounted = useRef(false);
  const owner = identity.role === 'Owner';
  const canEdit = owner || identity.permissions.includes('toggle_user_active');
  const canForceLogout = owner || identity.permissions.includes('force_logout');

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    listAccounts({ ...query, signal: controller.signal }).then(page => {
      if (!controller.signal.aborted) setState({ page });
    }).catch(error => {
      if (!controller.signal.aborted) setState({ error });
    });
    return () => controller.abort();
  }, [query]);

  function load(next) {
    setState({ loading: true });
    setConfirmation(null);
    setPermissionsId(null);
    setQuery(next);
  }

  function ask(next) {
    setFeedback(null);
    setPermissionsId(null);
    setConfirmation(next);
  }

  function togglePermissions(account) {
    setFeedback(null);
    setConfirmation(null);
    setPermissionsId(current => current === account.user_id ? null : account.user_id);
  }

  function search(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setFeedback(null);
    load({ ...query, keyword: fields.get('keyword'),
      active: fields.get('active'), offset: 0 });
  }

  async function confirmChange() {
    if (!confirmation || inFlight.current) return;
    const { account, action } = confirmation;
    const deleting = action === 'delete';
    inFlight.current = true;
    setBusy(true);
    setFeedback(null);
    try {
      if (deleting) await deleteAccount(account);
      else if (action === 'status') await setAccountStatus(account);
      else if (action === 'role') await changeAccountRole(account, confirmation.role);
      else await forceLogoutAccount(account);
      if (!mounted.current) return;
      setFeedback({ text: deleting ? `已刪除「${account.username}」。`
        : action === 'status' ? `已${account.is_active ? '停用' : '啟用'}「${account.username}」。`
          : action === 'role' ? `已更新「${account.username}」的角色。` : `已登出「${account.username}」的所有裝置。` });
      const offset = deleting && state.page.items.length === 1 && query.offset > 0 ? query.offset - PAGE_SIZE : query.offset;
      load({ ...query, offset });
    } catch (error) {
      if (!mounted.current) return;
      setFeedback({ error });
      load({ ...query });
    } finally {
      inFlight.current = false;
      if (mounted.current) setBusy(false);
    }
  }

  const page = state.page;
  return <section className="my-bookings admin-bookings">
    <div className="booking-heading">
      <h1>帳號管理</h1>
      <div className="booking-heading-actions">
        <a className="booking-secondary booking-back" href="#admin">← 回到管理概覽</a>
        <button className="booking-secondary" type="button" disabled={busy || state.loading}
          onClick={() => load({ ...query })}>重新整理</button>
      </div>
    </div>
    {owner && <nav className="account-categories" aria-label="帳號分類">
      {[['', '全部'], ...Object.entries(accountRoles)].map(([role, label]) => <button key={role} type="button"
        aria-pressed={query.role === role} disabled={busy}
        onClick={() => { setFeedback(null); load({ ...query, role, offset: 0 }); }}>{label}</button>)}
    </nav>}
    <form className="booking-card admin-filters" onSubmit={search}>
      <label>使用者名稱或 Email<input name="keyword" type="search" placeholder="輸入名稱或 Email" maxLength={254} disabled={busy} /></label>
      <label>狀態<select name="active" disabled={busy}>
        <option value="">全部狀態</option>
        <option value="true">啟用中</option>
        <option value="false">已停用</option>
      </select></label>
      <button className="booking-secondary" type="submit" disabled={busy}>搜尋</button>
    </form>

    {feedback?.error && <p className="booking-error" role="alert">{accountError(feedback.error)}</p>}
    {feedback?.text && <p className="booking-card" role="status">{feedback.text}</p>}
    {state.error && <p className="booking-error" role="alert">{accountError(state.error)}</p>}
    {state.loading && <p role="status">正在載入帳號…</p>}
    {page && !page.items.length && <p className="booking-card">沒有符合條件的帳號。</p>}
    {!!page?.items.length && <div className="admin-table-wrap">
      <table className="admin-booking-table">
        <thead><tr><th scope="col">使用者名稱</th><th scope="col">Email</th><th scope="col">角色</th><th scope="col">狀態</th>
          <th scope="col">操作</th></tr></thead>
        <tbody>{page.items.map(account => {
          const writable = owner ? account.role !== 'Owner'
            : account.role === 'Customer' && (canEdit || (canForceLogout && account.is_active));
          return <React.Fragment key={account.user_id}>
            <tr>
              <td>{owner && account.role === 'Admin'
                ? <button className="account-permission-toggle" type="button" disabled={busy}
                  aria-expanded={permissionsId === account.user_id} title="設定權限"
                  onClick={() => togglePermissions(account)}>{account.username}</button>
                : account.username}</td><td>{account.email || '—'}</td><td>{accountRoles[account.role]}</td>
              <td><span className={`booking-status account-status ${account.is_active ? 'is-active' : 'is-inactive'}`}>
                {account.is_active ? '啟用中' : '已停用'}
              </span></td>
              <td>
                {writable ? <div className="booking-actions">
                  {canEdit && <button className="booking-secondary" type="button" disabled={busy}
                    onClick={() => ask({ account, action: 'status' })}>
                    {account.is_active ? '停用' : '啟用'}
                  </button>}
                  {owner && <select aria-label={`變更 ${account.username} 的角色`} value={account.role}
                    disabled={busy} onChange={event => ask({ account, action: 'role', role: event.target.value })}>
                    <option value={account.role}>{accountRoles[account.role]}</option>
                    <option value={account.role === 'Admin' ? 'Customer' : 'Admin'}>{accountRoles[account.role === 'Admin' ? 'Customer' : 'Admin']}</option>
                  </select>}
                  {canForceLogout && account.is_active && <button className="booking-secondary" type="button" disabled={busy}
                    onClick={() => ask({ account, action: 'force-logout' })}>強制登出</button>}
                  {owner && <button className="booking-danger" type="button" disabled={busy}
                    onClick={() => ask({ account, action: 'delete' })}>
                    刪除
                  </button>}
                </div> : '—'}
              </td>
            </tr>
            {permissionsId === account.user_id && <tr>
              <td colSpan={5}>
                <AdminPermissionEditor account={account} onSaving={setBusy} onClose={() => setPermissionsId(null)} />
              </td>
            </tr>}
            {confirmation?.account.user_id === account.user_id && <tr>
              <td colSpan={5}>
                <section aria-label="確認帳號操作">
                  <p>{confirmation.action === 'delete'
                    ? `確定永久刪除「${account.username}」？`
                    : confirmation.action === 'role' ? `確定將「${account.username}」的角色改為${accountRoles[confirmation.role]}？這會使其所有裝置登出。`
                      : confirmation.action === 'force-logout' ? `確定登出「${account.username}」的所有裝置？`
                    : account.is_active
                      ? `確定停用「${account.username}」？停用後將登出所有裝置，並無法重新登入。`
                      : `確定重新啟用「${account.username}」？`}</p>
                  <div className="booking-actions">
                    <button className="booking-secondary" type="button" disabled={busy}
                      onClick={() => setConfirmation(null)}>取消</button>
                    <button className={confirmation.action === 'delete' ? 'booking-danger' : 'primary'} type="button"
                      disabled={busy} onClick={confirmChange}>
                      {busy ? '處理中…' : confirmation.action === 'delete' ? '確認刪除' : '確認'}
                    </button>
                  </div>
                </section>
              </td>
            </tr>}
          </React.Fragment>;
        })}</tbody>
      </table>
    </div>}
    {page && <nav className="booking-actions" aria-label="帳號分頁">
      <button className="booking-secondary" type="button" disabled={busy || query.offset === 0}
        onClick={() => load({ ...query, offset: query.offset - PAGE_SIZE })}>上一頁</button>
      <span>第 {query.offset / PAGE_SIZE + 1} 頁</span>
      <button className="booking-secondary" type="button" disabled={busy || !page.has_more}
        onClick={() => load({ ...query, offset: query.offset + PAGE_SIZE })}>下一頁</button>
    </nav>}
  </section>;
}
