# 風險管理模組：第一、二輪修正與整合契約

基準：`feature/risks` / `89f27ed40ada421920525a426ce270847b816674`。GitHub 已核對同一提交；`main` 快照為 `9e2c152`。本文件的 API、欄位與政策皆為候選，尚非核准的正式資料庫規格。正式路由與首頁入口仍未掛載。

## 使用方式

1. 確認在 `feature/risks`，先備份或提交自己原有的修改。原始 ZIP 的實際工作分支已是 `feature/risks`；不要把差異包直接覆蓋 `main`。
2. 將差異 ZIP 解壓至專案根目錄（與 `backend/`、`frontend/` 同層），覆蓋同名檔案。這一輪無需刪除任何檔案。
3. 開發預覽：`docker compose up --build -d`，開啟 `http://localhost:5173/src/risks-preview/index.html`。或於 `frontend` 執行 `npm ci`、`npm run dev -- --host 0.0.0.0`，使用 localhost 連線。預覽僅記憶體資料，重新整理即清除，不會呼叫正式 API。`crypto.randomUUID()` 需要 HTTPS 或 localhost 等安全環境。

## API 候選契約

所有端點都須由伺服器注入正式管理員依賴。正式合併後使用 `app.routers.auth.require_admin` 及 `require_request_header`；同源 HttpOnly `rental_session` Cookie，前端只接收帳號 `{user_id,username,role}`，不讀取或保存 token。寫入必須有 `X-Auth-Request: 1`。禁止任意帶憑證 CORS；跨來源部署須由會員及部署負責人確認精確允許來源。401/403 清除顯示中的管理資料、停止操作；後端每次請求仍驗證權限。

| 方法與路徑（前綴 `/api/v1`） | 輸入／輸出 |
|---|---|
| GET `/alerts/page` | `limit` 預設 50、1–100 且受 `policy.list_limit` 約束；`before_id` 可省略；`alert_type`、`status`、`severity` 可省略（精確篩選）；回傳 `{items:[AlertRead],next_before_id:null或整數}`。依 `alert_id DESC` 排序，下一頁用上一頁的 `next_before_id`；新資料不會推移舊頁游標；狀態變動可改變篩選結果，重新整理回第一頁。沒有全體統計。 |
| GET `/alerts` | 保留舊版陣列格式及超限 503 行為供舊呼叫端；新頁面一律使用 `/alerts/page`，不再因超限停用。 |
| POST `/inspections` | `Idempotency-Key: <UUID>` 為必填候選新契約（舊呼叫端需更新）；同 key、同內容回原始紀錄及 201；同 key、不同內容拒絕（合法但不同內容為 409）；缺少／格式錯誤為 422。 |
| PATCH `/alerts/{alert_id}` | JSON `{status:"investigating"}` 等；依核准政策執行狀態比較交換，回 200；狀態不合法回 400。 |

檢查 JSON 範例（僅欄位格式，非正式資料）：

```json
{"unit_id":1,"rental_id":null,"inspected_at":"2026-11-26T12:00:00Z","damage_level":2,"notes":"檢查備註","usage_days_since_service":4}
```

回應多一個 `inspection_id`；請求識別碼不放入 JSON 回應。時間轉 UTC、欄位嚴格驗證、不修改租借或器材狀態。警示包含 `alert_id, unit_id, rental_id, alert_type, severity, status, message, created_at`。四類：overlap、overdue、damage、service_due；狀態 open、investigating、resolved。錯誤格式：`{error_code,message,details:{}}`。回應禁止快取。

### 重送及資料一致性

`Inspection.request_key` 是候選 nullable 唯一字串欄位；舊資料可維持 NULL，新 API 必須提供 UUID。SQLite `INSERT ... ON CONFLICT(request_key) DO NOTHING RETURNING` 在同一交易中競爭唯一鍵，只有實際新增者建立損耗警示。回應遺失時用原 key、原 payload 重送，不以器材或時間去重。不同合法檢查使用不同 UUID。前端 10 秒逾時（含 response body），同一頁保留未確定寫入的 key 與內容並鎖定編輯；成功或明確拒絕才可重新建立。若關頁、重新整理或登出，前端記憶體 key 不保留；請依下方第二輪人工核對流程處理，不可把新 key 當原檢查重送。不同分頁如欲重送同一筆，呼叫方必須提供同一 UUID；兩個獨立建立表單產生不同 UUID，視為兩筆。跨頁持久化／查詢端點需另行核准。兩輪皆不在瀏覽器持久化檢查或登入資訊。

列表錯誤與寫入權限分離：GET 503 或網路逾時不阻斷候選管理員檢查表單；實際 POST 仍受後端權限與 schema 驗證。401/403 封鎖畫面及取消進行中的請求；更換帳號或卸載會取消並忽略舊回應。保養資料未知仍顯示未知，不推估風險等級。

## R01–R07 交付狀態

| 項目 | 狀態 | 內容及阻塞 |
|---|---|---|
| R01 | 部分完成 | Cookie 客戶端、管理員依賴、CSRF header 與暫存真實會員測試；正式路由、首頁掛載及 CORS 部署設定待 R04 與組員確認。 |
| R02 | 候選完成 | 新分頁端點、穩定游標、伺服器篩選、當頁統計與預覽同步；正式頁量與契約待確認。 |
| R03 | 候選完成 | UUID 唯一性、相同內容重放、衝突與並行測試、回滾；正式 migration 與跨頁持久化尚未核准。 |
| R04 | 阻塞 | 未核准共用租借 schema、外鍵、政策、事件入口和保養查詢；不新建正式資料表，不掛載正式路由。保留現有 SQLite 事件序列化協定。 |
| R05 | 部分完成 | 逾時、取消、頁面錯誤分離、同頁重送及權限封鎖已實作；API 行為測試已跑，真實瀏覽器／完整 React 行為未驗證。 |
| R06 | 部分完成 | 獨立 metadata fixture、真實 Cookie 測試、分頁／重送回歸、新增分支 CI；正式整合 migration、安全掃描及前端建置未驗證。 |
| R07 | 完成 | 補齊 README 原有連結文件；拆分警示表格、詳情、保養呈現及狀態流程，維持原有介面樣式。 |

## 待組員核准：正式整合與復原

- 會員及首頁：確認 `require_admin`、`require_request_header`、登出及帳號狀態變化；待 schema 就緒才在 main 的 `app/main.py` 加入 `create_risks_router(require_admin=auth.require_admin, require_write_header=auth.require_request_header, policy=approved_policy)`，再掛載 `RiskManagementPage` 與風險 CSS。不得直接使用測試政策或預覽資料。不要覆寫 main 的會員、商品或 migration。
- DB 負責人：確認 `rentals(rental_id,unit_id,end_at,status)`、`equipment_units(unit_id)` 等資料欄位與 FK、UTC、保留政策，核准 risk tables 及 Alembic revision 順序。若尚無 inspections，核准後才建立含 `request_key` 唯一約束的正式表；若已有 inspections，先備份、盤點舊紀錄，增加 nullable 欄位及唯一約束（SQLite 可由 Alembic batch migration 或唯一索引實現），舊列保留 NULL，不以猜測補 key、不刪既有重複檢查。先用複製的暫存資料庫驗證 upgrade/downgrade、資料與 FK 保留。本次未發行正式 migration。未就緒時保持 503/fail-closed。
- 租借／保養：核准逾期掃描頻率、衝突交易完成後通知、保養週期識別及門檻；使用既有 `serialized_alert_session` 或核准的唯一事件鍵。確認真實四類警示與保養來源才接 UI。
- CI：此基準沒有 main 的 `.github/workflows/ci.yml`。新增 `risks-ci.yml` 讓分支獨立測試，不覆蓋 main 的四層 CI。合併時由負責人將 `node --test tests/risks.test.mjs` 加入 main CI 前端 build 前；可在確認兩套 CI 合併後再移除重複 workflow，本輪不要求刪檔。`backend/pytest.ini` 與 main 的內容一致。
- 復原：尚未套用正式 migration，故本輪程式回退只需恢復修改檔原版及移除本次新增檔（見 ZIP 內路徑）。若日後已正式部署並有新檢查，先停寫、備份、由 DB 負責人制定回復計畫；移除 request_key 會失去重送保護，不得直接降級正式資料庫或刪檢查紀錄。

## 第一輪測試紀錄（歷史）

```bash
cd backend
python -m pip install -r requirements.txt pytest httpx
python -m pytest -q --strict-markers
cd ../frontend
node --test tests/risks.test.mjs
npm ci
npm run build
```

實際執行（Python 3.13.5、Node 22.16.0、SQLAlchemy 2.0.50、FastAPI 0.128.2）：

- 風險分支：51 passed、1 skipped（分支沒有 main auth）、8 subtests passed。原 44 項及 8 子測試保留；部分原測試名稱依 CI 命名規則小寫化，Bearer 測試改成 Cookie 契約。
- 暫存 main 快照 + 風險檔案：60 passed、8 subtests passed。含真實 register/login/logout、管理員／顧客／未登入、缺 CSRF 標頭、Cookie 撤銷後拒絕、既有 main migration 及商品測試。此為暫存整合，不等同正式租借 schema 或完整 E2E。
- Node：37 passed（原 32 項，新增 5 項）；修改的 JS 檔語法檢查通過。
- `npm ci --offline` 失敗：Vite 8.3.5 缺少快取。未完成 Vite build、瀏覽器測試、Ruff／Bandit（本環境未安裝）、依賴安全掃描、正式 migration 與壓測；不能宣稱正式部署已安全穩定。CI 尚未在 GitHub 實際執行。


## 第二輪修改：R08–R12、R06 與跨組阻塞

基準為 `89f27ed` 加第一輪的 12 個實質異動檔（本次收到的原始 ZIP 已包含同一內容；本次以第一輪差異包核對）。第二輪差異包僅相對第一輪新增 2 個、修改 7 個，無刪除；不包含其他組員的檔案或純行尾差異。請勿直接套到未套第一輪的 main。

| 項目 | 第二輪狀態 | 內容 |
|---|---|---|
| R08 | 候選修正完成 | API 收到 401/403 headers 立即回安全權限錯誤，不等待 body，最佳努力取消 body；保留其他回應逾時與外部取消。頁面同步封鎖寫入、取消進行中讀寫、清除警示與表單／key／備註，舊帳號回應不可覆寫；重新讀取成功後才可恢復。GET 503 不阻斷合法檢查。API 測試已通過，完整 DOM 測試待 CI。 |
| R09 | 候選修正完成 | `require_schema` 驗證實體 inspections 的 request_key 唯一性；接受完整單欄唯一索引／約束，拒絕普通、partial、composite、expression 索引。無自動 DDL、無資料刪除；缺表／欄位／唯一性回 503，普通 DB 故障維持 500。完整 schema 驗收時呼叫 `require_schema`，寫入另執行單一 SQLite catalog 查詢，不額外反射整張表或快取過期判定。正式 migration 待 DB 負責人。 |
| R10 | 契約待核准 | 後端 64-bit 正整數／天數範圍與 JS 安全整數上限不同；本輪只新增邊界回歸（2^53-1、2^53、非法值），未放寬前端驗證、未截斷或更改共用 ID。大於 2^53-1 的合法後端值仍可能造成前端資料驗證失敗。需 DB/API 負責人核准安全整數上限（先盤點舊資料與生成 ID），或統一字串序列化（包含分頁、檢查、PATCH）。 |
| R11 | 人工復原方案已實作，跨頁復原待核准 | 顯示未確認狀態、原 key 重送與人工核對說明；pending 期間鎖定表單；第一次不明後，後續拒絕不證明前次未寫入，仍保留 key 與內容。重新整理、關頁前有最佳努力的瀏覽器原生提醒；重新登入、重新載入的表單仍顯示核對指引。不儲存 token、key、payload、備註到瀏覽器持久儲存。無跨頁自動查詢／去重；正式使用前須由團隊接受人工限制或核准安全查詢方式。 |
| R06 | 部分完成 | 後端與 Node 新回歸通過；新增使用已安裝 React + Vite + Playwright Chromium 的實際 RiskWorkspace DOM 測試，CI 加入瀏覽器步驟；本機鎖定 npm 依賴無法下載，DOM/Vite/正式 Docker/正式 migration 未通過驗證。 |
| R12 | 差異包已排除 | 本次原始 ZIP 比對 HEAD 的 48 個追蹤修改中，39 個僅 CRLF/LF，9 個有實質修改；第二輪包不帶入任何純行尾檔。原始工作區不被強制還原；提交前依下方流程備份與篩選。 |
| R01/R04 | 仍阻塞 | 正式 Cookie、共用導覽、租借事件、保養來源、schema、migration 與四類真實事件驗收仍由組員協調，保持未掛載。不自行建立正式表、假資料、或更動器材／租借狀態。 |

### R09 整合 readiness（核准 migration 後，掛載前）

DB／整合負責人在已升級的暫存複本上，以真實 app session 呼叫：

```python
from app.services.risk_service import require_schema
# db 是由正式 app 的 SessionLocal 建立的 Session
require_schema(db, 'equipment_units', 'rentals', 'inspections', 'alerts')
```

如果回 `RiskError(503, risks_schema_unavailable, ...)`，停止掛載，查明缺少的表／欄位／唯一約束。若 SQLAlchemy 連線或查詢失敗，先處理 DB 故障，不假定為 migration 缺失。這不是完整 FK、欄位型別、事件政策或資料遷移驗收；仍須由 DB 負責人驗證。保留舊 NULL request_key 的允許策略。禁止線上任意 DDL 或猜測補 key。

### R11 人工核對流程（未核准跨頁查詢之前）

1. 同頁面若尚未確認寫入，保持頁面與表單內容不變，使用「安全重送原檢查」；成功回應含原 `inspection_id` 後才解除鎖定。不另產生 UUID。若後續回拒絕、仍不明或帳號失效，停止重建，改人工核對。
2. 若已重新整理、關頁、登出或換帳號，原 key 已清除；登入後進入損耗檢查時先閱讀核對指引，不直接重填同一筆。由原管理員聯繫 DB／整合負責人，在有權限的伺服器端以唯讀方式核對 `inspections` 中器材／租借 ID、UTC 檢查時間、損耗等級、保養後天數等必要資料；僅在授權範圍內核對備註，不以截圖或外部訊息散布。沒有警示不等於沒有檢查；相同器材或時間也不等於同一檢查。候選 schema 未記錄操作者，不能宣稱可依管理員 ID 查回；正式核對須結合核准的操作稽核資料。候選預覽不保留資料，無正式查詢功能。
3. 若找到原紀錄，記下 `inspection_id`，不再建立。若經負責人確認未寫入，且已排除仍在處理的原請求，再建立新紀錄；不同合法檢查可使用新 key。如果仍不確定，停止並交整合負責人處理。未提供自動跨頁恢復、未實作管理員查詢端點；團隊須決定是否接受此限制。`beforeunload` 只是一個瀏覽器可能不顯示的提醒，不能當成保證。

### R12 提交前排除純行尾差異（不會由差異包覆寫）

先完整備份工作區（包含未追蹤檔及未提交修改），並確認分支與第一輪修改已套用。以下 Python 在專案根目錄執行只列出未暫存、內容除 CRLF/LF 外與 HEAD 完全相同的檔案；不會修改工作區。已有暫存變更的路徑全部跳過。

```python
import subprocess
from pathlib import Path

def paths(*args):
    return [p.decode() for p in subprocess.check_output(['git', *args, '-z']).split(b'\0') if p]

staged = set(paths('diff', '--cached', '--name-only'))
for name in paths('diff', '--name-only', '--diff-filter=M'):
    path = Path(name)
    if name in staged or not path.is_file():
        continue
    old = subprocess.check_output(['git', 'show', 'HEAD:' + name])
    new = path.read_bytes()
    if old != new and old.replace(b'\r\n', b'\n') == new.replace(b'\r\n', b'\n'):
        print(name)
```

核對輸出後，只暫存實質改動檔及核准的新檔；不要 `git add .`、不要 `git reset --hard`，也不要整批還原。若要清除列出的行尾差異，確認備份及沒有暫存變更，再逐一選定純行尾檔以 `git -c core.autocrlf=false restore --source=HEAD --worktree -- <path>` 還原，或由團隊統一 `.gitattributes`。不要在未核准時新增全專案行尾設定。檢查 `git diff --cached --stat` 與 `git diff --cached` 後提交。

### 第二輪實際測試及限制

- 後端（Python 3.13.5）：`cd backend; python -m pytest -q --strict-markers`：62 passed、1 skipped（未包含 main auth）、8 subtests passed。包含 R09 缺表／欄／唯一性、普通／部分／複合／表達式索引、完整唯一索引重送、DB 故障區分、R10 邊界與第一輪並行／交易回滾。
- 暫存 main 9e2c152 + 第一輪完整風險模組 + 本輪後端異動：同指令 71 passed、8 subtests passed，包含真實 Cookie 管理員、顧客、未登入、CSRF、登出與其他既有 main 測試；不是正式租借 schema 或正式部署。未更改 GitHub/main。
- 前端（Node 22.16.0）：`cd frontend; node --test tests/risks.test.mjs`：40 passed（原 37 項保留，新增 3 項；多種端點／狀態／body 情境在測試內迴圈驗證）；JS 語法檢查與 Python 瀏覽器測試檔編譯通過。
- 新增 3 項實際瀏覽器 DOM 回歸：權限 headers 封鎖與取消舊請求；GET 503 及遺失寫入、安全重送與重新整理；分頁、body 逾時、登出換帳號與不同檢查。測試用 HTML 不接正式 API，只在測試伺服器以控制 transport 重現邊界。CI 使用 `npm ci` 後執行：

```bash
cd frontend
node --test tests/risks.test.mjs
python -m pip install pytest playwright
python -m playwright install --with-deps chromium
python -m pytest -q tests/test_risk_workspace_browser.py
npm run build
```

- 本機 `npm ci --offline`：Vite 8.3.5 未快取；`npm ci` 線上嘗試：registry DNS EAI_AGAIN、npm exit handler error。正式 React 19/Vite DOM 測試、build 未能執行。另嘗試以暫存 React 16/native ESM 及系統 Chromium 補充驗證，localhost 導航遭環境 `ERR_BLOCKED_BY_ADMINISTRATOR`，三項均在 setup 失敗，不能計入通過。這些暫存替代檔不在差異包中。
- 未完成：GitHub CI 實際運行、正式 React/Vite 瀏覽器、Docker（環境沒有 docker）、正式 risk migration 與回復、四類真實事件、Lint／資安依賴掃描、壓測。整合責任仍依第一輪分工，R10、R11 的決策由 DB/API/會員與整合負責人共同確認。

### 第二輪交付及復原

修改 7 個檔：`.github/workflows/risks-ci.yml`、`backend/app/services/risk_service.py`、`backend/tests/test_risks.py`、`docs/RISKS.md`、`frontend/src/pages/risks/RiskManagementPage.js`、`frontend/src/services/risksApi.js`、`frontend/tests/risks.test.mjs`。
新增 2 個檔：`frontend/tests/risk_workspace_browser.html`、`frontend/tests/test_risk_workspace_browser.py`。
需要刪除：無。

第二輪尚無 migration 及正式資料變更。回退時先備份；以第一輪差異包中的上述 7 個同名檔覆蓋回去，再刪除第二輪新增的 2 個瀏覽器測試檔（只在確定回退時刪除），或對已提交的第二輪 commit 使用 `git revert`。不得回退其他組員的修改、刪資料庫或降低正式 schema。若已部署並寫入正式資料，先停寫與備份，由 DB 負責人評估回退。

## 第三輪：驗收與 Git 整理（R06/R13/R12）

基準：本次只有第三輪企畫書新增上傳；可用的 `rental-system.zip` 是舊快照，HEAD `89f27ed`，48 個追蹤差異全為純行尾，未含第一、二輪程式內容。以該 ZIP 的 Git objects 重建乾淨的 `89f27ed` 副本，再依序套用已交付的兩輪差異包，得到 9 個實質追蹤修改與 5 個新增檔，符合第三輪企畫書所描述的程式範圍。未直接核對使用者最新未提交的第三版工作區；原始 ZIP、GitHub 及其他組員程式均未修改。

| 項目 | 第三輪狀態 |
|---|---|
| R13 | 新增獨立的 production-mode Risk 打包檢查，使用既有測試 HTML 為入口，明確檢查實際 RiskWorkspace/API/formatter 模組及 CSS、HTML、JS 產物；`configFile:false`、`publicDir:false`、`write:false`，不修改正式 Vite 設定或正式入口、不產生可部署測試頁。CI 已加入，實際執行因鎖定 Vite 缺失而阻塞。 |
| R06 | 既有後端、Node 回歸重跑通過；原 3 個 DOM 測試及斷言保留，測試入口新增 Risk CSS。正式 build、獨立 Risk build、DOM 與 GitHub CI 尚未通過實際驗證。 |
| R12 | 暫存副本中以乾淨 HEAD 加兩輪差異重建，排除純換行變更，只暫存預期 Risk 檔案。使用者電腦上的 39 個純行尾差異仍需依第二輪備份與逐檔核對流程清除或不暫存。 |
| R08/R09/R11 | 保留既有實作及人工核對流程；R11 正式啟用前仍須團隊接受人工限制或核准安全復原方案。 |
| R10、R01/R04 | 維持待核准：共用整數契約、正式 Cookie/CSRF、租借資料及事件、保養來源、migration、正式頁面及跨模組驗收。不掛載、不造正式資料。 |

### R13 專用打包與 R06 驗收指令

在能連線 npm registry 且具鎖定依賴的環境，於 frontend 目錄執行：

```bash
npm ci
node --test tests/risks.test.mjs
node tests/build_risk_workspace.mjs
python -m pip install pytest playwright
python -m playwright install --with-deps chromium
python -m pytest -q tests/test_risk_workspace_browser.py
npm run build
```

R13 成功時輸出 `R13 PASS`，只證明候選 Risk 模組透過獨立測試入口可打包，並不證明正式首頁已包含 Risk。正式 `npm run build` 仍維持原入口；核准正式掛載後必須另驗收正式產物及 Docker E2E。CI 的 Risk-only build 與 Default application build 為不同步驟，任何失敗均不能視為通過。禁止將測試 HTML 當作正式入口發布。

### R12 提交範圍

先備份完整工作區（含未提交與未追蹤檔），逐檔核對 `git diff`，確認沒有混入其他人的修改；下列清單是從原始 `89f27ed` 起累計三輪的預期範圍，而非第三輪 ZIP 的檔案清單。若前兩輪已提交，只暫存本輪四個異動檔即可。若有其他實質改動，先獨立保存，不要用此清單強制覆蓋。

```bash
git add -- backend/app/risk_models.py backend/app/routers/risks.py backend/app/schemas/risks.py backend/app/services/risk_service.py backend/tests/test_risks.py frontend/src/pages/risks/RiskManagementPage.js frontend/src/risks-preview/fixtures.js frontend/src/services/risksApi.js frontend/tests/risks.test.mjs .github/workflows/risks-ci.yml backend/pytest.ini docs/RISKS.md frontend/tests/risk_workspace_browser.html frontend/tests/test_risk_workspace_browser.py frontend/tests/build_risk_workspace.mjs
git diff --cached --name-status
git diff --cached --check
```

本副本預期 9 個追蹤修改、6 個新增（含本輪 build 檢查）；不暫存快取、資料庫、node_modules、純行尾差異或其他組員檔案。不使用 `git add .` 或 `git reset --hard`。工作區仍有純行尾檔時可保留未暫存，或依第二輪指引備份後逐檔恢復；本輪 ZIP 不含這些檔案。

### 第三輪實際驗證

- Python 3.13.5：`cd backend; python -m pytest -q --strict-markers`：62 passed、1 skipped（分支沒有 main auth）、8 subtests passed。暫存 `origin/main` 9e2c152 加同一套 Risk 後端檔：71 passed、8 subtests passed。非正式租借整合。
- Node 22.16.0：`cd frontend; node --test tests/risks.test.mjs`：40 passed；`node --check tests/build_risk_workspace.mjs`：通過語法檢查。
- `npm ci --offline`：ENOTCACHED，Vite 8.3.5 不在快取；線上 npm ci 嘗試亦未完成（逾時）。`node tests/build_risk_workspace.mjs`：缺 Vite 套件，exit 1；`npm run build`：vite not found，exit 127；`python -m pytest -q tests/test_risk_workspace_browser.py`：3 errors（Vite 測試伺服器無法啟動，測試尚未進入 DOM 斷言），不是三項通過，也未證實 UI 功能失敗。
- 未推送、未觸發 GitHub CI，無 CI run 結果；尚未完成正式 migration、Docker、資安掃描、壓測與正式四類事件驗收。責任與依賴順序維持：共用契約、資料遷移、路由與 UI、跨模組驗收。

### 第三輪交付及回退

相對第二輪，新增 `frontend/tests/build_risk_workspace.mjs`；修改 `.github/workflows/risks-ci.yml`、`frontend/tests/risk_workspace_browser.html`、`docs/RISKS.md`。無需刪除既有檔案。回退時備份，使用第二輪差異包恢復這三個修改檔，僅在回退時移除本輪新增的 build 檢查檔；已提交則使用 `git revert`。本輪沒有 schema 或正式資料異動。若正式資料已寫入，不自行回退 migration，須停寫、備份並由 DB 負責人核准復原方案。
