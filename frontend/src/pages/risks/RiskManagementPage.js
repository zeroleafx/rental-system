import React from 'react';
import {types,statuses,severities,label,formatTime,emptyInspection,inspectionPayload,filterAlerts,summarize,allowedTransitions} from '../../utils/riskFormatters.js';
import {risksApi,RiskApiError} from '../../services/risksApi.js';
const h=React.createElement;
const initial=()=>({tab:'alerts',rows:[],phase:'loading',cursor:null,next:null,history:[],error:'',authError:false,filters:{alert_type:'',status:'',severity:''},form:emptyInspection(),fieldErrors:{},message:'',writeError:'',busy:false,pending:false,selected:null,target:''});
const action=(text,props={})=>h('button',{type:'button',...props},text);
const messageOf=e=>e instanceof RiskApiError?e.message:'操作未完成，請確認連線及資料後再試。';
const idText=n=>n==null?'—':String(n);
const recoveryNotice='若先前送出檢查後未收到確認（例如逾時、重新整理、關頁或登出），請勿重新建立同一次檢查。請先由原管理員與 DB／整合負責人核對原紀錄；確認未寫入後才可新建。';
const tabNames={alerts:'異常總覽',inspection:'損耗檢查',maintenance:'保養提醒'};
const fields=[['unit_id','實體器材 ID','number',true],['rental_id','租借單 ID（選填）','number',false],['inspected_at','檢查時間（本機時區）','datetime-local',true],['damage_level','損耗等級','select',true],['usage_days_since_service','保養後累積使用天數','number',true],['notes','檢查備註','textarea',false]];
const riskLabels={low:'低風險',medium:'中風險',high:'高風險'};
const reasonLabels={calendar_threshold_exceeded:'超過保養日曆天數門檻',usage_threshold_exceeded:'超過累積使用天數門檻',manual_review_required:'需人工檢查',mild_damage:'輕微損耗'};
export function MaintenanceRiskCard({result}) {
  const missing=Array.isArray(result?.missing)?result.missing:null;
  const complete=missing?.length===0&&Object.hasOwn(riskLabels,result?.level);
  return h('section',{className:'rk-panel'},h('h2',null,'保養風險評估'),h('p',{className:`rk-badge rk-risk-${complete?result.level:'unknown'}`},complete?riskLabels[result.level]:'資料不足／尚未提供'),h('p',null,result?.recommendation||'待後端提供保養風險查詢介面與正式資料。'),Array.isArray(result?.reasons)&&result.reasons.length?h('ul',null,...result.reasons.map((r,i)=>h('li',{key:i},label(reasonLabels,r)))):null,missing?.length?h('p',null,`缺少資料：${missing.join('、')}`):null,h('small',null,'保養提醒與風險等級不同；規則式評估並非故障機率。'));
}
export function InspectionForm({form,errors,busy,pending,onChange,onSubmit,onClear}) {
  return h('form',{className:'rk-panel',onSubmit},h('h2',null,'新增器材檢查紀錄'),h('p',{className:'rk-warning',role:'note'},recoveryNotice),pending?h('p',{className:'rk-warning',role:'status'},'尚未確認寫入結果。請保留本頁；只能使用原識別碼及內容安全重送，不要重新建立。'):null,h('p',{className:'rk-muted'},'請輸入已存在的實體器材及租借 ID；此表單不會更新器材或租借狀態。'),h('div',{className:'rk-form-grid'},...fields.map(([key,title,type,required])=>{const common={id:`rk-${key}`,name:key,value:form[key],onChange:e=>onChange(key,e.target.value),disabled:busy||pending,required,'aria-invalid':!!errors[key],'aria-describedby':errors[key]?`rk-error-${key}`:undefined};return h('div',{key,className:key==='notes'?'rk-wide':''},h('label',{htmlFor:common.id},title+(required?' *':'')),type==='select'?h('select',common,...['無異常','輕微','中等','嚴重'].map((s,i)=>h('option',{key:i,value:String(i)},`${i} — ${s}`))):type==='textarea'?h('textarea',{...common,rows:4,maxLength:2000}):h('input',{...common,type,...(type==='number'?{min:key==='usage_days_since_service'?0:1,step:1,max:Number.MAX_SAFE_INTEGER}:{})}),errors[key]?h('small',{id:`rk-error-${key}`,className:'rk-error'},errors[key]):null);})),Number(form.damage_level)>=2?h('p',{className:'rk-warning',role:'status'},'此器材需要人工檢查；是否建立警示由後端判定。'):null,h('div',{className:'rk-actions'},h('button',{className:'rk-primary',type:'submit',disabled:busy},busy?'處理中…':pending?'安全重送原檢查':'送出檢查紀錄'),action('清除輸入',{onClick:onClear,disabled:busy||pending})));
}
export class RiskWorkspace extends React.Component {
  state = initial();
  alive = false;
  epoch = 0;
  loadId = 0;
  lock = false;
  readAbort = null;
  writeAbort = null;
  pendingInspection = null;
  authBlocked = false;

  // A navigation prompt is only a best-effort reminder, not persistence.
  beforeUnload = event => {
    if(this.pendingInspection){event.preventDefault();event.returnValue='';}
  };
  clearPending() {
    this.pendingInspection=null;
    globalThis.window?.removeEventListener('beforeunload',this.beforeUnload);
  }
  componentDidMount() { this.alive = true; this.load(); }
  componentDidUpdate(prev) {
    if (prev.accountKey !== this.props.accountKey || prev.client !== this.props.client) {
      this.cancel();
      this.clearPending();
      this.authBlocked=false;
      this.setState(initial(), () => this.load());
    }
  }
  componentWillUnmount() { this.alive = false; this.cancel(); this.clearPending(); }
  cancel() {
    this.epoch++;
    this.lock = false;
    this.readAbort?.abort();
    this.writeAbort?.abort();
  }
  active = epoch => this.alive && epoch === this.epoch;
  authOptions = signal => ({signal});
  blockAuth = error => {
    this.authBlocked=true;
    const unconfirmed=!!this.pendingInspection;
    this.cancel();
    this.clearPending();
    this.setState({authError:true, rows:[], form:emptyInspection(), fieldErrors:{}, pending:false, cursor:null, phase:'error', error:messageOf(error)+(unconfirmed?' '+recoveryNotice:''),
      selected:null, target:'', busy:false, next:null, history:[], message:'', writeError:''});
  };
  load = async ({cursor=null, history=[], filters=this.state.filters}={}) => {
    const epoch=this.epoch, id=++this.loadId;
    this.readAbort?.abort();
    const controller=new AbortController();
    this.readAbort=controller;
    this.setState({phase:'loading', error:'', rows:[], selected:null, target:'', cursor, history, next:null});
    try {
      const page=await this.props.client.getAlertPage({signal:controller.signal,beforeId:cursor,filters});
      if(this.active(epoch)&&id===this.loadId) {
        this.authBlocked=false;
        this.setState({rows:page.items, next:page.next_before_id, phase:'ready',authError:false});
      }
    } catch(e) {
      if(this.active(epoch)&&id===this.loadId&&!controller.signal.aborted) {
        if([401,403].includes(e.status))this.blockAuth(e);
        else this.setState({phase:'error',error:messageOf(e)});
      }
    }
  };
  changeFilter = (key,value) => {
    const filters={...this.state.filters,[key]:value};
    this.setState({filters},()=>this.load({filters}));
  };
  changeTab = tab => {
    const filters=tab==='maintenance'?{alert_type:'service_due',status:'',severity:''}:{alert_type:'',status:'',severity:''};
    this.setState({tab,filters,selected:null,target:''},()=>this.load({filters}));
  };
  nextPage = () => {
    const {next,cursor,history}=this.state;
    if(next!==null)this.load({cursor:next,history:[...history,cursor]});
  };
  previousPage = () => {
    const {history}=this.state;
    if(history.length)this.load({cursor:history.at(-1),history:history.slice(0,-1)});
  };
  edit = (key,value) => {
    if(!this.authBlocked&&!this.state.authError&&!this.pendingInspection)this.setState(s=>({form:{...s.form,[key]:value},fieldErrors:{...s.fieldErrors,[key]:undefined}}));
  };
  perform = async (work,onSuccess,{inspection=false}={}) => {
    if(this.lock||this.authBlocked||this.state.authError)return;
    this.lock=true;
    const epoch=this.epoch, controller=new AbortController();
    this.writeAbort=controller;
    this.setState({busy:true,writeError:'',message:''});
    try {
      const result=await work(this.authOptions(controller.signal));
      if(this.active(epoch)) {
        if(inspection)this.clearPending();
        this.setState(onSuccess(result));
        await this.load();
      }
    } catch(e) {
      if(this.active(epoch)) {
        if([401,403].includes(e.status)) { this.blockAuth(e); return; }
        // Only known rejections permit editing. Ambiguous results keep the same key and body.
        if(inspection&&this.pendingInspection) {
          const rejected=[400,404,422].includes(e.status)||e.code==='idempotency_conflict';
          // A later rejection cannot prove a prior ambiguous attempt did not commit.
          if(rejected&&!this.pendingInspection.uncertain)this.clearPending();
          else this.pendingInspection.uncertain=true;
        }
        const pending=!!this.pendingInspection;
        this.setState({pending,writeError:messageOf(e)+(inspection&&pending?' 寫入結果未確認。請留在本頁安全重送原檢查；若仍遭拒，請停止並人工核對。':e.status===0?' 請重新查詢確認狀態。':'')});
      }
    } finally {
      if(this.active(epoch)){this.lock=false;this.setState({busy:false});}
    }
  };
  submit = e => {
    e.preventDefault();
    if(this.lock||this.authBlocked||this.state.authError)return;
    if(!this.pendingInspection) {
      const {errors,payload}=inspectionPayload(this.state.form);
      this.setState({fieldErrors:errors});
      if(!payload)return;
      if(!globalThis.crypto?.randomUUID) {
        this.setState({writeError:'無法產生安全請求識別碼，請使用 HTTPS 或 localhost。'});return;
      }
      this.pendingInspection={payload,requestKey:globalThis.crypto.randomUUID(),uncertain:false};
      globalThis.window?.addEventListener('beforeunload',this.beforeUnload);
    }
    const {payload,requestKey}=this.pendingInspection;
    this.setState({pending:true});
    this.perform(options=>this.props.client.createInspection(payload,{...options,requestKey}),
      result=>({message:`檢查紀錄 #${result.inspection_id} 已建立或已確認；請確認更新後的警示清單。`,form:emptyInspection(),fieldErrors:{},pending:false}),{inspection:true});
  };
  update = () => {
    const {selected,target,rows,phase}=this.state;
    const a=rows.find(x=>x.alert_id===selected);
    if(this.authBlocked||this.state.authError||phase!=='ready'||!a||!allowedTransitions(this.props.transitions,a.status).includes(target))return;
    this.perform(options=>this.props.client.updateAlertStatus(a.alert_id,{status:target},options),
      ()=>({message:`警示 #${a.alert_id} 已更新；請確認更新後的警示清單。`,selected:null,target:''}));
  };
  renderPagination() {
    const s=this.state;
    return h('div',{className:'rk-actions'},action('上一頁',{disabled:s.busy||!s.history.length,onClick:this.previousPage}),
      h('span',null,`第 ${s.history.length+1} 頁`),action('下一頁',{disabled:s.busy||s.next===null,onClick:this.nextPage}));
  }
  renderAlerts() {
    const s=this.state;
    const filtered=filterAlerts(s.rows,s.filters);
    const severityOptions=[...new Set([...Object.keys(severities),...s.rows.map(a=>a.severity),...(s.filters.severity?[s.filters.severity]:[])])];
    const options=[['alert_type','異常類型',Object.keys(types),types],
      ['status','處理狀態',Object.keys(statuses),statuses],['severity','嚴重程度',severityOptions,severities]];
    const current=s.rows.find(a=>a.alert_id===s.selected);
    return h('section',{className:'rk-panel'},
      h('div',{className:'rk-section-head'},h('h2',null,'異常警示清單'),
        h('span',{className:'rk-muted'},`當頁 ${filtered.length} 筆（非全體）`)),
      h('div',{className:'rk-filters'},...options.map(([key,title,values,map])=>
        h('label',{key},title,h('select',{'aria-label':title,value:s.filters[key],disabled:s.busy,
          onChange:e=>this.changeFilter(key,e.target.value)},h('option',{value:''},'全部'),
          ...values.map(v=>h('option',{key:v,value:v},key==='severity'&&!Object.hasOwn(map,v)?v:label(map,v))))))),
      this.renderAlertTable(filtered),this.renderPagination(),current?this.renderAlertDetail(current):null);
  }
  renderAlertTable(rows) {
    const s=this.state;
    if(!rows.length)return h('p',{className:'rk-empty'},'此頁沒有異常警示。');
    return h('div',{className:'rk-table-wrap',tabIndex:0,'aria-label':'警示表格（可水平捲動）'},
      h('table',null,h('thead',null,h('tr',null,...['警示／器材','租借單','異常類型','嚴重度','訊息與時間','處理狀態','操作'].map(x=>h('th',{key:x,scope:'col'},x)))),
        h('tbody',null,...rows.map(a=>h('tr',{key:a.alert_id},
          h('td',null,h('strong',null,`#${a.alert_id}`),h('small',null,`實體器材 ${idText(a.unit_id)}`)),
          h('td',null,a.rental_id==null?'無對應租借單':`#${a.rental_id}`),
          h('td',null,label(types,a.alert_type)),
          h('td',null,h('span',{className:'rk-badge'},Object.hasOwn(severities,a.severity)?label(severities,a.severity):a.severity)),
          h('td',null,a.message,h('small',null,formatTime(a.created_at))),
          h('td',null,h('span',{className:`rk-badge rk-state-${Object.hasOwn(statuses,a.status)?a.status:'unknown'}`},label(statuses,a.status))),
          h('td',null,action('處理／詳情',{disabled:s.busy,'aria-label':`處理警示 ${a.alert_id}`,onClick:()=>this.setState({selected:a.alert_id,target:''})})))))));
  }
  renderAlertDetail(current) {
    const s=this.state, transitions=allowedTransitions(this.props.transitions,current.status);
    return h('section',{className:'rk-detail','aria-label':'警示詳細資料'},
      h('h3',null,`警示 #${current.alert_id} 詳細資料`),h('p',null,current.message),
      h('p',null,`目前狀態：${label(statuses,current.status)}`),
      transitions.length?h('div',null,
        h('label',null,'更新處理狀態',h('select',{'aria-label':'更新處理狀態',value:s.target,disabled:s.busy,
          onChange:e=>this.setState({target:e.target.value})},h('option',{value:''},'請選擇'),
          ...transitions.map(v=>h('option',{key:v,value:v},label(statuses,v))))),
        h('p',{className:'rk-muted'},'確認後才送出。結案不代表器材已修復。'),
        action('確認更新',{className:'rk-primary',disabled:!s.target||s.busy,onClick:this.update})):
        h('p',{className:'rk-muted'},'目前沒有已確認的可用狀態轉換。'),
      action('關閉詳情',{disabled:s.busy,onClick:()=>this.setState({selected:null,target:''})}));
  }
  renderMaintenance() {
    const s=this.state, rows=s.rows.filter(a=>a.alert_type==='service_due');
    return h('div',null,h(MaintenanceRiskCard,{result:null}),
      h('section',{className:'rk-panel'},h('h2',null,'已取得的保養提醒'),
        ...(rows.length?rows.map(a=>h('article',{key:a.alert_id,className:'rk-maintenance'},
          h('strong',null,`警示 #${a.alert_id} · 實體器材 ${idText(a.unit_id)}`),h('p',null,a.message),
          h('small',null,`${label(statuses,a.status)} · ${formatTime(a.created_at)}`))):[h('p',{key:'empty'},'此頁沒有保養提醒。')]),
        this.renderPagination()));
  }
  render() {
    const s=this.state, summary=summarize(s.rows);
    return h('section',{className:'risks-workspace'},
      h('header',{className:'rk-hero'},h('div',null,h('p',{className:'rk-kicker'},'序品 · CAMERA RENTALS / OPERATIONS'),
        h('h1',null,'異常與保養風險管理'),h('p',null,'追蹤租借異常、器材損耗與保養提醒。')),
        action('重新整理警示',{disabled:s.busy||s.phase==='loading',onClick:()=>this.load()})),
      h('div',{className:'rk-metrics'},...Object.keys(types).map(k=>h('article',{key:k},
        h('span',null,types[k]),h('strong',null,s.phase==='ready'?summary[k]:'—'),h('small',null,'當頁／篩選範圍，非全體')))),
      h('nav',{className:'rk-tabs','aria-label':'異常管理功能'},...Object.entries(tabNames).map(([k,v])=>
        action(v,{key:k,'aria-pressed':s.tab===k,disabled:s.busy,onClick:()=>this.changeTab(k)}))),
      !s.authError&&s.pending&&s.tab!=='inspection'?h('p',{role:'alert',className:'rk-warning'},'檢查寫入尚未確認，請回到損耗檢查安全重送，或依人工核對流程處理。'):null,
      !s.authError&&s.message?h('p',{role:'status',className:'rk-success'},s.message):null,
      !s.authError&&s.writeError?h('p',{role:'alert',className:'rk-error-box'},s.writeError):null,
      s.phase==='loading'?h('p',{role:'status',className:'rk-panel'},'正在載入警示…'):null,
      s.phase==='error'?h('section',{className:'rk-panel'},h('p',{role:'alert',className:'rk-error'},s.error||'權限或連線發生問題。'),
        action('重試查詢',{disabled:s.busy,onClick:()=>this.load()})):null,
      s.phase==='ready'&&s.tab==='alerts'?this.renderAlerts():null,
      !s.authError&&s.tab==='inspection'?h(InspectionForm,{form:s.form,errors:s.fieldErrors,busy:s.busy,pending:s.pending,
        onChange:this.edit,onSubmit:this.submit,onClear:()=>this.setState({form:emptyInspection(),fieldErrors:{},writeError:'',message:''})}):null,
      s.tab==='maintenance'&&!s.authError?(s.phase==='ready'?this.renderMaintenance():h(MaintenanceRiskCard,{result:null})):null);
  }
}
// Candidate production entry: identity comes from main's real account provider.
// No demo client, token fallback, localStorage lookup, or public route registration.
export default function RiskManagementPage({auth,transitions}){
  if(!Number.isSafeInteger(auth?.user_id)||auth.user_id<=0)return h('section',{className:'risks-workspace rk-panel',role:'status'},'請先登入管理員帳戶。');
  if(auth.role!=='admin')return h('section',{className:'risks-workspace rk-panel',role:'alert'},'權限不足：此功能僅供管理員使用。');
  return h(RiskWorkspace,{key:auth.user_id,client:risksApi,accountKey:auth.user_id,transitions});
}
