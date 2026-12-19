import React, { useMemo, useRef } from 'react';
import { hasEquipmentPermission } from '../api/equipmentUnitsApi.js';
import EquipmentCreateForm from './EquipmentCreateForm.jsx';
import { EquipmentPhoto } from './EquipmentPhoto.jsx';
import { formatRate, useEquipment } from './equipmentData.js';
import './equipment.css';

const EMPTY_ITEMS = [];
// 資料還沒回來時先用共用的空陣列。
// 同一個預設陣列也讓下方的 useMemo 不會因每次渲染產生新陣列而重算。

function searchText(value) {
  return value.normalize('NFKC').toLowerCase().replace(/[–—]/g, '-');
}
// searchText 先統一全形半形、英文字母大小寫和破折號。
// 使用者的關鍵字和器材名稱都套用同樣規則，再做比對。

export default function EquipmentListPage({ filters, onFiltersChange, identity }) {
  const { result, retry } = useEquipment();
  const items = result.items ?? EMPTY_ITEMS;
  const categories = useMemo(
    () => [...new Set(items.map(item => item.category))]
      .sort((left, right) => left.localeCompare(right, 'zh-TW')),
    [items],
  );
  // 從目前器材取出分類，去除重複後用台灣中文排序。
  // 器材資料變動時才重新整理下拉選項。
  const terms = searchText(filters.query).trim().split(/\s+/).filter(Boolean);
  const filteredItems = items.filter(item => {
    const name = searchText(item.name);
    return (!filters.category || item.category === filters.category) &&
      terms.every(term => name.includes(term));
  });
  const hasFilters = Boolean(filters.category || terms.length);
  // 把空白分隔的字拆成多個搜尋條件，且每個字都要在器材名稱裡。
  // 有選分類時也要同時符合該分類，hasFilters 則供清除按鈕與結果數量使用。
  const canCreateEquipment = hasEquipmentPermission(identity, 'manage_equipment');
  // 沿用帳號的「管理器材」權限來判斷是否提供新增入口。
  // 取得管理身分後，畫面才會顯示展開新增表單的按鈕。
  const createDisclosure = useRef(null);
  const createTrigger = useRef(null);

  function refreshCatalog(equipment) {
    if (equipment.is_listed && hasFilters) onFiltersChange({ query: '', category: '' });
    retry();
  }
  // 新增成功後重新讀取器材清單。
  // 若器材有立即上架，就清除目前的搜尋和分類，避免剛新增的項目被篩掉。

  return (
    <section className="equipment-directory" aria-labelledby="equipment-heading">
      <div className="equipment-directory-heading">
        <h1 id="equipment-heading">租借器材一覽</h1>
        <p>依器材名稱或分類瀏覽，查看每日租金基準與器材詳情，實際按小時計費。</p>
      </div>
      {/* 列表開頭說明可用的搜尋方式和租金顯示的意義。
        使用者可以先在這頁找器材，再進詳情頁查看內容。 */}

      {canCreateEquipment && (
        <details ref={createDisclosure} className="equipment-catalog-create">
          <summary ref={createTrigger} className="primary">新增器材</summary>
          <EquipmentCreateForm onCreated={refreshCatalog} onCancel={() => {
            createDisclosure.current.open = false;
            createTrigger.current.focus();
          }} />
        </details>
      )}
      {/* 新增入口使用可展開的區塊，表單沿用管理頁的元件。
        建立完成時透過 refreshCatalog 更新列表，讓新上架的器材直接出現。 */}

      {items.length > 0 && (
        <div className="catalog-filters" role="search" aria-label="器材篩選">
          <label>
            <span>搜尋器材</span>
            <input type="search" value={filters.query} placeholder="例如 Sony、R7、50mm"
              onChange={event => onFiltersChange({ ...filters, query: event.target.value })} />
          </label>
          <label>
            <span>器材分類</span>
            <select value={filters.category}
              onChange={event => onFiltersChange({ ...filters, category: event.target.value })}>
              <option value="">全部分類</option>
              {categories.map(category => <option key={category}>{category}</option>)}
            </select>
          </label>
          {hasFilters && (
            <button type="button" className="catalog-reset"
              onClick={() => onFiltersChange({ query: '', category: '' })}>清除篩選</button>
          )}
        </div>
      )}
      {/* 只有清單有器材時才顯示名稱和分類篩選。
        兩個欄位都由外層的 filters 保存，切回列表時可以沿用目前條件。 */}
      {items.length > 0 && (
        <p className="catalog-result-count" role="status">
          {hasFilters ? `找到 ${filteredItems.length} 項器材` : `共 ${items.length} 項上架器材`}
        </p>
      )}
      {/* 有篩選時顯示符合條件的筆數，平常顯示全部上架筆數。
        role="status" 讓結果數量變動時也能通知輔助閱讀工具。 */}

      {result.status === 'loading' && (
        <p className="equipment-directory-message" role="status">正在載入器材…</p>
      )}
      {result.status === 'error' && (
        <div className="equipment-directory-message">
          <p role="alert">目前無法載入器材，請稍後重試。</p>
          <button type="button" className="primary" onClick={retry}>重試</button>
        </div>
      )}
      {result.status === 'ready' && items.length === 0 && (
        <p className="equipment-directory-message">目前沒有上架的器材。</p>
      )}
      {items.length > 0 && filteredItems.length === 0 && (
        <p className="equipment-directory-message">找不到符合條件的器材。</p>
      )}
      {/* 載入中、請求失敗、器材尚未上架和找不到符合項目會各自顯示提示。
        只有載入失敗時提供重試，讓使用者知道下一步可以做什麼。 */}
      {filteredItems.length > 0 && (
        <ul className="equipment-grid" role="list">
          {filteredItems.map(item => (
            <li className="equipment-card" key={item.equipment_id}>
              <a href={`#equipment/${item.equipment_id}`} aria-labelledby={`equipment-name-${item.equipment_id}`}>
                <EquipmentPhoto name={item.name}
                  uploadedUrl={item.has_photo ? `/api/v1/equipment/${item.equipment_id}/photo` : undefined} />
                <div className="equipment-card-content">
                  <p className="equipment-category">{item.category}</p>
                  <h2 id={`equipment-name-${item.equipment_id}`}>{item.name}</h2>
                  <div className="equipment-card-footer">
                    <p className="equipment-rate">
                      <strong>NT$ {formatRate.format(item.daily_rate)}</strong>
                      <span>／日</span>
                    </p>
                    <span className="equipment-card-action">查看詳情</span>
                  </div>
                </div>
              </a>
            </li>
          ))}
        </ul>
      )}
      {/* 每張器材卡片顯示照片、分類、名稱和每日租金基準。
        點整張卡片就會用器材編號開啟詳情頁。 */}
    </section>
  );
}
// EquipmentListPage 是「瀏覽器材」的列表頁。
// 這個元件把搜尋、清單顯示和管理員新增器材的入口放在同一頁。
