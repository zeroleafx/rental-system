// Development-only preview fixture; never imported by RiskManagementPage or API client.
export const previewTransitions={open:['investigating','resolved'],investigating:['resolved'],resolved:[]};
export const sampleAlerts=[
 {alert_id:1,unit_id:1,rental_id:null,alert_type:'overlap',severity:'medium',status:'open',message:'示範：收到預約衝突回報',created_at:'2026-11-26T12:00:00Z'},
 {alert_id:2,unit_id:2,rental_id:11,alert_type:'overdue',severity:'high',status:'open',message:'示範：超過預定歸還期限',created_at:'2026-11-26T12:30:00Z'},
 {alert_id:3,unit_id:3,rental_id:12,alert_type:'damage',severity:'high',status:'investigating',message:'示範：損耗等級 3，需人工檢查',created_at:'2026-11-26T13:00:00Z'},
 {alert_id:4,unit_id:4,rental_id:null,alert_type:'service_due',severity:'medium',status:'open',message:'示範：已達測試保養門檻',created_at:'2026-11-26T14:00:00Z'}];
export function createPreviewClient() {
  let rows=structuredClone(sampleAlerts), inspectionId=0, next=5;
  const requests=new Map();
  return {
    async getAlerts(){return structuredClone(rows);},
    async getAlertPage({beforeId=null,limit=50,filters={}}={}) {
      const matches=rows.filter(a=>(beforeId===null||a.alert_id<beforeId)&&['alert_type','status','severity'].every(k=>!filters[k]||a[k]===filters[k])).sort((a,b)=>b.alert_id-a.alert_id);
      const items=matches.slice(0,limit);
      return structuredClone({items,next_before_id:matches.length>limit?items.at(-1).alert_id:null});
    },
    async createInspection(data,{requestKey}={}) {
      const old=requests.get(requestKey);
      if(requestKey&&old){if(JSON.stringify(data)!==old.body)throw Error('idempotency conflict');return structuredClone(old.result);}
      const inspection_id=++inspectionId;
      if(data.damage_level>=2)rows.unshift({alert_id:next++,unit_id:data.unit_id,rental_id:data.rental_id,alert_type:'damage',severity:data.damage_level===3?'high':'medium',status:'open',message:`示範：檢查 #${inspection_id}，需人工檢查`,created_at:new Date().toISOString()});
      const result={...data,inspection_id};
      if(requestKey)requests.set(requestKey,{body:JSON.stringify(data),result});
      return structuredClone(result);
    },
    async updateAlertStatus(id,data){const a=rows.find(x=>x.alert_id===id);if(!a||!previewTransitions[a.status]?.includes(data.status))throw Error('invalid preview transition');a.status=data.status;return structuredClone(a);}
  };
}
