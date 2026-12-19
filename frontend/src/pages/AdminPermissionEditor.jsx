import React, { useEffect, useRef, useState } from 'react';
import { accountError, getAdminPermissions, saveAdminPermissions, toggleGrant, PERMISSION_GROUPS } from '../api/authApi.js';

export const permissionLabels = {
  view_users: '帳號管理', toggle_user_active: '啟用／停用帳號', force_logout: '強制登出',
  view_rentals: '查看租借', checkout_rentals: '器材出借',
  cancel_rentals: '取消租借', return_rentals: '器材歸還',
  view_products_inventory: '查看商品與庫存', manage_equipment: '管理器材', update_equipment: '更新器材',
  view_risks: '查看風險', manage_risks: '管理風險', view_logs: '查看紀錄',
  handle_support: '回覆客服對話',
};

export default function AdminPermissionEditor({ account, onSaving, onClose }) {
  const id = account.user_id;
  const [original, setOriginal] = useState(null);
  const [grants, setGrants] = useState([]);
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const lock = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    setOriginal(null);
    setError('');
    setMessage('');
    getAdminPermissions(id, { signal: controller.signal }).then(data => {
      if (!controller.signal.aborted) { setOriginal(data); setGrants(data); }
    }).catch(err => { if (!controller.signal.aborted) setError(accountError(err)); });
    return () => controller.abort();
  }, [id, attempt]);

  const changed = original && JSON.stringify(grants) !== JSON.stringify(original);

  async function save(event) {
    event.preventDefault();
    if (lock.current || error || !changed) return;
    lock.current = true;
    setBusy(true);
    onSaving(true);
    setMessage('');
    try {
      const data = await saveAdminPermissions(id, grants);
      setOriginal(data);
      setGrants(data);
      setMessage('權限已更新。');
    } catch (err) {
      // The stored grants are unknown now, so they must be loaded again first.
      setError(accountError(err));
    } finally {
      lock.current = false;
      setBusy(false);
      onSaving(false);
    }
  }

  function toggle(key, checked) {
    setMessage('');
    setGrants(value => toggleGrant(value, key, checked));
  }

  return <form className="permission-editor" aria-label={`${account.username} 的管理員權限`} onSubmit={save}>
    {error && <p className="booking-error" role="alert">{error}</p>}
    {!original && !error && <p role="status">正在載入權限…</p>}
    {original && <fieldset disabled={busy || Boolean(error)}>
      <legend>「{account.username}」的權限</legend>
      <div className="permission-groups">
        {Object.entries(PERMISSION_GROUPS).map(([parent, children]) => <div className="permission-group" key={parent}>
          <label><input type="checkbox" checked={grants.includes(parent)}
            onChange={event => toggle(parent, event.target.checked)} />{permissionLabels[parent]}</label>
          {children.map(child => <label className="permission-child" key={child}>
            <input type="checkbox" disabled={!grants.includes(parent)} checked={grants.includes(child)}
              onChange={event => toggle(child, event.target.checked)} />{permissionLabels[child]}</label>)}
        </div>)}
      </div>
    </fieldset>}
    <div className="booking-actions booking-card-actions">
      {error
        ? <button className="booking-secondary" type="button" onClick={() => setAttempt(value => value + 1)}>重新載入權限</button>
        : original && <button className="primary" disabled={busy || !changed}>{busy ? '儲存中…' : '儲存權限'}</button>}
      <button className="booking-secondary" type="button" disabled={busy} onClick={onClose}>關閉</button>
      {message && <span role="status">{message}</span>}
    </div>
  </form>;
}
