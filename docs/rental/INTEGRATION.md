# 租借管理模組 — 跨模組整合契約

- 基準：`feature/rental-management`，Phase 9.8 已驗證程式碼快照（`7bd340ae2c3f3d2a6d04f723bb89c9db56967ae4`）
- 文件階段：9.9（帳號整合驗證後更新；金流與風險仍為原待整合契約）。
- 本文件以實際程式、測試、OpenAPI 為準，不以舊分工表判定人員責任。
- 「已實作」表示租借分支存在對應實作；「待整合」及「建議」不代表已存在端點、服務或已通過跨模組測試。

相關文件：[API](API.md)、[權限](PERMISSIONS.md)、[狀態轉換](STATE_TRANSITIONS.md)、[錯誤代碼](ERROR_CODES.md)。

## 1. 整合範圍

| 模組 | 既有租借能力 | 尚待整合 |
| --- | --- | --- |
| 帳號 | Django session、私有身分驗證、角色／權限檢查、本地外部身分映射 | 真實 Sheets 資料與正式部署驗收 |
| 金流 | 付款資料模型、付款確認服務、預約保留與逾期防護 | 建立付款交易、可信通知驗證、付款查詢與對帳、退款流程 |
| 風險 | 租借、器材、檢查、維護週期及 Alert 資料模型 | 風險分支資料及規則對接、警示生命週期 |
| 前端 | 顧客與管理員租借／器材頁面、登入態與帳戶操作入口 | 金流、風險、統計及真實 Sheets 驗收 |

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

Django 私有身分 API 只回傳有效租借權限，次權限必須同時具有所屬主權限；FastAPI 仍以回傳的精確權限逐端點檢查。不可將 view_rentals 自動當作 checkout_rentals。帳號頁面的 edit_rentals、cancel_rentals 尚無對應的管理修改或取消審核 API；confirm_rentals 是帳號頁面測試操作名稱，提供的差異顯示其檢查 view_rentals，不能因此授予付款確認能力。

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

預約建立會產生 Booking 與 Rental、價格快照、總額及 15 分鐘付款期限，但不會自動建立 Payment 或發送金流請求。付款確認目前是 Python 內部服務，不是公開的管理員或顧客 HTTP API。存在 provider 預設值 ecpay 不代表已實作該平台付款或驗證流程。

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

## 4. 風險模組整合契約

### 4.1 基準與模組邊界

租借端以 ecf5ba9 與 0005_maintenance_cycle 為基準；風險端以提供的 risk_integration_context.txt（feature/risks，當時遠端 744d1d4）為比較來源，不宣稱已合併或跨模組測試通過。風險模組負責偵測、評估及警示；租借模組是預約、借出、歸還、檢查和器材狀態更新的唯一業務入口。風險警示本身不能改變庫存、付款或租借狀態。

| 項目 | 租借端現況 | 風險分支現況 |
| --- | --- | --- |
| 重疊 | 已有分配與借出防衝突 | record_overlap 接收已判定的事件 |
| 逾期 | 已有可租阻擋與歸還事件 | scan_overdue 批次掃描 |
| 損壞 | Inspection、維護及 release | 檢查建立時產生 damage alert |
| 保養 | maintenance_cycle 記錄維護輪次 | assess_risk / record_service_risk |
| 警示 | Alert 資料模型 | 列表、狀態更新、規則與交易工具 |

### 4.2 資料模型衝突（合併前必須處理）

兩分支均宣告 inspections、alerts 且共用 SQLAlchemy Base。不可同時將 risk_models.py 與 app/models.py 的重複類別註冊到同一 metadata；不可用 extend_existing 掩蓋欄位差異，亦不可另建一套同名資料表。

| 欄位 | 租借正式模型 | 風險提案模型 |
| --- | --- | --- |
| Inspection.inspector_id | 必填 users.id 外鍵 | 無 |
| inspection_result | passed / failed，必填 | 無 |
| maintenance_cycle | 可空；新檢查有本期值 | 無 |
| notes | 可空 | 非空 |
| usage_days_since_service | 可空、非負 | 非空、非負 |
| inspected_at | 服務產生 | 客戶端輸入 aware datetime |
| Alert.target | 至少 unit_id 或 rental_id | 無此約束 |
| Alert 字串欄位 | String(30) | String(50) |
| Alert.created_at | 有 DB 預設 | 無 DB 預設 |

建議保留 app/models.py 作為共享模型唯一來源，調整風險服務引用它；保留已套用的 0005 migration，不改寫歷史。任何新增索引、持久事件鍵或保養欄位皆須另議 schema 並使用後續 migration，驗證升降級、資料保留及外鍵。風險 schema 欄位存在檢查不能證明完整約束相容。

### 4.3 既有風險規則（尚未接到租借分支）

| 警示 | 偵測條件 | 去重方式（風險分支現況） |
| --- | --- | --- |
| overlap | 租借端確定衝突後呼叫 record_overlap | type + unit_id + rental_id + 含 event_key 的 message |
| overdue | Rental.status=checked_out 且 now > end_at | type + unit_id + rental_id，包含 resolved |
| damage | damage_level >= 2；等於 1 時依 AlertPolicy.damage_1 | 原始 create_inspection 每筆檢查建立警示，無獨立重放鍵 |
| service_due | 已知日曆天數或使用天數嚴格大於分類門檻 | type + unit_id + rental_id=null + 含 service_cycle_key 的 message |

注意：租借可租服務的逾期占用阻擋使用 end_at <= now；風險逾期警示及歸還逾期判斷使用 now > end_at。不可任意統一兩者的邊界。

scan_overdue(db, now, policy, batch_size=500) 每次批次處理尚未曾通報的逾期租借，依 rental_id 排序；批次上限可設 1–10000。應由排程重複執行至空批次，並設執行時間與重試上限。現有分支未提供正式排程器。

record_overlap 要求 ASCII 英數、連字號或底線組成的 1–100 字元 event_key，並驗證器材和可選租借的關聯。庫存不足不必然代表重疊（也可能無庫存、維護、退役），不得把每個 409 或公開查詢失敗轉為警示。匿名可租查詢不得寫入警示，避免濫用。失敗預約未建立 Rental 時不能捏造 rental_id；可使用已確認的實體器材及可信事件識別碼。

### 4.4 保養評估資料及政策

RiskInput 包含 category、calendar_days_since_service、usage_days_since_service、recent_damage、historical_max_damage、unit_status。MaintenanceThresholds 包含正整數 calendar_days、usage_days，依器材分類提供，沒有正式預設。

assess_risk 回傳 level（low/medium/high 或 null）、reasons、missing、service_due、recommendation；缺資料或缺分類門檻時 level=null，即使部分條件可判定 service_due 或需人工檢查。完整資料下，維護／退役或近期／歷史最高損壞 >=2 為 high；否則逾保或輕微損壞為 medium；其餘 low。這是提案規則，不是經驗證的故障機率。

| 欄位 | 建議來源／限制 |
| --- | --- |
| category | Equipment.category |
| recent_damage | 最近可信檢查 |
| historical_max_damage | 確認統計期間後從檢查紀錄計算 |
| unit_status | EquipmentUnit.unit_status |
| usage_days_since_service | 最近有效檢查欄位或未來核准的累計方式 |
| calendar_days_since_service | 保養完成日期；目前不能從 maintenance_started_at 推算 |

maintenance_cycle 是維護輪次，不代表實際定期保養完成次數；每次歸還都可進入維護，不得自動視為保養完成。service_cycle_key 必須代表真實保養週期，不能擅用維護輪次代替。缺資料保持 null，不補零、不虛構分類門檻。

AlertPolicy 要求明確設定 damage_1、damage_severity、overdue_severity、overlap_severity、service_severity、transitions、list_limit（1–10000）。風險端嚴重度接受至 50 字元，但合併時須與共享欄位及核准值一致。狀態轉換由政策決定，不預設 resolved 可重新開啟；相同狀態可重送。update_alert 使用 compare-and-swap 防止過期讀取覆寫，競爭失敗應重新取得狀態。

### 4.5 檢查寫入及警示交易策略（建議）

保留租借端 POST /api/v1/equipment-units/{unit_id}/inspections 作為唯一檢查入口，使用可信 inspector_id、伺服器時間、當前維護週期及 returned rental 驗證。不直接註冊風險分支 POST /api/v1/inspections，避免繞過維護、檢查結果或權限限制。風險服務改讀已提交的 Inspection，依 inspection_id 產生警示。

- 成功檢查、借出或歸還後的警示：建議使用可重試的已提交事件／持久 outbox 或掃描方式；若採同一交易，須改為共享 Session 且不自行 commit，不可內嵌另一個寫入鎖。
- 衝突預約／借出失敗：在租借交易 rollback 並釋放鎖後，再用獨立風險寫入交易記錄可信衝突，不能讓原交易失敗時留下部分租借資料。
- 風險分支 serialized_alert_session(engine) 使用新 Session + BEGIN IMMEDIATE，負責 commit/rollback；所有有去重需求的寫入者須遵守同一序列化策略或採核准的唯一事件鍵。
- 現有 message 比對僅是提案去重方式；正式化宜使用穩定持久事件鍵及 DB 唯一約束（需 migration），避免訊息改版後重複通報。
- 警示寫入失敗不得把已提交的租借操作顯示成未提交；應留下可重試紀錄。若尚未建立可靠重試機制，不能聲稱警示必達。
- 時間統一：外部 aware datetime；SQLite UTC naive；回應轉 UTC aware。避免本機時間直接寫入。

### 4.6 風險 API 及權限（待整合）

| 風險分支提案路由 | 合併處理 |
| --- | --- |
| POST /api/v1/inspections | 不直接註冊；改由既有器材檢查入口 |
| GET /api/v1/alerts | 待確認讀取權限與正式分頁 |
| PATCH /api/v1/alerts/{alert_id} | 待確認處理權限、政策、稽核 |

create_risks_router 必須由呼叫者注入 require_admin、AlertPolicy，沒有預設登入繞過，也不會自動註冊至 app。不可將僅登入或任意 Admin 視為已授權；新增權限鍵需與帳號模組協議。列表目前按 alert_id DESC，超過 list_limit 回 503 pagination_required，尚無正式分頁。

風險提案錯誤包含 risks_schema_unavailable、pagination_required、unit_not_found、rental_not_found、rental_unit_mismatch、invalid_event_key、invalid_service_cycle、alert_not_found、invalid_status_transition、validation_error、unauthenticated、forbidden、request_rejected、database_error。整合時需與租借既有錯誤格式、401/403/503 語意對齊，保留原本驗證 header，不可將身分服務不可用誤報成未登入。這些提案錯誤不屬於目前租借 API.md 的正式契約。

### 4.7 風險整合驗收（待執行）

- [ ] 合併後只有一個共享 Inspection / Alert 模型；Alembic 只有預期 head，既有資料與外鍵完整。
- [ ] 所有檢查寫入皆通過租借維護週期、身分、損壞程度及租借關聯驗證。
- [ ] 正常可租查詢不產生警示；真正的衝突事件可重試且只通報一次。
- [ ] end_at 精確相等不產生 overdue；已歸還不再被掃描；逾期重掃（含 resolved）不重複警示。
- [ ] 多程序同時掃描與事件重放不重複建立 alert，失敗不留部分交易資料。
- [ ] 損壞 0–3、門檻相等／超出、缺資料與缺分類政策均符合規則。
- [ ] 保養週期與維護輪次分離；新保養週期可通報新的 service_due。
- [ ] 無權限不得取得或處理警示；競爭狀態更新不能覆寫新決策。
- [ ] 警示 resolved 不會自動恢復器材、取消訂單或改寫付款狀態；恢復出租仍走 release。
- [ ] 真實整合後更新 API、權限、狀態、錯誤及前端文件，並執行完整 CI。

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

風險參考位置：feature/risks 的 backend/app/risk_models.py、routers/risks.py、schemas/risks.py、services/risk_rules.py、services/risk_service.py、tests/test_risks.py。

本文件不改動業務程式、資料庫或 CI；所有未完成的契約應由整合後的實作與測試更新，不能以文件取代驗證。
