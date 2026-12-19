import React, { useEffect, useRef, useState } from 'react';
import {
  UNIT_STATUSES, unitStatusLabel, listEquipmentUnits, getEquipmentUnit, listInspections,
  hasEquipmentPermission, statusChoices, mayRequestRelease, createEquipmentUnit, restockEquipment, restockBlocked,
  deleteEquipmentUnit, changeUnitStatus, createInspection, releaseEquipmentUnit, unitWriteBlocked, creationBlocked,
  equipmentUnitErrorMessage, formatTaipeiSeconds, retryInspection, canRetryInspection, inspectionRetryRequired,
} from '../api/equipmentUnitsApi.js';
import { requestJson } from '../api/apiClient.js';
import { PAGE_SIZE } from '../api/myBookingsApi.js';
import { formatTaipeiTime } from '../api/rentalApi.js';
import './my-bookings.css';
import './admin-bookings.css';
import './equipment-units.css';
import EquipmentCreateForm from './EquipmentCreateForm.jsx';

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
function ListingControls({ equipment, onUpdated }) {
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const lock = useRef(false);

  async function toggleListing() {
    if (!equipment || lock.current) return;
    lock.current = true;
    setBusy(true);
    setFeedback(null);
    try {
      const row = await requestJson(`/api/v1/equipment/${equipment.equipment_id}/listing`, {
        method: 'PATCH',
        body: { is_listed: !equipment.is_listed },
      });
      onUpdated(row);
      setFeedback({ text: row.is_listed ? '器材已上架。' : '器材已下架。' });
    } catch (error) {
      setFeedback({ error });
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  if (!equipment) return null;
  return <div>
    <p>顧客清單狀態：{equipment.is_listed ? '已上架' : '已下架'}</p>
    <button className="booking-secondary" type="button" disabled={busy} onClick={toggleListing}>
      {busy ? '更新中…' : equipment.is_listed ? '下架器材' : '重新上架'}
    </button>
    <Feedback value={feedback} />
  </div>;
}

function UnitList({ identity }) {
  const [filterId, setFilterId] = useState('');
  const [filterStatus, setFilterStatus] = useState('');
  const [params, setParams] = useState({ equipmentId: '', status: '' });
  const [state, setState] = useState({ loading: true });
  const [equipmentId, setEquipmentId] = useState('');
  const [assetTag, setAssetTag] = useState('');
  const [quantity, setQuantity] = useState('1');
  const [catalog, setCatalog] = useState([]);
  const [catalogError, setCatalogError] = useState(null);
  const [catalogVersion, setCatalogVersion] = useState(0);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const busyRef = useRef(false);
  const mounted = useMounted();
  const allowed = hasEquipmentPermission(identity, 'manage_equipment');
  const canView = hasEquipmentPermission(identity, 'view_products_inventory');
  const groups = new Map();
  for (const row of state.rows ?? []) {
    if (!groups.has(row.equipment_id)) groups.set(row.equipment_id, []);
    groups.get(row.equipment_id).push(row);
  }
  const models = new Map(catalog.map(item => [item.equipment_id, item]));
  const blocked = creationBlocked(assetTag) || restockBlocked(equipmentId);
  useEffect(() => {
    if (!canView) return;
    const controller = new AbortController();
    setCatalogError(null);
    requestJson('/api/v1/equipment/catalog', { signal: controller.signal })
      .then(items => { if (!controller.signal.aborted) setCatalog(items); })
      .catch(error => { if (!controller.signal.aborted) setCatalogError(error); });
    return () => controller.abort();
  }, [canView, catalogVersion]);
  useEffect(() => {
    const controller = new AbortController();
    listEquipmentUnits({ ...params, signal: controller.signal }).then(rows => {
      if (!controller.signal.aborted) setState({ rows });
    }).catch(error => {
      if (!controller.signal.aborted) setState({ error });
    });
    return () => controller.abort();
  }, [params]);
  function load(next) {
    setState({ loading: true });
    setParams(next);
  }
  async function removeUnit(row) {
    if (!allowed || busyRef.current || unitWriteBlocked(row.unit_id)) return;
    if (!window.confirm(`確定要刪除實體器材 ${row.asset_tag}？`)) return;
    busyRef.current = true;
    setBusy(true);
    setFeedback(null);
    try {
      await deleteEquipmentUnit(row, identity);
      if (!mounted.current) return;
      setState(current => current.rows ? { rows: current.rows.filter(unit => unit.unit_id !== row.unit_id) } : current);
      setFeedback({ text: `已刪除實體器材 ${row.asset_tag}。` });
    } catch (error) {
      if (!mounted.current) return;
      setFeedback({ error });
      if (error.uncertain || error.status === 404) load({ ...params });
    } finally {
      busyRef.current = false;
      if (mounted.current) setBusy(false);
    }
  }
  async function submit(event) {
    event.preventDefault();
    if (!allowed || blocked || busyRef.current || !state.rows) return;
    busyRef.current = true;
    setBusy(true);
    setFeedback(null);
    try {
      const rows = quantity === '1' && assetTag.trim()
        ? [await createEquipmentUnit({ equipment_id: equipmentId, asset_tag: assetTag }, identity)]
        : await restockEquipment(equipmentId, quantity, identity);
      if (!mounted.current) return;
      setFeedback({ text: `已補入 ${rows.length} 台器材。` });
      setAssetTag('');
      setQuantity('1');
      setFilterId(equipmentId);
      setFilterStatus('');
      load({ equipmentId, status: '' });
    } catch (error) {
      if (!mounted.current) return;
      setFeedback({ error });
      // Close write controls until GET confirms read access again.
      setState({});
    } finally {
      busyRef.current = false;
      if (mounted.current) setBusy(false);
    }
  }
  return <>
    <a className="booking-link" href="#admin">← 管理概覽</a>
    <div className="booking-heading"><h1>實體器材管理</h1>
      <button className="booking-secondary" disabled={state.loading || busy} onClick={() => { load({ ...params }); setCatalogVersion(value => value + 1); }}>重新整理</button>
    </div>
    {allowed ? <EquipmentCreateForm onCreated={row => {
      setEquipmentId(String(row.equipment_id));
      setCatalogVersion(value => value + 1);
      setFilterId(String(row.equipment_id));
      setFilterStatus('');
      load({ equipmentId: String(row.equipment_id), status: '' });
    }} />
      : <p className="booking-muted">新增租借器材需要「管理器材」權限。</p>}
    <p className="booking-muted">每筆為一件實體器材。可供分配不代表任意時段均可出租，實際占用由租借紀錄決定。</p>
    <form className="booking-card admin-filters" onSubmit={event => {
      event.preventDefault(); if (!busy) load({ equipmentId: filterId, status: filterStatus });
    }}>
      <label>器材型號 ID<input inputMode="numeric" value={filterId} onChange={e => setFilterId(e.target.value)} placeholder="留空查全部" /></label>
      <label>器材狀態<select value={filterStatus} onChange={e => setFilterStatus(e.target.value)}>
        <option value="">全部狀態</option>
        {UNIT_STATUSES.map(value => <option key={value} value={value}>{unitStatusLabel(value)}</option>)}
      </select></label>
      <button className="booking-secondary" type="submit" disabled={busy}>查詢</button>
      <button className="booking-secondary" type="button" disabled={busy} onClick={() => {
        setFilterId(''); setFilterStatus(''); load({ equipmentId: '', status: '' });
      }}>清除篩選</button>
    </form>
    {state.loading && <p role="status">正在查詢實體器材…</p>}
    <ErrorText error={state.error} />
    <Feedback value={feedback} />
    {state.rows && <>
      <p>符合條件：{state.rows.length} 件實體器材</p>
      {!state.rows.length && <p className="booking-card">沒有符合條件的器材。</p>}
      {[...groups].map(([id, rows]) => <details key={id} open className="booking-card equipment-unit-group">
        <summary>{models.get(id)?.name ?? `器材型號 #${id}`} · {rows.length} 台</summary>
        <div className="admin-table-wrap"><table className="admin-booking-table">
          <thead><tr><th scope="col">資產編號</th><th scope="col">狀態</th><th scope="col">維護開始（台灣時間）</th><th scope="col">操作</th></tr></thead>
          <tbody>{rows.map(row => <tr key={row.unit_id}>
            <td>{row.asset_tag}</td>
            <td><span className="booking-status">{unitStatusLabel(row.unit_status)}</span></td>
            <td>{row.unit_status === 'maintenance' ? formatTaipeiSeconds(row.maintenance_started_at) : '—'}</td>
            <td><div className="equipment-unit-actions">
              <a className="booking-link" href={`#admin/units/${row.unit_id}`}>詳情與檢查</a>
              {allowed && <button type="button" className="booking-secondary" disabled={busy || unitWriteBlocked(row.unit_id)}
                aria-label={`刪除 ${row.asset_tag}`} onClick={() => removeUnit(row)}>刪除</button>}
            </div></td>
          </tr>)}</tbody>
        </table></div>
      </details>)}
      <section className="booking-card">
        <h2>既有器材補庫存</h2>
        <p className="booking-muted">同一批器材共用型號，每台的資產編號由系統分別產生。</p>
        <PermissionNotice identity={identity} allowed={allowed} />
        <ErrorText error={catalogError} />
        {blocked && <p className="booking-error" role="alert">有處理中或結果不明的補庫存請求，請先查詢核對。</p>}
        <form className="admin-filters unit-form" onSubmit={submit}>
          <label>器材型號<select required value={equipmentId} disabled={!allowed || busy}
            onChange={e => setEquipmentId(e.target.value)}>
            <option value="">選擇器材</option>
            {catalog.map(item => <option key={item.equipment_id} value={item.equipment_id}>
              {item.name}（{item.category}，#{item.equipment_id}{item.is_listed ? '' : '，未上架'}）
            </option>)}
          </select></label>
          <label>補庫存台數<input type="number" min={1} max={100} step={1} required value={quantity}
            disabled={!allowed || busy} onChange={e => { setQuantity(e.target.value); setAssetTag(''); }} /></label>
          {quantity === '1' && <label>資產編號<input maxLength={100} value={assetTag} placeholder="留空自動產生"
            disabled={!allowed || busy} onChange={e => setAssetTag(e.target.value)} /></label>}
          <button className="booking-secondary" type="submit" disabled={!allowed || busy || blocked || !equipmentId || Boolean(catalogError)}>{busy ? '新增中…' : '補庫存'}</button>
        </form>
        {allowed && <ListingControls key={equipmentId}
          equipment={catalog.find(row => String(row.equipment_id) === equipmentId)}
          onUpdated={item => setCatalog(rows => rows.map(row => row.equipment_id === item.equipment_id ? item : row))} />}

      </section>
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
function UnitDetail({ unitId, identity }) {
  const [params, setParams] = useState({ offset: 0, revision: 0 });
  const [state, setState] = useState({ loading: true });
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
      if (!controller.signal.aborted) setState({ unit, history });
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
  return <>
    <a className="booking-link" href="#admin/units">← 返回實體器材管理</a>
    <div className="booking-heading"><h1>器材詳情與維護檢查</h1>
      <button className="booking-secondary" disabled={busy || state.loading} onClick={() => load()}>重新查詢</button>
    </div>
    {state.loading && <p role="status">正在查詢器材及檢查紀錄…</p>}
    <ErrorText error={state.error} />
    <Feedback value={feedback} />
    {unit && <>
      <section className="booking-card">
        <h2>{unit.asset_tag}</h2>
        <dl className="booking-facts">
          <div><dt>實體器材 ID</dt><dd>{unit.unit_id}</dd></div>
          <div><dt>器材型號 ID</dt><dd>{unit.equipment_id}</dd></div>
          <div><dt>目前狀態</dt><dd><span className="booking-status">{unitStatusLabel(unit.unit_status)}</span></dd></div>
          <div><dt>維護週期</dt><dd>{unit.maintenance_cycle ?? '未提供'}</dd></div>
          <div><dt>本次維護開始（UTC+8）</dt><dd>{unit.maintenance_started_at === null && unit.unit_status !== 'maintenance' ? '目前無維護' : formatTaipeiSeconds(unit.maintenance_started_at)}</dd></div>
        </dl>
        <p className="booking-muted">目前 API 未提供器材的維護開始時間或當前維護週期。檢查週期是否合法由後端最終判斷。</p>
      </section>
      <PermissionNotice identity={identity} allowed={allowed} />
      {retryRequired && <InspectionRetryNotice retryable={retryable} onRetry={e => submit(e, 'retry')} />}
      {blocked && !retryRequired && <p className="booking-error" role="alert">此器材有處理中或結果不明的寫入，請重新查詢核對，不要重送。</p>}
      <section className="booking-card">
        <h2>變更實體器材狀態</h2>
        {unit.unit_status === 'retired' ? <p>已退役，不可重新啟用。</p> : <form onSubmit={e => submit(e, 'status')}>
          <label className="unit-field">目標狀態<select value={target} disabled={!usable} onChange={e => {
            setTarget(e.target.value); setStatusConfirm(false);
          }}>
            <option value="">請選擇</option>
            {statusChoices(unit.unit_status).map(value => <option key={value} value={value}>{unitStatusLabel(value)}</option>)}
          </select></label>
          {target === 'retired' && <p className="booking-error">退役為不可逆操作，器材不能再次啟用。</p>}
          {unit.unit_status === 'maintenance' && <p className="booking-muted">維護轉為可供分配必須使用下方恢復出租流程，不可直接變更狀態。</p>}
          <label className="booking-confirm"><input type="checkbox" checked={statusConfirm} disabled={!usable || !target} onChange={e => setStatusConfirm(e.target.checked)} />
            我已確認要變更此器材狀態。</label>
          <button className={target === 'retired' ? 'booking-danger' : 'booking-secondary'} disabled={!usable || !target || !statusConfirm} type="submit">確認變更</button>
        </form>}
      </section>
      {unit.unit_status === 'maintenance' && <>
        <section className="booking-card">
          <h2>建立維護檢查</h2>
          <p className="booking-muted">檢查人、檢查時間及本次週期由後端填寫。可選填對應已歸還的租借 ID。</p>
          <form onSubmit={e => submit(e, 'inspection')}>
            <div className="unit-grid">
              <label className="unit-field">檢查結果<select value={fields.inspection_result} disabled={!usable} onChange={e => {
                const value = e.target.value;
                setFields(old => ({ ...old, inspection_result: value, damage_level: value === 'passed' && Number(old.damage_level) > 1 ? '' : old.damage_level }));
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
            <button className="booking-secondary" type="submit" disabled={!usable || !fields.inspection_result || fields.damage_level === ''}>儲存檢查結果</button>
          </form>
        </section>
        <section className="booking-card">
          <h2>恢復出租</h2>
          {params.offset !== 0 ? <p>請返回最新檢查頁面確認結果。</p>
            : !releaseCandidate ? <p>尚未取得有效週期且通過的最新檢查紀錄，不能提出恢復出租。</p>
              : <p>最新檢查通過。是否屬於本次維護週期、是否有未歸還租借等條件，仍需後端驗證。</p>}
          <form onSubmit={e => submit(e, 'release')}>
            <label className="booking-confirm"><input type="checkbox" checked={releaseConfirm} disabled={!usable || !releaseCandidate} onChange={e => setReleaseConfirm(e.target.checked)} />
              我已確認器材符合恢復出租條件，並交由後端驗證。</label>
            <button className="booking-secondary" type="submit" disabled={!usable || !releaseCandidate || !releaseConfirm}>確認恢復出租</button>
          </form>
        </section>
      </>}
      <section className="booking-card">
        <h2>檢查歷史</h2>
        <p className="booking-muted">依時間由新到舊排列，包含舊維護週期；不能選取舊紀錄替代最新檢查。</p>
        {!state.history.length && <p>此頁沒有檢查紀錄。</p>}
        {state.history.map((row, index) => <article className="booking-item" key={row.inspection_id}>
          <h3>檢查 #{row.inspection_id} {params.offset === 0 && index === 0 && <span className="booking-status">最新</span>}</h3>
          <dl className="booking-facts">
            <div><dt>檢查結果</dt><dd>{row.inspection_result === 'passed' ? '通過' : '未通過'}</dd></div>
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
          <button className="booking-secondary" disabled={busy || !params.offset} onClick={() => load(Math.max(0, params.offset - PAGE_SIZE))}>上一頁</button>
          <span>第 {Math.floor(params.offset / PAGE_SIZE) + 1} 頁</span>
          <button className="booking-secondary" disabled={busy || state.history.length < PAGE_SIZE} onClick={() => load(params.offset + PAGE_SIZE)}>下一頁</button>
        </nav>
      </section>
    </>}
  </>;
}

export default function EquipmentUnitsPage({ unitId, identity = null }) {
  return <section className="my-bookings admin-bookings equipment-units" aria-label="實體器材管理">
    <p className="booking-muted">管理作業 · 所有時間以台灣時間（UTC+8）顯示</p>
    {unitId === null ? <UnitList identity={identity} /> : <UnitDetail unitId={unitId} identity={identity} />}
  </section>;
}
