const messages={400:'操作不符合業務規則，請檢查資料。',401:'尚未登入或登入已失效。',403:'權限不足，無法執行管理操作。',404:'找不到資料或異常 API 尚未註冊。',409:'操作發生衝突，請確認最新資料。',422:'輸入欄位格式不符，請檢查表單。',500:'系統錯誤，請聯繫管理員。',503:'資料表尚未整合或列表超出目前上限，請聯繫整合負責人。'};
const known={unit_not_found:'找不到實體器材。',rental_not_found:'找不到租借紀錄。',rental_unit_mismatch:'租借與實體器材不一致。',alert_not_found:'找不到指定警示。',pagination_required:'列表超過候選上限，正式分頁尚未提供。',risks_schema_unavailable:'異常模組資料表尚未完成整合。'};
export class RiskApiError extends Error {constructor(status,code){super((status!==401&&status!==403&&Object.hasOwn(known,code)?known[code]:messages[status])||'無法取得有效回應，請確認服務連線。');this.status=status;this.name='RiskApiError';}}
const id = n=>Number.isSafeInteger(n)&&n>0;
const nullableId = n=>n===null||id(n);
const time = s=>typeof s==='string'&&/(Z|[+-]\d{2}:\d{2})$/.test(s)&&Number.isFinite(Date.parse(s));
const alert = x=>x&&id(x.alert_id)&&nullableId(x.unit_id)&&nullableId(x.rental_id)&&['alert_type','severity','status','message'].every(k=>typeof x[k]==='string')&&time(x.created_at);
const inspection = x=>x&&id(x.inspection_id)&&id(x.unit_id)&&nullableId(x.rental_id)&&time(x.inspected_at)&&Number.isInteger(x.damage_level)&&x.damage_level>=0&&x.damage_level<=3&&typeof x.notes==='string'&&Number.isSafeInteger(x.usage_days_since_service)&&x.usage_days_since_service>=0;
export function createRisksApi(fetchImpl=(...args)=>fetch(...args)) {
  async function request(path,{token,signal,method='GET',body,expected,validate}) {
    if(typeof token!=='string'||!token.trim())throw new RiskApiError(401);
    let response;try{response=await fetchImpl(`/api/v1${path}`,{method,signal,cache:'no-store',credentials:'same-origin',redirect:'error',headers:{Accept:'application/json',Authorization:`Bearer ${token}`,...(body?{'Content-Type':'application/json'}:{})},...(body?{body:JSON.stringify(body)}:{})});}catch(e){if(signal?.aborted)throw e;throw new RiskApiError(0);}
    let json;try{json=await response.json();}catch{throw new RiskApiError(response.ok?0:response.status);}
    if(response.status!==expected)throw new RiskApiError(response.status,json?.error_code);
    if(!validate(json))throw new RiskApiError(0);
    return json;
  }
  return Object.freeze({getAlerts:({token,signal}={})=>request('/alerts',{token,signal,expected:200,validate:x=>Array.isArray(x)&&x.every(alert)&&new Set(x.map(a=>a.alert_id)).size===x.length}),createInspection:(body,{token,signal}={})=>request('/inspections',{token,signal,method:'POST',body,expected:201,validate:x=>inspection(x)&&['unit_id','damage_level','usage_days_since_service'].every(k=>x[k]===body[k])&&x.rental_id===(body.rental_id??null)&&x.notes===(body.notes??'')&&Date.parse(x.inspected_at)===Date.parse(body.inspected_at)}),updateAlertStatus:(alertId,body,{token,signal}={})=>{if(!id(alertId))return Promise.reject(new RiskApiError(422));return request(`/alerts/${alertId}`,{token,signal,method:'PATCH',body,expected:200,validate:x=>alert(x)&&x.alert_id===alertId&&x.status===body.status});}});
}
export const risksApi=createRisksApi();
