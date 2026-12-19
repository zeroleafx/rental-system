# 租借管理錯誤代碼規格

基準：feature/rental-management，Phase 10.7 已驗證程式碼快照（租借業務錯誤沿用 ecf5ba9）。以已提供的 Router、Service、Auth dependency 原始碼為準；搭配 [API.md](API.md)、[PERMISSIONS.md](PERMISSIONS.md)、[STATE_TRANSITIONS.md](STATE_TRANSITIONS.md)。

## 1. 回應約定

已攔截的業務錯誤為 JSON 物件：

```json
{"error_code":"insufficient_inventory","message":"指定租借時段的可用器材數量不足","details":{}}
```

Auth dependency 的 HTTPException 由對應 router 展平，details 為 null；其他 service 錯誤通常為 {}；公開器材詳情的 equipment_not_found 可帶 {"equipment_id":1}。不要假設 details 一定是物件或有欄位級錯誤。未匹配 URL、框架錯誤、未攔截例外、代理錯誤及非 JSON 回應不保證此格式。

| HTTP | 意義 | 前端處理 |
|---|---|---|
| 401 | 未登入 | 提示登入，不自動重送寫入 |
| 403 | 未啟用、缺權限或 cookie 寫入來源不符 | 提示原因、重新確認權限，不以 UI 繞過 |
| 404 | 資源不存在或私人訂單非本人 | 顯示找不到，不透露他人訂單 |
| 409 | 業務狀態、資料或交易衝突 | 保留輸入、重新讀取相關資料；必要時人工核對 |
| 422 | 格式／參數不合規 | 顯示提示並修正輸入 |
| 503 | AuthProvider 不可用 | 提示服務未就緒或暫時不可用，不當成未登入 |

未配置帳號時保留 UnavailableAuthProvider（503）；已配置的 DjangoAuthProvider 依有效 session、帳號啟用與服務狀態回 401／403／503。GET /api/v1/auth/me 的已處理認證錯誤有 Cache-Control: no-store。Django 私有 service_forbidden（403）由 FastAPI 視為 authentication_unavailable（503），不是瀏覽器管理權限錯誤。

## 2. 錯誤代碼索引

下表依 HTTP status 與 error_code 排列；同一 code 可能有多個訊息或 HTTP status。訊息列取自實際程式（同一 code 的不同訊息合併）；不是每個分支都必然能從公開 HTTP 到達。來源列為相對模組檔名。內部付款確認 service 沒有 HTTP 路由，其 status_code 是內部例外屬性，不是已公開的 HTTP 回應。

### 401

| error_code | 程式訊息（亦說明觸發原因） | 來源 |
|---|---|---|
| `authentication_required` | 請先登入 | `dependencies.py` |

### 403

| error_code | 程式訊息（亦說明觸發原因） | 來源 |
|---|---|---|
| `account_inactive` | 此帳號尚未啟用；此帳號已停用 | `dependencies.py`, `inspection_service.py`, `maintenance_service.py`, `rental_service.py` |
| `permission_denied` | 無法驗證操作來源；只有顧客可以建立租借預約；您沒有執行此操作的權限；您的角色無法執行此操作；沒有執行此器材檢查操作的權限；沒有執行此租借操作的權限；沒有恢復器材出租的權限；沒有查看租借訂單的權限 | `dependencies.py`, `inspection_service.py`, `maintenance_service.py`, `rental_service.py` |

### 404

| error_code | 程式訊息（亦說明觸發原因） | 來源 |
|---|---|---|
| `booking_not_found` | 找不到指定的租借訂單；找不到指定租借訂單 | `payment_confirmation_service.py`, `rental_service.py` |
| `equipment_not_found` | 找不到上架的器材；找不到對應的器材商品 | `availability_service.py`, `equipment.py`, `equipment_unit_service.py` |
| `equipment_unit_not_found` | 找不到指定的實體器材 | `equipment_unit_service.py`, `inspection_service.py`, `maintenance_service.py` |
| `payment_not_found` | 找不到對應的付款紀錄 | `payment_confirmation_service.py` |
| `rental_not_found` | 找不到指定的租借紀錄 | `inspection_service.py` |

### 409

| error_code | 程式訊息（亦說明觸發原因） | 來源 |
|---|---|---|
| `booking_already_started` | 已借出或已歸還的訂單無法取消 | `rental_service.py` |
| `booking_checkout_conflict` | 器材借出時發生資料衝突 | `rental_service.py` |
| `booking_conflict` | 取消訂單時發生資料衝突；預約資料與既有資料發生衝突 | `rental_service.py` |
| `booking_has_no_rentals` | 此訂單沒有租借項目 | `payment_confirmation_service.py`, `rental_service.py` |
| `booking_not_cancelable` | 目前的訂單狀態不允許取消 | `rental_service.py` |
| `booking_not_checkoutable` | 只有已確認的訂單才能借出器材 | `rental_service.py` |
| `booking_not_confirmable` | 目前訂單狀態不允許確認付款 | `payment_confirmation_service.py` |
| `booking_not_payable` | 目前訂單狀態不允許付款 | `mock_payment_service.py` |
| `booking_not_reviewable` | 只有取消申請中的訂單可以審核 | `rental_service.py` |
| `booking_not_returnable` | 目前訂單狀態不允許執行一般歸還流程 | `rental_service.py` |
| `booking_payment_not_verified` | 訂單尚未完成有效付款確認 | `rental_service.py` |
| `booking_payment_requires_review` | 此訂單存在其他需要核對的付款紀錄；訂單存在其他需要核對的付款紀錄 | `payment_confirmation_service.py`, `rental_service.py` |
| `booking_return_conflict` | 器材歸還時發生資料衝突 | `rental_service.py` |
| `duplicate_asset_tag` | 此實體器材編號已存在 | `equipment_unit_service.py` |
| `duplicate_provider_trade_no` | 此金流交易編號已被其他付款紀錄使用 | `payment_confirmation_service.py` |
| `duplicate_reserved_unit` | 訂單內存在重複分配的實體器材 | `payment_confirmation_service.py`, `rental_service.py` |
| `equipment_damage_not_acceptable` | 器材損壞程度不符合出租條件 | `maintenance_service.py` |
| `equipment_release_conflict` | 恢復出租時發生資料衝突 | `maintenance_service.py` |
| `equipment_unit_checked_out` | 器材仍在借出中，不能執行檢查；器材仍有尚未歸還的租借紀錄 | `inspection_service.py`, `maintenance_service.py` |
| `equipment_unit_conflict` | 器材資料與既有資料發生衝突 | `equipment_unit_service.py` |
| `equipment_unit_has_active_rentals` | 此器材仍有未完成的租借紀錄 | `equipment_unit_service.py` |
| `equipment_unit_not_in_maintenance` | 器材必須處於維護狀態才能執行檢查；器材目前不在維護狀態 | `inspection_service.py`, `maintenance_service.py` |
| `equipment_unit_not_returned` | 此器材仍有尚未歸還的租借紀錄 | `rental_service.py` |
| `equipment_unit_retired` | 已退役器材不能修改為其他狀態；已退役器材不能執行此檢查流程；已退役器材不能恢復出租；已退役器材不能重新進入維護狀態 | `equipment_unit_service.py`, `inspection_service.py`, `maintenance_service.py` |
| `inspection_conflict` | 器材檢查資料與既有資料發生衝突 | `inspection_service.py` |
| `inspection_cycle_mismatch` | 最新檢查紀錄不屬於本次維護週期 | `maintenance_service.py` |
| `inspection_not_passed` | 最新檢查未通過，不能恢復出租 | `maintenance_service.py` |
| `inspection_rental_unit_mismatch` | 租借紀錄與指定器材不相符 | `inspection_service.py` |
| `inspection_required` | 器材尚未完成檢查；器材必須完成檢查才能恢復可用 | `equipment_unit_service.py`, `maintenance_service.py` |
| `insufficient_inventory` | 指定租借時段的可用器材數量不足 | `rental_service.py` |
| `invalid_booking_payment` | 訂單付款紀錄不完整或金額不一致 | `rental_service.py` |
| `invalid_equipment_unit_status` | 器材目前的狀態不允許進入維護 | `maintenance_service.py` |
| `invalid_inspection_time` | 檢查時間不得早於本次維護開始時間；檢查時間不得晚於目前時間 | `inspection_service.py`, `maintenance_service.py` |
| `invalid_maintenance_cycle` | 器材尚未建立有效的維護週期；器材沒有有效的維護週期；器材維護週期資料不正確 | `inspection_service.py`, `maintenance_service.py` |
| `invalid_maintenance_time` | 維護開始時間不得晚於目前時間 | `maintenance_service.py` |
| `invalid_rental_status` | 租借項目狀態異常，無法取消；租借項目狀態異常，無法申請取消；租借項目狀態異常，無法確認付款；訂單內有器材不符合借出條件；訂單內有器材尚未借出或狀態異常 | `payment_confirmation_service.py`, `rental_service.py` |
| `maintenance_cycle_overflow` | 器材維護週期已達系統上限 | `maintenance_service.py` |
| `payment_amount_invalid` | 訂單金額無法使用線上付款（綠界金額須大於 0） | `ecpay_payment_service.py` |
| `payment_amount_mismatch` | 付款金額與訂單金額不一致 | `payment_confirmation_service.py` |
| `payment_confirmation_conflict` | 付款確認時發生資料衝突 | `payment_confirmation_service.py` |
| `payment_deadline_passed` | 付款期限已過，必須先進行金流核對 | `payment_confirmation_service.py` |
| `payment_not_confirmable` | 目前付款狀態不允許確認 | `payment_confirmation_service.py` |
| `payment_requires_review` | 付款紀錄需要確認，暫時無法取消 | `rental_service.py` |
| `payment_trade_no_mismatch` | 金流交易編號與既有紀錄不一致 | `payment_confirmation_service.py` |
| `rental_not_returned` | 只有已歸還的租借紀錄才能建立歸還檢查 | `inspection_service.py` |
| `rental_not_started` | 尚未到達租借開始時間 | `rental_service.py` |
| `refund_unavailable` | 此付款方式尚不支援自動退款，請人工處理 | `rental_service.py` |
| `rental_period_ended` | 租借時段已經結束 | `payment_confirmation_service.py`, `rental_service.py` |
| `reserved_unit_conflict` | 器材與其他有效租借紀錄發生衝突；訂單器材與其他租借紀錄發生衝突 | `payment_confirmation_service.py`, `rental_service.py` |
| `reserved_unit_not_found` | 找不到訂單分配的實體器材；訂單分配的實體器材不存在 | `payment_confirmation_service.py`, `rental_service.py` |
| `reserved_unit_unavailable` | 訂單分配的器材目前不可使用；訂單分配的實體器材目前不可使用 | `payment_confirmation_service.py`, `rental_service.py` |
| `stale_inspection` | 檢查紀錄早於本次維護開始時間 | `maintenance_service.py` |
| `user_identity_conflict` | 依身分映射例外訊息 | `dependencies.py`, `inspection_service.py`, `rental_service.py` |

### 422

| error_code | 程式訊息（亦說明觸發原因） | 來源 |
|---|---|---|
| `booking_amount_too_large` | 訂單總金額超過系統允許範圍 | `rental_service.py`, `availability_service.py` |
| `invalid_asset_tag` | 器材編號必須為 1 至 100 個字元 | `equipment_unit_service.py` |
| `invalid_booking_status` | 無效的訂單狀態 | `rental_service.py` |
| `invalid_keyword` | 搜尋關鍵字過長 | `rental_service.py` |
| `invalid_maintenance_time` | 維護時間必須使用系統內部 UTC 時間格式 | `maintenance_service.py` |
| `invalid_pagination` | 分頁參數不合法；查詢筆數或分頁參數不正確；訂單分頁參數錯誤 | `inspection_service.py`, `rental_service.py` |
| `invalid_payment_amount` | 付款金額格式錯誤 | `payment_confirmation_service.py` |
| `invalid_provider_trade_no` | 金流交易編號格式錯誤 | `payment_confirmation_service.py` |
| `invalid_quantity` | 租借數量必須介於 1 至 1000 | `availability_service.py` |
| `invalid_rental_period` | 租借結束時間必須晚於開始時間 | `availability_service.py` |
| `rental_hour_required` | 租借起訖時間必須為台灣時間整點 | `availability_service.py` |
| `rental_start_in_past` | 租借開始時間不能早於現在 | `availability_service.py` |
| `timezone_required` | 租借時間必須包含時區 | `availability_service.py` |
| `validation_error` | 器材編號必須是有效的正整數；器材資料格式錯誤；租借查詢資料格式錯誤；預約資料格式錯誤 | `availability.py`, `bookings.py`, `equipment.py`, `equipment_units.py` |

### 503

| error_code | 程式訊息（亦說明觸發原因） | 來源 |
|---|---|---|
| `authentication_unavailable` | 身分驗證服務目前無法使用 | `dependencies.py` |
| `refund_failed` | 綠界拒絕退款，訂單回到取消申請中 | `rental_service.py` |
| `refund_uncertain` | 無法確認綠界退款結果（503），訂單維持退款處理中，可再次核准重試 | `rental_service.py` |
| `support_not_open` | 顧客目前沒有進行中的真人客服對話 | `support_service.py` |
| `support_closed` | 客服對話已結束，不能再回覆 | `support_service.py` |
| `support_not_found` | 找不到客服對話（404） | `support_service.py` |
| `support_conversation_full` | 對話訊息已達 300 則上限 | `support_service.py` |
| `support_conflict` | 同時開啟客服對話等寫入衝突 | `support_service.py` |
| `payment_not_in_progress` | 這筆預約沒有進行中的綠界付款可放棄 | `ecpay_payment_service.py` |
| `payment_query_unavailable` | 暫時無法向綠界查詢付款結果 | `ecpay_payment_service.py` |
| `payment_unavailable` | 目前未啟用付款服務（`RENTAL_PAYMENT_MODE` 不是 `mock`） | `mock_payment_service.py` |

## 3. 各流程前端處理

| 情境／代碼 | 建議處理 |
|---|---|
| validation_error | 核對必填欄位、ID、日期時區、數量、分頁、enum、額外欄位；現有 router 不傳個別 Pydantic 錯誤欄位 |
| timezone_required / invalid_rental_period / rental_start_in_past | 修正時區與時段；前兩者在 HTTP schema 可能先被包成 validation_error；時間須依伺服器校驗 |
| invalid_quantity / invalid_asset_tag / invalid_pagination / invalid_keyword | 修正輸入；HTTP schema 可能先回 validation_error |
| equipment_not_found | 公開端點未上架與不存在一致；新增實體器材時代表型號不存在 |
| insufficient_inventory | 重新查 availability、調整數量／時段；availability 本身不足為 200 can_rent=false，非此錯誤 |
| booking_not_found | 個人頁面不區分非本人和不存在；管理頁重新整理 |
| booking_not_cancelable / booking_already_started / invalid_rental_status | 更新明細、停止不合法取消或交接 |
| payment_requires_review / booking_payment_requires_review / booking_payment_not_verified / invalid_booking_payment | 停止取消或借出；請可信金流核對，不能在前端直接改 paid |
| booking_not_checkoutable / rental_not_started / rental_period_ended | 更新訂單與租借時間，停止借出 |
| duplicate_reserved_unit / reserved_unit_not_found / reserved_unit_unavailable / reserved_unit_conflict / equipment_unit_not_returned | 停止交接或確認付款、查核器材分配與占用；不要自動換器材 |
| booking_not_returnable | 重新讀取整筆訂單，異常狀態需人工核對 |
| duplicate_asset_tag | 要求使用唯一器材編號 |
| equipment_unit_retired | 禁止重啟退役器材 |
| equipment_unit_has_active_rentals / equipment_unit_checked_out | 先核對未完成租借／實際借出，不繞過限制 |
| inspection_rental_unit_mismatch / rental_not_returned | 改選屬於該器材且已歸還的租借 |
| equipment_unit_not_in_maintenance | 重新讀取器材狀態；不重複 release |
| inspection_required | 先建立有效檢查再獨立 release，不以 PATCH 改 available |
| inspection_cycle_mismatch / stale_inspection / inspection_not_passed / equipment_damage_not_acceptable | 以本次維護週期最新有效檢查為準；不得選舊合格紀錄 |
| invalid_maintenance_cycle / invalid_maintenance_time / invalid_inspection_time / maintenance_cycle_overflow / invalid_equipment_unit_status | 維護資料異常，請管理端核對，不由 client 偽造時間或週期 |
| user_identity_conflict | 停止寫入，核對帳號識別與名稱衝突，不以 username 自動綁定 |
| booking_conflict / booking_checkout_conflict / booking_return_conflict / equipment_unit_conflict / inspection_conflict / equipment_release_conflict | 重新讀取狀態、確認實際結果再決定是否重試；不自動重送 |

### 3.1 內部付款確認錯誤

invalid_payment_amount、invalid_provider_trade_no、payment_not_found、payment_amount_mismatch、payment_trade_no_mismatch、duplicate_provider_trade_no、booking_not_confirmable、payment_not_confirmable、payment_deadline_passed、payment_confirmation_conflict 均需在可信金流整合流程處理。其他重用錯誤見索引。不得將這些碼直接視為已存在的付款 HTTP API。晚到付款或交易衝突須留下核對依據，不擅自釋放庫存、退款或改訂單狀態。

### 3.2 傳遞與驗證優先順序

- create_booking 將 availability service 的錯誤原樣轉為 BookingServiceError；手動器材狀態更新、歸還將 enter_maintenance 的錯誤轉為對應 service error。
- EquipmentUnitRoute 同時攔截 EquipmentUnitServiceError、InspectionServiceError、MaintenanceServiceError；BookingRoute 也用於管理員訂單。
- user_identity_conflict 訊息取自 UserIdentityError（例如使用者名稱已被其他帳號使用）；不一定是固定字串。
- invalid_maintenance_time 在 enter_maintenance 是 422（內部 UTC naive 格式），在 release 是 409（維護開始時間在未來）；必須同時判斷 status 與 code。
- 先通過 auth / schema / 業務檢查方可觸發後續錯誤，不承諾多個錯誤同時存在時的固定優先級。
- 非預期資料庫例外會回滾後重新拋出，不保證統一 409 或 JSON。不要捏造 database_locked 等尚未定義的 code。

## 4. 前端通用策略

成功以 HTTP 2xx 與實際 response schema 為準。失敗先讀 HTTP status，安全嘗試解析 JSON，確認 error_code/message 型別後顯示適當提示；未知碼以通用提示處理。不要比對中文訊息作為唯一判斷，不要顯示堆疊、token 或原始伺服器例外。網路中斷／逾時不表示寫入未成功；尤其 POST 建立預約、建立檢查、新增器材等不可盲目自動重送，應先核對現況。已成功的取消、借出、歸還具有特定重複操作處理，但不能推論所有 POST 均冪等。

## 5. 維護與驗證

本文件從提供的原始碼抽取固定 status/code 與訊息（含 router JSONResponse），彙整動態身分映射訊息及轉拋行為。修改錯誤契約時同步更新 API 與前端文件、相關測試；Phase 9.8 已完成完整後端回歸與隔離跨服務認證測試；Phase 9.9 僅更新文件，未改動業務程式。


## 6. Phase 10 新增風險／保養錯誤

| HTTP | error_code | 處理 |
|---|---|---|
| 404 | alert_not_found | 重新載入警示列表 |
| 409 | invalid_status_transition | 重新讀取警示；不可重開 resolved |
| 404 | equipment_category_not_found | 核對真實分類名稱 |
| 404 | equipment_unit_not_found | 核對實體 ID |
| 409 | maintenance_record_not_allowed | 確認當次維護週期及未還租借 |
| 409 | maintenance_record_conflict | 核對既有紀錄與保養時間 |
| 409 / 422 | invalid_service_time | 核對實際操作時間與維護起訖 |
| 409 | user_identity_conflict | 人工核對外部身分映射 |
| 422 | validation_error | 核對欄位及格式 |
| 503 | database_unavailable | 寫入結果先核對，不自動重試 |

風險 route 沿用 error_code、message、details 及身分相關 401/403/503；攔截的回應標記 Cache-Control: no-store。未攔截的框架／網路錯誤不保證同樣格式。詳見 [RISKS.md](RISKS.md)。

### 檢查冪等性（Phase 12.8.7.5）

| HTTP | error_code | 處理 |
|---|---|---|
| 422 | `invalid_idempotency_key` | UUID Header 格式不正確或重複 |
| 422 | `invalid_inspection_cycle` | 週期 Header 格式錯誤或未搭配冪等鍵 |
| 422 | `invalid_inspection_actor` | 操作者前置條件格式錯誤或未搭配冪等鍵 |
| 409 | `idempotency_conflict` | 原鍵與請求人、器材、內容或原週期不符，不揭露原紀錄；人工核對 |
| 409 | `inspection_cycle_mismatch` | 新檢查指定週期與目前週期不符 |
| 409 | `inspection_actor_mismatch` | 目前登入帳號與瀏覽器原檢查不符 |

連線中斷或不明寫入結果後的拒絕不能證明原請求未提交。僅以原鍵、安全凍結的相同資料重送；不得自動產生新鍵。
