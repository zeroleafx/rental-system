# 租借管理角色與權限規格

適用版本：`feature/rental-management`，Phase 10.7 已驗證程式碼快照（租借權限契約沿用 `ecf5ba9`），資料庫 `0006_maintenance_records`。

本文件描述目前實作的授權契約，以及帳號系統整合時需要確認的事項。與 [API.md](API.md) 搭配使用。不以舊分工表判定組員責任，也不修改其他模組的權限定義。

## 1. 角色與基本規則

| 角色 | 程式識別字 | 目前行為 |
|---|---|---|
| 未登入訪客 | 無 | 僅公開 API |
| 顧客 | Customer | 建立預約、查詢及取消本人預約；不能使用管理權限端點 |
| 管理員 | Admin | 依授予的精確 permission 字串使用管理端點；可查詢及取消本人既有預約 |
| 擁有者 | Owner | 通過管理 permission 檢查，不需要逐一授權；仍須符合帳號啟用、資料歸屬及業務條件 |

- 角色字串區分大小寫，不接受自行定義的小寫別名。
- Owner 並不是 Customer 的超集合：建立預約限定 Customer，Admin 與 Owner 都不通過該角色檢查。
- 本人預約端點沒有 Customer 專屬角色限制，但任何角色都只能存取本人既有訂單。
- 停用帳號不通過受保護端點。公開端點沒有身分驗證 dependency，不因帳號停用而拒絕一般公開查詢。
- 管理權限和業務狀態是兩層獨立檢查。有權限不代表必定能執行操作。

## 2. HTTP API 權限矩陣

表中「本人」代表有效身分經 external_user_id 映射後，僅能存取自己的 Booking；「指定權限」代表 Admin 必須持有該列所列的 permission。所有受保護端點皆需要啟用中的可信身分。

| Method | Path | 訪客 | Customer | Admin | Owner | Admin 所需 permission |
|---|---|---|---|---|---|---|
| GET | /api/health | 允許 | 允許 | 允許 | 允許 | — |
| GET | /api/v1/auth/me | 拒絕 | 自身摘要 | 自身摘要 | 自身摘要 | — |
| GET | /api/v1/equipment | 允許 | 允許 | 允許 | 允許 | — |
| GET | /api/v1/equipment/{equipment_id} | 允許 | 允許 | 允許 | 允許 | — |
| GET | /api/v1/equipment/{equipment_id}/availability | 允許 | 允許 | 允許 | 允許 | — |
| GET | /api/v1/equipment-units | 拒絕 | 拒絕 | 指定權限 | 允許 | view_products_inventory |
| GET | /api/v1/equipment-units/{unit_id} | 拒絕 | 拒絕 | 指定權限 | 允許 | view_products_inventory |
| POST | /api/v1/equipment-units | 拒絕 | 拒絕 | 指定權限 | 允許 | manage_equipment |
| PATCH | /api/v1/equipment-units/{unit_id}/status | 拒絕 | 拒絕 | 指定權限 | 允許 | update_equipment |
| POST | /api/v1/equipment-units/{unit_id}/inspections | 拒絕 | 拒絕 | 指定權限 | 允許 | update_equipment |
| GET | /api/v1/equipment-units/{unit_id}/inspections | 拒絕 | 拒絕 | 指定權限 | 允許 | view_products_inventory |
| POST | /api/v1/equipment-units/{unit_id}/release | 拒絕 | 拒絕 | 指定權限 | 允許 | update_equipment |
| POST | /api/v1/bookings | 拒絕 | 允許 | 拒絕 | 拒絕 | — |
| GET | /api/v1/bookings/me | 拒絕 | 本人 | 本人 | 本人 | — |
| GET | /api/v1/bookings/{booking_id} | 拒絕 | 本人 | 本人 | 本人 | — |
| POST | /api/v1/bookings/{booking_id}/cancel | 拒絕 | 本人 | 本人 | 本人 | — |
| GET | /api/v1/admin/bookings | 拒絕 | 拒絕 | 指定權限 | 允許 | view_rentals |
| GET | /api/v1/admin/bookings/{booking_id} | 拒絕 | 拒絕 | 指定權限 | 允許 | view_rentals |
| POST | /api/v1/admin/bookings/{booking_id}/checkout | 拒絕 | 拒絕 | 指定權限 | 允許 | checkout_rentals |
| POST | /api/v1/admin/bookings/{booking_id}/return | 拒絕 | 拒絕 | 指定權限 | 允許 | return_rentals |
| POST | /api/v1/admin/bookings/{booking_id}/cancellation | 拒絕 | 拒絕 | 指定權限 | 允許 | cancel_rentals |
| GET | /api/v1/admin/bookings/{booking_id}/events | 拒絕 | 拒絕 | 指定權限 | 允許 | view_rentals |
| POST | /api/v1/support/bot、GET /api/v1/support/faq | 允許 | 允許 | 允許 | 允許 | — |
| GET/POST | /api/v1/support/conversation（含 /messages、/close） | 拒絕 | 本人 | 拒絕 | 拒絕 | — |
| GET/POST | /api/v1/admin/support/conversations（含 /{id}、/messages、/close） | 拒絕 | 拒絕 | 指定權限 | 允許 | handle_support |
| GET | /api/v1/alerts | 拒絕 | 拒絕 | 指定權限 | 允許 | view_risks |
| PATCH | /api/v1/alerts/{alert_id} | 拒絕 | 拒絕 | 指定權限 | 允許 | view_risks, manage_risks |
| POST | /api/v1/alerts/scan | 拒絕 | 拒絕 | 指定權限 | 允許 | view_risks, manage_risks |
| GET | /api/v1/maintenance-policies | 拒絕 | 拒絕 | 指定權限 | 允許 | view_risks |
| PUT | /api/v1/maintenance-policies/{category} | 拒絕 | 拒絕 | 指定權限 | 允許 | view_risks, manage_risks |
| DELETE | /api/v1/equipment-maintenance-policies/{equipment_id} | 拒絕 | 拒絕 | 指定權限 | 允許 | view_risks, manage_risks |
| GET | /api/v1/equipment-units/{unit_id}/maintenance-records | 拒絕 | 拒絕 | 指定權限 | 允許 | view_risks |
| POST | /api/v1/equipment-units/{unit_id}/maintenance-records | 拒絕 | 拒絕 | 指定權限 | 允許 | view_risks, manage_risks, view_products_inventory, update_equipment |
| GET | /api/v1/equipment-units/{unit_id}/risk-assessment | 拒絕 | 拒絕 | 指定權限 | 允許 | view_risks |

共 26 條路徑、29 個 HTTP 操作：4 個公開、1 個自身身分摘要、1 個 Customer 專屬、3 個本人端點、20 個管理權限端點。已設定 provider 的未登入拒絕通常為 401；預設未配置或服務不可用回 503；見第 5 節。

## 3. 權限字典與帳號系統對應

### 3.1 已由租借後端使用的 permission

| permission | 用途 | HTTP 操作數 |
|---|---|---:|
| view_rentals | 查詢全部租借訂單、管理員詳情及事件 | 3 |
| checkout_rentals | 整筆訂單辦理借出 | 1 |
| return_rentals | 整筆訂單辦理歸還 | 1 |
| view_products_inventory | 查詢實體器材清單、單件資料及檢查歷史；新增保養紀錄的必要權限之一 | 4 |
| manage_equipment | 新增實體器材 | 1 |
| update_equipment | 修改實體狀態、建立檢查、恢復出租；新增保養紀錄的必要權限之一 | 4 |
| view_risks | 讀取風險與保養資料、所有風險端點的共同前置權限 | 8 |
| manage_risks | 更新警示、掃描、設定門檻及新增保養紀錄 | 4 |

目前 FastAPI 使用的是精確字串集合比對，不自行推導權限階層或別名。例如：

- 單獨具有 checkout_rentals 的 Admin，可通過借出端點授權，但不能因此取得訂單列表或詳情的讀取權限。
- 單獨具有 update_equipment 的 Admin，可通過檢查建立及 release 授權，但不能因此讀取檢查清單。
- view_rentals 不包含 checkout_rentals 或 return_rentals；manage_equipment 不包含 update_equipment。
- Customer 即使帶有管理 permission，仍不通過 require_permission 的角色限制。
- 不得將前端頁面可見性當成後端授權。

### 3.2 帳號分支的主次權限

匯入 `origin/feat/account_system` commit `ee2ea24` 後，帳號端租借選項與器材管理選項使用下列名稱：

| 主權限 | 次權限 | 租借後端使用情況 |
|---|---|---|
| view_rentals | edit_rentals | 尚無修改預約端點 |
| view_rentals | checkout_rentals | 已使用 |
| view_rentals | cancel_rentals | `POST /api/v1/admin/bookings/{booking_id}/cancellation` 審核取消申請 |
| view_rentals | return_rentals | 已使用 |
| view_products_inventory | manage_equipment | 已使用 |
| view_products_inventory | update_equipment | 已使用 |
| handle_support | （無次權限） | 客服對話：查看與回覆顧客、結束對話。管理員預設擁有，Owner 可取消 |
| view_risks | manage_risks | 已使用；須同時具備主權限 |

主權限本身也用於對應讀取 API。帳號分支的管理頁面提供 `confirm_rentals` 測試操作，以 view_rentals 檢查該操作；這不代表 FastAPI 有付款確認 HTTP 端點，也不代表僅有查看權就能確認付款。

Django 私有身分 API 從 AdminPermissions 讀取授權，僅輸出允許清單中的有效租借及風險權限：次權限須同時具有所屬主權限，撤銷主權限則次權限不再有效。FastAPI 仍僅比對可信回應中的各端點指定權限，不自行推導階層。

帳號分支的 view_users、view_logs 等其他模組權限，不在本租借 API 權限矩陣內，不推論其完整定義。

### 3.3 舊權限名稱

以實際程式為準，不將舊名視作自動授權的別名：

| 舊名稱（歷史版本） | 現行名稱／處理 |
|---|---|
| view_equipment_units | view_products_inventory |
| manage_equipment_units | manage_equipment |
| update_equipment_status | update_equipment |
| view_orders | view_rentals（帳號端改名） |
| edit_orders | edit_rentals（帳號端改名；租借修改 API 未實作） |
| manage_products | manage_equipment（帳號端改名） |
| manage_inventory | update_equipment（帳號端改名） |

confirm_orders、approve_orders 不應自動映射成付款確認、取消審核或其他敏感操作。歷史名稱只用於整合比對，既有帳號權限資料是否遷移及如何遷移需由團隊確認。

## 4. 身分與資料歸屬

### 4.1 可信身分契約

`backend/app/auth/schemas.py` 的 AuthenticatedUser 是後端內部身分模型，不是可由瀏覽器送出即被信任的 HTTP body：

| 欄位 | 型別及限制 | 意義 |
|---|---|---|
| external_user_id | str，1–100 字元 | 帳號服務提供的穩定唯一識別 |
| username | str，1–100 字元 | 使用者名稱，不作永久資料歸屬鍵 |
| role | UserRole | Customer / Admin / Owner |
| is_active | bool | 是否啟用 |
| permissions | frozenset[str]，預設空集合 | 帳號服務解析後的有效權限 |

模型為 frozen；空權限集合不代表管理員具有全部權限。

後端不得信任 client 自行提供的 user_id、role、permissions、username、external_user_id 或自訂身分 header。選用帳號 overlay 的 DjangoAuthProvider 透過私有 session API 解析身分；Django 使用 server-side session、CSRF 表單保護、token_version 及即時帳號／權限查詢，FastAPI cookie 寫入要求精確 Origin。真實 Sheets 及正式部署仍待驗收。

### 4.2 外部／本地使用者映射

- 本地 users.id 為資料庫主鍵；external_user_id 為可空、唯一的外部識別欄位。新外部帳號使用可信的 external_user_id 對應，不可以 username 相同直接綁定既有帳號。
- sync_authenticated_user 先拒絕停用身分，再查 external_user_id 與 username 衝突，建立／更新角色、名稱及啟用狀態。新映射的 password_hash 為 null，不複製外部憑證或密碼。
- username 已被不同本地帳號占用時，拒絕映射，HTTP 對應 user_identity_conflict（409）；不得自動接管或合併帳號。
- 映射寫入由服務交易管理；sync_authenticated_user 本身 flush 而非 commit。建立預約、借出、歸還與建立檢查等流程可能同步本地身分。
- 本人查詢不為尚未映射的帳號新增 users 紀錄：列表回 []，單筆查詢與取消回 404。
- 授權依本次可信 identity，不依賴本地角色欄位或前端快取自行授予管理 permission。

### 4.3 本人資料隔離

本人明細與取消同時限定 booking_id 及映射後的 Booking.user_id。非本人與不存在均為 booking_not_found（404），不透露他人訂單是否存在。即使 Owner 呼叫本人端點，也不會例外；管理查詢使用獨立的 admin API。

| 介面 | 資料範圍 |
|---|---|
| 公開目錄、詳情及 availability | 上架型號、價格及彙總庫存；不含其他顧客、訂單與實體器材標籤 |
| 本人 BookingRead / Summary | 本人訂單與租借明細；不含管理專用使用者及實體器材欄位 |
| 管理員訂單讀取 | user_id、username、unit_id、asset_tag、unit_status 等業務必要資訊 |
| 管理員借出及歸還 | 回傳一般 BookingRead；不因操作權自動取得管理讀取回應 |
| 管理員事件及檢查清單 | 依各自查看權限取得事件、實體器材或檢查人 ID 等必要資料 |

不可將密碼雜湊、token、金流憑證或外部帳號機密加入上述回應。

## 5. 驗證與授權流程

```mermaid
flowchart TD
    A[受保護 API] --> B[AuthProvider]
    B --> C{可信身分可用}
    C -->|服務不可用| D[503]
    C -->|未登入| E[401]
    C -->|取得身分| F{帳號啟用}
    F -->|否| G[403]
    F -->|是| H{符合端點角色或權限}
    H -->|否| I[403]
    H -->|是| J[本人歸屬及業務檢查]
    J --> K[成功或業務錯誤]
```

實作來源：

- backend/app/auth/provider.py：AuthProvider.authenticate、DjangoAuthProvider 與未配置的 UnavailableAuthProvider。
- backend/app/auth/dependencies.py：get_current_user、require_roles、require_permission、get_current_local_user。
- backend/app/routers/bookings.py、admin_bookings.py、equipment_units.py：HTTP dependency 契約。
- backend/app/services/rental_service.py、inspection_service.py、maintenance_service.py：相關身分操作再次驗證及業務條件。
- backend/app/services/user_service.py：外部身分映射。

get_current_user：provider 不可用 → 503；provider 回 None → 401；identity.is_active 為 false → 403。其餘才進入角色、權限及業務檢查。get_auth_provider 在未配置或無效配置時回 UnavailableAuthProvider，正確配置則建立 DjangoAuthProvider。cookie 寫入來源錯誤回 403 permission_denied。測試中的 dependency override 只用於測試，不是正式登入方式。

並非所有 service 都自行接收 identity，例如器材新增和狀態修改的 service 由 router 先驗權限。日後新增其他 HTTP 入口或跨模組呼叫時，必須保留可信授權邊界，不能因可直接 import service 就將其公開。

### 5.1 常見錯誤

| HTTP | error_code | 說明 |
|---|---|---|
| 401 | authentication_required | 帳號服務可用但無可信登入身分 |
| 403 | account_inactive | 帳號停用 |
| 403 | permission_denied | 角色或指定權限不足、cookie 寫入來源不符 |
| 404 | booking_not_found | 本人訂單不存在或不屬於本人 |
| 409 | user_identity_conflict | 使用者身分映射衝突 |
| 503 | authentication_unavailable | 認證尚未啟用或暫時不可用 |

auth dependency 的錯誤回應具有 error_code、message、details（null）；業務 service 錯誤的 details 通常為 {}。不要混淆 503 與 401，或把狀態衝突 409 誤判為權限不足。其他業務錯誤請見 API.md，後續由 ERROR_CODES.md 統整。

## 6. 管理操作的業務限制

| 操作 | 仍需符合的條件（摘要） |
|---|---|
| 新增實體器材 | 型號存在，資產編號唯一 |
| 更新器材狀態 | 不可重啟退役器材；維護轉可用需走 release；未完成租借限制 |
| 借出 | 已確認訂單及有效付款、租借時段、實體器材與無衝突；整筆辦理 |
| 歸還 | 合法借出狀態；整筆歸還，非退役器材進入維護 |
| 建立檢查 | 維護中、未借出、有效維護週期；檢查結果與損壞程度符合規則 |
| 恢復出租 | 最新檢查屬本次週期且通過；未借出；不可略過檢查 |

Owner 也必須遵守這些條件。權限不等於資料庫任意更新能力。

付款確認目前是內部 service，沒有公開 HTTP 端點，也沒有已定義的管理 permission 可替代金流驗證。日後的付款 callback 必須驗證可信金流通知；管理取消審核、退款、修改預約尚待對應模組確定；警示及保養授權如第 2 節。不因帳號 UI 出現某權限就推論對應後端功能已完成。

## 7. 前端整合指引

- 預設未配置帳號時保留公開器材功能；選用帳號 overlay 以 GET /api/v1/auth/me 顯示登入態、帳戶與登出入口。
- 身分摘要只供 UI 使用；管理預覽與入口仍可能顯示，後端拒絕不具權限的請求。進一步依權限隱藏導航、避免無權限的讀取請求屬 UI 改善，不是已驗證的授權邊界。讀取與操作權限各自判斷。
- 未知登入狀態不得預設為 Admin 或 Owner；頁面 hash、URL、localStorage 或隱藏按鈕不是授權憑據。
- 401 提示登入；403 提示權限不足／停用；503 提示驗證服務不可用；404 本人資源統一提示找不到；409 提示衝突並依 error_code 處理。操作失敗不顯示虛假的已借出／已歸還／已付款狀態。
- 登出、帳號停用或權限變更後，應清除前端敏感資料並重新驗證。後端每次受保護請求仍須獨立檢查。
- 不自行新增假 token、固定管理員或測試認證捷徑。實際 cookie 與 private API 契約見 [帳號整合文件](../../account-service/INTEGRATION.md)。

## 8. 驗證及回歸檢查

下列為持續回歸清單。Phase 9.8 已完成全部既有 CI 測試及模擬 Sheets 的 191 項 HTTP E2E 斷言；本清單不代表真實 Sheets 已驗收：

- [ ] 公開 API 不需要 AuthProvider，且不揭露隱藏器材或私人租借資料。
- [ ] provider 不可用、未登入、停用、角色不符及缺權限各回對應的錯誤。
- [ ] Customer 無法使用管理端點，即使 identity 帶有管理權限。
- [ ] Admin 無指定權限被拒絕；具有指定權限可進入業務檢查；不同權限不可互相替代。
- [ ] Owner 通過 permission 檢查，但不能建立 Customer 專屬預約，也不能繞過業務限制。
- [ ] 每個角色的本人查詢及取消均只能操作自己的訂單；別人的訂單與不存在一致回 404。
- [ ] 新外部身分映射不儲存外部密碼，username 衝突時拒絕。
- [ ] 檢查人、租借人及需記錄的操作者由可信身分取得，不接受 client 偽造。
- [x] 模擬 Sheets 的 Django 登入、停用、登出、權限撤銷與主次權限行為端對端驗證。
- [ ] 真實 Sheets 及正式部署驗收。

既有測試位置：backend/tests/test_auth.py、test_equipment_units_api.py、test_bookings_api.py、test_admin_bookings_api.py、test_booking_service.py、test_booking_query_service.py、test_booking_cancel_service.py、test_admin_booking_service.py、test_checkout_service.py、test_return_service.py、test_inspection_service.py、test_maintenance_service.py。

文件維護時需比對 API.md、OpenAPI 路由及實際 dependency/service；新增端點或調整 permission 時同步更新矩陣與測試。模擬 Sheets 的實際登入流程已驗證，不代表真實 Sheets 或正式部署驗收完成。


Phase 10.7：Django 私有身分 API 與 React session 摘要已串接風險權限；撤銷 view_risks 時 manage_risks 不再有效。新增保養紀錄同時跨風險與庫存權限，不可僅以 manage_risks 授權。管理頁的操作按鈕以可信管理摘要判斷，但每次 HTTP 請求仍由後端獨立驗證。權限計數可能重疊（單一端點同時要求多個 permission）。
