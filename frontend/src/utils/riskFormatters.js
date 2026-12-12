export const types = Object.freeze({overlap:'預約衝突',overdue:'逾期未還',damage:'器材損耗',service_due:'保養提醒'});
export const statuses = Object.freeze({open:'待處理',investigating:'處理中',resolved:'已完成'});
export const severities = Object.freeze({low:'低',medium:'中',high:'高'}); // display aliases only; not approved allowed values
export function label(map, code) {return Object.hasOwn(map,code) ? map[code] : `未知（${String(code ?? '—')}）`;}
export function formatTime(value, timeZone) {
  if (typeof value !== 'string' || !/(Z|[+-]\d{2}:\d{2})$/.test(value)) return '時間未提供';
  const date = new Date(value); if (!Number.isFinite(date.getTime())) return '時間格式不符';
  return new Intl.DateTimeFormat('zh-TW',{dateStyle:'medium',timeStyle:'short',...(timeZone?{timeZone}:{})}).format(date);
}
export function localDateValue(date=new Date()) {return new Date(date.getTime()-date.getTimezoneOffset()*60000).toISOString().slice(0,16);}
export const emptyInspection = () => ({unit_id:'',rental_id:'',inspected_at:localDateValue(),damage_level:'0',notes:'',usage_days_since_service:''});
function integer(value, min, max=Number.MAX_SAFE_INTEGER) {
  if (typeof value !== 'string' || !/^\d+$/.test(value)) return null;
  const n=Number(value);return Number.isSafeInteger(n)&&n>=min&&n<=max?n:null;
}
export function inspectionPayload(form) {
  const errors={}; const unit=integer(form.unit_id,1), rental=form.rental_id===''?null:integer(form.rental_id,1), days=integer(form.usage_days_since_service,0), damage=integer(form.damage_level,0,3);
  if(unit===null)errors.unit_id='請輸入有效的正整數 ID';
  if(form.rental_id!==''&&rental===null)errors.rental_id='請輸入有效的正整數 ID，或留空';
  if(days===null)errors.usage_days_since_service='請輸入非負整數天數';
  if(damage===null)errors.damage_level='損耗等級必須是 0 至 3';
  let iso;const date=new Date(form.inspected_at);
  if(!/^\d{4}-\d\d-\d\dT\d\d:\d\d$/.test(form.inspected_at)||!Number.isFinite(date.getTime())||localDateValue(date)!==form.inspected_at)errors.inspected_at='請輸入有效的當地日期時間';else iso=date.toISOString();
  if(typeof form.notes!=='string'||Array.from(form.notes).length>2000)errors.notes='備註最多 2000 字';
  return Object.keys(errors).length?{errors}:{errors,payload:{unit_id:unit,rental_id:rental,inspected_at:iso,damage_level:damage,notes:form.notes,usage_days_since_service:days}};
}
export function filterAlerts(rows,f) {return rows.filter(a=>['alert_type','status','severity'].every(k=>!f[k]||a[k]===f[k]));}
export function summarize(rows) {return Object.fromEntries(Object.keys(types).map(k=>[k,rows.filter(a=>a.alert_type===k).length]));}
export function allowedTransitions(policy,status) {return Object.hasOwn(statuses,status)&&Array.isArray(policy?.[status])?[...new Set(policy[status])].filter(x=>x!==status&&Object.hasOwn(statuses,x)):[];}
