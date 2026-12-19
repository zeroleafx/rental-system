import React, { useEffect, useRef, useState } from 'react';
import {
  askBot, getFaq, getMyConversation, handOff, sendCustomerMessage, closeMyConversation,
  cleanMessage, supportErrorMessage, MAX_MESSAGE,
} from '../api/supportApi.js';
import './support-widget.css';

const GREETING = { sender: 'bot', body: '你好，我是序品客服小幫手。可以問我預約、付款、取消或取件的問題；需要的話也能轉給真人客服。' };
const POLL_OPEN = 4000;
const POLL_CLOSED = 20000;

function lastAgentId(conversation) {
  const agents = conversation?.messages.filter(m => m.sender === 'agent') ?? [];
  return agents.length ? agents[agents.length - 1].message_id : 0;
}

function Bubble({ message }) {
  const who = message.sender === 'agent' ? `客服 ${message.agent_name ?? ''}`.trim()
    : message.sender === 'bot' ? '小幫手' : message.sender === 'system' ? null : '你';
  return <div className={`support-bubble support-${message.sender}`}>
    {who && <span className="support-who">{who}</span>}
    <p>{message.body}</p>
  </div>;
}

// Customer support chat in the bottom-right corner: FAQ bot first, then a person.
// Rendered only for a signed-in customer, so signing out also discards the chat.
export default function SupportWidget() {
  const [open, setOpen] = useState(false);
  const [botLines, setBotLines] = useState([GREETING]);
  const [suggestions, setSuggestions] = useState([]);
  const [offerHandoff, setOfferHandoff] = useState(false);
  const [conversation, setConversation] = useState(null);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [seenAgent, setSeenAgent] = useState(0);
  const busyRef = useRef(false);
  const listRef = useRef(null);
  const inputRef = useRef(null);
  const hadConversation = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    getFaq({ signal: controller.signal }).then(setSuggestions).catch(() => {});
    return () => controller.abort();
  }, []);

  // Keep the human conversation fresh: often while the panel is open, rarely for the unread badge.
  useEffect(() => {
    let active = true;
    let controller;
    async function poll() {
      controller?.abort();
      controller = new AbortController();
      try {
        const row = await getMyConversation({ signal: controller.signal });
        if (!active) return;
        if (!row && hadConversation.current) {
          setBotLines(lines => [...lines, { sender: 'bot', body: '真人客服對話已結束。還有問題可以繼續問我，或再次轉真人客服。' }]);
        }
        hadConversation.current = Boolean(row);
        setConversation(row);
      } catch {
        // Polling errors are silent; sending shows its own errors.
      }
    }
    poll();
    const timer = setInterval(poll, open ? POLL_OPEN : POLL_CLOSED);
    return () => { active = false; controller?.abort(); clearInterval(timer); };
  }, [open]);

  const human = conversation && conversation.status !== 'closed';
  const unread = human && lastAgentId(conversation) > seenAgent;
  useEffect(() => {
    if (open && conversation) setSeenAgent(lastAgentId(conversation));
  }, [open, conversation]);

  const shown = human ? conversation.messages : botLines;
  useEffect(() => {
    if (open) listRef.current?.scrollTo({ top: listRef.current.scrollHeight });
  }, [open, shown.length]);
  useEffect(() => { if (open) inputRef.current?.focus(); }, [open]);

  async function run(work) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (failure) {
      setError(supportErrorMessage(failure));
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  function ask(text) {
    const message = cleanMessage(text);
    if (!message) return;
    setInput('');
    if (human) {
      run(async () => {
        const row = await sendCustomerMessage(message);
        hadConversation.current = true;
        setConversation(row);
      });
      return;
    }
    setBotLines(lines => [...lines, { sender: 'customer', body: message }]);
    run(async () => {
      const reply = await askBot(message);
      setBotLines(lines => [...lines, { sender: 'bot', body: reply.answer }]);
      setSuggestions(reply.suggestions);
      setOfferHandoff(reply.handoff_suggested);
    });
  }

  function transfer() {
    const pending = cleanMessage(input);
    setInput('');
    run(async () => {
      const row = await handOff(botLines.filter(line => line !== GREETING), pending);
      hadConversation.current = true;
      setConversation(row);
      setOfferHandoff(false);
    });
  }

  function endChat() {
    run(async () => {
      await closeMyConversation();
      hadConversation.current = false;
      setConversation(null);
      setBotLines(lines => [...lines, { sender: 'bot', body: '已結束真人客服對話，謝謝你的耐心。' }]);
    });
  }

  return <div className="support-widget">
    {open && <section className="support-panel" role="dialog" aria-label="線上客服"
      onKeyDown={event => { if (event.key === 'Escape') setOpen(false); }}>
      <div className="support-head">
        <div>
          <strong>線上客服</strong>
          <span>{human ? (conversation.status === 'waiting' ? '已轉真人客服，等待回覆中' : '真人客服對話中') : '小幫手自動回覆'}</span>
        </div>
        <button type="button" className="support-icon" onClick={() => setOpen(false)} aria-label="關閉客服視窗">×</button>
      </div>
      <div className="support-messages" ref={listRef} aria-live="polite">
        {shown.map((message, index) => <Bubble key={message.message_id ?? `bot-${index}`} message={message} />)}
        {busy && !human && <div className="support-bubble support-bot support-typing"><p>…</p></div>}
      </div>
      {!human && suggestions.length > 0 && <div className="support-chips" aria-label="常見問題">
        {suggestions.map(question => <button key={question} type="button" disabled={busy} onClick={() => ask(question)}>{question}</button>)}
      </div>}
      {error && <p className="support-error" role="alert">{error}</p>}
      <form className="support-input" onSubmit={event => { event.preventDefault(); ask(input); }}>
        <div className="support-field"><textarea ref={inputRef} rows={1} value={input} maxLength={MAX_MESSAGE} placeholder={human ? '輸入訊息給客服人員…' : '輸入你的問題…'}
          aria-label="訊息" onChange={event => setInput(event.target.value)}
          onKeyDown={event => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              ask(input);
            }
          }} /></div>
        <button type="submit" className="primary" disabled={busy || !cleanMessage(input)}>送出</button>
      </form>
      <div className="support-foot">
        {human
          ? <button type="button" className="support-link" disabled={busy} onClick={endChat}>結束真人客服對話</button>
          : <button type="button" className={offerHandoff ? 'support-handoff support-handoff-hint' : 'support-handoff'} disabled={busy} onClick={transfer}>轉真人客服</button>}
      </div>
    </section>}
    <button type="button" className="support-launcher" aria-expanded={open}
      aria-label={open ? '關閉線上客服' : unread ? '開啟線上客服（有新回覆）' : '開啟線上客服'}
      onClick={() => setOpen(value => !value)}>
      {open ? '×' : <svg viewBox="0 0 24 24" width="26" height="26" aria-hidden="true"><path fill="currentColor"
        d="M12 3C6.5 3 2 6.9 2 11.7c0 2.4 1.1 4.6 3 6.2L4.3 21l3.6-1.8c1.3.4 2.7.6 4.1.6 5.5 0 10-3.9 10-8.7S17.5 3 12 3Zm-4 9.9a1.2 1.2 0 1 1 0-2.4 1.2 1.2 0 0 1 0 2.4Zm4 0a1.2 1.2 0 1 1 0-2.4 1.2 1.2 0 0 1 0 2.4Zm4 0a1.2 1.2 0 1 1 0-2.4 1.2 1.2 0 0 1 0 2.4Z" /></svg>}
      {!open && unread && <span className="support-badge" aria-hidden="true" />}
    </button>
  </div>;
}
