import React, { useId, useRef, useState } from 'react';
import { accountError, logoutLocal } from '../api/authApi.js';
import './account-controls.css';

export default function LogoutButton({ onLogout }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const trigger = useRef(null);
  const title = useId();
  const panel = useId();

  function close() {
    if (busy) return;
    setOpen(false);
    setError(null);
    trigger.current?.focus();
  }

  async function confirm() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await logoutLocal();
      setOpen(false);
      // Back to the customer home page, like the Django logout redirect to "/".
      if (window.location.hash && window.location.hash !== '#') window.location.hash = '';
      onLogout();
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  }

  return <span className="logout-control" onKeyDown={event => {
    if (open && event.key === 'Escape') close();
  }}>
    <button ref={trigger} className="login" type="button" aria-expanded={open}
      aria-controls={open ? panel : undefined} disabled={busy}
      onClick={() => open ? close() : setOpen(true)}>登出</button>
    {open && <span className="logout-popup" id={panel} role="group" aria-labelledby={title}>
      <strong id={title}>確定要登出嗎？</strong>
      {error && <span className="account-field-error" role="alert">{accountError(error)}</span>}
      <span className="logout-actions">
        <button className="login" type="button" disabled={busy} onClick={close}>取消</button>
        {error?.uncertain
          ? <button className="login" type="button" onClick={onLogout}>重新確認狀態</button>
          : <button className="primary" type="button" disabled={busy} onClick={confirm}>
            {busy ? '登出中…' : '確認登出'}
          </button>}
      </span>
    </span>}
  </span>;
}
