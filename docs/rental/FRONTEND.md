# 租借管理模組 — 前端串接指南

基準：feature/rental-management，Phase 10.7 已驗證程式碼快照。本文是 React 串接規格，不代表前端已實作全部頁面。正式 API 以 [API.md](API.md) 及 OpenAPI 為準；權限、狀態、錯誤及跨模組契約分別見 [PERMISSIONS.md](PERMISSIONS.md)、[STATE_TRANSITIONS.md](STATE_TRANSITIONS.md)、[ERROR_CODES.md](ERROR_CODES.md)、[INTEGRATION.md](INTEGRATION.md)。

## 1. 現況與開發順序

| 檔案 | 現況 | 建議工作 |
| --- | --- | --- |
| frontend/src/main.jsx | hash 導覽、健康檢查、可信登入摘要、管理預覽及入口 | 統計資料與 UI 權限改善 |
| pages/equipmentData.js | 已有公開清單與詳情 fetch | 延用，不另做一套目錄 |
| pages/EquipmentListPage.jsx | 已有搜尋分類與器材列表 | 保留 |
| pages/EquipmentDetailPage.jsx | 已有詳情、照片、租金並傳 equipment_id | 保留 |
| pages/EquipmentAvailability.jsx | 可租查詢、台灣時區轉換、數量與預約建立 | 真實帳號與金流驗收 |
| pages/CustomerHome.jsx | 首頁及帳號入口 | 保留 |
| 管理概覽 | 版面預覽及管理操作入口 | 統計 API 待接 |

已新增 MyBookingsPage、AdminBookingsPage、EquipmentUnitsPage 與對應 API client，並由 AccountControls 顯示登入態。模擬 Sheets 端對端測試與完整回歸已通過，真實 Sheets 待驗收。風險警示、器材風險評估、保養紀錄及政策頁已串接；付款建立及通知、退款仍待整合。本指南不要求更換 React、路由套件或現有設計風格。

## 2. API 呼叫共同規則

前端使用相對路徑 /api/v1/...，開發環境由既有 proxy 轉發；健康檢查 /api/health。勿硬編碼 localhost:8000 作為部署位址。health 200 只代表服務及 DB 正常，不代表登入服務可用。

實際封裝見 frontend/src/api/apiClient.js；以下簡化示例僅供理解，不應取代既有封裝：

```js
async function api(path, { method = 'GET', body, signal } = {}) {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    signal,
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const error = new Error(data?.message || '請求失敗');
    error.status = response.status;
    error.code = data?.error_code;
    error.details = data?.details;
    throw error;
  }
  return data;
}
```

走同源 /api，瀏覽器透過 HttpOnly cookie 傳遞 session；Django 表單使用 CSRF，FastAPI 驗證 cookie 寫入的 Origin。不自行加入 token、角色 header 或假 Owner。GET 可取消過期查詢；寫入不能因 timeout 自動重送，不確定結果時重新查詢。

所有 ID 與金額可能達 SQLite 64-bit 整數上限，超過 JS Number.MAX_SAFE_INTEGER 時原生 JSON.parse 已可能失真；整合前須共同決定可安全序列化的 ID／金額契約，切勿默默四捨五入。一般表單數字須驗證 Number.isSafeInteger、上下界及非布林。伺服器仍做最終驗證。

### 時間

租借表單使用日期與 00–23 整點選單，固定台灣時間，最少 1 小時。使用 rentalApi.js 的 taipeiToIso 明確轉換：

```js
import { taipeiToIso } from './api/rentalApi.js';
```

必須明示表單時區；若店家固定台灣時區，應以明確 Asia/Taipei／+08:00 的轉換方式處理，而非假定瀏覽器永遠在台灣。開始時間不得早於伺服器現在時間，結束須晚於開始。顯示時間用 Intl.DateTimeFormat 指定所需時區。期限倒數僅供提示，逾期及可否付款以後端最新結果為準。

## 3. 公開可租查詢

GET /api/v1/equipment/{equipment_id}/availability，參數 start_at、end_at、quantity（預設 1，範圍 1–1000）。

```js
const query = new URLSearchParams({
  start_at: taipeiToIso(start),
  end_at: taipeiToIso(end),
  quantity: String(quantity),
});
const result = await api(
  `/api/v1/equipment/${equipmentId}/availability?${query}`
);
```

| 結果 | 畫面 |
| --- | --- |
| total_units | 型號所有實體件數，非可出租數 |
| available_quantity | 所選區間可用件數 |
| can_rent | 是否滿足本次要求 |
| requested_quantity | 本次查詢件數 |
| rental_hours、daily_rate、estimated_unit_amount、estimated_total_amount | 小時計價摘要 |
| rental_days | 相容欄位，不作為新訂單計費依據 |

整點選擇時可使用同公式即時試算（標明尚未查詢庫存）；正式估價採後端回傳值，每件四捨五入至元後乘件數；前端驗證一致性，不送出自訂金額。歷史訂單以 rental_hours=null 辨識舊制並顯示原始金額。

200 且 can_rent=false 是正常結果；非上架型號 404。表單異動時清除舊結果或標示已過期；舊請求不能覆蓋新查詢，採 AbortController 或序號控制。查詢不保留庫存，送出預約仍可能 409。

## 4. 顧客預約

```mermaid
flowchart TD
 A[選器材與時段] --> B[查詢可租]
 B --> C{是否有庫存}
 C -->|否| A
 C -->|是| D[登入 Customer]
 D --> E[建立預約]
 E --> F{建立成功}
 F -->|否| B
 F -->|是| G[顯示待付款訂單]
 G --> H[等待金流整合]
```

POST /api/v1/bookings，body 只允許 items：

```json
{"items":[{"equipment_id":1,"quantity":2,"start_at":"2030-01-10T10:00:00+08:00","end_at":"2030-01-11T10:00:00+08:00"}]}
```

最多 50 個不同器材型號、總數最多 1000，不重複 equipment_id。不要傳 user_id、unit_id、status、total_amount、booking_number 或期限。201 回傳 BookingRead，以伺服器實際計價顯示訂單編號、總額、期限及每件 Rental。畫面使用 booking_id 作資源路由識別，booking_number 作人類可讀編號。建立中禁用送出；timeout 時先查本人訂單，不盲目重送。

| 操作 | API |
| --- | --- |
| 我的訂單 | GET /api/v1/bookings/me |
| 本人訂單詳情 | GET /api/v1/bookings/{booking_id} |
| 本人取消 | POST /api/v1/bookings/{booking_id}/cancel（無 body） |

列表以 limit、offset 分頁（預設 50、limit 最大 100），空陣列為正常無資料。詳細查詢不提供其他使用者資料。取消依伺服器回傳狀態決定是否已取消或只是取消申請；不得顯示「退款完成」或自行將庫存加回。尚未實作付款 HTTP API，不顯示能真正扣款的按鈕，也不透過瀏覽器呼叫內部付款服務。

## 5. 訂單狀態顯示

| Booking 狀態 | 建議中文 |
| --- | --- |
| pending_payment | 待付款 |
| payment_verifying | 付款確認中 |
| confirmed | 已確認 |
| cancel_requested | 取消申請中 |
| cancel_rejected | 取消遭拒 |
| refunding | 退款處理中 |
| canceled | 已取消 |
| expired | 已逾期 |
| completed | 已完成 |

Rental 狀態：pending（待確認）、confirmed（已確認）、checked_out（已借出）、returned（已歸還）、canceled（已取消）。Booking confirmed 不等於全部已借出，應另外顯示 Rental 狀態。伺服器查詢可能回傳有效逾期狀態，不代表已持久化；以前端取得的 API 狀態為準，不以倒數自行轉移。

## 6. 管理員租借操作

| 操作 | API | Admin 權限 |
| --- | --- | --- |
| 清單 | GET /api/v1/admin/bookings | view_rentals |
| 詳情 | GET /api/v1/admin/bookings/{booking_id} | view_rentals |
| 事件 | GET /api/v1/admin/bookings/{booking_id}/events | view_rentals |
| 借出 | POST /api/v1/admin/bookings/{booking_id}/checkout | checkout_rentals |
| 歸還 | POST /api/v1/admin/bookings/{booking_id}/return | return_rentals |

Owner 通過管理 permission 檢查，但不能繞過業務條件。清單支援 booking_status、keyword、limit、offset，搜尋以 URLSearchParams 編碼；詳情才顯示管理員所需實體器材資訊。事件依 API 回應顯示，不假造事件。借出與歸還皆無 body，整筆操作、不支援逐件操作。按鈕須檢查角色、精確 permission 及已知狀態；付款一致性、時間及其他衝突由後端最終判斷。借出／歸還回傳 BookingRead 而非 AdminBookingRead，成功後重新 GET 詳情、事件與相關器材（僅具讀權限才查）。歸還後器材進入維護（退役除外），不能直接出租。

## 7. 實體器材與檢查

| 操作 | API | Admin 權限 |
| --- | --- | --- |
| 清單、詳情 | GET /api/v1/equipment-units；GET /api/v1/equipment-units/{unit_id} | view_products_inventory |
| 新增 | POST /api/v1/equipment-units | manage_equipment |
| 修改狀態 | PATCH /api/v1/equipment-units/{unit_id}/status | update_equipment |
| 建立檢查 | POST /api/v1/equipment-units/{unit_id}/inspections | update_equipment |
| 檢查歷史 | GET /api/v1/equipment-units/{unit_id}/inspections | view_products_inventory |
| 恢復出租 | POST /api/v1/equipment-units/{unit_id}/release | update_equipment |

新增 body：{"equipment_id":1,"asset_tag":"CAM-001"}；狀態修改 body：{"unit_status":"maintenance"}。unit_status 僅 available、maintenance、retired；借出狀態屬 Rental，不新增 rented。清單可用 equipment_id、unit_status 篩選。退役不可逆，請顯示確認對話框；maintenance -> available 必走 release。

檢查表單示例：

```json
{"rental_id":31,"inspection_result":"passed","damage_level":0,"notes":"功能正常","usage_days_since_service":1}
```

rental_id 可空，有值時須對應同件器材已歸還紀錄；notes、usage_days_since_service 可空；damage_level 整數 0–3，passed 只允許 0 或 1。不得傳 inspector_id、inspected_at、maintenance_cycle。檢查成功不代表可租，需另按 release（無 body）。最新檢查必須屬本期且通過，不可選舊紀錄來解除維護。release 成功後刷新器材及可租狀態；重複 release 可能 409。

## 8. 登入、路由與錯誤介面

已接 GET /api/v1/auth/me，前端辨別 loading、authenticated、anonymous、inactive、unavailable；AccountControls 提供 /account/login/?next=%2F、/account/profile/ 與 /account/rental-logout/。未得到可信身分時後端拒絕管理資料請求；管理預覽及入口仍可能顯示。依可信角色改善導航與操作按鈕可另做，後端仍逐次驗證。可讀與可寫權限分開判斷，例如 update_equipment 不自動包含 view_products_inventory。登出、切換帳號、403 或撤銷時清除前一身分私有資料與快取。

| 回應 | UI 行為 |
| --- | --- |
| 401 | 提示未登入，依核准流程重新驗證 |
| 403 | 無權限／停權，停止操作，不無限重試 |
| 404 | 不存在或無權存取，避免洩露其他帳號 |
| 409 | 業務衝突，保留輸入、刷新最新狀態 |
| 422 | 欄位或時段錯誤，依 message / error_code 顯示 |
| 503 | 服務暫不可用（包含 authentication_unavailable），不能當作登入成功或未登入 |
| 網路中斷／非 JSON | 顯示中性錯誤，查詢可重試，寫入先查結果 |

錯誤處理使用 error_code 作邏輯分支、message 作可讀提示；不得依中文訊息比對。具體錯誤見 ERROR_CODES.md。不要把後端原始 stack trace、憑證或敏感資料展示給使用者。

## 9. 待整合頁面

付款、管理取消審核、退款及營運統計尚未開放；帳號登入與登出由 Django 處理，真實 Sheets 驗收仍待完成。不自行建立假 API 或假付款成功流程。風險頁已串接，操作與路由詳見 [RISKS.md](RISKS.md)。

## 10. 前端驗收清單

- [ ] 公開目錄、詳情、可租查詢、數量與時區；不可租及無庫存仍正常顯示。
- [ ] 快速切換器材及時段時，回應不會覆蓋新查詢；loading、空資料、網路失敗可區分。
- [ ] 真實登入後 Customer 可建立預約；停權、未登入、Admin/Owner 不可建立。
- [ ] 同時競爭庫存 409 時保留表單並重新查詢；建立 timeout 不重複送出。
- [ ] 本人訂單及管理資料不跨帳號殘留；權限撤銷後重新驗證。
- [ ] 借出、歸還、檢查、release 均使用正確 API method、body、權限；後端拒絕時不先改畫面為成功。
- [ ] 期限、時區、價格顯示和訂單狀態以 API 為準。
- [ ] 維護與退役不誤顯示為可租；檢查 passed 尚需 release。
- [ ] 手機版表單與表格可使用，錯誤提示可讀，按鈕鍵盤操作及 loading 狀態正常。
- [x] Node 測試、npm run build 與隔離 Compose HTTP proxy E2E 測試通過。
- [ ] 真實 Sheets、瀏覽器操作驗收及金流待完成。

本文件不修改前端程式，也不要求此次文件提交重新部署服務。


## 風險頁與管理身分（Phase 10.7）

`RisksPage.jsx` 與 `risksApi.js` 使用同源受保護 API。管理概覽僅在具備有效風險查看權限時顯示風險入口；租借、器材頁透過 `managementIdentity(session)` 取得啟用中的 Admin／Owner 可信摘要，無效或未登入身分不授予管理權限。次權限須具備所屬主權限，頁面按鈕不是後端授權依據。

風險掃描、警示狀態更新、保養紀錄和門檻設定不自動重試寫入；寫入結果不明時先讀取核對。未知資料顯示未知，不偽造統計。已完成 Node API／初始頁面渲染測試及隔離 HTTP E2E；正式帳號與真實瀏覽器互動驗收仍需實際環境。

### 維護檢查安全重送（Phase 12.8.7.5）

每次新檢查產生 UUID v4 並凍結正規化內容、器材、維護週期與目前帳號。遇逾時、斷線、不明回應或格式錯誤，不自行重送或分配新鍵；顯示「安全重送原檢查」。只有原帳號仍具更新器材的權限才可重送原鍵與原內容；同時阻止此器材的其他寫入。收到可信成功後重新查詢歷史；初次明確拒絕可修正後新送出，但不明結果之後的拒絕不代表之前未提交。鍵衝突須人工核對。

原內容及 UUID 僅留在目前網頁執行記憶體；不將備註、內容、憑證或 UUID 放入瀏覽器儲存。使用同一分頁可在站內重新查詢或切換路由後安全重送；重新載入前若有未確認請求會嘗試提醒，分頁 sessionStorage 只記錄待核對的器材 ID，重新載入後阻擋新寫入，不能復原原請求。若已重新載入或關閉頁面，必須先由管理員核對歷史與週期再開始新操作，不能把新鍵當成舊請求。跨分頁／瀏覽器不共享重送狀態；伺服器仍依同一鍵提供冪等保證。
