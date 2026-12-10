const messages = {400:'操作不符合業務規則，請檢查資料。',401:'尚未登入或登入已失效。',403:'權限不足，無法執行管理操作。',404:'找不到資料或異常 API 尚未註冊。',409:'操作發生衝突，請確認最新資料。',422:'輸入欄位格式不符，請檢查表單。',500:'系統錯誤，請聯繫管理員。',503:'異常服務暫時無法使用，請稍後重試。'};
const known = {unit_not_found:'找不到實體器材。',rental_not_found:'找不到租借紀錄。',rental_unit_mismatch:'租借與實體器材不一致。',alert_not_found:'找不到指定警示。',pagination_required:'請改用分頁 API。',risks_schema_unavailable:'異常模組資料表尚未完成整合。',idempotency_conflict:'同一請求識別碼不可用於不同檢查內容。',timeout:'請求逾時，請重試。'};
export class RiskApiError extends Error {
  constructor(status, code) {
    super((status!==401&&status!==403&&Object.hasOwn(known,code)?known[code]:messages[status])||'無法取得有效回應，請確認服務連線。');
    this.status=status; this.code=code; this.name='RiskApiError';
  }
}
const id = n=>Number.isSafeInteger(n)&&n>0;
const nullableId = n=>n===null||id(n);
const time = s=>typeof s==='string'&&/(Z|[+-]\d{2}:\d{2})$/.test(s)&&Number.isFinite(Date.parse(s));
const alert = x=>x&&id(x.alert_id)&&nullableId(x.unit_id)&&nullableId(x.rental_id)&&['alert_type','severity','status','message'].every(k=>typeof x[k]==='string')&&time(x.created_at);
const inspection = x=>x&&id(x.inspection_id)&&id(x.unit_id)&&nullableId(x.rental_id)&&time(x.inspected_at)&&Number.isInteger(x.damage_level)&&x.damage_level>=0&&x.damage_level<=3&&typeof x.notes==='string'&&Number.isSafeInteger(x.usage_days_since_service)&&x.usage_days_since_service>=0;
const alertArray = x=>Array.isArray(x)&&x.every(alert)&&new Set(x.map(a=>a.alert_id)).size===x.length;
const uuid = x=>typeof x==='string'&&/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(x);
export function createRisksApi(fetchImpl=(...args)=>fetch(...args), {timeoutMs=10000}={}) {
  async function request(path,{signal,method='GET',body,expected,validate,requestKey}) {
    const controller=new AbortController();
    let timedOut=false;
    const abort=()=>controller.abort();
    const timer=setTimeout(()=>{timedOut=true;abort();},timeoutMs);
    if(signal?.aborted)abort();
    signal?.addEventListener('abort',abort,{once:true});
    // Race covers both headers and body, including a stalled response body.
    let rejectAbort;
    const stopped=new Promise((_,reject)=>{rejectAbort=()=>reject(new DOMException('Aborted','AbortError'));controller.signal.addEventListener('abort',rejectAbort,{once:true});});
    try {
      if(controller.signal.aborted)throw new DOMException('Aborted','AbortError');
      const operation=(async()=>{
        const response=await fetchImpl(`/api/v1${path}`,{method,signal:controller.signal,cache:'no-store',credentials:'same-origin',redirect:'error',headers:{Accept:'application/json',...(method!=='GET'?{'X-Auth-Request':'1'}:{}),...(requestKey?{'Idempotency-Key':requestKey}:{}),...(body?{'Content-Type':'application/json'}:{})},...(body?{body:JSON.stringify(body)}:{})});
        // Auth rejection is authoritative as soon as headers arrive. Never wait
        // for (or expose) an error body that might be stalled or malformed.
        if(response.status===401||response.status===403) {
          try { response.body?.cancel()?.catch(()=>{}); } catch { /* best effort */ }
          throw new RiskApiError(response.status,response.status===401?'unauthenticated':'forbidden');
        }
        let json;try{json=await response.json();}catch{throw new RiskApiError(response.ok?0:response.status);}
        if(response.status!==expected)throw new RiskApiError(response.status,json?.error_code);
        if(!validate(json))throw new RiskApiError(0);
        return json;
      })();
      return await Promise.race([operation,stopped]);
    } catch(e) {
      if(signal?.aborted)throw e;
      if(e instanceof RiskApiError&&[401,403].includes(e.status))throw e;
      if(timedOut)throw new RiskApiError(0,'timeout');
      if(e instanceof RiskApiError)throw e;
      throw new RiskApiError(0);
    } finally {
      clearTimeout(timer); signal?.removeEventListener('abort',abort);
      controller.signal.removeEventListener('abort',rejectAbort);
    }
  }
  return Object.freeze({
    getAlerts:({signal}={})=>request('/alerts',{signal,expected:200,validate:alertArray}),
    getAlertPage:({signal,beforeId=null,limit=50,filters={}}={})=>{
      const params=new URLSearchParams({limit:String(limit)});
      if(beforeId!==null)params.set('before_id',String(beforeId));
      for(const key of ['alert_type','status','severity'])if(filters[key])params.set(key,filters[key]);
      return request(`/alerts/page?${params}`,{signal,expected:200,validate:x=>x&&alertArray(x.items)&&x.items.length<=limit&&x.items.every((a,i)=>(beforeId===null||a.alert_id<beforeId)&&(!i||a.alert_id<x.items[i-1].alert_id))&&(x.next_before_id===null||(id(x.next_before_id)&&x.next_before_id===x.items.at(-1)?.alert_id))});
    },
    createInspection:(body,{signal,requestKey}={})=>{
      if(!uuid(requestKey))return Promise.reject(new RiskApiError(422));
      return request('/inspections',{signal,requestKey,method:'POST',body,expected:201,validate:x=>inspection(x)&&['unit_id','damage_level','usage_days_since_service'].every(k=>x[k]===body[k])&&x.rental_id===(body.rental_id??null)&&x.notes===(body.notes??'')&&Date.parse(x.inspected_at)===Date.parse(body.inspected_at)});
    },
    updateAlertStatus:(alertId,body,{signal}={})=>{
      if(!id(alertId))return Promise.reject(new RiskApiError(422));
      return request(`/alerts/${alertId}`,{signal,method:'PATCH',body,expected:200,validate:x=>alert(x)&&x.alert_id===alertId&&x.status===body.status});
    }
  });
}
export const risksApi=createRisksApi();
