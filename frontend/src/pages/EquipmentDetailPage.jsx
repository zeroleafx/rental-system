import React from 'react';
import EquipmentAvailability from './EquipmentAvailability.jsx';
import { EquipmentPhoto, equipmentDescription } from './EquipmentPhoto.jsx';
import { formatRate, useEquipment } from './equipmentData.js';
import './equipment.css';

export default function EquipmentDetailPage({ equipmentId }) {
  const { result, retry } = useEquipment(equipmentId);
  const { item } = result;
  // 用網址交進來的器材編號向後端取得單件資料。
  // result 保存載入結果，retry 提供請求失敗後重新讀取的操作。

  return (
    <section className="equipment-detail" aria-labelledby="equipment-detail-heading">
      <a className="equipment-back" href="#equipment">← 返回器材列表</a>
      {/* 返回連結會切回器材目錄。
        搜尋條件保存在上層，所以從詳情回去還能沿用原本的篩選。 */}
      {item ? <>
        <div className="equipment-detail-layout">
          <EquipmentPhoto name={item.name}
                  uploadedUrl={item.has_photo ? `/api/v1/equipment/${item.equipment_id}/photo` : undefined} showCredit />
          <div className="equipment-detail-content">
            <p className="equipment-category">{item.category}</p>
            <h1 id="equipment-detail-heading">{item.name}</h1>
            <p className="equipment-rate">
              <span>每日租金基準（按小時計費）</span>
              <strong>NT${formatRate.format(item.daily_rate)}</strong>
              <span>／日</span>
            </p>
            {/* 以台灣的數字格式顯示每日租金基準。
              實際租金會在下方依選定的租借時段計算。 */}
            <h2>器材介紹</h2>
            <p className="equipment-description">{equipmentDescription(item) || '目前沒有器材介紹。'}</p>
          </div>
        </div>
        {/* 詳情區放器材照片、分類、名稱和介紹。
          沒有可用的介紹時，畫面會提示目前沒有器材介紹。 */}
        <EquipmentAvailability key={item.equipment_id} equipmentId={item.equipment_id} />
        {/* 用目前的器材編號載入租借查詢表單。
          編號換了就會重新建立表單，避免沿用上一件器材的選擇。 */}
      </> : (
        <div className="equipment-directory-message">
          <h1 id="equipment-detail-heading">器材詳情</h1>
          {result.status === 'loading' && <p role="status">正在載入器材…</p>}
          {result.status === 'missing' && <p role="status">找不到這件上架器材。</p>}
          {result.status === 'error' && (
            <>
              <p role="alert">目前無法載入器材，請稍後重試。</p>
              <button type="button" className="primary" onClick={retry}>重試</button>
            </>
          )}
        </div>
      )}
      {/* 還沒取得器材資料時，依原因顯示載入中、找不到或連線失敗。
        連線失敗時可以留在詳情頁按重試。 */}
    </section>
  );
}
// EquipmentDetailPage 整理單件器材資料和租借表單的版面。
// 只有器材資料成功載入後，才把器材編號交給租借區。
