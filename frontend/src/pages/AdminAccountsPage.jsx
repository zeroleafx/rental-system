import React, { useEffect, useRef, useState } from 'react';
import { accountRoles, deleteAccount, listAccounts, setAccountStatus } from '../api/adminAccountsApi.js';
import { accountError } from '../api/authApi.js';
import { PAGE_SIZE } from '../api/myBookingsApi.js';
import './my-bookings.css';
import './admin-bookings.css';

const initialQuery = { keyword: '', role: '', active: '', offset: 0 };

export default function AdminAccountsPage({ identity }) {
  const [query, setQuery] = useState(initialQuery);
  const [state, setState] = useState({ loading: true });
  const [confirmation, setConfirmation] = useState(null);
  const [feedback, setFeedback] = useState(null);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const mounted = useRef(false);
  const owner = identity.role === 'Owner';
  const canEdit = owner || identity.permissions.includes('toggle_user_active');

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
    setQuery(next);
  }

  function search(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setFeedback(null);
    load({ keyword: fields.get('keyword'), role: fields.get('role') ?? '',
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
      await (deleting ? deleteAccount(account) : setAccountStatus(account));
      if (!mounted.current) return;
      setFeedback({ text: deleting ? `已刪除「${account.username}」。`
        : `已${account.is_active ? '停用' : '啟用'}「${account.username}」。` });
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
        <a className="booking-secondary booking-back" href="#admin">← 管理概覽</a>
        <button className="booking-secondary" type="button" disabled={busy || state.loading}
        onClick={() => load({ ...query })}>重新整理</button>
      </div>
    </div>
    <form className="booking-card admin-filters" onSubmit={search}>
      <label>帳號<input name="keyword" type="search" placeholder="輸入帳號關鍵字" maxLength={100} disabled={busy} /></label>
      {owner && <label>角色<select name="role" disabled={busy}>
        <option value="">全部角色</option>
        {Object.entries(accountRoles).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select></label>}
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
        <thead><tr><th scope="col">帳號</th><th scope="col">角色</th><th scope="col">狀態</th>
          <th scope="col">操作</th></tr></thead>
        <tbody>{page.items.map(account => {
          const writable = account.role === 'Customer' || (owner && account.role === 'Admin');
          return <React.Fragment key={account.user_id}>
            <tr>
              <td>{account.username}</td><td>{accountRoles[account.role]}</td>
              <td><span className="booking-status">{account.is_active ? '啟用中' : '已停用'}</span></td>
              <td>
                {writable ? <div className="booking-actions">
                  {canEdit && <button className="booking-secondary" type="button" disabled={busy}
                    onClick={() => { setFeedback(null); setConfirmation({ account, action: 'status' }); }}>
                    {account.is_active ? '停用' : '啟用'}
                  </button>}
                  <button className="booking-danger" type="button" disabled={busy}
                    onClick={() => { setFeedback(null); setConfirmation({ account, action: 'delete' }); }}>
                    刪除
                  </button>
                </div> : '—'}
              </td>
            </tr>
            {confirmation?.account.user_id === account.user_id && <tr>
              <td colSpan={4}>
                <section aria-label="確認帳號操作">
                  <p>{confirmation.action === 'delete'
                    ? `確定永久刪除「${account.username}」？`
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
