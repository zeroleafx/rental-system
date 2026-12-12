> Integration note: `compose.yaml` defaults to local authentication for the upstream account workflow, with loopback origin `http://127.0.0.1:5173`. Set `RENTAL_BROWSER_ORIGIN` to the exact browser origin (including localhost vs 127.0.0.1). The application itself still defaults to Django when the environment is unset. Explicitly select Django and configure its provider when needed.

# 新版帳號系統整合：資料庫遷移（Phase 12.2）

## 基準與範圍

- 租借分支基準：`7033b0a`（Phase 11.5 小時計價）。
- 帳號分支來源：`origin/main` 的 `9e2c152`（PR #7）。
- 本階段僅整合資料庫結構，不啟用新的登入路由、不修改前端、
  不移除 Django 帳號服務、不存取 Google Sheets、不切換實際資料庫。
- 使用上游原有的 `0003_auth` 遷移內容；不得修改已發布的 revision 或以 stamp 跳過遷移。

## 遷移圖

```mermaid
flowchart TD
  A[0002_equipment] --> B[0003_auth]
  A --> C[0003_rental_booking]
  C --> D[租借遷移至 0007]
  B --> E[0008_auth_merge]
  D --> E
  E --> F[0009_admin_permissions]
```

完整租借鏈為 `0003_rental_booking` → `983829c6c369` →
`0004_external_user_identity` → `0005_maintenance_cycle` →
`0006_maintenance_records` → `0007_hourly_rental_pricing`。
最終只有一個 head：`0009_admin_permissions`。

## 資料保護及身份

| 欄位／資料表 | 遷移行為 |
| --- | --- |
| users.id | 保留原始主鍵；訂單、預約及檢查紀錄的外鍵不重建身份。 |
| users.external_user_id | 保留既有外部身份；上游本地帳號維持 NULL，不以同名自動合併。 |
| users.password_hash | 完整保留原值；舊外部帳號允許 NULL，不生成假密碼。 |
| roles、users.is_active | 不更名、不升級角色、不重新啟用帳號。 |
| auth_sessions | 沿用上游 token_hash、user_id、expires_at 與到期索引；Session 不因遷移重寫。 |
| admin_permissions | 新建 (user_id, permission_key) 複合主鍵及使用者外鍵，空表，不自動授權。 |
| bookings、rentals、payments | 保留歷史價格、金額、狀態及所有既有關聯。 |

Session 及權限外鍵使用 ON DELETE CASCADE，且仍受其他業務外鍵限制。
本地 Session 的驗證、撤銷與過期政策不在本階段啟用。
權限資料表只提供儲存；寫入權限前須由後續服務驗證角色、權限白名單、
主要與次要權限關係，並限制授權操作者。Admin 不因角色名稱自動獲得全部租借權限。

未設定本地密碼的既有外部帳號不能直接當作已啟用的新本地帳號。
實際切換需要明確、安全的身份連結或密碼重設程序，不得無驗證以同名接管。
同時保留不同資料庫內的帳號不表示可自動合併兩個資料庫。

## 驗證與回復

測試僅使用全新暫存 SQLite 檔案，涵蓋空資料庫、舊租借 head、
上游帳號 head、兩分支 head 的升級路徑。確認 `alembic check`、
`PRAGMA integrity_check` 及 `PRAGMA foreign_key_check`。
驗證禁止重複權限、孤兒權限及有權限資料時的降級。
上游 auth migration 自帶的 downgrade 會刪除 Session 表；不可將 downgrade 當成備份。
舊租借遷移已包含無密碼外部帳號與歷史小時計價的降級保護。
正式環境切換應先做可還原的 SQLite 備份並驗證，不能直接執行測試清理命令。

## Phase 12.3 — 本地 FastAPI 帳號端點（獨立預覽）

沿用上游 PR #7 的 SQLite Session、scrypt 格式與註冊、登入、登出 API。
維持唯一的 `GET /api/v1/auth/me`，前端既有的 username、role（Customer、
Admin、Owner）、permissions 回傳契約不變；register/login 保留上游
user_id、username、lowercase role 契約。所有帳號 API 回應均為 no-store。

| API | 行為 |
| --- | --- |
| POST /api/v1/auth/register | 只建立 customer，不接受用戶指定角色或權限；重複名稱拒絕。 |
| POST /api/v1/auth/login | 查詢本地使用者原始 ID、驗證既有密碼、建立或更新瀏覽器 Session。 |
| GET /api/v1/auth/me | 檢查有效 Session、期限、帳號啟用狀態及已知角色。 |
| POST /api/v1/auth/logout | 刪除該 Session 雜湊、清除 Cookie；可重複呼叫。 |

- 預設 `RENTAL_AUTH_MODE=django`，舊 Django 模式不變，本地寫入 API 回傳 503。
- 本地預覽需明確設定 `RENTAL_AUTH_MODE=local` 及
  `RENTAL_BROWSER_ORIGIN=http://localhost:5173`（只允許 loopback HTTP 或
  明確 HTTPS origin）。寫操作需 `X-Auth-Request: 1`；瀏覽器若提供 Origin，
  必須完全符合設定。HTTPS 強制 Secure Cookie；HTTP loopback 僅供開發。
- Session cookie 名為 rental_session，HttpOnly、SameSite=Strict、8 小時；
  原始 token 不寫入資料庫，只儲存 SHA-256 雜湊。
- 註冊沿用上游 scrypt；對已存在的本地帳號可驗證上游 scrypt 或格式合法、
  迭代數 100,000 至 2,000,000 的 Django PBKDF2-SHA256 雜湊。
  NULL、未支援格式或外部身份連結帳號均不接受本地密碼登入；
  不匯入 Google Sheets、不修改原有密碼雜湊、不自動連結同名帳號。
- 本地預覽的 /me 不回傳任何管理權限；租借受保護 API 一律 fail closed
  （503），直到 Phase 12.4 完成，以防同時使用兩套身份而造成越權。
  不會自動 fallback 到 Django，未知模式亦不啟用驗證。
- 本階段不改 Compose 預設環境與前端畫面，測試透過獨立資料庫及 TestClient。
  正式啟用前仍須完成細部權限、租借身份、帳號遷移流程及登入流量限制；
  每個 process 目前只允許同時兩個密碼運算，不等同帳號/IP 登入頻率限制。

## Phase 12.4 — 本地租借身份及細部權限

本節取代 Phase 12.3 中本地受保護 API 尚未啟用的限制。明確選擇
`RENTAL_AUTH_MODE=local` 並設定合法 Origin 後，所有既有租借、器材、
檢查、維護及風險 API 共用本地 Session 驗證；預設仍為 Django。
沒有遷移資料表或改動既有 API 的業務欄位。

- 本地身分只使用已驗證 Session 的 `users.id`。外部模式仍使用
  `external_user_id`；兩種身份不能同時存在於同一驗證結果。
  本地服務不建立影子使用者、不更新角色名稱、不重新連結同名帳號。
  自己的訂單以原始主鍵比較；外部帳號不因 Cookie、使用者名稱或請求 Header
  被轉成本地帳號。
- 每次請求檢查 Session 到期、帳號啟用狀態、角色和當下權限。
  本地受保護寫入必須提供與設定完全相符的 Origin。
  註冊／登入／登出的既有 X-Auth-Request 規則維持不變。
- Customer 無管理員權限；Owner 維持既有全權限角色；
  Admin 僅取得明確儲存在 admin_permissions 的有效授權。
  未知的授權資料不會生效，次要權限只有在主要權限同時存在時才生效。
  讀取身份的短交易和租借寫入交易分離，保留 BEGIN IMMEDIATE 安全機制。
- GET /api/v1/auth/me 的既有回應格式不變；Admin 回傳有效授權清單，
  Owner 以角色判斷，不需要儲存個別授權。撤權後下一次請求即重新判斷。

| 主要權限 | 可授予的次要權限 |
| --- | --- |
| view_users | toggle_user_active、force_logout |
| view_rentals | edit_rentals、checkout_rentals、cancel_rentals、return_rentals |
| view_products_inventory | manage_equipment、update_equipment |
| view_risks | manage_risks |
| view_logs | 無 |

權限清單沿用舊服務的名稱；其中尚未實作的使用者管理、強制登出、
租借修改等 API 不因授權清單而自動新增。

| 新增 API（僅本地 Owner） | 行為 |
| --- | --- |
| GET /api/v1/auth/admin-permissions/{user_id} | 讀取指定本地 Admin 的有效授權 |
| PUT /api/v1/auth/admin-permissions/{user_id} | 以 permissions 字串陣列完整取代授權（空陣列代表撤銷全部） |

未知、重複或缺少主要權限的更新回傳 422；目標非本地 Admin 回傳
404 admin_not_found。更新須帶有效本地 Owner Session 及合法 Origin。
不接受外部帳號授權、不提供角色升級、不自動授予任何帳號權限。
本階段尚未提供管理員建立、Owner 初始化、帳號移轉或登入前端，
也未啟用實際環境。正式切換前須另行完成上述流程及登入頻率限制。

### Phase 12.5：React 帳號入口與權限編輯

- `GET /api/v1/auth/mode`：僅回傳已設定的 `local` 或 `django` 模式，未設定或不合法時 503；禁止快取。不提供服務端網址、金鑰或身分資料。
- 本機模式下，`#account` 支援顧客註冊、登入、登出及本人帳號資訊。註冊不自動登入；登入與登出後重新讀取 `/me`。密碼不寫入瀏覽器儲存空間，Cookie 由後端管理。Django 模式保留原本的帳戶連結。
- `GET /api/v1/auth/admin-permissions`：僅本機 Owner 可讀取本機 Admin 清單，每筆只包含 `user_id`、`username`、`is_active`。排除外部連結帳號及無密碼帳號。
- `#account/permissions`：Owner 可選擇既有管理員，讀取並更新完整有效權限集合。移除主要權限同時移除子權限；子權限不能單獨啟用。失敗需重新查詢後才可再次儲存。
- 前端權限顯示不等於授權；每個租借、器材與風險 API 仍由後端重新檢查有效身分及權限。部分權限名稱對應的管理功能尚待實作。
- 本階段未啟用正式 local 模式、未遷移 Google Sheets 帳號、未建立 Owner/Admin、未新增重設密碼或一般使用者管理。正式環境的帳號來源與切換流程仍須另行確認。
