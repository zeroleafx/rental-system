import React, { useState } from 'react';

export async function authRequest(action, data) {
  const response = await fetch(`/api/v1/auth/${action}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Auth-Request': '1' },
    body: JSON.stringify(data),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(typeof error?.detail === 'string' ? error.detail : '帳號操作失敗，請稍後再試。');
  }
  return response.status === 204 ? null : response.json();
}

export default function AccountPage({ registering, onLogin }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function submit(event) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    const credentials = { username: form.get('username'), password: form.get('password') };
    setBusy(true);
    setError('');
    try {
      if (registering) await authRequest('register', credentials);
      onLogin(await authRequest('login', credentials));
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="rental-panel account-panel">
      <h1>{registering ? '註冊顧客帳號' : '登入帳戶'}</h1>
      <form className="account-form" onSubmit={submit}>
        <label>
          帳號
          <input name="username" autoComplete="username" required maxLength={100} />
        </label>
        <label>
          密碼
          <input
            name="password"
            type="password"
            autoComplete={registering ? 'new-password' : 'current-password'}
            required
            minLength={registering ? 12 : undefined}
            maxLength={128}
          />
        </label>
        {registering && <p>帳號可使用英數字或 ._-；密碼至少 12 個字元。</p>}
        {error && <p role="alert">{error}</p>}
        <button className="primary" disabled={busy}>
          {busy ? '處理中…' : registering ? '註冊並登入' : '登入'}
        </button>
      </form>
      <p><a href={registering ? '#login' : '#register'}>{registering ? '已有帳號？登入' : '還沒有帳號？註冊'}</a></p>
    </section>
  );
}
