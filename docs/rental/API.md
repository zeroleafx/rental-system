# 租借管理 API 規格

- 適用後端版本：`feature/rental-management`，Phase 10.7 已驗證程式碼快照（租借業務契約沿用 `ecf5ba9`）
- 資料庫版本：`0006_maintenance_records`
- 規格依據：該版本的 OpenAPI、router、Pydantic schema 與 service 實作。
- 範圍：已公開的 26 條路徑、29 個 HTTP 操作（含健康檢查）。本文件不是尚未實作功能的承諾，也不定義組員分工。

## 1. 共通約定

| 項目 | 約定 |
|---|---|
| 開發後端 | `http://127.0.0.1:8000` |
| 開發前端 | `http://127.0.0.1:5173`，透過 Vite 的 `/api` proxy 呼叫後端 |
| 業務 API 前綴 | `/api/v1` |
| OpenAPI / Swagger | `/openapi.json`、`/docs`（後端） |
| 請求 | JSON body（有 body 時使用 `Content-Type: application/json`） |
| 回應 | JSON 物件或陣列；一般租借列表為陣列；警示及保養紀錄使用 items / next_cursor 物件 |
| 欄位命名 | snake_case |
| ID | 路徑及指定 ID 參數為正整數，最大值 9223372036854775807 |
| 日期時間 | ISO 8601，租借輸入必須附時區，例：`2030-01-10T10:00:00+08:00` 或 `2030-01-10T02:00:00Z`；下述時間回應以 UTC 表示 |
| 金額 | 整數，日租金與租借金額使用相同單位；API 沒有幣別欄位或貨幣轉換，需與金流規格統一單位 |

前端的 `datetime-local` 不含時區，不可直接當作租借 API 的日期時間。須依使用者選擇的時間所代表的時區轉換成帶偏移量的 ISO 字串。查詢字串應透過 `URLSearchParams` 編碼（尤其是時區中的 `+`）。

JSON body 的嚴格整數欄位不可傳入字串、布林值或非整數數值；新增器材、修改器材狀態、新增預約及建立檢查的 schema 不接受未定義欄位。Availability 資料模型亦拒絕未定義 query 參數；不要將此行為推論為所有路由都會拒絕額外 query 參數。

SQLite ID 上限超過 JavaScript Number 的安全整數範圍。若未來 ID 接近該範圍，須另議無損序列化介面；目前不要自行改寫後端 ID 型別。

下列 API 示例的 ID、時間與金額為示意，不表示開發資料庫已有該筆資料。

### 1.1 分頁

支援分頁的四個清單：個人訂單、管理員訂單、租借事件、器材檢查。

| 參數 | 型別 | 預設 | 範圍 |
|---|---|---:|---|
| limit | integer | 50 | 1–100 |
| offset | integer | 0 | 0–9223372036854775807 |

上述四個清單回傳陣列，沒有總筆數與 next cursor。空結果為 `[]`。警示及保養紀錄另採游標分頁，見第 14 節。

### 1.2 身分驗證

- 公開端點：器材目錄、器材詳情、可租查詢、健康檢查。
- 私人端點使用 `get_current_user`；建立預約另限定角色 `Customer`。
- 權限端點使用 `require_permission`：有效且啟用的 `Owner` 通過權限檢查，`Admin` 必須具備該端點指定的 permission，`Customer` 不通過管理權限。
- 訂單「我的」端點依可信身分的 `external_user_id` 找到本地使用者，再限制僅能存取自己的訂單；不因 Owner 身分而跳過。
- 預設兩服務架構保留 `UnavailableAuthProvider`（503）；選用三服務架構啟用 DjangoAuthProvider，透過私有 session API 驗證。無有效 cookie 回 401，服務無法驗證回 503。
- Django 提供 /account/login/、/account/profile/、/account/rental-logout/；FastAPI 提供 GET /api/v1/auth/me。Cookie 寫入要求精確 Origin，Django 表單採 CSRF 保護。不以自行提供的 user_id、role、permissions 或前端自訂 header 作為身分證明。詳見 [帳號整合文件](../../account-service/INTEGRATION.md)。

## 2. API 總覽

| Method | Path | 身分／權限 | 成功狀態 | 回應 |
|---|---|---|---:|---|
| GET | `/api/health` | 公開 | 200 | 健康檢查物件 |
| GET | `/api/v1/auth/me` | 登入且啟用 | 200 | SessionRead |
| GET | `/api/v1/equipment` | 公開 | 200 | EquipmentRead[] |
| GET | `/api/v1/equipment/{equipment_id}` | 公開 | 200 | EquipmentRead |
| GET | `/api/v1/equipment/{equipment_id}/availability` | 公開 | 200 | AvailabilityRead |
| GET | `/api/v1/equipment-units` | view_products_inventory | 200 | EquipmentUnitRead[] |
| GET | `/api/v1/equipment-units/{unit_id}` | view_products_inventory | 200 | EquipmentUnitRead |
| POST | `/api/v1/equipment-units` | manage_equipment | 201 | EquipmentUnitRead |
| PATCH | `/api/v1/equipment-units/{unit_id}/status` | update_equipment | 200 | EquipmentUnitRead |
| POST | `/api/v1/equipment-units/{unit_id}/inspections` | update_equipment | 201 | InspectionRead |
| GET | `/api/v1/equipment-units/{unit_id}/inspections` | view_products_inventory | 200 | InspectionRead[] |
| POST | `/api/v1/equipment-units/{unit_id}/release` | update_equipment | 200 | EquipmentUnitRead |
| POST | `/api/v1/bookings` | Customer | 201 | BookingRead |
| GET | `/api/v1/bookings/me` | 登入（本人） | 200 | BookingSummary[] |
| GET | `/api/v1/bookings/{booking_id}` | 登入（本人） | 200 | BookingRead |
| POST | `/api/v1/bookings/{booking_id}/cancel` | 登入（本人） | 200 | BookingRead |
| POST | `/api/v1/bookings/{booking_id}/payments/mock` | Customer（本人，僅 mock 模式） | 200 | BookingRead |
| POST | `/api/v1/bookings/{booking_id}/payments/ecpay` | Customer（本人，僅 ecpay 模式） | 200 | ECPayCheckout |
| POST | `/api/v1/bookings/{booking_id}/payments/ecpay/refresh` | Customer（本人，僅 ecpay 模式） | 200 | BookingRead |
| POST | `/api/v1/bookings/{booking_id}/payments/ecpay/abandon` | Customer（本人，僅 ecpay 模式） | 200 | BookingRead |
| GET | `/api/v1/payments/mode` | 公開 | 200 | `{"mode": "mock" \| "ecpay" \| "disabled"}` |
| POST | `/api/v1/payments/ecpay/notify` | 綠界伺服器（CheckMacValue） | 200 | `1\|OK` |
| POST | `/api/v1/payments/ecpay/result` | 顧客瀏覽器自綠界返回（CheckMacValue） | 303 | 轉址到預約頁 |
| GET | `/api/v1/admin/bookings` | view_rentals | 200 | AdminBookingSummary[] |
| GET | `/api/v1/admin/bookings/{booking_id}` | view_rentals | 200 | AdminBookingRead |
| POST | `/api/v1/admin/bookings/{booking_id}/checkout` | checkout_rentals | 200 | BookingRead |
| POST | `/api/v1/admin/bookings/{booking_id}/return` | return_rentals | 200 | BookingRead |
| POST | `/api/v1/admin/bookings/{booking_id}/cancellation` | cancel_rentals | 200 | BookingRead |
| GET | `/api/v1/admin/bookings/{booking_id}/events` | view_rentals | 200 | RentalEventRead[] |
| GET | `/api/v1/alerts` | view_risks | 200 | AlertPage |
| PATCH | `/api/v1/alerts/{alert_id}` | view_risks, manage_risks | 200 | AlertRead |
| POST | `/api/v1/alerts/scan` | view_risks, manage_risks | 200 | ScanCounts（JSON 物件） |
| GET | `/api/v1/maintenance-policies` | view_risks | 200 | PolicyRead[] |
| PUT | `/api/v1/maintenance-policies/{category}` | view_risks, manage_risks | 200 | PolicyRead |
| DELETE | `/api/v1/equipment-maintenance-policies/{equipment_id}` | view_risks, manage_risks | 200 | EquipmentPolicyRead |
| GET | `/api/v1/equipment-units/{unit_id}/maintenance-records` | view_risks | 200 | RecordPage |
| POST | `/api/v1/equipment-units/{unit_id}/maintenance-records` | view_risks, manage_risks, view_products_inventory, update_equipment | 200 | RecordRead |
| GET | `/api/v1/equipment-units/{unit_id}/risk-assessment` | view_risks | 200 | RiskAssessment |

權限字串大小寫與拼字需完全一致。借出與歸還端點各自檢查指定權限，不在此額外假定必須同時具有 `view_rentals`。Django 私有身分 API 依主次權限規則回傳有效權限；FastAPI 不自行推導其他權限。

## 3. 健康檢查與公開器材目錄

### GET /api/health

無參數、無 body。後端執行資料庫連線查詢成功後回傳：

```json
{"status":"ok","database":"connected"}
```

不代表帳號、金流或風險服務已連接。

### GET /api/v1/auth/me

已啟用的可信登入 session，無 body。回傳 `SessionRead`，例如：

```json
{"username":"demo_admin","role":"Admin","permissions":["view_rentals"]}
```

permissions 為排序後的有效權限清單；Customer 與 Owner 不需要明示管理權限。此端點不回傳外部 ID、密碼、email 或 session token，不建立本地使用者映射。已處理成功及認證錯誤回應帶 Cache-Control: no-store。401 authentication_required、403 account_inactive、503 authentication_unavailable；前端不得將回應當成授權憑證。

### GET /api/v1/equipment

無必要參數、無分頁。只回傳 `is_listed=true` 的器材型號，依 equipment_id 遞增排序。前端若要搜尋名稱或分類，可從取得的陣列自行篩選。

### GET /api/v1/equipment/{equipment_id}

依型號 ID 查詢單筆上架資料。不存在或未上架均為 404 `equipment_not_found`，不可利用此端點查詢隱藏器材。無效 ID 回傳 422。

EquipmentRead 示例（清單為相同物件的陣列）：

```json
{
  "equipment_id": 1,
  "name": "Sony A7 IV",
  "category": "相機",
  "daily_rate": 1000,
  "description": "器材介紹",
  "is_listed": true
}
```

以上六欄皆存在；equipment_id、daily_rate 為整數，is_listed 為布林，其餘為字串。沒有庫存量、照片 URL 或實體器材資訊欄位。照片可沿用現有前端素材對應。

## 4. 可租查詢

### GET /api/v1/equipment/{equipment_id}/availability

| Query | 必填 | 規則 |
|---|---|---|
| start_at | 是 | 含時區的日期時間，不可早於伺服器現在時間 |
| end_at | 是 | 含時區的日期時間，必須晚於 start_at |
| quantity | 否 | 整數 1–1000，預設 1 |

示例：

```http
GET /api/v1/equipment/1/availability?start_at=2030-01-10T10%3A00%3A00%2B08%3A00&end_at=2030-01-11T10%3A00%3A00%2B08%3A00&quantity=2
```

AvailabilityRead：

```json
{
  "equipment_id": 1,
  "start_at": "2030-01-10T02:00:00Z",
  "end_at": "2030-01-11T02:00:00Z",
  "total_units": 3,
  "available_quantity": 2,
  "requested_quantity": 2,
  "can_rent": true,
  "rental_days": 1,
  "rental_hours": 24,
  "estimated_unit_amount": 1000,
  "daily_rate": 1000,
  "estimated_total_amount": 2000
}
```

- total_units 包含該型號所有實體器材（含維護與退役）；不等於可出租庫存。
- available_quantity 為該區間通過狀態及占用檢查的實體件數。只有 unit_status=available 才可能被分配。
- 重疊使用半開區間 `[start_at, end_at)`；相接但不重疊的預約可以共用同一器材。有效的待付款及其他仍占用設備的租借會阻擋分配；已借出的器材即使訂單狀態異常，只要時段重疊也會阻擋；已借出且 end_at ≤ now 的器材持續阻擋所有新時段。
- Phase 11.5：台灣時間起訖皆須整點，最少 1 小時。rental_hours 為實際小時數；estimated_unit_amount = (daily_rate × rental_hours + 12) // 24（非負整數四捨五入至元）；estimated_total_amount = estimated_unit_amount × requested_quantity。rental_days = ceil(rental_hours / 24) 僅保留相容欄位，不再作為新訂單的計價依據。
- 庫存不足或零庫存仍為 200，can_rent=false；估價仍依要求件數計算。
- 查詢不保留庫存，也不鎖定日租金，建立預約時後端會重新驗證並計價。
- 不存在／未上架為 404；輸入格式、無效時段或過去開始時間為 422。
- 不回傳其他顧客、訂單、實體器材 ID 或資產編號。

## 5. 實體器材管理

EquipmentUnitRead（六欄必定回傳）：

```json
{
  "unit_id": 21,
  "equipment_id": 1,
  "asset_tag": "CAM-021",
  "unit_status": "available",
  "maintenance_cycle": 0,
  "maintenance_started_at": null
}
```

unit_id、equipment_id 為整數，asset_tag 為字串。unit_status 為 available（可供分配）、maintenance（維護）、retired（退役）之一。`available` 不等於任意時段有空；借出中由 Rental.status 追蹤，不是 unit_status 額外列舉值。maintenance_cycle 是累計維護週期（0 表示尚未進入維護）；maintenance_started_at 是本次維護開始時間（UTC 帶時區），無目前或已知開始時間時為 null。兩欄由後端提供，非寫入欄位。

### GET /api/v1/equipment-units

權限：`view_products_inventory`。可選 query：

| 參數 | 規則 |
|---|---|
| equipment_id | 正整數 ID，依型號篩選 |
| unit_status | available / maintenance / retired |

未提供篩選時列出所有實體器材，包含未上架型號所屬器材及維護／退役器材。依 unit_id 遞增排序，無分頁，無符合資料時回傳 []。

### GET /api/v1/equipment-units/{unit_id}

權限：`view_products_inventory`。回傳指定實體器材；找不到為 404。

### POST /api/v1/equipment-units

權限：`manage_equipment`。Body（兩欄必填）：

```json
{"equipment_id":1,"asset_tag":"CAM-021"}
```

- equipment_id 為已存在型號的嚴格整數 ID；不要求型號已上架。
- asset_tag 去除頭尾空白後須為 1–100 字元且全域唯一。
- 新器材預設 available；不接受 client 指定 unit_id、unit_status 或維護週期。
- 成功為 201 EquipmentUnitRead；型號不存在 404，編號重複 409，格式錯誤 422。

### PATCH /api/v1/equipment-units/{unit_id}/status

權限：`update_equipment`。Body：

```json
{"unit_status":"maintenance"}
```

- 唯一可傳欄位 unit_status 為三種列舉值之一。
- 相同狀態不重複改動；退役後不能修改為其他狀態。
- 未完成租借會阻擋其他狀態修改（安全可過期的待付款租借除外）。
- 進入維護時建立維護週期；maintenance → available 必須使用 release API，不能以 PATCH 繞過檢查。
- 成功為 200 EquipmentUnitRead；不存在 404，狀態衝突 409，格式錯誤 422。

## 6. 顧客預約與本人訂單

### POST /api/v1/bookings

僅啟用中的 Customer。Body：

```json
{
  "items": [
    {
      "equipment_id": 1,
      "quantity": 1,
      "start_at": "2030-01-10T10:00:00+08:00",
      "end_at": "2030-01-11T10:00:00+08:00"
    }
  ]
}
```

| 欄位 | 規則 |
|---|---|
| items | 必填，1–50 個項目 |
| items[].equipment_id | 必填，嚴格整數 ID；同型號不能重複出現在同筆預約 |
| items[].quantity | 必填，嚴格整數 1–1000；整筆總件數不可超過 1000 |
| items[].start_at / end_at | 必填，含時區；開始不可早於現在，結束必須晚於開始 |

- 所有項目在單一寫入交易中重新驗證上架狀態、價格及庫存，依可用 unit_id 順序分配不同實體器材。任一項失敗整筆回滾。
- 建立一筆 Booking，並為每一實體件數建立一筆 Rental；不是每一型號只有一筆 Rental。
- 初始 booking.status=pending_payment，rental.status=pending，付款期限為建立時起 15 分鐘。
- 價格快照與總價由伺服器計算（總金額超過 SQLite 整數上限回 422）；不得指定租借人、付款狀態、實體器材、金額、訂單編號或期限。
- 成功 201 BookingRead；庫存不足 409，型號未上架或不存在 404，格式或時段錯誤 422。
- 本操作沒有 HTTP idempotency key；不要因網路逾時便自動重送建立預約，應先確認是否已有訂單。

BookingRead 例：

```json
{
  "booking_id": 12,
  "booking_number": "BK-0123456789ABCDEF0123456789ABCDEF",
  "total_amount": 1000,
  "status": "pending_payment",
  "payment_deadline_at": "2030-01-09T02:15:00Z",
  "created_at": "2030-01-09T02:00:00Z",
  "rentals": [
    {
      "rental_id": 31,
      "equipment_id": 1,
      "equipment_name": "Sony A7 IV",
      "daily_rate_at_booking": 1000,
      "start_at": "2030-01-10T02:00:00Z",
      "end_at": "2030-01-11T02:00:00Z",
      "rental_days": 1,
      "rental_hours": 24,
      "rental_amount": 1000,
      "status": "pending"
    }
  ]
}
```

舊訂單 rental_hours=null，保留原本 rental_days、daily_rate_at_booking 與 rental_amount，不重新計價。新訂單 rental_hours 為計費時數，付款與退款仍以已儲存金額為準。

booking_number 格式由服務產生，不應由前端自行組合或解析。payment_deadline_at 可以是 null。

### GET /api/v1/bookings/me

啟用且已驗證身分即可，只查本人。支援 limit、offset（見 1.1）；依 created_at DESC、booking_id DESC 排序。未建立本地身分映射或無訂單時為 []。

BookingSummary[] 的單一元素：

```json
{
  "booking_id": 12,
  "booking_number": "BK-0123456789ABCDEF0123456789ABCDEF",
  "total_amount": 1000,
  "status": "pending_payment",
  "payment_deadline_at": "2030-01-09T02:15:00Z",
  "created_at": "2030-01-09T02:00:00Z",
  "rental_count": 1
}
```

rental_count 為實體租借紀錄數，不是器材型號數。摘要無 rentals 陣列。

### GET /api/v1/bookings/{booking_id}

只查本人，成功為 200 BookingRead；不存在或非本人訂單一致回傳 404 `booking_not_found`。明細按 rental_id 遞增排列。

### POST /api/v1/bookings/{booking_id}/payments/mock

模擬金流付款，只在後端設定 `RENTAL_PAYMENT_MODE=mock` 時可用，否則回傳 503 `payment_unavailable`。不會實際扣款，也不會連線任何外部金流。只允許 Customer 為本人的訂單付款，Admin 與 Owner 為 403 `permission_denied`。

Body：`{"outcome": "success" | "failure"}`，不接受其他欄位。

| 情境 | 行為 |
|---|---|
| `success` | 在同一個寫入交易內建立 `provider=mock` 的 Payment，並執行與真實金流通知相同的付款確認檢查（金額、期限、器材分配、重複付款）。成功後 Payment 為 paid，Booking 與所有 Rental 改為 confirmed，回傳 200 BookingRead。任何檢查失敗都整筆回滾，不留下付款紀錄 |
| `failure` | 建立一筆 failed 的 Payment，Booking 維持 pending_payment，回傳 200 BookingRead。可在期限內再付款；failed 付款不會阻擋取消或逾期釋放 |
| 不存在或非本人訂單 | 404 `booking_not_found` |
| Booking 不是 pending_payment | 409 `booking_not_payable` |
| 付款期限已到 | 409 `payment_deadline_passed` |
| 已有 pending、paid 或退款相關付款 | 409 `booking_payment_requires_review` |

### 綠界 ECPay 信用卡付款

設定 `RENTAL_PAYMENT_MODE=ecpay` 及 `ECPAY_MERCHANT_ID`、`ECPAY_HASH_KEY`、`ECPAY_HASH_IV`、`ECPAY_ENV`（stage / production）。只使用信用卡（`ChoosePayment=Credit`），因為 ATM、超商付款要數天後才入帳，超過 15 分鐘付款期限。

1. `POST /api/v1/bookings/{booking_id}/payments/ecpay`（本人 Customer，無 body）：建立 pending 的 `provider=ecpay` Payment，Booking 改為 `payment_verifying`，回傳 `{"action_url", "fields"}`。前端把 fields 以 POST 表單送到 action_url。`payment_verifying` 不受付款期限逾期影響，避免顧客在期限邊緣付款成功卻被釋放器材。錯誤：`booking_not_payable`、`payment_deadline_passed`、`booking_payment_requires_review`、`payment_amount_invalid`（409），`payment_unavailable`（503）。
2. 綠界回報付款結果，兩個入口都必須通過 CheckMacValue 與 MerchantID 驗證，重送也不會重複處理：
   - `POST /api/v1/payments/ecpay/notify`（ReturnURL）：綠界伺服器直接通知，處理後回應 `1|OK`。綠界必須連得到這個網址，因此需要設定公開的 `RENTAL_PUBLIC_BASE_URL`；本機沒有公開網址時收不到。
   - `POST /api/v1/payments/ecpay/result`（OrderResultURL）：顧客瀏覽器付款後帶結果回來，本機也能使用。處理後 303 轉址到 `#bookings/{booking_id}`。
3. `POST /api/v1/bookings/{booking_id}/payments/ecpay/refresh`（本人 Customer）：以 QueryTradeInfo 向綠界查詢並套用結果。`TradeStatus=1` 確認付款；查無訂單（顧客沒送出付款頁），或建立超過 10 分鐘仍未付款，視為放棄，Payment 改 failed、Booking 回到 pending_payment（若已過期限即顯示 expired）。查詢失敗為 503 `payment_query_unavailable`。

核准綠界付款的取消申請（`POST /api/v1/admin/bookings/{booking_id}/cancellation`，`approve`）會直接向綠界退刷：先把 Booking 與 Payment 標為 `refunding` 並提交，再呼叫綠界，避免連線等待時鎖住資料庫，也防止重複退款。退款成功後改為 canceled / refunded 並釋放器材；綠界明確拒絕時回到 cancel_requested / paid，回 409 `refund_failed`（message 帶綠界原因）；結果不明時維持 refunding，回 503 `refund_uncertain`，可再次核准重試（此時不能駁回）。

4. `POST /api/v1/bookings/{booking_id}/payments/ecpay/abandon`（本人 Customer）：顧客放棄進行中的付款（例如關掉付款頁）。先向綠界查詢：已付款就直接確認；否則 Payment 改 failed、Booking 立即回到 pending_payment，可重新付款或取消。查詢失敗為 503 `payment_query_unavailable`，不會盲目釋放；沒有進行中的付款為 409 `payment_not_in_progress`。

已放棄或已釋放的付款若之後仍在舊付款頁完成，會先記錄綠界交易編號（防止重送通知時重複退款），再自動向綠界退款；退款失敗時 Payment 標為 `refund_failed`，需人工處理。

前端以彈出視窗開啟綠界付款頁，預約頁保持開啟；視窗關閉或在視窗內按「返回商店」後，預約頁才向綠界查詢結果。彈出視窗被封鎖時改在同一分頁付款。

付款成功時沿用 `confirm_payment_locked` 的所有檢查。若綠界已扣款但訂單無法確認（例如器材已進維護），Payment 仍記為 paid、Booking 維持 payment_verifying，需人工處理退款。綠界後台的「模擬付款」（`SimulatePaid=1`）只在 stage 接受。

### POST /api/v1/bookings/{booking_id}/cancel

只允許本人執行，不需 body，成功為 200 BookingRead。

| 當前情境 | 行為 |
|---|---|
| pending_payment，均為 pending 租借且付款紀錄無須審查 | 期限未到：改 canceled；期限已到：改 expired。所有 Rental 改 canceled，產生取消事件 |
| confirmed 且均為 confirmed 租借 | Booking 改 cancel_requested；不取消 Rental、不釋放器材、不直接退款 |
| canceled / expired / cancel_requested | 若其餘基本檢查通過，回傳現有結果、不重複執行 |
| 無租借項目、已借出、已歸還、付款紀錄需審查、其他不允許狀態 | 409 |
| 不存在或非本人 | 404 |

未付款過期的顯示狀態：若付款期限已到，且至少有一筆 Rental、所有 Rental 都為 pending、沒有付款紀錄或所有付款均為 failed / expired，GET 回應將 Booking 顯示 expired、pending Rental 顯示 canceled，不表示 GET 已實際寫入資料庫。付款驗證中或其他需審查的付款不得僅依倒數時間判為過期。實際寫入由適當的寫入流程執行。

### 訂單與租借的回應狀態

Booking.status：pending_payment、payment_verifying、confirmed、cancel_requested、cancel_rejected、refunding、canceled、expired、completed。

Rental.status：pending、confirmed、checked_out、returned、canceled。

這是資料模型容許的字串集合，不代表每個狀態均已有 HTTP 轉換端點。借出後 Booking 仍為 confirmed；前端須以 rentals[].status 判別是否已取件。取消申請不等於退款完成。

## 7. 管理員租借作業

### GET /api/v1/admin/bookings

權限：`view_rentals`。Query：

| 參數 | 必填 | 說明 |
|---|---|---|
| booking_status | 否 | 6 節列出的 Booking.status 之一，最大 40 字元 |
| keyword | 否 | 最大 100 字元，搜尋訂單編號或使用者名稱（去頭尾空白，字面子字串比對） |
| limit | 否 | 預設 50，1–100 |
| offset | 否 | 預設 0，0–9223372036854775807 |

依 created_at DESC、booking_id DESC 排序。pending_payment / expired 的篩選依有效顯示狀態；無效狀態為 422。
回傳 AdminBookingSummary[]，每項為 BookingSummary 加上 user_id（本地 ID，整數）與 username（字串）：

```json
[
  {
    "booking_id": 12,
    "booking_number": "BK-0123456789ABCDEF0123456789ABCDEF",
    "total_amount": 1000,
    "status": "confirmed",
    "payment_deadline_at": "2030-01-09T02:15:00Z",
    "created_at": "2030-01-09T02:00:00Z",
    "rental_count": 1,
    "user_id": 8,
    "username": "customer_example"
  }
]
```

### GET /api/v1/admin/bookings/{booking_id}

權限：`view_rentals`。成功 200 AdminBookingRead，不存在 404。
AdminBookingRead 包含 BookingRead 的所有欄位，另加 user_id、username；其中 rentals 元素改為 AdminRentalRead（RentalRead 加 unit_id、asset_tag、unit_status）。實體器材欄位表示目前資料，不是歷史狀態快照。

### POST /api/v1/admin/bookings/{booking_id}/checkout

權限：`checkout_rentals`。無 body。整筆訂單一次借出，不提供部分借出。

- Booking 必須 confirmed 或 cancel_rejected（取消申請被駁回）；恰有一筆已驗證的 paid 付款，金額正確且具有 paid_at 與非空白 provider_trade_no；其他付款只能為 failed 或 expired。
- 所有 Rental 均 confirmed，且每件器材的 start_at ≤ 現在時間 < end_at。
- 實體器材必須 available、分配不得重複，無其他未歸還借出與衝突租借占用。
- 全部成功才將 Rental 改為 checked_out 並建立對應事件，Booking 保持原狀態（confirmed 或 cancel_rejected），unit_status 不因借出改為其他狀態。
- 在基本訂單及付款驗證通過後，已全部 checked_out 的訂單重送會回傳目前結果，不重複產生事件。
- 成功 200 **BookingRead**（不是 AdminBookingRead）。404 找不到訂單；409 條件不符、分配器材缺失或衝突。需要管理員欄位時重新 GET 管理員詳情。

### POST /api/v1/admin/bookings/{booking_id}/return

權限：`return_rentals`。無 body。整筆一次歸還。

- Booking 為 confirmed 或 cancel_rejected，且所有 Rental 都 checked_out；允許提前歸還或逾期歸還（now > end_at 標記逾期）；不重新要求付款驗證。
- 成功將所有 Rental 改 returned、Booking 改 completed，產生歸還事件。
- 未退役的實體器材進入新維護週期並等待檢查；已退役保持 retired。不得直接視為恢復可租。
- 已 completed 且全部 returned 時重送，回傳既有結果，不新增維護週期或事件。
- 成功 200 **BookingRead**；訂單不存在 404，分配器材缺失、狀態異常／衝突 409。管理員詳情及器材狀態須另外透過讀取 API 更新。

### POST /api/v1/admin/bookings/{booking_id}/cancellation

權限：`cancel_rentals`（需同時具有 `view_rentals`；Owner 不需授權）。審核顧客對已付款預約提出的取消申請。

Body：`{"decision": "approve" | "reject"}`，不接受其他欄位。只有 Booking 為 `cancel_requested` 且所有 Rental 仍為 confirmed（尚未借出）時可審核，否則 409 `booking_not_reviewable` 或 `invalid_rental_status`。

| decision | 行為 |
|---|---|
| `approve` | 訂單必須恰有一筆 paid 付款且金額等於訂單總額，且沒有其他需要核對的付款。付款改為 refunded，Booking 與所有 Rental 改為 canceled，每筆 Rental 產生 canceled 事件（notes「取消申請核准，已退款」），器材立即釋放 |
| `reject` | Booking 改為 cancel_rejected，Rental 維持 confirmed，付款維持 paid。顧客不能再次申請取消；之後可照常借出、歸還，借出不會改變 Booking 狀態 |

自動退款只支援 `mock` 與 `local_demo` 付款；其他金流的付款回 409 `refund_unavailable`，資料不變，需人工處理。成功 200 **BookingRead**；訂單不存在 404。

### GET /api/v1/admin/bookings/{booking_id}/events

權限：`view_rentals`。支援 limit、offset，依 occurred_at ASC、event_id ASC；訂單存在但無事件回 []，不存在回 404。

RentalEventRead[] 示例：

```json
[
  {
    "event_id": 51,
    "rental_id": 31,
    "booking_id": 12,
    "unit_id": 21,
    "asset_tag": "CAM-021",
    "event_type": "checked_out",
    "occurred_at": "2030-01-10T02:00:00Z",
    "notes": "器材借出"
  }
]
```

依每筆 Rental 查詢已落地的事件，包含 confirmed、checked_out、returned、canceled 等本版流程所產生的類型。notes 可為 null。asset_tag 由現有實體器材資料取得。此端點不是完整的帳號稽核或付款交易紀錄；取消申請等行為不保證有事件，GET 顯示過期也不會自行新增事件。

## 8. 器材檢查與恢復出租

### POST /api/v1/equipment-units/{unit_id}/inspections

權限：`update_equipment`。Body：

```json
{
  "rental_id": 31,
  "inspection_result": "passed",
  "damage_level": 0,
  "notes": "功能檢查正常",
  "usage_days_since_service": 1
}
```

| 欄位 | 必填 | 規則 |
|---|---|---|
| rental_id | 否 | null 或嚴格整數 ID；如提供須為該器材的已歸還租借紀錄 |
| inspection_result | 是 | passed / failed |
| damage_level | 是 | 嚴格整數 0–3；passed 只允許 0 或 1 |
| notes | 否 | null 或最多 2000 字元字串，去頭尾空白 |
| usage_days_since_service | 否 | null 或嚴格整數 0–9223372036854775807 |

- 僅可檢查維護中的器材，且無 checked_out 租借，已建立有效維護週期。
- 伺服器由可信任身分設定 inspector_id、現在時間設定 inspected_at、目前週期設定 maintenance_cycle。不得由 client 指定。
- 建立檢查不變更 unit_status；即使 passed 仍需獨立 release。
- 成功 201 InspectionRead，器材或指定租借不存在 404，狀態／租借關聯／週期衝突依 service 回傳，無效輸入 422。

InspectionRead 示例：

```json
{
  "inspection_id": 71,
  "unit_id": 21,
  "rental_id": 31,
  "inspector_id": 9,
  "inspected_at": "2030-01-11T03:00:00Z",
  "inspection_result": "passed",
  "damage_level": 0,
  "notes": "功能檢查正常",
  "usage_days_since_service": 1,
  "maintenance_cycle": 1
}
```

rental_id、notes、usage_days_since_service 及 maintenance_cycle 可為 null（舊檢查的週期可能為 null）。新檢查的 maintenance_cycle 由伺服器指定為有效的正整數。

### GET /api/v1/equipment-units/{unit_id}/inspections

權限：`view_products_inventory`。支援 limit、offset，包含歷史週期的所有檢查（即使器材已退役也可查）。依 inspected_at DESC、inspection_id DESC。200 InspectionRead[]；器材不存在 404；沒有檢查 []。

### POST /api/v1/equipment-units/{unit_id}/release

權限：`update_equipment`。無 body；成功 200 EquipmentUnitRead。

器材須為 maintenance 且無未歸還借出，維護週期及時間有效。依該器材全部檢查紀錄的 inspected_at DESC、inspection_id DESC 選最新一筆，必須同時符合：

1. 最新檢查屬於本次 maintenance_cycle。
2. maintenance_started_at ≤ inspected_at ≤ 現在時間。
3. inspection_result=passed 且 damage_level 為 0 或 1。

不能挑選較舊的通過紀錄來略過最新失敗結果。成功改 available、清除 maintenance_started_at，保留 maintenance_cycle 及歷史檢查。退役、目前非維護、尚未檢查、舊週期、未通過、時間異常等為 409；不存在 404。重複 release 已 available 的器材為 409，不是重複成功。

## 9. 回應欄位型別補充

上文 JSON 示例已列出回應完整欄位。下列為易混淆欄位的型別及意義：

| Schema | 欄位 | 型別 |
|---|---|---|
| BookingRead / BookingSummary | booking_id、total_amount | integer |
| BookingRead / BookingSummary | booking_number、status | string |
| BookingRead / BookingSummary | created_at | datetime string |
| BookingRead / BookingSummary | payment_deadline_at | datetime string 或 null |
| BookingRead | rentals | RentalRead[] |
| BookingSummary | rental_count | integer |
| RentalRead | rental_id、equipment_id、daily_rate_at_booking、rental_days、rental_amount | integer |
| RentalRead | equipment_name、status | string |
| RentalRead | start_at、end_at | datetime string |
| AdminBookingRead / AdminBookingSummary | user_id、username | integer、string |
| AdminRentalRead | unit_id、asset_tag、unit_status | integer、string、string |
| RentalRead | rental_hours | integer 或 null（舊制） |
| AvailabilityRead | equipment_id、total_units、available_quantity、requested_quantity、rental_days、rental_hours、daily_rate、estimated_unit_amount、estimated_total_amount | integer |
| AvailabilityRead | start_at、end_at、can_rent | datetime string、datetime string、boolean |
| RentalEventRead | event_id、rental_id、booking_id、unit_id | integer |
| RentalEventRead | asset_tag、event_type、occurred_at | string、string、datetime string |
| RentalEventRead | notes | string 或 null |
| InspectionRead | inspection_id、unit_id、inspector_id、damage_level | integer |
| InspectionRead | rental_id、usage_days_since_service、maintenance_cycle | integer 或 null |
| InspectionRead | inspected_at、inspection_result、notes | datetime string、enum string、string 或 null |

BookingRead、BookingSummary 的基本欄位相同，但前者是 rentals、後者是 rental_count，不要假定兩者都有。顧客端不回傳 user_id、username、unit_id、asset_tag、unit_status 或付款交易資訊。

## 10. 錯誤回應

已定義租借業務錯誤的格式：

```json
{
  "error_code": "authentication_unavailable",
  "message": "身分驗證服務目前無法使用",
  "details": null
}
```

| HTTP status | 一般意義 |
|---|---|
| 401 | 需登入（authentication_required） |
| 403 | 帳號停用（account_inactive）、權限不足或 cookie 寫入來源不符（permission_denied） |
| 404 | 查不到指定資源；私人訂單亦用於非本人 |
| 409 | 狀態、庫存、交易、身分映射等衝突 |
| 422 | 輸入格式或業務參數無效（常見 validation_error） |
| 503 | 身分驗證服務未啟用或暫時無法使用（authentication_unavailable） |

details 可為 null 或物件；多數租借 service 錯誤使用 {}，器材目錄 404 可含 equipment_id。前端應使用 HTTP status 與 error_code 處理，message 作為提示，不依賴中文文字判斷。未知路由、框架未攔截錯誤、網路錯誤、5xx 不保證符合上述 envelope；需有通用錯誤處理。

## 11. 尚未開放的 HTTP 介面

| 項目 | 此版本狀態 |
|---|---|
| 金流付款確認 | 已有內部 confirm_booking_payment 與 validate_reserved_units service，非 HTTP API；必須由可信金流驗證後呼叫 |
| 真實金流付款發起／callback／退款／付款查詢 | 未公開；目前只有模擬金流付款與模擬退款 |
| 真實金流退款完成通知／修改預約 | 未公開 |
| 器材型號新增／編輯／刪除及實體器材刪除 | 未公開於本版本 |
| 部分借出／歸還、延長租期、換器材 | 未公開 |
| 管理概覽統計 | 未公開 |

禁止為上述功能推測 URL 或從前端直接修改資料庫狀態。後續新增有關端點時應同步更新 OpenAPI、測試與文件。

## 12. 目前前端的接口對應

| 現有檔案 | 已有能力 | 下一步串接 |
|---|---|---|
| frontend/src/main.jsx | hash 導覽、health check、可信登入摘要與管理頁入口 | 統計 API 待接 |
| frontend/src/pages/equipmentData.js | fetch 器材列表／詳情、逾時、載入與重試 | 沿用既有 API 路徑，不重新做器材目錄 |
| frontend/src/pages/EquipmentListPage.jsx | 真實器材列表、前端搜尋／分類 | 保留 |
| frontend/src/pages/EquipmentDetailPage.jsx | 真實詳情、照片、租金顯示、傳入 equipment_id | 保留 |
| frontend/src/pages/EquipmentAvailability.jsx | 可租查詢、台灣時區、數量及預約建立 | 真實帳號及金流驗收 |
| frontend/src/pages/CustomerHome.jsx | 首頁及租借流程、帳號入口 | 真實 Sheets 驗收 |

現有器材列表與詳情直接以 NT$ 顯示 daily_rate（未做比例轉換）。新金流介面仍需明確確認整數金額的幣別和單位，不可從既有 UI 標籤推論所有新交易介面的貨幣契約。前端使用 React 原生 fetch 與 hash 導覽，無需為本次文件引入額外套件。

## 13. 驗證及更新方式

在專案根目錄、開發容器健康後以 PowerShell 檢查：

```powershell
$openapi = Invoke-RestMethod http://127.0.0.1:8000/openapi.json
$openapi.paths.PSObject.Properties.Count
$openapi.paths.PSObject.Properties | ForEach-Object {
    $path = $_.Name
    $_.Value.PSObject.Properties | ForEach-Object {
        "{0} {1}" -f $_.Name.ToUpper(), $path
    }
}
Invoke-RestMethod http://127.0.0.1:8000/api/health
```

Phase 9 增加 GET /api/v1/auth/me；Phase 10 再增加 7 條風險／保養路徑、8 個操作，合計 26 paths、29 HTTP operations。OpenAPI 描述 schema 與路由；權限及服務限制同時以實際 router/service 為準。預設未配置帳號時受保護端點 503；已配置後依 session 與服務狀態分別回 401／403／503，不應繞過驗證。新增端點或修改契約時須同步更新本文件。


## 14. 風險與保養 API

第 2 節的八個操作均要求可信管理身分，並回傳 Cache-Control: no-store。警示列表與保養紀錄使用 limit（預設 50，1–100）及正整數 cursor；依各自 ID 遞減排序，下一頁傳回上一頁 next_cursor，沒有下一頁時為 null。警示可另以 status、alert_type、severity（low / medium / high）篩選；三者可組合，先篩選再分頁。未指定 severity 時仍回傳其他既有嚴重程度。所有操作成功均為 200；掃描不接受身分欄位。

完整的 request、response、狀態轉換、保養時間、門檻及安全限制見 [RISKS.md](RISKS.md)。前端不得從警示自行修改租借、付款、器材狀態或假造保養紀錄。後端啟動後會立即掃描一次，之後依 `RISK_SCAN_INTERVAL_SECONDS` 自動掃描（預設 300 秒，0 為停用）；授權管理員也可手動觸發。

### 檢查寫入冪等性（Phase 12.8.7.5）

既有 POST 檢查端點支援單一選填 Header `Idempotency-Key`（標準帶連字號 UUID，大小寫正規化）；新前端每次新檢查使用 UUID v4。舊客戶端不帶鍵仍可建立紀錄，但不具冪等保證，不可盲目重送。沒有新增另一個檢查端點。

新版前端一併送出 `X-Inspection-Cycle`（畫面取得的正整數週期）與 `X-Inspection-Actor`（URL 編碼 JSON 字串陣列：[登入模式, 帳號名稱]）。兩者皆為操作前置條件，不是授權來源；不得覆寫伺服器身分或週期。兩者僅能搭配冪等鍵。未帶週期的舊呼叫仍依伺服器現況檢查。

- 第一次有效請求：201，建立一筆檢查；若損壞程度達門檻，風險警示與檢查同一交易寫入。
- 同一鍵、同一可信任檢查人、同一器材及同一正規化五個 body 欄位（如提供週期也必須與原紀錄一致）：201 與原始 InspectionRead 完全相同；不新增檢查／警示，不更新器材，也不重設時間或週期。即使器材已恢復出租或進入新週期亦同；舊檢查仍不可解除新週期維護。
- 同鍵不同人／器材／資料／指定週期：409 `idempotency_conflict`，不揭露原紀錄。鍵無效或重複 Header：422 `invalid_idempotency_key`；週期格式錯誤：422 `invalid_inspection_cycle`；操作者格式錯誤：422 `invalid_inspection_actor`；新寫入週期不符：409 `inspection_cycle_mismatch`；帳號前置條件不符：409 `inspection_actor_mismatch`。
- 每次請求（包含重播）仍經原登入與權限驗證；不得以鍵代替權限。失敗交易不占用鍵。SQLite 寫入交易鎖與唯一索引共同防止並行重複建立。
- Migration `0010_inspection_idempotency` 僅增加 nullable `inspections.request_key` 及唯一索引；歷史紀錄為 NULL，API 回應不公開鍵。已有非 NULL 鍵時禁止降級，避免遺失重送保護。

前後端應一起部署，避免由舊後端忽略新 Header。重送的保證限於同一鍵，並非所有內容相同的檢查都自動去重。

## 15. 線上客服

右下角的客服視窗只在顧客登入後顯示，先由規則式 FAQ 機器人回答（關鍵字比對，不讀取也不修改任何訂單），答不出來或顧客要求時可轉真人客服。

| 方法 | 路徑 | 權限 | 說明 |
|---|---|---|---|
| POST | `/api/v1/support/bot` | 公開 | `{"message"}` → `{"answer", "suggestions", "handoff_suggested"}`，訊息上限 1000 字 |
| GET | `/api/v1/support/faq` | 公開 | 常見問題（快速提問按鈕） |
| GET | `/api/v1/support/conversation` | Customer 本人 | `{"conversation": ConversationRead \| null}`，只回傳進行中的對話；前端開啟視窗時每 4 秒、關閉時每 20 秒輪詢 |
| POST | `/api/v1/support/conversation` | Customer 本人 | 轉真人客服：`{"transcript": [{"sender": "customer"\|"bot", "body"}], "message"?}`。轉接前最多 20 則機器人對話會存成一則系統訊息，供客服參考（由顧客端提供，僅作參考）。已有進行中對話時沿用同一段 |
| POST | `/api/v1/support/conversation/messages` | Customer 本人 | `{"body"}` |
| POST | `/api/v1/support/conversation/close` | Customer 本人 | 結束對話 |
| GET | `/api/v1/admin/support/conversations?status=open\|closed` | `handle_support` | 最多 100 筆；等待中的排最前，`awaiting_reply` 表示最後一則是顧客訊息或尚未回覆 |
| GET | `/api/v1/admin/support/conversations/{id}` | `handle_support` | 對話與全部訊息 |
| POST | `/api/v1/admin/support/conversations/{id}/messages` | `handle_support` | `{"body"}`，狀態由 waiting 變 active |
| POST | `/api/v1/admin/support/conversations/{id}/close` | `handle_support` | 結束對話 |

對話狀態為 `waiting`（已轉接、等待客服）、`active`（客服已回覆）、`closed`。每位顧客同時只有一段進行中的對話（資料庫部分唯一索引），每段最多 300 則訊息。客服回覆頁面為前端 `#admin/support`。
