import { ApiError, requestJson } from './apiClient.js';

export const MAX_MESSAGE = 1000;
const SENDERS = ['customer', 'bot', 'agent', 'system'];
const STATUSES = ['waiting', 'active', 'closed'];
const validId = id => Number.isSafeInteger(id) && id > 0;

function validConversation(row) {
  return row && validId(row.conversation_id) && STATUSES.includes(row.status)
    && Array.isArray(row.messages) && row.messages.every(m => validId(m.message_id)
      && SENDERS.includes(m.sender) && typeof m.body === 'string'
      && (m.agent_name === null || typeof m.agent_name === 'string'));
}

function conversation(row) {
  if (!validConversation(row)) throw new ApiError('invalid_response');
  return row;
}

export function cleanMessage(value) {
  const text = String(value ?? '').trim();
  return text && Array.from(text).length <= MAX_MESSAGE ? text : null;
}

export async function askBot(message, { signal } = {}) {
  const data = await requestJson('/api/v1/support/bot', { method: 'POST', body: { message }, signal });
  if (typeof data?.answer !== 'string' || !Array.isArray(data.suggestions)
    || !data.suggestions.every(s => typeof s === 'string') || typeof data.handoff_suggested !== 'boolean') {
    throw new ApiError('invalid_response');
  }
  return data;
}

export async function getFaq({ signal } = {}) {
  const data = await requestJson('/api/v1/support/faq', { signal });
  if (!Array.isArray(data) || !data.every(s => typeof s === 'string')) throw new ApiError('invalid_response');
  return data;
}

export async function getMyConversation({ signal } = {}) {
  const data = await requestJson('/api/v1/support/conversation', { signal });
  if (!data || !('conversation' in data)) throw new ApiError('invalid_response');
  return data.conversation === null ? null : conversation(data.conversation);
}

// Only the customer's and the bot's own lines are sent as context for the agent.
export async function handOff(transcript, message, { signal } = {}) {
  const lines = transcript.filter(line => ['customer', 'bot'].includes(line.sender))
    .slice(-20).map(line => ({ sender: line.sender, body: Array.from(line.body).slice(0, MAX_MESSAGE).join('') }));
  return conversation(await requestJson('/api/v1/support/conversation', {
    method: 'POST', body: { transcript: lines, ...(message ? { message } : {}) }, signal }));
}

export async function sendCustomerMessage(body, { signal } = {}) {
  return conversation(await requestJson('/api/v1/support/conversation/messages', { method: 'POST', body: { body }, signal }));
}

export async function closeMyConversation({ signal } = {}) {
  return conversation(await requestJson('/api/v1/support/conversation/close', { method: 'POST', signal }));
}

export async function listSupportConversations(status = 'open', { signal } = {}) {
  if (!['open', 'closed'].includes(status)) throw new ApiError('validation_error');
  const rows = await requestJson(`/api/v1/admin/support/conversations?status=${status}`, { signal });
  if (!Array.isArray(rows) || !rows.every(r => validId(r.conversation_id) && STATUSES.includes(r.status)
    && typeof r.username === 'string' && typeof r.last_message === 'string'
    && typeof r.awaiting_reply === 'boolean')) throw new ApiError('invalid_response');
  return rows;
}

const id = value => {
  const n = Number(value);
  if (!validId(n) || String(n) !== String(value)) throw new ApiError('invalid_conversation_id');
  return n;
};

export async function getSupportConversation(value, { signal } = {}) {
  return conversation(await requestJson(`/api/v1/admin/support/conversations/${id(value)}`, { signal }));
}

export async function replySupport(value, body, { signal } = {}) {
  return conversation(await requestJson(`/api/v1/admin/support/conversations/${id(value)}/messages`,
    { method: 'POST', body: { body }, signal }));
}

export async function closeSupport(value, { signal } = {}) {
  return conversation(await requestJson(`/api/v1/admin/support/conversations/${id(value)}/close`,
    { method: 'POST', signal }));
}

export function supportErrorMessage(error) {
  if (error?.uncertain) return '無法確認訊息是否送出，請重新整理對話後再試。';
  return ({
    too_many_attempts: '操作過於頻繁，請稍候一分鐘再試。',
    authentication_required: '請先登入才能使用真人客服。',
    account_inactive: '此帳號已停用。',
    permission_denied: '你沒有使用這個功能的權限。',
    support_not_open: '目前沒有進行中的真人客服對話。',
    support_closed: '這段對話已結束。',
    support_not_found: '找不到這段客服對話。',
    support_conversation_full: '這段對話訊息已達上限，請結束後重新開啟。',
    validation_error: `訊息需為 1 到 ${MAX_MESSAGE} 個字。`,
    invalid_conversation_id: '對話編號格式不正確。',
  })[error?.code] ?? '客服服務暫時無法使用，請稍後再試。';
}
