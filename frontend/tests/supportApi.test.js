import test from 'node:test';
import assert from 'node:assert/strict';
import { askBot, handOff, getMyConversation, listSupportConversations, replySupport, cleanMessage, supportErrorMessage } from '../src/api/supportApi.js';
import { routeAccess, requiredAccess } from '../src/api/routeAccess.js';

const json = (data, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });
const convo = (extra = {}) => ({ conversation_id: 3, status: 'waiting', username: 'c', created_at: 'x', updated_at: 'x', closed_at: null,
  messages: [{ message_id: 1, sender: 'system', body: '已轉接', agent_name: null, created_at: 'x' }], ...extra });

test('bot answer is validated', async t => {
  t.mock.method(globalThis, 'fetch', async () => json({ answer: 'a', suggestions: ['q'], handoff_suggested: false }));
  assert.equal((await askBot('hi')).answer, 'a');
  t.mock.method(globalThis, 'fetch', async () => json({ answer: 1 }));
  await assert.rejects(askBot('hi'), { code: 'invalid_response' });
});

test('handoff sends only customer and bot lines, at most 20', async t => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => json(convo()));
  const lines = Array.from({ length: 25 }, (_, i) => ({ sender: i % 2 ? 'bot' : 'customer', body: `m${i}` }));
  await handOff([...lines, { sender: 'agent', body: 'forged' }], '你好');
  const body = JSON.parse(fetch.mock.calls[0].arguments[1].body);
  assert.equal(body.transcript.length, 20);
  assert.ok(body.transcript.every(line => line.sender !== 'agent'));
  assert.equal(body.message, '你好');
});

test('current conversation may be null, malformed rows are rejected', async t => {
  t.mock.method(globalThis, 'fetch', async () => json({ conversation: null }));
  assert.equal(await getMyConversation(), null);
  t.mock.method(globalThis, 'fetch', async () => json({ conversation: convo({ status: 'weird' }) }));
  await assert.rejects(getMyConversation(), { code: 'invalid_response' });
});

test('desk list and reply use validated ids', async t => {
  t.mock.method(globalThis, 'fetch', async () => json([{ conversation_id: 3, status: 'waiting', username: 'c', updated_at: 'x', last_message: 'hi', awaiting_reply: true }]));
  assert.equal((await listSupportConversations()).length, 1);
  await assert.rejects(replySupport('3/close', 'x'), { code: 'invalid_conversation_id' });
});

test('message cleaning and errors', () => {
  assert.equal(cleanMessage('  hi '), 'hi');
  assert.equal(cleanMessage('   '), null);
  assert.equal(cleanMessage('x'.repeat(1001)), null);
  assert.match(supportErrorMessage({ code: 'authentication_required' }), /登入/);
});

test('support desk route needs handle_support', () => {
  assert.equal(requiredAccess('#admin/support/4'), 'support');
  const admin = permissions => ({ status: 'authenticated', mode: 'local', role: 'Admin', username: 'a', permissions });
  assert.equal(routeAccess(admin(['handle_support'])).support, true);
  assert.equal(routeAccess(admin([])).support, false);
  assert.equal(routeAccess({ ...admin([]), role: 'Owner' }).support, true);
});
