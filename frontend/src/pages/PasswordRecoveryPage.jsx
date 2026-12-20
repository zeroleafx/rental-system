import React, { useState } from 'react';
import { accountError, confirmPasswordReset, requestPasswordReset } from '../api/authApi.js';
import './local-account.css';

export default function PasswordRecoveryPage() {
  const [email, setEmail] = useState('');
  const [code, setCode] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [codeSent, setCodeSent] = useState(false);
  const [complete, setComplete] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const [busy, setBusy] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setFeedback(null);
    try {
      if (!codeSent) {
        const result = await requestPasswordReset(email);
        setCodeSent(true);
        setFeedback({ message: result.message });
        return;
      }
      if (!/^[A-Z0-9]{6}$/.test(code)) {
        throw { message: '請輸入 6 位大寫英文字母或數字驗證碼。' };
      }
      if (password !== confirm) throw { message: '兩次輸入的新密碼不一致。' };
      if (Array.from(password).length < 8 || Array.from(password).length > 16) {
        throw { message: '密碼長度需為 8 至 16 個字元。' };
      }
      const result = await confirmPasswordReset(email, code, password);
      setComplete(true);
      setFeedback({ message: result.message });
    } catch (error) {
      setFeedback({ error: error?.code ? accountError(error) : error.message ?? accountError(error) });
    } finally {
      setBusy(false);
      setPassword('');
      setConfirm('');
    }
  }

  return <section className="local-account">
    <form className="account-panel" onSubmit={submit}>
      <h1>{codeSent ? '重設密碼' : '忘記密碼'}</h1>
      {feedback?.message && <p role="status">{feedback.message}</p>}
      {feedback?.error && <p role="alert">{feedback.error}</p>}
      {!complete && <><label>Email
        <input type="email" autoComplete="email" required maxLength={254}
          value={email} onChange={event => setEmail(event.target.value)} disabled={busy || codeSent} />
      </label>
      {codeSent && <>
        <label>6 位驗證碼
          <input type="text" autoComplete="one-time-code" required minLength={6} maxLength={6}
            pattern="[A-Z0-9]{6}" value={code}
            onChange={event => setCode(event.target.value.toUpperCase())} disabled={busy} />
        </label>
        <label>新密碼
          <input type="password" autoComplete="new-password" required minLength={8} maxLength={16}
            value={password} onChange={event => setPassword(event.target.value)} disabled={busy} />
        </label>
        <label>再次輸入新密碼
          <input type="password" autoComplete="new-password" required minLength={8} maxLength={16}
            value={confirm} onChange={event => setConfirm(event.target.value)} disabled={busy} />
        </label>
      </>}
      <button className="primary" disabled={busy}>
        {busy ? '處理中…' : codeSent ? '確認重設密碼' : '申請驗證碼'}
      </button>
      </>}
      <p><a href="#account">返回登入</a></p>
    </form>
  </section>;
}
