import React, { useEffect, useRef, useState } from 'react';
import {
  listSupportConversations, getSupportConversation, replySupport, closeSupport,
  cleanMessage, supportErrorMessage, MAX_MESSAGE,
} from '../api/supportApi.js';
import './support-widget.css';

const STATUS = { waiting: '等待客服', active: '對話中', closed: '已結束' };
const time = value => new Date(value.endsWith?.('Z') ? value : `${value}Z`).toLocaleString('zh-TW', { hour12: false });

function Conversation({ conversationId }) {
  const [row, setRow] = useState(null);
  const [error, setError] = useState(null);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const listRef = useRef(null);

  useEffect(() => {
    let active = true;
    let controller;
    async function load() {
      controller?.abort();
      controller = new AbortController();
      try {
        const data = await getSupportConversation(conversationId, { signal: controller.signal });
        if (active) { setRow(data); setError(null); }
      } catch (failure) {
        if (active && failure?.code !== 'request_aborted') setError(supportErrorMessage(failure));
      }
    }
    setRow(null);
    load();
    const timer = setInterval(load, 4000);
    return () => { active = false; controller?.abort(); clearInterval(timer); };
  }, [conversationId]);

  useEffect(() => { listRef.current?.scrollTo({ top: listRef.current.scrollHeight }); }, [row?.messages.length]);

  async function run(work) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(null);
    try {
      setRow(await work());
    } catch (failure) {
      setError(supportErrorMessage(failure));
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  function send(event) {
    event.preventDefault();
    const body = cleanMessage(input);
    if (!body) return;
    setInput('');
    run(() => replySupport(conversationId, body));
  }

  if (!row) return <section className="support-desk-chat">{error ? <p role="alert" className="booking-error">{error}</p> : <p role="status">讀取對話中…</p>}</section>;
  const closed = row.status === 'closed';
  return <section className="support-desk-chat" aria-label={`與 ${row.username} 的對話`}>
    <div className="support-desk-head">
      <div><h2>{row.username}</h2><span className={`support-status support-status-${row.status}`}>{STATUS[row.status]}</span></div>
      {!closed && <button type="button" className="booking-secondary" disabled={busy} onClick={() => run(() => closeSupport(conversationId))}>結束對話</button>}
    </div>
    <div className="support-messages support-desk-messages" ref={listRef} aria-live="polite">
      {row.messages.map(message => <div key={message.message_id} className={`support-bubble support-desk-${message.sender}`}>
        {message.sender !== 'system' && <span className="support-who">
          {message.sender === 'agent' ? `客服 ${message.agent_name ?? ''}` : row.username} · {time(message.created_at)}
        </span>}
        <p>{message.body}</p>
      </div>)}
    </div>
    {error && <p role="alert" className="support-error">{error}</p>}
    {!closed && <form className="support-input" onSubmit={send}>
      <div className="support-field"><textarea rows={2} value={input} maxLength={MAX_MESSAGE} aria-label="回覆內容" placeholder="輸入回覆…（Enter 送出，Shift+Enter 換行）"
        onChange={event => setInput(event.target.value)}
        onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) send(event); }} /></div>
      <button type="submit" className="primary" disabled={busy || !cleanMessage(input)}>回覆</button>
    </form>}
  </section>;
}

export default function AdminSupportPage({ conversationId }) {
  const [status, setStatus] = useState('open');
  const [rows, setRows] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    let active = true;
    let controller;
    async function load() {
      controller?.abort();
      controller = new AbortController();
      try {
        const data = await listSupportConversations(status, { signal: controller.signal });
        if (active) { setRows(data); setError(null); }
      } catch (failure) {
        if (active && failure?.code !== 'request_aborted') setError(supportErrorMessage(failure));
      }
    }
    setRows(null);
    load();
    const timer = setInterval(load, 5000);
    return () => { active = false; controller?.abort(); clearInterval(timer); };
  }, [status]);

  return <section className="support-desk" aria-label="客服對話">
    <div className="booking-heading"><h1>客服對話</h1>
      <a className="booking-secondary booking-back" href="#admin">← 回到管理概覽</a>
    </div>
    <div className="support-desk-layout">
      <aside className="support-desk-list">
        <div className="support-tabs" role="tablist">
          {[['open', '進行中'], ['closed', '已結束']].map(([key, label]) =>
            <button key={key} type="button" role="tab" aria-selected={status === key} onClick={() => setStatus(key)}>{label}</button>)}
        </div>
        {error && <p role="alert" className="booking-error">{error}</p>}
        {!rows && !error && <p role="status">讀取中…</p>}
        {rows?.length === 0 && <p className="booking-muted">{status === 'open' ? '目前沒有顧客在等待客服。' : '沒有已結束的對話。'}</p>}
        {rows?.map(row => <a key={row.conversation_id} href={`#admin/support/${row.conversation_id}`}
          className={`support-desk-row${String(row.conversation_id) === conversationId ? ' current' : ''}`}
          aria-current={String(row.conversation_id) === conversationId ? 'page' : undefined}>
          <span className="support-desk-name">{row.username}
            {row.awaiting_reply && row.status !== 'closed' && <span className="support-badge-inline">待回覆</span>}</span>
          <span className="support-desk-preview">{row.last_message}</span>
          <span className="support-desk-time">{STATUS[row.status]} · {time(row.updated_at)}</span>
        </a>)}
      </aside>
      {conversationId ? <Conversation key={conversationId} conversationId={conversationId} />
        : <section className="support-desk-chat support-desk-empty"><p>從左側選擇一段對話。</p></section>}
    </div>
  </section>;
}
