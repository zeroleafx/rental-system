import React, { useEffect, useRef, useState } from 'react';
import { accountError, changeLocalPassword, getLocalAdmins, getAdminPermissions, loginLocal, registrationErrors, usernameError, checkUsername,
  registerLocal, saveAdminPermissions, toggleGrant, PERMISSION_GROUPS } from '../api/authApi.js';
import './local-account.css';

const labels = {
  view_users: '查看使用者', toggle_user_active: '啟用／停用帳號', force_logout: '強制登出',
  view_rentals: '查看租借', edit_rentals: '編輯租借', checkout_rentals: '器材出借',
  cancel_rentals: '取消租借', return_rentals: '器材歸還',
  view_products_inventory: '查看商品與庫存', manage_equipment: '管理器材', update_equipment: '更新器材',
  view_risks: '查看風險', manage_risks: '管理風險', view_logs: '查看紀錄',
};
const roleLabels = { Customer: '顧客', Admin: '管理員', Owner: '系統擁有者' };

export default function LocalAccountPage({ session, refreshSession, permissionsPage = false, initialRegister = false }) {
  const [register, setRegister] = useState(initialRegister);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [fields, setFields] = useState({});
  const [uncertain, setUncertain] = useState(false);
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  const usernameCheck = useRef(null);
  useEffect(() => () => usernameCheck.current?.abort(), []);

  async function validateUsername() {
    if (!register || lock.current || uncertain) return;
    usernameCheck.current?.abort();
    const issue = usernameError(username);
    setFields(current => ({ ...current, username: issue }));
    if (issue) return;

    const controller = new AbortController();
    usernameCheck.current = controller;
    try {
      const available = await checkUsername(username, { signal: controller.signal });
      if (!controller.signal.aborted && !available) {
        setFields(current => ({ ...current, username: '此帳號已存在。' }));
      }
    } catch {
      // Registration still checks uniqueness if the preliminary request fails.
    }
  }

  async function act(event, action) {
    event.preventDefault();
    if (lock.current || uncertain || session.mode !== 'local') return;
    usernameCheck.current?.abort();
    if (action === 'register') {
      const errors = registrationErrors(username, password);
      errors.confirmation = !confirmation ? '請再次輸入密碼。'
        : confirmation !== password ? '兩次輸入的密碼不一致。' : '';
      setFields(errors);
      if (Object.values(errors).some(Boolean)) return;
    }
    lock.current = true;
    setBusy(true);
    setError('');
    setMessage('');
    try {
      if (action === 'register') {
        await registerLocal(username, password);
        setRegister(false);
        setMessage('註冊成功，請使用新帳號登入。');
      } else {
        await loginLocal(username, password);
        setUsername('');
        setMessage('登入請求已完成，以下為重新查詢的帳號狀態。');
        refreshSession();
      }
    } catch (err) {
      if (action === 'register' && err.code === 'username_conflict') {
        setFields({ username: '此帳號已存在。' });
      } else if (action === 'register' && err.code === 'invalid_password_length') {
        setFields({ password: '密碼須為 8～16 個字元。' });
      } else setError(accountError(err));
      if (err?.uncertain) {
        setUncertain(true);
        refreshSession();
      }
    } finally {
      setPassword('');
      setConfirmation('');
      lock.current = false;
      setBusy(false);
    }
  }
  return <section className="local-account">
    <h1>{permissionsPage ? '管理員權限' : '我的帳戶'}</h1>
    {message && <p className="account-feedback" role="status">{message}</p>}
    {error && <p className="account-feedback error" role="alert">{error}</p>}
    {uncertain && <button className="login" onClick={() => window.location.reload()}>重新載入並確認帳號狀態</button>}
    {session.status === 'loading' && <p role="status">正在確認登入狀態…</p>}
    {session.status !== 'loading' && session.mode !== 'local' && <p role="alert">目前無法使用本機帳號功能，請從上方帳號入口操作。</p>}
    {session.mode === 'local' && session.status === 'unavailable' && <p role="alert">帳號服務暫時無法使用。</p>}
    {session.mode === 'local' && session.status === 'inactive' && <p>此帳號已停用。</p>}
    {session.mode === 'local' && session.status === 'anonymous' && <form className="account-panel" noValidate={register} onSubmit={event => act(event, register ? 'register' : 'login')}>
      <h2>{register ? '註冊顧客帳號' : '登入帳戶'}</h2>
      <label>帳號<input name="username" autoComplete="username" required onBlur={register ? validateUsername : undefined}
        value={username} aria-invalid={Boolean(fields.username)}
        aria-describedby={fields.username ? 'account-username-error' : undefined}
        onChange={e => { usernameCheck.current?.abort(); setUsername(e.target.value); setFields(current => ({ ...current, username: '' })); }}
        disabled={busy || uncertain} />
        {fields.username && <small id="account-username-error" className="account-field-error" role="alert">{fields.username}</small>}
      </label>
      <label>密碼<input name="password" type="password" autoComplete={register ? 'new-password' : 'current-password'}
        required maxLength={register ? undefined : 128}
        value={password} aria-invalid={Boolean(fields.password)}
        aria-describedby={fields.password ? 'account-password-error' : undefined}
        onChange={e => { setPassword(e.target.value); setFields(current => ({ ...current, password: '', confirmation: '' })); }}
        disabled={busy || uncertain} />
        {fields.password && <small id="account-password-error" className="account-field-error" role="alert">{fields.password}</small>}
      </label>
      {register && <label>確認密碼
        <input name="confirm_password" type="password" autoComplete="new-password" required
          value={confirmation} aria-invalid={Boolean(fields.confirmation)}
          aria-describedby={fields.confirmation ? 'account-confirmation-error' : undefined}
          disabled={busy || uncertain}
          onChange={e => { setConfirmation(e.target.value); setFields(current => ({ ...current, confirmation: '' })); }} />
        {fields.confirmation && <small id="account-confirmation-error" className="account-field-error" role="alert">{fields.confirmation}</small>}
      </label>}
      <button className="primary" disabled={busy || uncertain}>{busy ? '處理中…' : register ? '註冊' : '登入'}</button>
      <button type="button" className="login" disabled={busy || uncertain} onClick={() => {
        usernameCheck.current?.abort();
        setRegister(value => !value); setFields({}); setPassword(''); setConfirmation(''); setError(''); setMessage('');
      }}>{register ? '返回登入' : '建立顧客帳號'}</button>
    </form>}
    {session.mode === 'local' && session.status === 'authenticated' && (permissionsPage
      ? session.role === 'Owner'
        ? <AdminPermissions key={session.username} />
        : <p role="alert">僅限系統擁有者管理權限。</p>
      : <section className="account-panel account-profile" aria-label="帳號資訊">
        <header className="account-profile-header">
          <div className="account-profile-identity">
            <span className="account-profile-avatar" aria-hidden="true">
              {Array.from(session.username)[0]?.toUpperCase()}
            </span>
            <div>
              <h2>{session.username}</h2>
              <span className="account-role">{roleLabels[session.role]}</span>
            </div>
          </div>
        </header>
        {session.role === 'Customer' && <a className="account-rental-history" href="#bookings">
          <span>
            <strong>租借紀錄</strong>
            <small>查看預約狀態與租借明細</small>
          </span>
          <span aria-hidden="true">→</span>
        </a>}
        <PasswordSettings key={session.username} />
        {session.role === 'Owner' && <a className="primary" href="#account/permissions">管理員權限</a>}
        {session.role === 'Admin' && <section className="account-profile-permissions" aria-labelledby="account-grants">
          <h3 id="account-grants">目前權限</h3>
          {session.permissions.length ? <ul className="account-grants" role="list">
            {session.permissions.map(key => <li key={key}>{labels[key] ?? key}</li>)}
          </ul> : <p>尚未授權管理功能。</p>}
        </section>}
      </section>)}
    {permissionsPage && <a href="#account">← 返回我的帳戶</a>}
  </section>;
}

function PasswordSettings() {
  const [feedback, setFeedback] = useState(null);
  const [saving, setSaving] = useState(false);
  const lock = useRef(false);

  async function save(event) {
    event.preventDefault();
    if (lock.current || feedback?.uncertain) return;
    const form = event.currentTarget;
    const fields = new FormData(form);
    const current = fields.get('current_password');
    const password = fields.get('new_password');
    const length = Array.from(password).length;
    if (length < 8 || length > 16) {
      setFeedback({ error: '新密碼須為 8～16 個字元。' });
      return;
    }
    if (password !== fields.get('confirm_password')) {
      setFeedback({ error: '兩次輸入的新密碼不一致。' });
      return;
    }
    lock.current = true;
    setSaving(true);
    setFeedback(null);
    try {
      await changeLocalPassword(current, password);
      form.reset();
      setFeedback({ message: '密碼已更新，其他裝置已登出。' });
    } catch (error) {
      if (error?.uncertain) form.reset();
      setFeedback({
        error: error?.uncertain ? '無法確認密碼是否已更新，請重新登入確認。' : accountError(error),
        uncertain: error?.uncertain,
      });
    } finally {
      setSaving(false);
      lock.current = false;
    }
  }

  return <section className="account-security" aria-labelledby="account-security-heading">
    <h3 id="account-security-heading">帳號安全</h3>
    <details>
      <summary>變更密碼</summary>
      <form className="account-password-form" onSubmit={save}>
        <p>變更後，其他裝置需要重新登入。</p>
        <label>目前密碼
          <input name="current_password" type="password" autoComplete="current-password" maxLength={128} required disabled={saving} />
        </label>
        <label>新密碼
          <input name="new_password" type="password" autoComplete="new-password" required disabled={saving} />
        </label>
        <label>確認新密碼
          <input name="confirm_password" type="password" autoComplete="new-password" required disabled={saving} />
        </label>
        {feedback?.error && <p className="account-field-error" role="alert">{feedback.error}</p>}
        {feedback?.message && <p className="account-feedback" role="status">{feedback.message}</p>}
        <button className="primary" disabled={saving || feedback?.uncertain}>
          {saving ? '儲存中…' : '儲存新密碼'}
        </button>
      </form>
    </details>
  </section>;
}

function AdminPermissions() {
  const [admins, setAdmins] = useState(null);
  const [saving, setSaving] = useState(false);
  const [selected, setSelected] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    setAdmins(null);
    setSelected('');
    setError('');
    getLocalAdmins({ signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setAdmins(data); })
      .catch(err => { if (!controller.signal.aborted) setError(accountError(err)); });
    return () => controller.abort();
  }, [attempt]);
  return <section className="account-panel">
    <p>只列出本機管理員。權限依主要項目及子項目設定；部分管理功能仍待整合。新增或升級管理員不在本頁提供。</p>
    <button className="login" disabled={saving} onClick={() => setAttempt(n => n + 1)}>重新查詢管理員</button>
    {error && <p role="alert" className="account-feedback error">{error}</p>}
    {!admins && !error && <p role="status">正在查詢管理員…</p>}
    {admins?.length === 0 && <p>目前沒有符合條件的本機管理員。</p>}
    {admins?.length > 0 && <label>選擇管理員<select disabled={saving} value={selected} onChange={e => setSelected(e.target.value)}>
      <option value="">請選擇</option>
      {admins.map(admin => <option key={admin.user_id} value={admin.user_id}>{admin.username}（ID {admin.user_id}，{admin.is_active ? '啟用' : '停用'}）</option>)}
    </select></label>}
    {selected && <PermissionEditor key={selected} id={Number(selected)} onSaving={setSaving} />}
  </section>;
}

function PermissionEditor({ id, onSaving }) {
  const [original, setOriginal] = useState(null);
  const [grants, setGrants] = useState([]);
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState(false);
  const [blocked, setBlocked] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const lock = useRef(false);
  useEffect(() => {
    const controller = new AbortController();
    setOriginal(null); setGrants([]); setBlocked(false); setError(''); setMessage('');
    getAdminPermissions(id, { signal: controller.signal }).then(data => {
      if (!controller.signal.aborted) { setOriginal(data); setGrants(data); }
    }).catch(err => { if (!controller.signal.aborted) setError(accountError(err)); });
    return () => controller.abort();
  }, [id, attempt]);
  async function save(event) {
    event.preventDefault();
    if (lock.current || blocked || !original || JSON.stringify(grants) === JSON.stringify(original)) return;
    lock.current = true;
    setBusy(true); onSaving(true); setError(''); setMessage('');
    try {
      const data = await saveAdminPermissions(id, grants);
      setOriginal(data); setGrants(data); setMessage('權限已更新。');
    } catch (err) {
      setError(accountError(err));
      setBlocked(true);
    } finally { lock.current = false; setBusy(false); onSaving(false); }
  }
  return <form onSubmit={save}>
    <button type="button" className="login" disabled={busy} onClick={() => setAttempt(n => n + 1)}>重新查詢權限（放棄未儲存變更）</button>
    {error && <p className="account-feedback error" role="alert">{error}</p>}
    {message && <p className="account-feedback" role="status">{message}</p>}
    {original && <fieldset disabled={busy || blocked || !original}><legend>管理員 ID {id} 的權限</legend>
      {Object.entries(PERMISSION_GROUPS).map(([parent, children]) => <div className="permission-group" key={parent}>
        <label><input type="checkbox" checked={grants.includes(parent)}
          onChange={e => setGrants(value => toggleGrant(value, parent, e.target.checked))} />{labels[parent]}</label>
        {children.map(child => <label className="permission-child" key={child}>
          <input type="checkbox" disabled={!grants.includes(parent)} checked={grants.includes(child)}
            onChange={e => setGrants(value => toggleGrant(value, child, e.target.checked))} />{labels[child]}</label>)}
      </div>)}
      <button className="primary" disabled={JSON.stringify(grants) === JSON.stringify(original)}>{busy ? '儲存中…' : '儲存權限變更'}</button>
    </fieldset>}
  </form>;
}
