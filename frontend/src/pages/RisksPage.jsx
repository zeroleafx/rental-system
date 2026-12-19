import React, { useEffect, useRef, useState } from 'react';
import { UnitDetail } from './EquipmentUnitsPage.jsx';
import { managementIdentity } from '../api/authApi.js';
import { requestJson } from '../api/apiClient.js';
import { formatTaipeiTime } from '../api/rentalApi.js';
import { parseUnitId, listEquipmentUnits, unitStatusLabel, formatTaipeiSeconds } from '../api/equipmentUnitsApi.js';
import {
  ALERT_TYPES, ALERT_STATUSES, LEVELS, alertChoices, hasRiskPermission, listAlerts,
  listPolicies, listMaintenanceRecords, getRiskAssessment,
  updateAlert, scanAlerts, savePolicy, addMaintenanceRecord, riskWriteBlocked, riskErrorMessage, maintenanceReferenceInput,
} from '../api/risksApi.js';
import './my-bookings.css';
import './admin-bookings.css';
import './equipment-units.css';
import './risks.css';

const UNKNOWN = '資料不足';
const display = (value, labels) => Object.hasOwn(labels, value) ? labels[value] : value;
const known = value => value ?? UNKNOWN;
const time = value => value === null ? UNKNOWN : formatTaipeiTime(value);
const reasonLabels = {
  calendar_threshold_exceeded: '已超過日曆天數門檻',
  usage_threshold_exceeded: '已超過實際使用天數門檻',
  manual_review_required: '需要人工檢查',
  mild_damage: '曾有輕微損耗',
  calendar_days_since_service: '上次保養後日曆天數',
  usage_days_since_service: '上次保養後實際使用天數',
  recent_damage: '最近檢查損耗',
  historical_max_damage: '歷史最高損耗',
  unit_status: '器材狀態',
  category_thresholds: '器材型號保養門檻',
};

function useRead(key, loader) {
  const [state, setState] = useState({ key: null });
  const [revision, setRevision] = useState(0);
  const loadRef = useRef(loader);
  loadRef.current = loader;
  const identity = JSON.stringify([key, revision]);
  useEffect(() => {
    if (key === null) return;
    const controller = new AbortController();
    setState({ key: identity, loading: true });
    const load = loadRef.current;
    Promise.resolve().then(() => load(controller.signal)).then(data => {
      if (!controller.signal.aborted) setState({ key: identity, data });
    }).catch(error => {
      if (!controller.signal.aborted) setState({ key: identity, error });
    });
    return () => controller.abort();
  }, [identity, key]);
  return {
    ...(key === null ? {} : state.key === identity ? state : { loading: true }),
    refresh: () => setRevision(n => n + 1),
  };
}

function useAction() {
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const active = useRef(false);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  async function run(operation, onSuccess, onError) {
    if (active.current) return;
    active.current = true;
    setBusy(true); setFeedback(null);
    try {
      const result = await operation();
      if (mounted.current) setFeedback({ text: onSuccess(result) });
    } catch (error) {
      if (mounted.current) {
        onError?.(error);
        setFeedback({ error });
      }
    } finally {
      active.current = false;
      if (mounted.current) setBusy(false);
    }
  }
  return { busy, feedback, run, clear: () => setFeedback(null) };
}

function ReadStatus({ state }) {
  if (state.loading) return <p role="status">查詢中…</p>;
  if (state.error) return <p role="alert" className="booking-error">{riskErrorMessage(state.error)}</p>;
  return null;
}
function Feedback({ action }) {
  return action.feedback && <p role={action.feedback.error ? 'alert' : 'status'}
    className={action.feedback.error ? 'booking-error' : 'booking-card'}>
    {action.feedback.error ? riskErrorMessage(action.feedback.error) : action.feedback.text}
  </p>;
}
function Pager({ cursors, setCursors, page, disabled }) {
  return <nav className="booking-actions" aria-label="紀錄分頁">
    <button className="booking-secondary" disabled={disabled || cursors.length === 1}
      onClick={() => setCursors(old => old.slice(0, -1))}>上一頁</button>
    <span>第 {cursors.length} 頁</span>
    <button className="booking-secondary" disabled={disabled || !page?.next_cursor}
      onClick={() => setCursors(old => [...old, page.next_cursor])}>下一頁</button>
  </nav>;
}
function Severity({ value, assessment = false }) {
  return <span className={'risk-badge ' + (Object.hasOwn(LEVELS, value) ? 'risk-' + value : 'risk-unknown')}>
    {value === null ? UNKNOWN : Object.hasOwn(LEVELS, value) ? LEVELS[value] + (assessment ? '風險' : '嚴重度') : value}
  </span>;
}

// Counts are derived only from the validated, currently displayed page.
export function AlertPageSummary({ items }) {
  return <section className="risk-summary" aria-label="本頁警示統計">
    <div className="risk-metrics">
      {Object.entries(ALERT_TYPES).map(([k, v]) => <article className="booking-card" key={k}>
        <span>{v}</span><strong>{items ? items.filter(row => row.alert_type === k).length : '—'}</strong>
      </article>)}
    </div>
  </section>;
}

// Tabs without their own unfiltered alert list still show the latest alert page.
function LatestAlertSummary() {
  const state = useRead('summary', signal => listAlerts({ signal }));
  return <AlertPageSummary items={state.data?.items}/>;
}

function AlertsPanel({ session, unresolved = false, reminders = false, tabs = null, onRefresh }) {
  const [status, setStatus] = useState('');
  const [type, setType] = useState(reminders ? 'service_due' : '');
  const [selectedAlert, setSelectedAlert] = useState(null);
  const [severity, setSeverity] = useState('');
  const [cursors, setCursors] = useState([null]);
  const [confirm, setConfirm] = useState(null);
  const action = useAction();
  const manage = hasRiskPermission(session, 'manage');
  const cursor = cursors.at(-1);
  const state = useRead(JSON.stringify([unresolved, status, type, severity, cursor]),
    signal => listAlerts({ unresolved, status, type, severity, cursor, signal }));
  const page = state.data;
  function reset() {
    setCursors([null]); setConfirm(null); setSelectedAlert(null); state.refresh(); onRefresh?.();
  }
  function changeFilter(setter, value) {
    setter(value); setCursors([null]); setConfirm(null); setSelectedAlert(null); action.clear();
  }
  function submitAlert(row, target) {
    if (!manage || action.busy || !page || riskWriteBlocked('alert:' + row.alert_id)) return;
    action.run(() => updateAlert(row, target, session), () => {
      reset(); return '後端已確認警示 #' + row.alert_id + ' 的狀態變更。';
    }, reset);
  }
  function scan() {
    if (!manage || action.busy || !page || riskWriteBlocked('scan')) return;
    setConfirm(null);
    action.run(() => scanAlerts(session), result => {
      reset();
      return '掃描完成，新增逾期 ' + result.overdue_created + ' 筆、重疊 ' + result.overlap_created
        + ' 筆、保養逾期 ' + result.service_due_created + ' 筆。';
    }, reset);
  }
  return <>
    {!unresolved && !reminders && <AlertPageSummary items={page?.items}/>}
    {tabs}
    <section className="booking-card risk-alert-panel">
    <div className="booking-heading">
      {unresolved ? <h1>待處理異常</h1> : <h2>{reminders ? '保養提醒清單' : '異常警示清單'}</h2>}
      <div className="risk-actions">
        <button className="booking-secondary" disabled={action.busy || state.loading} onClick={reset}>重新整理</button>
        {manage && <button className="primary" disabled={!page || action.busy || riskWriteBlocked('scan')} onClick={scan}>手動掃描</button>}
      </div>
    </div>
    {!manage && <p className="booking-muted">目前僅有查看權限。</p>}
    {riskWriteBlocked('scan') && !action.busy && <p className="booking-error" role="alert">掃描結果待核對，請重新查詢警示，不要重送。</p>}
    {!unresolved && !reminders && <section className="admin-filters risk-alert-filters" aria-label="警示篩選">
      <label>警示類型<select value={type} disabled={action.busy} onChange={e => changeFilter(setType, e.target.value)}>
        <option value="">全部類型</option>{Object.entries(ALERT_TYPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
      </select></label>
      <label>處理狀態<select value={status} disabled={action.busy} onChange={e => changeFilter(setStatus, e.target.value)}>
        <option value="">全部狀態</option>{Object.entries(ALERT_STATUSES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
      </select></label>
      <label>警示嚴重程度<select value={severity} disabled={action.busy} onChange={e => changeFilter(setSeverity, e.target.value)}>
        <option value="">全部嚴重程度</option>{Object.entries(LEVELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
      </select></label>
    </section>}
    <ReadStatus state={state}/><Feedback action={action}/>
    {page && <>
      <p className="booking-muted" role="status">{unresolved ? `待處理與調查中，共 ${page.total} 筆。` : `本頁 ${page.items.length} 筆`}</p>
      {!page.items.length && <p>沒有符合條件的警示。</p>}
      {!!page.items.length && <div className="admin-table-wrap"><table className="admin-booking-table risk-alert-table">
        <thead><tr>
          <th scope="col">警示／器材</th><th scope="col">租借 ID</th><th scope="col">異常類型</th>
          <th scope="col">嚴重度</th><th scope="col">訊息與時間</th><th scope="col">處理狀態</th><th scope="col">操作</th>
        </tr></thead>
        <tbody>{page.items.map(row => <React.Fragment key={row.alert_id}>
          <tr>
            <td><strong>#{row.alert_id}</strong>{row.unit_id !== null && <small>實體器材 {row.unit_id}</small>}</td>
            <td>{row.rental_id === null ? '—' : `#${row.rental_id}`}</td>
            <td>{ALERT_TYPES[row.alert_type]}</td><td><Severity value={row.severity}/></td>
            <td>{row.message}<small>{time(row.created_at)}</small></td>
            <td><span className={`booking-status risk-alert-${row.status}`}>{ALERT_STATUSES[row.status]}</span></td>
            <td><button className="booking-secondary" type="button" aria-expanded={selectedAlert === row.alert_id}
              disabled={action.busy} onClick={() => {
                setSelectedAlert(selectedAlert === row.alert_id ? null : row.alert_id); setConfirm(null);
              }}>處理／詳情</button></td>
          </tr>
          {selectedAlert === row.alert_id && <tr><td colSpan={7}><div className="risk-detail">
            <h3>警示 #{row.alert_id} 詳細資料</h3>
            <p className="risk-notes">{row.message}</p>
            <p>目前狀態：{ALERT_STATUSES[row.status]}</p>
            {manage && <p className="booking-muted">結案不代表器材已修復，也不會變更器材或租借狀態；已解決的警示不能重新開啟。</p>}
            <div className="risk-actions">
              {row.unit_id !== null && <a className="booking-link" href={`#admin/risks/units/${row.unit_id}`}>查看器材風險</a>}
              {manage && alertChoices(row.status).map(target => <button className="booking-secondary" key={target}
                disabled={action.busy || riskWriteBlocked('alert:' + row.alert_id)}
                onClick={() => setConfirm({ id: row.alert_id, target })}>{ALERT_STATUSES[target]}</button>)}
            </div>
            {manage && riskWriteBlocked('alert:' + row.alert_id) && !action.busy && <p role="alert">此警示的寫入結果待核對。</p>}
            {confirm?.id === row.alert_id && <div className="risk-confirm">
              <p>確認將此警示標記為「{ALERT_STATUSES[confirm.target]}」？</p>
              <div className="risk-actions">
                <button className="primary" disabled={action.busy} onClick={() => submitAlert(row, confirm.target)}>確認變更</button>
                <button className="booking-secondary" disabled={action.busy} onClick={() => setConfirm(null)}>取消</button>
              </div>
            </div>}
          </div></td></tr>}
        </React.Fragment>)}</tbody>
      </table></div>}
      <Pager cursors={cursors} setCursors={next => { setConfirm(null); setSelectedAlert(null); setCursors(next); }} page={page} disabled={action.busy}/>
    </>}
    </section>
  </>;
}

function AssessmentCard({ assessment: a }) {
  return <section className="booking-card">
    <div className="risk-row"><h2>{a.equipment_name} · {a.asset_tag}</h2><Severity value={a.level} assessment/></div>
    <div className="risk-row"><span className="booking-status">{unitStatusLabel(a.unit_status)}</span>
      {a.service_due && <span className="risk-badge risk-medium">已超過保養門檻</span>}</div>
    <p className="booking-muted">評估時間（UTC+8）：{formatTaipeiSeconds(a.as_of)}。由後端規則評估，非故障機率。</p>
    <dl className="booking-facts">
      <div><dt>維護週期</dt><dd>{known(a.maintenance_cycle)}</dd></div>
      <div><dt>本次維護開始（UTC+8）</dt><dd>{a.maintenance_started_at === null && a.unit_status !== 'maintenance' ? '目前無維護' : formatTaipeiSeconds(a.maintenance_started_at)}</dd></div>
      <div><dt>最近保養完成</dt><dd>{time(a.last_serviced_at)}</dd></div>
      <div><dt>日曆天數</dt><dd>{known(a.calendar_days_since_service)}</dd></div>
      <div><dt>實際使用天數</dt><dd>{known(a.usage_days_since_service)}</dd></div>
      <div><dt>日曆天數門檻</dt><dd>{a.policy?.calendar_days ?? '未設定'}</dd></div>
      <div><dt>使用天數門檻</dt><dd>{a.policy?.usage_days ?? '未設定'}</dd></div>
      <div><dt>近期損耗（0–3）</dt><dd>{known(a.recent_damage)}</dd></div>
      <div><dt>歷史最高損耗（0–3）</dt><dd>{known(a.historical_max_damage)}</dd></div>
      <div><dt>處理建議</dt><dd>{a.recommendation}</dd></div>
    </dl>
    {!!a.reasons.length && <><h3>判斷依據</h3><ul>{a.reasons.map((reason, i) => <li key={i}>{display(reason, reasonLabels)}</li>)}</ul></>}
    {!!a.missing.length && <><h3>缺少資料</h3><ul>{a.missing.map((reason, i) => <li key={i}>{display(reason, reasonLabels)}</li>)}</ul></>}
    {a.level === null && <p className="booking-muted">資料不足不等於低風險；已知的超標或人工檢查建議仍需處理。</p>}
  </section>;
}

// Only units under maintenance accept inspections, so only those are offered.
export function InspectionEntry({ units, models, session, onRecorded }) {
  const [unitId, setUnitId] = useState('');
  const options = units.filter(row => row.unit_status === 'maintenance');
  const selected = options.find(row => String(row.unit_id) === unitId);
  const name = row => `${models.get(row.equipment_id)?.name ?? `器材型號 #${row.equipment_id}`} · ${row.asset_tag}`;
  return <>
    <section className="booking-card">
      <h2>新增器材檢查紀錄</h2>
      {options.length ? <label className="risk-unit-picker">要檢查的器材（僅列出維護中）
        <select value={selected ? unitId : ''} onChange={event => setUnitId(event.target.value)}>
          <option value="">請選擇器材</option>
          {options.map(row => <option key={row.unit_id} value={row.unit_id}>{name(row)}</option>)}
        </select>
      </label> : <p>目前沒有維護中的器材。器材歸還後會自動進入維護，也可以到
        <a className="booking-link" href="#admin/units">實體器材管理</a>把狀態改為維護中，再回來新增檢查。</p>}
    </section>
    {selected && <UnitDetail key={selected.unit_id} unitId={String(selected.unit_id)} identity={managementIdentity(session)}
      inspectionOnly onRecorded={onRecorded} heading={<h2>{name(selected)}</h2>}/>}
  </>;
}

function UnitLookup({ session, inspection = false, onRecorded }) {
  const [value, setValue] = useState('');
  const [error, setError] = useState(null);
  const [category, setCategory] = useState('');
  const [modelId, setModelId] = useState('');
  const canInventory = hasRiskPermission(session, 'inventory');
  const unitPath = inspection ? '#admin/risks/inspection/' : '#admin/risks/units/';
  const inventory = useRead(canInventory ? 'inventory' : null, signal => listEquipmentUnits({ signal }));
  const catalog = useRead(canInventory ? 'equipment-catalog' : null,
    signal => requestJson('/api/v1/equipment/catalog', { signal }));
  const models = new Map((catalog.data ?? []).map(model => [model.equipment_id, model]));
  const groups = new Map();
  for (const row of inventory.data ?? []) {
    if (!groups.has(row.equipment_id)) groups.set(row.equipment_id, []);
    groups.get(row.equipment_id).push(row);
  }
  const categories = [...new Set([...groups.keys()].map(id => models.get(id)?.category).filter(Boolean))]
    .sort((a, b) => a.localeCompare(b, 'zh-TW'));
  const selected = categories.includes(category) ? category : '';
  const categoryGroups = [...groups]
    .filter(([id]) => !selected || models.get(id)?.category === selected)
    .sort(([a], [b]) => (models.get(a)?.name ?? '').localeCompare(models.get(b)?.name ?? '', 'zh-TW') || a - b);
  const selectedModel = selected && categoryGroups.some(([id]) => String(id) === modelId) ? modelId : '';
  const visibleGroups = categoryGroups.filter(([id]) => !selectedModel || String(id) === selectedModel);
  function go(event) {
    event.preventDefault();
    try { window.location.hash = unitPath + parseUnitId(value); }
    catch (err) { setError(err); }
  }
  return <>
    {inspection && inventory.data && !catalog.loading
      && <InspectionEntry units={inventory.data} models={models} session={session} onRecorded={onRecorded}/>}
    <div className="booking-heading">
      <h2>{inspection ? '各器材的檢查紀錄' : '器材風險與保養紀錄'}</h2>
      {canInventory && <button className="booking-secondary" disabled={inventory.loading || catalog.loading}
        onClick={() => { inventory.refresh(); catalog.refresh(); }}>重新整理器材清單</button>}
    </div>
    {!canInventory && <>
      <form className="booking-card admin-filters" onSubmit={go}>
        <label>實體器材 ID<input required inputMode="numeric" value={value}
          onChange={e => { setValue(e.target.value); setError(null); }}/></label>
        <button className="booking-secondary" type="submit">查詢器材</button>
      </form>
      {error && <p className="booking-error" role="alert">{riskErrorMessage(error)}</p>}
    </>}
    {canInventory && <>
      <div className="booking-card admin-filters">
        <label>器材分類
          <select value={selected} disabled={inventory.loading || catalog.loading || !categories.length}
            onChange={event => { setCategory(event.target.value); setModelId(''); }}>
            <option value="">全部分類</option>
            {categories.map(name => <option key={name} value={name}>{name}</option>)}
          </select>
        </label>
        <label>器材型號（選填）
          <select value={selectedModel} disabled={!selected || inventory.loading || catalog.loading}
            onChange={event => setModelId(event.target.value)}>
            <option value="">{selected ? '該分類的全部型號' : '請先選擇分類'}</option>
            {selected && categoryGroups.map(([id]) => (
              <option key={id} value={id}>{models.get(id).name}</option>
            ))}
          </select>
        </label>
      </div>
      <ReadStatus state={inventory}/>
      {inventory.data && <ReadStatus state={catalog}/>}
      {inventory.data && !inventory.data.length && <p>沒有實體器材。</p>}
      {!catalog.loading && visibleGroups.map(([id, units]) => <details key={id} open className="booking-card equipment-unit-group">
        <summary>{models.get(id)?.name ?? `器材型號 #${id}`} · {units.length} 台</summary>
        <div className="admin-table-wrap"><table className="admin-booking-table"><thead><tr>
          <th scope="col">資產編號</th><th scope="col">狀態</th><th scope="col">評估</th>
        </tr></thead><tbody>{units.map(row => <tr key={row.unit_id}>
          <td>{row.asset_tag}</td>
          <td>{unitStatusLabel(row.unit_status)}</td>
          <td><a className="booking-link" href={unitPath + row.unit_id}>{inspection ? "檢查紀錄" : "風險與保養"}</a></td>
        </tr>)}</tbody></table></div>
      </details>)}
    </>}
  </>;
}

// Pure presentation: unauthorized viewers never receive mutation controls in the DOM.
export function MaintenanceRecordEditor({ a, allowed, blocked, busy, usable, reference,
  fields, confirmed, fillReference, update, setConfirmed, submit }) {
  return (
      <section className="booking-card">
        <h2>{allowed ? '新增保養完成紀錄' : '保養紀錄權限'}</h2>
        <p className="booking-muted">僅記錄已完成的實際保養。時間以台灣時間輸入，後端驗證維護開始及租借時間；不會自動解除維護或改變檢查結果。</p>
        {!allowed && <p className="booking-muted">僅可查看保養歷史。新增紀錄需要風險查看、風險管理、庫存查看與器材更新權限。</p>}
        {allowed && a.unit_status !== 'maintenance' && <p className="booking-muted">器材未處於維護中，不可新增保養紀錄。</p>}
        {blocked && !busy && <p className="booking-error" role="alert">此器材已有結果待核對的保養寫入。</p>}
        {allowed && a.unit_status === 'maintenance' && <form onSubmit={submit}>
          <p className="booking-muted">伺服器時間參考（UTC+8）：{formatTaipeiSeconds(reference ?? a.as_of)}（查詢當下，非即時時鐘）</p>
          <button className="booking-secondary" type="button" disabled={!usable || !a.maintenance_started_at || !a.maintenance_cycle}
            onClick={fillReference}>取得最新伺服器時間並帶入</button>
          <label className="unit-field">實際保養完成時間（台灣 UTC+8）<input type="datetime-local" step="1" required disabled={!usable}
            value={fields.serviced_at} onChange={e => update('serviced_at', e.target.value)}/></label>
          <label className="unit-field">備註（選填）<textarea maxLength={2000} disabled={!usable} value={fields.notes}
            onChange={e => update('notes', e.target.value)} rows={3}/></label>
          <label className="booking-confirm"><input type="checkbox" disabled={!usable} checked={confirmed}
            onChange={e => setConfirmed(e.target.checked)}/>我已確認保養實際完成，並確認輸入時間。</label>
          <button className="primary" disabled={!usable || !confirmed || !fields.serviced_at} type="submit">登記保養完成</button>
        </form>}
      </section>
  );
}

function UnitPanel({ unitId, session }) {
  const [cursors, setCursors] = useState([null]);
  const [fields, setFields] = useState({ serviced_at: '', notes: '' });
  const [confirmed, setConfirmed] = useState(false);
  const action = useAction();
  const assessment = useRead(unitId, signal => getRiskAssessment(unitId, { signal }));
  const cursor = cursors.at(-1);
  const history = useRead(JSON.stringify([unitId, cursor]), signal => listMaintenanceRecords(unitId, { cursor, signal }));
  const a = assessment.data;
  const allowed = hasRiskPermission(session, 'record');
  const [reference, setReference] = useState(null);
  const cycleKey = a ? JSON.stringify([a.unit_id, a.maintenance_cycle, a.maintenance_started_at, a.unit_status]) : null;
  const latestAccess = useRef(null);
  latestAccess.current = { allowed, cycleKey };
  // Losing write permission or changing cycle invalidates the previous draft.
  useEffect(() => {
    setFields({ serviced_at: '', notes: '' }); setConfirmed(false); setReference(null);
  }, [allowed, cycleKey]);
  const blocked = a && riskWriteBlocked('record:' + a.unit_id);
  const usable = Boolean(a && history.data && allowed && a.unit_status === 'maintenance' && !blocked && !action.busy);
  function reset() {
    setCursors([null]); setConfirmed(false); setReference(null); assessment.refresh(); history.refresh();
  }
  function fillReference() {
    if (!usable) return;
    setConfirmed(false);
    setReference(null);
    action.run(async () => {
      const fresh = await getRiskAssessment(unitId);
      return { value: maintenanceReferenceInput(a, fresh), asOf: fresh.as_of };
    }, result => {
      if (!latestAccess.current.allowed || latestAccess.current.cycleKey !== cycleKey) return '器材或權限已變動，請重新確認。';
      setFields(old => ({ ...old, serviced_at: result.value }));
      setReference(result.asOf);
      setConfirmed(false);
      return '已帶入最新伺服器時間作為參考；請確認實際保養已完成，再手動送出。';
    }, reset);
  }
  function submit(event) {
    event.preventDefault();
    if (!usable || !confirmed) return;
    action.run(() => addMaintenanceRecord(a, fields, session), row => {
      setFields({ serviced_at: '', notes: '' }); reset();
      return '後端已確認保養紀錄 #' + row.maintenance_id + '，器材仍須依原維護檢查流程解除維護。';
    }, reset);
  }
  function update(name, value) {
    setFields(old => ({ ...old, [name]: value })); setConfirmed(false);
  }
  return <>
    <a className="booking-link" href="#admin/risks/units">← 返回器材查詢</a>
    <div className="booking-heading"><h2>器材風險評估與保養紀錄</h2>
      <button className="booking-secondary" disabled={action.busy || assessment.loading || history.loading} onClick={reset}>重新查詢</button></div>
    <ReadStatus state={assessment}/><Feedback action={action}/>
    {a && <><AssessmentCard assessment={a}/>
      {hasRiskPermission(session, 'inventory') && <p><a href={'#admin/units/' + a.unit_id} className="booking-link">前往實體器材詳情與維護檢查</a></p>}
      <MaintenanceRecordEditor {...{ a, allowed, blocked, busy: action.busy, usable, reference,
        fields, confirmed, fillReference, update, setConfirmed, submit }}/>
    </>}
    <section className="booking-card"><h2>保養歷史</h2><ReadStatus state={history}/>
      {history.data && <>
        {!history.data.items.length && <p>此頁沒有保養紀錄。</p>}
        {history.data.items.map(row => <article key={row.maintenance_id} className="booking-item">
          <h3>保養 #{row.maintenance_id}</h3><dl className="booking-facts">
            <div><dt>實際完成時間</dt><dd>{time(row.serviced_at)}</dd></div>
            <div><dt>登記時間</dt><dd>{time(row.created_at)}</dd></div>
            <div><dt>執行人 ID（本地）</dt><dd>{row.performed_by}</dd></div>
          </dl>{row.notes !== null && <p className="risk-notes">{row.notes}</p>}</article>)}
        <Pager cursors={cursors} setCursors={setCursors} page={history.data} disabled={action.busy}/>
      </>}
    </section>
  </>;
}

function PoliciesPanel({ session }) {
  const state = useRead('equipment-policies', signal => listPolicies({ signal }));
  const [modelId, setModelId] = useState('');
  const [fields, setFields] = useState({ calendar_days: '', usage_days: '' });
  const [confirm, setConfirm] = useState(false);
  const action = useAction();
  const manage = hasRiskPermission(session, 'manage');
  const models = state.data ?? [];
  const selected = models.find(model => String(model.equipment_id) === modelId);
  const blocked = riskWriteBlocked('policy:' + modelId);
  const configured = models.filter(model => model.policy);

  function choose(value) {
    const policy = models.find(model => String(model.equipment_id) === value)?.policy;
    setModelId(value);
    setFields({ calendar_days: policy ? String(policy.calendar_days) : '', usage_days: policy ? String(policy.usage_days) : '' });
    setConfirm(false);
  }
  function update(name, value) {
    setFields(old => ({ ...old, [name]: value }));
    setConfirm(false);
  }
  function submit(event) {
    event.preventDefault();
    if (!manage || !selected || action.busy || blocked || !confirm) return;
    action.run(() => savePolicy(selected.equipment_id, fields, session), model => {
      state.refresh();
      setConfirm(false);
      return `已儲存「${model.name}」的保養門檻。`;
    }, () => { state.refresh(); setConfirm(false); });
  }
  return <>
    <div className="booking-heading"><h2>器材保養門檻</h2>
      <button className="booking-secondary" disabled={action.busy || state.loading} onClick={() => {
        setConfirm(false); state.refresh();
      }}>重新查詢</button></div>
    <ReadStatus state={state}/><Feedback action={action}/>
    {state.data && <>
      {manage && <section className="booking-card"><h2>設定或更新門檻</h2>
        {!models.length && <p className="booking-muted">請先新增器材型號。</p>}
        {blocked && !action.busy && <p className="booking-error" role="alert">此型號的寫入結果待核對，不要重送。</p>}
        <form onSubmit={submit}>
          <label className="unit-field">器材型號<select required disabled={!models.length || action.busy}
            value={selected ? modelId : ''} onChange={event => choose(event.target.value)}>
            <option value="">選擇器材型號</option>
            {models.map(model => <option key={model.equipment_id} value={model.equipment_id}>
              {model.name}（{model.category}）
            </option>)}
          </select></label>
          <fieldset className="unit-grid risk-policy-thresholds" disabled={!selected || action.busy}>
            <label className="unit-field">日曆天數門檻
              <small>上次保養後經過的完整 24 小時數。</small>
              <input type="number" min="1" max="36500" step="1" required
                value={fields.calendar_days} onChange={event => update('calendar_days', event.target.value)} />
            </label>
            <label className="unit-field">實際使用天數門檻
              <small>上次保養後實際借出的時間，每累計 24 小時計為 1 天。</small>
              <input type="number" min="1" max="36500" step="1" required
                value={fields.usage_days} onChange={event => update('usage_days', event.target.value)} />
            </label>
          </fieldset>
          <label className="booking-confirm"><input type="checkbox" checked={confirm} disabled={!selected || action.busy}
            onChange={event => setConfirm(event.target.checked)}/>確認此門檻適用於這個型號的所有實體器材。</label>
          <button type="submit" className="primary"
            disabled={!selected || action.busy || blocked || !confirm || !fields.calendar_days || !fields.usage_days}>儲存門檻</button>
        </form>
      </section>}
      <section className="booking-card"><h2>已設定門檻</h2>
        {!configured.length && <p>尚未設定任何器材門檻。</p>}
        {configured.map(model => <article className="booking-item" key={model.equipment_id}>
          <div className="risk-row"><h3>{model.name}（{model.category}）</h3>
            {manage && <button className="booking-secondary" disabled={action.busy}
              onClick={() => choose(String(model.equipment_id))}>載入至編輯表單</button>}
          </div>
          <dl className="booking-facts"><div><dt>日曆天數</dt><dd>{model.policy.calendar_days}</dd></div>
            <div><dt>使用天數</dt><dd>{model.policy.usage_days}</dd></div>
            <div><dt>最後更新</dt><dd>{time(model.policy.updated_at)}</dd></div></dl>
        </article>)}
      </section>
    </>}
  </>;
}

export default function RisksPage({ session, section, unitId, onRetry }) {
  const [summaryRevision, setSummaryRevision] = useState(0);
  if (!hasRiskPermission(session)) return <section className="my-bookings admin-bookings">
    <a className="booking-link" href="#admin">← 管理概覽</a><h1>風險管理</h1>
    <p role="status">{session?.status === 'loading' ? '正在確認登入權限…'
      : session?.status === 'anonymous' ? '請先登入管理帳號。'
        : session?.status === 'unavailable' ? '帳號驗證服務暫時無法使用。'
          : '目前帳號沒有風險查看權限。'}</p>
    <button className="booking-secondary" disabled={session?.status === 'loading'} onClick={onRetry}>重新確認登入狀態</button>
  </section>;
  const maintenance = section === 'units' || section === 'policies';
  const refreshSummary = () => setSummaryRevision(n => n + 1);
  const alerts = section === 'alerts' || section === 'unresolved';
  const tabs = <nav className="risk-tabs" aria-label="風險管理導覽">
    <a aria-current={alerts ? 'page' : undefined} href="#admin/risks">異常總覽</a>
    <a aria-current={section === 'inspection' ? 'page' : undefined} href="#admin/risks/inspection">損耗檢查</a>
    <a aria-current={maintenance ? 'page' : undefined} href="#admin/risks/units">保養提醒</a>
  </nav>;
  return <section className="my-bookings admin-bookings equipment-units risk-page" aria-label="風險管理">
    {section !== 'unresolved' && <header className="risk-hero">
      <p className="risk-kicker">序品 · CAMERA RENTALS / OPERATIONS</p>
      <h1>異常與保養風險管理</h1>
      <p>追蹤租借異常、器材損耗與保養提醒。</p>
    </header>}
    {alerts ? <AlertsPanel session={session} unresolved={section === 'unresolved'} tabs={tabs}/> : <>
      {unitId === null && <LatestAlertSummary key={summaryRevision}/>}
      {tabs}
    </>}
    {section === 'inspection' && (hasRiskPermission(session, 'inventory')
      ? unitId === null ? <UnitLookup session={session} inspection onRecorded={refreshSummary}/>
        : <UnitDetail key={unitId} unitId={unitId} identity={managementIdentity(session)} inspectionOnly/>
      : <p className="booking-card">查看器材與損耗檢查紀錄需要庫存查看權限。</p>)}
    {section === 'units' && <div className="risk-actions risk-maintenance-links">
      <a className="booking-secondary" href="#admin/risks/policies">器材保養門檻</a>
    </div>}
    {section === 'policies' && <PoliciesPanel session={session}/>}
    {section === 'units' && (unitId === null ? <>
      <AlertsPanel session={session} reminders onRefresh={refreshSummary}/>
      <UnitLookup session={session}/>
    </> : <UnitPanel key={unitId} unitId={unitId} session={session}/>)}
  </section>;
}
