import React from 'react';
import './account-controls.css';
import LogoutButton from './LogoutButton.jsx';

const roleLabels = { Customer: '顧客', Admin: '管理員', Owner: '擁有者' };

export default function AccountControls({ session, onRetry }) {
  if (session.status === 'authenticated') {
    return <div className="account-controls account-controls-signed-in">
      <a className="account-identity account-profile-link" href="#account"
        aria-label={'帳戶：' + session.username + '（' + roleLabels[session.role] + '）'}>
        <strong>{session.username}</strong>
        <small>{roleLabels[session.role]}</small>
      </a>
      <LogoutButton onLogout={onRetry} />
    </div>;
  }
  if (session.status === 'anonymous') {
    return <div className="account-controls">
      <a className="login" href="#account">登入帳戶</a>
      <a className="login account-register" href="#register">註冊</a>
    </div>;
  }
  if (session.status === 'inactive') {
    return <div className="account-controls">
      <small role="status">帳戶已停用</small>
      <LogoutButton onLogout={onRetry} />
    </div>;
  }
  if (session.status === 'loading') {
    return <span className="account-identity" role="status">正在確認登入狀態</span>;
  }
  return <div className="account-controls">
    <small role="status">帳號服務暫時無法使用</small>
    <button className="login" type="button" onClick={onRetry}>重試</button>
  </div>;
}
