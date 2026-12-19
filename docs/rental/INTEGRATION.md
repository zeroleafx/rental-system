# 租借管理模組 — 跨模組整合契約

- 基準：`feature/rental-management`，Phase 10.7 已驗證程式碼快照（`d7743d51633bea9d7a8ef0a9a63fa343b819d302`）
- 文件階段：10.8（風險、保養與權限整合驗證後的文件更新；金流仍待整合）。
- 本文件以實際程式、測試、OpenAPI 為準，不以舊分工表判定人員責任。
- 「已實作」表示租借分支存在對應實作；「待整合」及「建議」不代表已存在端點、服務或已通過跨模組測試。

相關文件：[API](API.md)、[權限](PERMISSIONS.md)、[狀態轉換](STATE_TRANSITIONS.md)、[錯誤代碼](ERROR_CODES.md)。

## 1. 整合範圍

| 模組 | 既有租借能力 | 尚待整合 |
| --- | --- | --- |
| 帳號 | Django session、私有身分驗證、角色／權限檢查、本地外部身分映射 | 真實 Sheets 資料與正式部署驗收 |
| 金流 | 付款資料模型、付款確認服務、預約保留與逾期防護 | 建立付款交易、可信通知驗證、付款查詢與對帳、退款流程 |
| 風險 | 警示查詢、狀態處理、損壞與逾期事件、重疊與保養掃描（手動及自動排程）、保養政策及完成紀錄、風險評估 | 真實分類政策設定、正式環境驗收 |
| 前端 | 顧客與管理員租借／器材／風險頁面、登入態與帳戶操作入口 | 金流、統計及真實 Sheets 驗收 |

## 2. 帳號模組

### 2.1 現況與證據

帳號分支 `ee2ea24` 的程式已匯入 `account-service/`，原分支與租借分支無共同 Git 歷史。Phase 9.7 使用模擬 Sheets 完成 191 項 HTTP 端對端斷言，Phase 9.8 完整回歸通過。真實 Sheets 尚待驗收。操作與設定見 [帳號整合文件](../../account-service/INTEGRATION.md)。

帳號實作以 Django session 保存登入識別資料（包含 user_id、username、role、token_version），並使用 Google Sheets 作為帳號資料來源。FastAPI 則有獨立 SQLite 資料庫及 AuthProvider 介面。Django session 不會因兩個服務同屬一個專案就自動成為 FastAPI 的可信身分。不可直接從瀏覽器傳來的 session 欄位或角色判斷授權。

### 2.2 AuthProvider（已實作的 Python 介面）

```python
authenticate(request) -> AuthenticatedUser | None
```

| 欄位 | 型別／限制 | 語意 |
| --- | --- | --- |
| external_user_id | str，1–100 字元 | 帳號系統穩定識別碼，不因改名而改變 |
| username | str，1–100 字元 | 目前帳號名稱 |
| role | UserRole | Customer、Admin、Owner，大小寫須一致 |
| is_active | bool | 帳號是否啟用 |
| permissions | frozenset[str] | 可信帳號系統解析的有效權限 |

以下為 Django 私有 GET /internal/auth/session/ 的成功回應範例（不是瀏覽器 request body）：

```json
{
  "external_user_id": "account-001",
  "username": "demo_admin",
  "role": "Admin",
  "is_active": true,
  "permissions": ["view_rentals", "checkout_rentals"]
}
```

DjangoAuthProvider 驗證並轉成 AuthenticatedUser；瀏覽器不可自行提供上述 JSON 作為認證。GET /api/v1/auth/me 僅公開自身 username、role、permissions。

| 驗證結果 | 租借端行為 |
| --- | --- |
| 無有效身分（None） | 401 |
| 帳號停用 | 403 |
| 身分服務不可用（AuthenticationUnavailableError） | 503 |
| 已驗證且啟用 | 依角色、權限及業務條件繼續 |

未設定或無效設定時保留 UnavailableAuthProvider，受保護路由回 503；選用三服務架構後才啟用 DjangoAuthProvider。沒有有效 cookie 回 401；Sheets 不可用回 503；已帶有效格式 cookie 的非安全方法若 Origin 不符回 403 permission_denied。公開器材查詢及健康檢查不需要登入。不得使用固定 Owner 或跳過驗證。

### 2.3 權限契約

| 帳號權限鍵 | 租借端用途 |
| --- | --- |
| view_rentals | 管理預約列表、詳情、事件 |
| checkout_rentals | 借出 |
| return_rentals | 歸還 |
| view_products_inventory | 實體器材及檢查歷史查詢 |
| manage_equipment | 新增實體器材 |
| update_equipment | 修改器材狀態、檢查建立、維護解除 |

Admin 必須有精確權限鍵；Owner 通過管理權限檢查，但仍受帳號啟用及業務限制；Customer 不因擁有管理權限字串而能使用管理路由。建立預約是 Customer 專屬，本人預約查詢及取消仍受資料歸屬限制。

Django 私有身分 API 只回傳有效租借權限，次權限必須同時具有所屬主權限；FastAPI 仍以回傳的精確權限逐端點檢查。不可將 view_rentals 自動當作 checkout_rentals。cancel_rentals 對應管理端取消申請審核 API；edit_rentals 尚無對應的修改預約 API；confirm_rentals 是帳號頁面測試操作名稱，提供的差異顯示其檢查 view_rentals，不能因此授予付款確認能力。

舊鍵 view_equipment_units、manage_equipment_units、update_equipment_status 不應被當成新鍵的自動別名。詳見 [PERMISSIONS.md](PERMISSIONS.md)。

### 2.4 本地使用者映射（已實作）

`sync_authenticated_user` 使用 external_user_id 查找或建立本地 User。外部識別碼與本地 users.id 是不同命名空間；Booking.user_id、Inspection.inspector_id 等外鍵仍使用本地 users.id。

- 已有映射時重用本地使用者並同步相關身分資料；新使用者可沒有本地 password_hash。
- 同名但外部識別碼不同，或已有未映射的本地同名帳號，不可自動合併；衝突回傳 409。
- 同步服務 flush 而非自行 commit，應由具備交易所有權的呼叫者控制提交與回滾。
- 權限判定以本次可信 AuthenticatedUser 為準，本地角色不得作為過期授權的替代來源。
- 不匯入帳號密碼、完整資料表或 Google Sheets 憑證；不讓 Django 直接操作租借 SQLite 內部帳號欄位。

### 2.5 已實作對接方式

1. Django 先驗證登入 session、帳號啟用、token_version 及最新權限。
2. FastAPI 帶私有 Bearer service token 及 Django session cookie 呼叫內部 GET /internal/auth/session/，不轉送瀏覽器自行提供的身分 header。
3. FastAPI AuthProvider 解析結果並執行原有角色及權限依賴。
4. 租借服務自行進行本地映射、資源歸屬及交易驗證。
5. 登出刪除 server-side session；token_version、帳號啟用與有效權限在後續受保護請求重新驗證。

帳號 cookie 為 HttpOnly、SameSite=Lax、24 小時有效期；Django 表單使用 CSRF，FastAPI cookie 寫入檢查精確 Origin。服務呼叫 timeout 5 秒、不重試、不追蹤 redirect。正式部署的 HTTPS、私有金鑰輪替與實際 Sheets 操作仍待驗收。不得信任客戶端自行指定的 user_id、role、permissions 或任意身分 header。不在文件中保存真實 secret、token、密碼或憑證檔案。

## 3. 金流整合

### 3.1 已實作與未實作的分界

預約建立會產生 Booking 與 Rental、價格快照、總額及 15 分鐘付款期限，但不會自動建立 Payment 或發送金流請求。付款確認是 Python 內部服務，沒有開放給真實金流的 HTTP 通知端點。存在 provider 預設值 ecpay 不代表已實作該平台付款或驗證流程。

展示與測試用的模擬金流：設定 `RENTAL_PAYMENT_MODE=mock` 後，顧客可在「預約詳情」頁按「模擬付款成功／失敗」，呼叫 `POST /api/v1/bookings/{booking_id}/payments/mock`（見 API.md）。成功時沿用同一個確認流程（`confirm_payment_locked`），Payment 的 provider 為 `mock`。正式部署不得使用 mock，否則顧客可以不付款就確認訂單。

綠界 ECPay：設定 `RENTAL_PAYMENT_MODE=ecpay` 後，顧客按「前往綠界付款」會被導到綠界信用卡付款頁，付款完成自動回到預約頁並確認訂單（流程見 API.md「綠界 ECPay 信用卡付款」）。本機 Compose 預設為 ecpay，並使用綠界公開的測試商店（MerchantID 3002607）；正式上線需換成自己的商店代號、HashKey、HashIV，設定 `ECPAY_ENV=production`，並把 `RENTAL_PUBLIC_BASE_URL` 設為綠界連得到的公開網址。核准取消申請時，綠界付款會以 CreditDetail/DoAction 直接退刷（依請款狀態依序嘗試 R 退刷、E 取消請款後 N 放棄、N 放棄授權）；其他付款來源仍需人工退款。

| Payment 欄位 | 契約 |
| --- | --- |
| payment_id | 本地付款識別碼 |
| booking_id | 對應本地 Booking |
| provider | 金流來源；預設 ecpay |
| payment_type | 付款方式；預設 credit |
| merchant_trade_no | 商戶交易編號，資料庫唯一 |
| provider_trade_no | 金流交易編號，可空；確認服務查重範圍為相同 provider |
| amount | 非負整數 |
| status | pending、paid、failed、expired、refunding、refunded、refund_failed |
| paid_at | 付款確認時間，可空 |

付款金額須由可信資料及 Booking.total_amount 核對，不可取用前端傳入的價格作為結算依據。金額最小計價單位及幣別尚須與金流模組共同確認；目前確認服務使用整數比較，不應自行乘除 100 或假定 API 有 currency 欄位。

### 3.2 內部付款確認服務（已實作）

```python
from app.services.payment_confirmation_service import confirm_booking_payment

booking = confirm_booking_payment(
    db=db,
    booking_id=booking_id,
    payment_id=payment_id,
    verified_amount=verified_amount,
    provider_trade_no=provider_trade_no,
)
```

| 參數 | 呼叫者責任 |
| --- | --- |
| db | 專用 SQLAlchemy Session，不帶入無關交易修改 |
| booking_id | 根據可信商戶交易映射取得 |
| payment_id | 已存在且屬於該 Booking 的本地 Payment |
| verified_amount | 真實驗證的金額，整數 0 至 2^63−1，不接受 bool |
| provider_trade_no | 已驗證非空字串，原長度不超過 100，服務會 trim |

回傳 BookingRead。服務自行取得 SQLite 寫入交易鎖、提交或回滾；不得假定可嵌入另一筆需要共同提交的外部交易。金流網路驗證先完成，再進入資料庫寫入鎖。

### 3.3 確認條件

- Payment 與 Booking 關聯正確，Payment.amount、verified_amount、Booking.total_amount 三者相等。
- 金流交易編號與已有紀錄一致，不能被同 provider 的其他 Payment 重複使用。
- 首次確認：Booking 為 pending_payment 或 payment_verifying，Payment 為 pending，至少存在一筆 Rental 且全部為 pending。
- pending_payment 有期限且 now >= payment_deadline_at 時不能首次確認。payment_verifying 可跨期限，但進入該狀態的真實金流流程尚未實作。
- 其他已付款或退款中的／已退款／退款失敗交易會阻止新確認；其他 pending 付款不一定在此步被拒絕。不得據此允許重複向使用者收款。
- 保留器材仍存在、可用且互異，租借尚未結束，沒有衝突。
- 成功時原子地設定 Payment 為 paid、Booking 為 confirmed、所有 Rental 為 confirmed，寫入租借事件。失敗時回滾，不允許只更新其中一部分。

### 3.4 重複通知與逾期

同一已付款 Payment、相同交易編號及有效 paid_at，在 Booking confirmed 且所有 Rental confirmed/checked_out，或 Booking completed 且所有 Rental returned 的一致情況下，可安全重複確認，不應重複建立事件或再次配置器材。取消、退款或不一致狀態不能視為任意重放成功。

安全逾期只適用 pending_payment、有期限且期限已到、存在 Rental 且全部 pending、無付款紀錄或只有 failed/expired 付款。pending 付款可能是尚未收到結果的交易，不能只因時間已到而釋放器材。payment_verifying 與有金流風險的狀態需要對帳；不得直接把狀態改回 pending_payment 以強行重新收款。

借出前另有更嚴格付款一致性要求：恰有一筆有效 paid，其他付款只能 failed/expired，且器材及 Rental 符合借出條件。付款成功不等於已借出。

### 3.5 建議金流接入順序（未實作）

```mermaid
sequenceDiagram
    participant C as 顧客
    participant R as 租借後端
    participant P as 金流接入服務
    participant G as 金流平台
    C->>R: 建立預約
    R-->>C: Booking 與總額
    C->>P: 發起付款
    P->>G: 依可信訂單建立交易
    G-->>P: 付款通知
    P->>P: 驗證通知及交易資料
    P->>R: 呼叫付款確認介面
    R-->>P: 確認結果
```

此圖是目標流程；付款建立、通知接收及平台回應方式均待設計。P 到 R 的呼叫若在同一後端可使用既有 Python service，若跨服務則需額外定義可信介面；現在沒有這個公開 HTTP 路由。

- 付款建立：從可信訂單取得金額、建立 Payment 及穩定的 merchant_trade_no；限制並行發起付款與重複收款；狀態與過期期限需一致。
- 通知：使用金流端確認的真實通知，驗證簽章、商戶身分、交易編號、付款成功狀態、金額及必要幣別，再進入租借確認服務。不能使用瀏覽器付款完成頁或未驗證 JSON 直接確認。
- 回應：在確定提交成功或符合安全冪等重複條件後，依金流平台實際要求回覆。平台 ACK 格式、重試規則尚未確定。
- 網路逾時、重複通知、付款成功但本地確認失敗、逾期後才收到款項等，應建立可追查的待對帳流程；不可重新配置已釋放器材或默默丟棄已收款項。
- 退款：顧客取消已確認訂單所產生的取消申請不等於退款完成，不能僅憑取消申請釋放器材。管理審核、退款請求、退款回調與對帳尚待實作。
- 避免記錄完整卡號、金流 secret、完整未遮罩的敏感通知；日誌保留可追查的必要識別碼。

錯誤以 [ERROR_CODES.md](ERROR_CODES.md) 與服務實際回傳為準。對帳不得以繞過服務的直接 SQL 更新作為一般流程。

## 4. 風險模組整合契約（已整合）

Phase 10.3–10.7 參考 feature/risks 基準 744d1d4 的規則與服務，調整為此分支共享模型、交易、權限及 API；不是將原分支完整照搬。以本分支目前程式及 [RISKS.md](RISKS.md) 為正式介面，舊提案契約不再適用。

| 模組責任 | 已實作邊界 |
|---|---|
| 帳號 | Django 驗證 session、讀取 AdminPermissions 並輸出有效 view_risks / manage_risks；FastAPI 每次獨立檢查 |
| 租借 | 預約、借出、歸還、檢查、釋出與付款一致性；仍是唯一業務入口 |
| 風險 | 依真實租借、檢查、保養資料產生及查詢警示、評估與管理處理狀態 |
| 保養 | 獨立完成紀錄及分類門檻；不等同維護輪次或放行檢查 |

### 4.1 共享模型與交易

- 沿用 app/models.py 的 Inspection 與 Alert，不註冊另一份同名 model 或 route；新增 0006_maintenance_records migration，保留 0005 歷史。詳見 [資料庫文件](../DATABASE.md)。
- 唯一檢查寫入入口仍為 POST /api/v1/equipment-units/{unit_id}/inspections。damage 警示與檢查同交易；overdue 警示於逾期歸還改變租借狀態前、同交易建立。寫入失敗則原交易一併回滾。
- 手動掃描使用既有 SQLite 寫入交易策略；只掃已持久化資料，不將每個庫存不足或拒絕預約當重疊警示。端點採統一驗證、錯誤格式及 no-store。
- 逾期警示 now > end_at，與可租逾期占用阻擋 end_at <= now 的語意不同。警示去重包含 resolved；重疊以租借配對、損壞以檢查 ID、保養提醒以保養 ID 區分。
- 保養完成不改動維護週期、器材狀態、檢查或租借；不補造歷史、預設門檻或實際使用天數。評估為規則型，不是故障機率。
- 警示處理不自動取消、收費、退款或放行器材；器材仍需通過原 release 流程。

### 4.2 驗收與限制

- [x] Phase 10.7 完整隔離回歸與 305 項 HTTP E2E 檢查通過；以 Django session、FastAPI、Vite proxy、模擬 Sheets 驗證。
- [x] Alembic current 為 0006_maintenance_records (head)，alembic check 無新操作；隔離清除及前後 Git tree 一致。
- [ ] 團隊在授權測試試算表驗收真實帳號、實際分類政策及角色權限；正式資料先備份，再協議升版。
- [ ] 確認手動掃描的操作責任、自動排程間隔與資料量／效能需求；目前預設每 300 秒自動掃描。
- [ ] 正式支付、退款與統計 API，另依各模組實際契約驗收。

## 5. 跨模組驗收清單

### 帳號
- [x] 模擬 Sheets、實際 Django session 登入；Customer 建立預約與本人隔離、管理權限、歸還與維護流程。
- [x] Phase 9.7 HTTP 測試涵蓋停權、權限撤銷、token_version、登出舊 cookie 重放、服務不可用及偽造身分 header 的拒絕。
- [x] Phase 9.8 完整後端、帳號、前端、安全與資料庫回歸通過，Git Tree 一致。
- [ ] 經授權連線真實 Sheets，確認帳號資料、所有有效權限與實際操作；真實資料驗收不由 mock 結果取代。

### 金流
- [ ] 建立付款、驗證通知與合法確認的端到端成功路徑。
- [ ] 金額不符、錯誤交易映射、偽造通知及相同 provider 交易重複使用都被拒絕。
- [ ] 重複及並行通知只造成一次有效狀態改變與事件。
- [ ] 精確期限邊界、晚到付款及 payment_verifying 不會錯誤釋放或重分配器材。
- [ ] 付款確認失敗原子回滾，具備對帳與異常處理。
- [ ] 借出前檢查多筆付款、退款風險及器材狀態。
- [ ] 取消審核與退款接入後驗證庫存一致性。

## 6. 參考程式位置

| 路徑 | 用途 |
| --- | --- |
| backend/app/auth/ | 身分模型、provider、依賴 |
| backend/app/services/user_service.py | 本地外部身分映射 |
| backend/app/services/rental_service.py | 預約、逾期、取消、借出、歸還 |
| backend/app/services/payment_guard_service.py | 安全逾期及付款防護 |
| backend/app/services/payment_confirmation_service.py | 付款確認及保留驗證 |
| backend/app/services/transaction_service.py | 寫入交易 |
| backend/app/models.py | 本地資料庫模型 |
| backend/tests/test_payment_confirmation_service.py | 付款確認測試 |
| backend/tests/test_booking_payment_consistency.py | 預約付款一致性測試 |
| account-service/accounts/services.py、views.py、internal_auth.py | 帳號服務、Django 頁面與私有身分 API |
| backend/app/routers/auth_session.py、frontend/src/api/authApi.js | 瀏覽器自身身分查詢與登入狀態 |
| compose.account.yaml | 選用帳號服務的 Compose overlay |

風險現行程式位置：backend/app/routers/risks.py、maintenance_risks.py；schemas/risks.py、maintenance_risks.py；services/risk_rules.py、risk_service.py、risk_events.py、maintenance_risk_service.py；tests/test_risk_management.py、test_risk_events.py、test_maintenance_risks.py；frontend/src/pages/RisksPage.jsx、api/risksApi.js。

本文件不改動業務程式、資料庫或 CI；所有未完成的契約應由整合後的實作與測試更新，不能以文件取代驗證。

## 本機展示帳號與模擬付款

啟動本機 Compose 後，在專案根目錄執行以下指令。管理員密碼由終端機互動輸入，
公開註冊仍只會建立顧客帳號。測試管理員具有全部管理操作授權，限使用於測試 SQLite。

```sh
docker compose exec -e RENTAL_ENABLE_DEV_TOOLS=1 backend python -m app.dev_tools create-admin demo_admin
```

先用顧客帳號建立一筆待付款預約。取得「我的預約」中的預約 ID，並在付款期限內執行：

```sh
docker compose exec -e RENTAL_ENABLE_DEV_TOOLS=1 backend python -m app.dev_tools simulate-payment 123
```

把 123 換成預約 ID。此指令透過既有付款確認服務更新訂單，重送同一筆會沿用同一個測試付款識別碼。
測試付款標記為 `local_demo`。管理員可在預約管理頁繼續測借出、歸還及器材檢查。
