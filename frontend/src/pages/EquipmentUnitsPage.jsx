import React, { useEffect, useRef, useState } from 'react';
import {
  UNIT_STATUSES, unitStatusLabel, unitStatusTone, listEquipmentUnits, getEquipmentUnit, listInspections,
  hasEquipmentPermission, statusChoices, mayRequestRelease, createEquipmentUnit, restockEquipment, restockBlocked,
  deleteEquipmentUnit, changeUnitStatus, createInspection, releaseEquipmentUnit, unitWriteBlocked, creationBlocked,
  equipmentUnitErrorMessage, formatTaipeiSeconds, retryInspection, canRetryInspection, inspectionRetryRequired,
} from '../api/equipmentUnitsApi.js';
import { requestJson } from '../api/apiClient.js';
import EquipmentCreateForm from './EquipmentCreateForm.jsx';
import { PAGE_SIZE } from '../api/myBookingsApi.js';
import { formatTaipeiTime } from '../api/rentalApi.js';
import './my-bookings.css';
import './admin-bookings.css';
import './equipment-units.css';

function ErrorText({ error }) {
  return error ? <p className="booking-error" role="alert">{equipmentUnitErrorMessage(error)}</p> : null;
}
function Feedback({ value }) {
  return value ? <p className={value.error ? 'booking-error' : 'booking-card'} role={value.error ? 'alert' : 'status'}>
    {value.error ? equipmentUnitErrorMessage(value.error) : value.text}
  </p> : null;
}
function useMounted() {
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  return mounted;
}
function PermissionNotice({ identity, allowed }) {
  return allowed ? null : <p className="booking-muted">{identity
    ? '目前帳號沒有此操作的權限。' : '尚未取得可信的帳號權限資訊，寫入操作暫不開放。'}</p>;
}
function RestockForm({ id, busy, onRestock }) {
  const [quantity, setQuantity] = useState('1');
  const [assetTag, setAssetTag] = useState('');
  const blocked = restockBlocked(id) || creationBlocked(assetTag);

  async function submit(event) {
    event.preventDefault();
    if (blocked) return;
    if (await onRestock(id, quantity, assetTag)) {
      setQuantity('1');
      setAssetTag('');
    }
  }

  return <details className="equipment-restock">
    <summary className="booking-secondary">補庫存</summary>
    {blocked && <p className="booking-error" role="alert">有結果不明的補庫存請求，請先核對庫存。</p>}
    <form className="admin-filters unit-form" onSubmit={submit}>
      <label>台數<input type="number" min={1} max={100} step={1} required value={quantity}
        disabled={busy} onChange={event => { setQuantity(event.target.value); setAssetTag(''); }} /></label>
      {quantity === '1' && <label>資產編號<input maxLength={100} value={assetTag}
        placeholder="留空自動產生" disabled={busy} onChange={event => setAssetTag(event.target.value)} /></label>}
      <button className="booking-secondary" type="submit" disabled={busy || blocked}>確認補庫存</button>
    </form>
  </details>;
}

function UnitList({ identity }) {
  const [filterId, setFilterId] = useState('');
  const [filterStatus, setFilterStatus] = useState('');
  const [params, setParams] = useState({ equipmentId: '', status: '' });
  const [state, setState] = useState({ loading: true });
  const [unitsVersion, setUnitsVersion] = useState(0);
  const [catalog, setCatalog] = useState({ loading: true });
  const [catalogVersion, setCatalogVersion] = useState(0);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const busyRef = useRef(false);
  const mounted = useMounted();
  const allowed = hasEquipmentPermission(identity, 'manage_equipment');
  const canView = hasEquipmentPermission(identity, 'view_products_inventory');
  const models = new Map((catalog.rows ?? []).map(item => [item.equipment_id, item]));
  const groups = new Map([...models.keys()].map(id => [id, []]));
  for (const row of state.rows ?? []) {
    if (!groups.has(row.equipment_id)) groups.set(row.equipment_id, []);
    groups.get(row.equipment_id).push(row);
  }
  const visibleGroups = [...groups]
    .filter(([id]) => !params.equipmentId || String(id) === params.equipmentId)
    .map(([id, units]) => ({
      id,
      units,
      shownUnits: params.status ? units.filter(row => row.unit_status === params.status) : units,
    }))
    .filter(group => !params.status || group.shownUnits.length > 0);

  useEffect(() => {
    if (!canView) return;
    const controller = new AbortController();
    requestJson('/api/v1/equipment/catalog', { signal: controller.signal })
      .then(rows => { if (!controller.signal.aborted) setCatalog({ rows }); })
      .catch(error => { if (!controller.signal.aborted) setCatalog({ error }); });
    return () => controller.abort();
  }, [canView, catalogVersion]);
  useEffect(() => {
    const controller = new AbortController();
    listEquipmentUnits({ signal: controller.signal }).then(rows => {
      if (!controller.signal.aborted) setState({ rows });
    }).catch(error => {
      if (!controller.signal.aborted) setState({ error });
    });
    return () => controller.abort();
  }, [unitsVersion]);

  function refreshCatalog() {
    setCatalog(current => ({ rows: current.rows, loading: true }));
    setCatalogVersion(value => value + 1);
  }
  function refreshUnits() {
    setState({ loading: true });
    setUnitsVersion(value => value + 1);
  }
  async function updateGroup(id, operation) {
    if (!allowed || catalog.loading || busyRef.current || !state.rows) return false;
    busyRef.current = true;
    setBusy(true);
    setFeedback(null);
    try {
      const text = await operation();
      if (mounted.current) setFeedback({ id, text });
      return true;
    } catch (error) {
      if (mounted.current) {
        setFeedback({ id, error });
        if (error.uncertain || error.status === 404) {
          refreshUnits();
          refreshCatalog();
        }
      }
      return false;
    } finally {
      busyRef.current = false;
      if (mounted.current) setBusy(false);
    }
  }
  function removeUnit(row) {
    if (!allowed || busyRef.current || unitWriteBlocked(row.unit_id)) return;
    if (!window.confirm(`確定要刪除實體器材 ${row.asset_tag}？刪除最後一台時，該型號會自動下架。`)) return;
    void updateGroup(row.equipment_id, async () => {
      await deleteEquipmentUnit(row, identity);
      if (mounted.current) {
        setState(current => ({ rows: current.rows.filter(unit => unit.unit_id !== row.unit_id) }));
        refreshCatalog();
      }
      return `已刪除實體器材 ${row.asset_tag}。`;
    });
  }

  function restock(id, quantity, assetTag) {
    return updateGroup(id, async () => {
      const rows = quantity === '1' && assetTag.trim()
        ? [await createEquipmentUnit({ equipment_id: id, asset_tag: assetTag }, identity)]
        : await restockEquipment(id, quantity, identity);
      if (mounted.current) setState(current => ({ rows: [...current.rows, ...rows] }));
      return `已補入 ${rows.length} 台器材。`;
    });
  }

  function toggleListing(model) {
    void updateGroup(model.equipment_id, async () => {
      const row = await requestJson(`/api/v1/equipment/${model.equipment_id}/listing`, {
        method: 'PATCH',
        body: { is_listed: !model.is_listed },
      });
      if (mounted.current) setCatalog(current => ({
        rows: current.rows.map(item => item.equipment_id === row.equipment_id ? row : item),
      }));
      return row.is_listed ? '器材已上架。' : '器材已下架。';
    });
  }
  return <>
    <div className="booking-heading"><h1>實體器材管理</h1>
      <div className="booking-heading-actions">
        <a className="booking-secondary booking-back" href="#admin">← 回到管理概覽</a>
        <button className="booking-secondary" disabled={state.loading || busy} onClick={() => { refreshUnits(); refreshCatalog(); }}>重新整理</button>
        {allowed && <a className="primary" href="#admin/units/new">新增器材</a>}
      </div>
    </div>
    <p className="booking-muted">每筆為一件實體器材。可供分配不代表任意時段均可出租，實際占用由租借紀錄決定。</p>
    <form className="booking-card admin-filters" onSubmit={event => {
      event.preventDefault(); if (!busy) setParams({ equipmentId: filterId, status: filterStatus });
    }}>
      <label>器材型號<select value={filterId} onChange={event => setFilterId(event.target.value)}>
        <option value="">全部型號</option>
        {[...groups.keys()].map(id => <option key={id} value={id}>{models.get(id)?.name ?? `器材型號 #${id}`}</option>)}
      </select></label>
      <label>器材狀態<select value={filterStatus} onChange={e => setFilterStatus(e.target.value)}>
        <option value="">全部狀態</option>
        {UNIT_STATUSES.map(value => <option key={value} value={value}>{unitStatusLabel(value)}</option>)}
      </select></label>
      <button className="booking-secondary" type="submit" disabled={busy}>查詢</button>
      <button className="booking-secondary" type="button" disabled={busy} onClick={() => {
        setFilterId(''); setFilterStatus(''); setParams({ equipmentId: '', status: '' });
      }}>清除篩選</button>
    </form>
    {(state.loading || (canView && catalog.loading)) && <p role="status">正在查詢器材資料…</p>}
    <ErrorText error={state.error} />
    <ErrorText error={catalog.error} />
    {feedback && !visibleGroups.some(group => group.id === feedback.id) && <Feedback value={feedback} />}
    {state.rows && <>
      {!visibleGroups.length && (!canView || !catalog.loading) && <p className="booking-card">沒有符合條件的器材。</p>}
      {visibleGroups.map(({ id, units, shownUnits }) => {
        const model = models.get(id);
        const available = units.filter(unit => unit.unit_status === 'available').length;
        const writeDisabled = busy || catalog.loading;
        return <section key={id} className="booking-card equipment-model-group">
          <div className="equipment-model-header">
            <div>
              <h2>{model?.name ?? `器材型號 #${id}`}</h2>
              <div className="equipment-unit-actions">
                <span>可供分配 <strong>{available}</strong>／{units.length} 台</span>
                <span className={`booking-status equipment-listing-status ${model ? (model.is_listed ? 'is-listed' : 'is-unlisted') : ''}`}>
                  {model ? (model.is_listed ? '已上架' : '已下架') : '上架狀態未取得'}
                </span>
              </div>
            </div>
          </div>
          {allowed && model && <div className="equipment-model-controls">
            <button className="booking-secondary" type="button" disabled={writeDisabled}
              onClick={() => toggleListing(model)}>{model.is_listed ? '下架' : '上架'}</button>
            <RestockForm id={id} busy={writeDisabled} onRestock={restock} />
          </div>}
          {feedback?.id === id && <Feedback value={feedback} />}
          {shownUnits.length ? <details open className="equipment-unit-group">
            <summary>實體器材 · {shownUnits.length} 台</summary>
            <div className="admin-table-wrap"><table className="admin-booking-table">
              <thead><tr><th scope="col">資產編號</th><th scope="col">狀態</th><th scope="col">維護開始（台灣時間）</th><th scope="col">操作</th></tr></thead>
              <tbody>{shownUnits.map(row => <tr key={row.unit_id}>
                <td>{row.asset_tag}</td>
                <td><span className={`booking-status status-${unitStatusTone(row.unit_status)}`}>{unitStatusLabel(row.unit_status)}</span></td>
                <td>{row.unit_status === 'maintenance' ? formatTaipeiSeconds(row.maintenance_started_at) : '—'}</td>
                <td><div className="equipment-unit-actions">
                  <a className="booking-link" href={`#admin/units/${row.unit_id}`}>詳情與檢查</a>
                  {allowed && <button type="button" className="booking-secondary" disabled={writeDisabled || unitWriteBlocked(row.unit_id)}
                    aria-label={`刪除 ${row.asset_tag}`} onClick={() => removeUnit(row)}>刪除</button>}
                </div></td>
              </tr>)}</tbody>
            </table></div>
          </details> : <p className="booking-muted">目前沒有實體器材。</p>}
        </section>;
      })}
    </>}
  </>;
}

export function InspectionRetryNotice({ retryable, onRetry }) {
  return <section className="booking-card">
    <p className="booking-error" role="alert">原檢查尚待確認。其他器材寫入暫停；只可重送原內容及識別碼。</p>
    <button type="button" className="booking-secondary" disabled={!retryable} onClick={onRetry}>安全重送原檢查</button>
    {!retryable && <p>若已重新載入網頁、切換帳號或請求識別碼衝突，請由原操作者核對檢查歷史及維護週期；不要建立新的重複檢查。</p>}
  </section>;
}

const initialInspection = { inspection_result: '', damage_level: '', rental_id: '', notes: '', usage_days_since_service: '' };
// State and guarded writes for one unit, shared by this page and the risk workspace.
export function useUnitDetail(unitId, identity, onRecorded) {
  const [params, setParams] = useState({ offset: 0, revision: 0 });
  const [state, setState] = useState({ loading: true });
  const [recent, setRecent] = useState([]);
  const [feedback, setFeedback] = useState(null);
  const [busy, setBusy] = useState(false);
  const [target, setTarget] = useState('');
  const [statusConfirm, setStatusConfirm] = useState(false);
  const [releaseConfirm, setReleaseConfirm] = useState(false);
  const [fields, setFields] = useState(initialInspection);
  const mounted = useMounted();
  const busyRef = useRef(false);
  const allowed = hasEquipmentPermission(identity, 'update_equipment');

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      getEquipmentUnit(unitId, { signal: controller.signal }),
      listInspections(unitId, { offset: params.offset, signal: controller.signal }),
    ]).then(([unit, history]) => {
      if (controller.signal.aborted) return;
      if (params.offset === 0) setRecent(history);
      setState({ unit, history });
    }).catch(error => {
      if (!controller.signal.aborted) {
        setState({ error });
        controller.abort();
      }
    });
    return () => controller.abort();
  }, [unitId, params]);

  const unit = state.unit;
  const latest = params.offset === 0 ? state.history?.[0] : null;
  const blocked = Boolean(unit && unitWriteBlocked(unit.unit_id));
  const usable = allowed && !busy && !blocked;
  const retryRequired = Boolean(unit && inspectionRetryRequired(unit.unit_id));
  const retryable = allowed && !busy && unit && canRetryInspection(unit.unit_id, identity);
  const releaseCandidate = mayRequestRelease(unit, latest);
  function load(offset = 0, preserveFeedback = false) {
    setTarget(''); setStatusConfirm(false); setReleaseConfirm(false);
    if (!preserveFeedback) setFeedback(null);
    setState({ loading: true });
    setParams(old => ({ offset, revision: old.revision + 1 }));
  }
  async function submit(event, action) {
    event.preventDefault();
    if (!unit || busyRef.current || (action === 'retry' ? !retryable : !usable)) return;
    if (action === 'status' && (!statusConfirm || !statusChoices(unit.unit_status).includes(target))) return;
    if (action === 'release' && (!releaseConfirm || !releaseCandidate)) return;
    busyRef.current = true;
    setBusy(true); setFeedback(null); setStatusConfirm(false); setReleaseConfirm(false);
    try {
      let message;
      if (action === 'status') {
        await changeUnitStatus(unit, target, identity);
        message = '後端確認狀態已更新。';
      } else if (action === 'inspection') {
        await createInspection(unit, fields, identity);
        message = '後端確認檢查已記錄；檢查通過不代表已恢復出租。';
      } else if (action === 'retry') {
        await retryInspection(unitId, identity);
        message = '後端已確認原檢查紀錄；請核對最新週期及歷史後再操作。';
      } else if (action === 'release') {
        await releaseEquipmentUnit(unit, latest, identity);
        message = '後端確認已恢復可供分配，實際可租仍須依時段檢查。';
      } else return;
      if (!mounted.current) return;
      setFeedback({ text: message });
      setFields(initialInspection);
      load(0, true);
      onRecorded?.();
    } catch (error) {
      if (!mounted.current) return;
      setFeedback({ error });
      if (!inspectionRetryRequired(unit.unit_id)) setState({});
    } finally {
      busyRef.current = false;
      if (mounted.current) setBusy(false);
    }
  }
  function updateField(name, value) {
    setFields(old => ({ ...old, [name]: value }));
  }
  return { state, unit, recent, params, feedback, busy, target, setTarget, statusConfirm, setStatusConfirm,
    releaseConfirm, setReleaseConfirm, fields, setFields, updateField, allowed, blocked, usable,
    retryRequired, retryable, releaseCandidate, load, submit };
}

export function UnitNotices({ detail: d, identity }) {
  return <>
    <PermissionNotice identity={identity} allowed={d.allowed} />
    {d.retryRequired && <InspectionRetryNotice retryable={d.retryable} onRetry={e => d.submit(e, 'retry')} />}
    {d.blocked && !d.retryRequired && <p className="booking-error" role="alert">此器材有處理中或結果不明的寫入，請重新查詢核對，不要重送。</p>}
  </>;
}

export function UnitStatusMessages({ detail: d }) {
  return <>
    {d.state.loading && <p role="status">正在查詢器材及檢查紀錄…</p>}
    <ErrorText error={d.state.error} />
    <Feedback value={d.feedback} />
  </>;
}

export function StartMaintenanceForm({ detail: d }) {
  return <form onSubmit={e => d.submit(e, 'status')}>
    <label className="booking-confirm"><input type="checkbox" checked={d.statusConfirm} disabled={!d.usable} onChange={e => {
      d.setTarget(e.target.checked ? 'maintenance' : ''); d.setStatusConfirm(e.target.checked);
    }} />我要把這台器材改為維護中，維護期間不能出租。</label>
    <button className="booking-secondary" disabled={!d.usable || !d.statusConfirm} type="submit">開始維護</button>
  </form>;
}

function StatusForm({ detail: d }) {
  const { unit, target, usable } = d;
  return <section className="booking-card">
    <h2>變更實體器材狀態</h2>
    {unit.unit_status === 'retired' ? <p>已退役，不可重新啟用。</p> : <form onSubmit={e => d.submit(e, 'status')}>
      <label className="unit-field">目標狀態<select value={target} disabled={!usable} onChange={e => {
        d.setTarget(e.target.value); d.setStatusConfirm(false);
      }}>
        <option value="">請選擇</option>
        {statusChoices(unit.unit_status).map(value => <option key={value} value={value}>{unitStatusLabel(value)}</option>)}
      </select></label>
      {target === 'retired' && <p className="booking-error">退役為不可逆操作，器材不能再次啟用。</p>}
      {unit.unit_status === 'maintenance' && <p className="booking-muted">維護轉為可供分配必須使用下方恢復出租流程，不可直接變更狀態。</p>}
      <label className="booking-confirm"><input type="checkbox" checked={d.statusConfirm} disabled={!usable || !target} onChange={e => d.setStatusConfirm(e.target.checked)} />
        我已確認要變更此器材狀態。</label>
      <button className={target === 'retired' ? 'booking-danger' : 'booking-secondary'} disabled={!usable || !target || !d.statusConfirm} type="submit">確認變更</button>
    </form>}
  </section>;
}

export function InspectionForm({ detail: d, title = '建立維護檢查', primary = false }) {
  const { fields, usable, updateField } = d;
  return <section className="booking-card">
    <h2>{title}</h2>
    <form onSubmit={e => d.submit(e, 'inspection')}>
      <div className="unit-grid">
        <label className="unit-field">檢查結果<select value={fields.inspection_result} disabled={!usable} onChange={e => {
          const value = e.target.value;
          d.setFields(old => ({ ...old, inspection_result: value, damage_level: value === 'passed' && Number(old.damage_level) > 1 ? '' : old.damage_level }));
        }}><option value="">請選擇</option><option value="passed">通過</option><option value="failed">未通過</option></select></label>
        <label className="unit-field">損壞程度<select value={fields.damage_level} disabled={!usable} onChange={e => updateField('damage_level', e.target.value)}>
          <option value="">請選擇</option><option value="0">0 — 無損壞</option><option value="1">1 — 輕微</option>
          <option value="2" disabled={fields.inspection_result === 'passed'}>2 — 中度</option>
          <option value="3" disabled={fields.inspection_result === 'passed'}>3 — 嚴重</option>
        </select></label>
        <label className="unit-field">租借 ID（選填）<input inputMode="numeric" value={fields.rental_id} disabled={!usable} onChange={e => updateField('rental_id', e.target.value)} /></label>
        <label className="unit-field">上次保養後使用天數（選填）<input inputMode="numeric" value={fields.usage_days_since_service} disabled={!usable} onChange={e => updateField('usage_days_since_service', e.target.value)} /></label>
      </div>
      <label className="unit-field">備註（選填）<textarea maxLength={2000} rows={3} value={fields.notes} disabled={!usable} onChange={e => updateField('notes', e.target.value)} /></label>
      <button className={primary ? 'primary' : 'booking-secondary'} type="submit" disabled={!usable || !fields.inspection_result || fields.damage_level === ''}>儲存檢查結果</button>
    </form>
  </section>;
}

export function ReleaseForm({ detail: d, title = '恢復出租', primary = false }) {
  const { params, releaseCandidate, usable } = d;
  return <section className="booking-card">
    <h2>{title}</h2>
    {params.offset !== 0 ? <p>請返回最新檢查頁面確認結果。</p>
      : !releaseCandidate ? <p>尚未取得有效週期且通過的最新檢查紀錄，不能提出恢復出租。</p>
        : <p>最新檢查通過。</p>}
    <form onSubmit={e => d.submit(e, 'release')}>
      <label className="booking-confirm"><input type="checkbox" checked={d.releaseConfirm} disabled={!usable || !releaseCandidate} onChange={e => d.setReleaseConfirm(e.target.checked)} />
        我已確認器材符合恢復出租條件，並交由後端驗證。</label>
      <button className={primary ? 'primary' : 'booking-secondary'} type="submit" disabled={!usable || !releaseCandidate || !d.releaseConfirm}>確認恢復出租</button>
    </form>
  </section>;
}

export function InspectionHistory({ detail: d }) {
  const { state, params, busy } = d;
  return <section className="booking-card">
    <h2>檢查歷史</h2>
    {!state.history.length && <p>此頁沒有檢查紀錄。</p>}
    {state.history.map((row, index) => <article className="booking-item" key={row.inspection_id}>
      <h3>檢查 #{row.inspection_id} {params.offset === 0 && index === 0 && <span className="booking-status">最新</span>}</h3>
      <dl className="booking-facts">
        <div><dt>檢查結果</dt><dd><span className={`booking-status status-${row.inspection_result === 'passed' ? 'positive' : 'negative'}`}>
          {row.inspection_result === 'passed' ? '通過' : '未通過'}</span></dd></div>
        <div><dt>損壞程度</dt><dd>{row.damage_level}</dd></div>
        <div><dt>維護週期</dt><dd>{row.maintenance_cycle ?? '未提供'}</dd></div>
        <div><dt>檢查時間</dt><dd>{formatTaipeiTime(row.inspected_at)}</dd></div>
        <div><dt>檢查人 ID</dt><dd>{row.inspector_id}</dd></div>
        <div><dt>租借 ID</dt><dd>{row.rental_id ?? '未提供'}</dd></div>
        <div><dt>保養後使用天數</dt><dd>{row.usage_days_since_service ?? '未提供'}</dd></div>
      </dl>
      {row.notes && <p className="unit-notes">{row.notes}</p>}
    </article>)}
    <nav className="booking-actions" aria-label="檢查歷史分頁">
      <button className="booking-secondary" disabled={busy || !params.offset} onClick={() => d.load(Math.max(0, params.offset - PAGE_SIZE))}>上一頁</button>
      <span>第 {Math.floor(params.offset / PAGE_SIZE) + 1} 頁</span>
      <button className="booking-secondary" disabled={busy || state.history.length < PAGE_SIZE} onClick={() => d.load(params.offset + PAGE_SIZE)}>下一頁</button>
    </nav>
  </section>;
}

function UnitDetail({ unitId, identity }) {
  const d = useUnitDetail(unitId, identity);
  const unit = d.unit;
  return <>
    <div className="booking-heading"><h1>器材詳情與維護檢查</h1>
      <div className="booking-heading-actions">
        <a className="booking-secondary booking-back" href="#admin/units">← 返回實體器材管理</a>
        <button className="booking-secondary" disabled={d.busy || d.state.loading} onClick={() => d.load()}>重新查詢</button>
      </div>
    </div>
    <UnitStatusMessages detail={d} />
    {unit && <>
      <section className="booking-card">
        <h2>{unit.asset_tag}</h2>
        <dl className="booking-facts">
          <div><dt>實體器材 ID</dt><dd>{unit.unit_id}</dd></div>
          <div><dt>器材型號 ID</dt><dd>{unit.equipment_id}</dd></div>
          <div><dt>目前狀態</dt><dd><span className={`booking-status status-${unitStatusTone(unit.unit_status)}`}>{unitStatusLabel(unit.unit_status)}</span></dd></div>
          <div><dt>維護週期</dt><dd>{unit.maintenance_cycle ?? '未提供'}</dd></div>
          <div><dt>本次維護開始（UTC+8）</dt><dd>{unit.maintenance_started_at === null && unit.unit_status !== 'maintenance' ? '目前無維護' : formatTaipeiSeconds(unit.maintenance_started_at)}</dd></div>
        </dl>
        <p className="booking-muted">目前 API 未提供器材的維護開始時間或當前維護週期。檢查週期是否合法由後端最終判斷。</p>
      </section>
      <UnitNotices detail={d} identity={identity} />
      <StatusForm detail={d} />
      {unit.unit_status === 'maintenance' && <>
        <InspectionForm detail={d} />
        <ReleaseForm detail={d} />
      </>}
      <InspectionHistory detail={d} />
    </>}
  </>;
}

function CreateEquipment({ identity }) {
  const allowed = hasEquipmentPermission(identity, 'manage_equipment');
  return <>
    <div className="booking-heading"><h1>新增器材</h1>
      <div className="booking-heading-actions">
        <a className="booking-secondary booking-back" href="#admin/units">← 返回實體器材管理</a>
      </div>
    </div>
    <PermissionNotice identity={identity} allowed={allowed} />
    {allowed && <EquipmentCreateForm onCancel={() => { window.location.hash = '#admin/units'; }} />}
  </>;
}

export default function EquipmentUnitsPage({ unitId, identity = null }) {
  return <section className="my-bookings admin-bookings equipment-units" aria-label="實體器材管理">
    <p className="booking-muted">管理作業 · 所有時間以台灣時間（UTC+8）顯示</p>
    {unitId === null ? <UnitList identity={identity} />
      : unitId === 'new' ? <CreateEquipment identity={identity} />
      : <UnitDetail unitId={unitId} identity={identity} />}
  </section>;
}
