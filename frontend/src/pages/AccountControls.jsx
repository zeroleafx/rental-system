import React from 'react';
import { LOGIN_URL, PROFILE_URL, LOGOUT_URL } from '../api/authApi.js';
import './account-controls.css';
import LogoutButton from './LogoutButton.jsx';

const roleLabels = { Customer: '顧客', Admin: '管理員', Owner: '系統擁有者' };

function LogoutControl({ session, onLogout }) {
  return session.mode === 'local' ? <LogoutButton onLogout={onLogout} />
    : <a className="login" href={LOGOUT_URL}>登出</a>;
}

export default function AccountControls({ session, onRetry }) {
  if (session.status === 'authenticated') {
    return <div className="account-controls account-controls-signed-in">
      <a className="account-identity account-profile-link"
        href={session.mode === 'local' ? '#account' : PROFILE_URL}
        aria-label={`帳戶：${session.username}（${roleLabels[session.role]}）`}>
        <strong>{session.username}</strong>
        <small>{roleLabels[session.role]}</small>
      </a>
      <LogoutControl session={session} onLogout={onRetry} />
    </div>;
  }
  if (session.status === 'anonymous') {
    return <a className="login" href={session.mode === 'local' ? '#account' : LOGIN_URL}>登入帳戶 <span aria-hidden="true">↗</span></a>;
  }
  if (session.status === 'inactive') {
    return <div className="account-controls">
      <small role="status">帳號已停用</small>
      <LogoutControl session={session} onLogout={onRetry} />
    </div>;
  }
  if (session.status === 'loading') {
    return <span className="account-identity" role="status">正在確認登入…</span>;
  }
  return <div className="account-controls">
    <small role="status">帳號服務暫不可用</small>
    <button className="login" type="button" onClick={onRetry}>重試</button>
  </div>;
}
