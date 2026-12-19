# 風險管理與保養（Phase 10.3–10.7）

## 資料來源與界線

- 保養「完成紀錄」與實體器材維護週期是不同事實。進入 maintenance、檢查通過、解除維護均不會自動成為保養完成紀錄。
- Migration `0006_maintenance_records` 新增 `maintenance_records` 與 `maintenance_policies`，不補造既有歷史、不預設保養門檻。舊資料不變；已有新紀錄或政策時拒絕 downgrade，以防遺失歷史。
- 保養完成紀錄只能在已知維護開始時間的 maintenance 狀態下新增，時間需介於當次維護開始及伺服器現在之間，且晚於上一筆紀錄。尚未歸還、紀錄時間之後有實際租借活動均拒絕。
- 完成紀錄不解除 maintenance、不修改 maintenance_cycle、不改動檢查與租借狀態；原釋出條件繼續適用。
- 時間以 UTC 保存、輸出含時區；前端顯示台灣時間時需自行轉換。

## API 合約

所有路徑以 `/api/v1` 開頭。未登入 401、停權或權限不足 403、驗證服務不可用 503。Owner 可操作；Admin 必須有下列權限。回應皆 `Cache-Control: no-store`。不信任客戶端提供的身分欄位。

| Method | Path | Admin 權限 |
|---|---|---|
| GET | /alerts | view_risks |
| PATCH | /alerts/{alert_id} | view_risks, manage_risks |
| GET | /maintenance-policies | view_risks |
| PUT | /maintenance-policies/{category} | view_risks, manage_risks |
| DELETE | /equipment-maintenance-policies/{equipment_id} | view_risks, manage_risks |
| GET | /equipment-units/{unit_id}/maintenance-records | view_risks |
| POST | /equipment-units/{unit_id}/maintenance-records | view_risks, manage_risks, view_products_inventory, update_equipment |
| GET | /equipment-units/{unit_id}/risk-assessment | view_risks |
| POST | /alerts/scan | view_risks, manage_risks |

GET alerts：可用 unit_id（正整數）只查單一器材；limit 1–100（預設 50）、cursor 為正整數、status 為 open / investigating / resolved、alert_type 為 overlap / overdue / damage / service_due、可選 severity 為 low / medium / high；各篩選條件以 AND 組合並在分頁前套用。未指定 severity 時仍包含既有其他值，避免舊資料被隱藏；不合法篩選回傳 422。依 alert_id 遞減排列，回傳 items 與 next_cursor（沒有下一頁時 null）。AlertRead 包含 alert_id、unit_id（可空）、rental_id（可空）、alert_type、severity、status、message、created_at。

PATCH alert：body 僅接受 status。open 可轉 investigating 或 resolved；investigating 可轉 resolved；resolved 不得重新開啟。同狀態重送成功；不存在 404 alert_not_found，不合法轉換 409 invalid_status_transition。狀態更新在序列化交易中驗證，不改動器材、付款或租借狀態。

POST alerts/scan：不需 body；成功回傳 overdue_created、overlap_created、service_due_created（本次新增數）。逾期採 checked_out 且 now > end_at；在逾期歸還前亦於原歸還交易建立警示。同一租借只通報一次。檢查 damage_level >= 2 在原檢查交易建立警示（2 為 medium、3 為 high），以 inspection ID 區分。重疊掃描只針對已存在、仍占用器材的租借，採半開時段交集並以租借 ID 配對去重；公開查詢或失敗預約不產生警示。所有去重均包含已 resolved 的警示；交易失敗回滾。後端啟動時會自動掃描一次，之後依 `RISK_SCAN_INTERVAL_SECONDS`（預設 300 秒，設為 0 停用）在背景定期執行同一個 scan_risks；手動掃描仍可使用，兩者同時執行也會去重。排程掃描失敗（例如 SQLite 寫入鎖忙碌）只記錄錯誤，下一輪重試。

自動結案：逾期警示的租借，或重疊警示中任一筆租借，變為 returned 或 canceled 時自動轉為 resolved。歸還、取消、付款逾期清理與退款會在同一交易內處理，掃描時再補做一次。租借結束後不會恢復，時段與器材也不會修改，因此結案後同一問題不會再發生。不新增欄位記錄是由系統或人員結案。

逾期掃描效能：在同一個 BEGIN IMMEDIATE 寫入交易內，以 NOT EXISTS 排除相同警示類型、器材與租借 ID 的既有警示（不限制警示狀態或訊息），依租借主鍵遞增每批最多 500 筆；每批 flush 但不 commit，最後與重疊、保養警示一起 commit。保留 Python 嚴格時間比較 end_at < now，避免 SQLite 舊時間字串精度差異造成誤報；即使整批皆被排除也前移游標。歸還交易的單筆逾期檢查、付款占用與 API 契約不變；不新增索引或 migration。

PUT policy：body 僅接受 `calendar_days`、`usage_days`（嚴格整數，1–36500）。category 使用既有器材分類的精確名稱，URL 需正確編碼；未知分類回 404。回應包含 category、兩個門檻、updated_by（本地使用者 ID）、updated_at。GET 政策回傳已設定政策陣列，沒有政策時為 []。

POST record：body 只接受 `serviced_at`（含時區 ISO 8601 字串）與選填 `notes`（最多 2000 字元）。成功 200；回應 maintenance_id、unit_id、performed_by（本地使用者 ID）、serviced_at、notes、created_at。相同器材、時間、操作者及備註的重送回原紀錄；不同內容或操作者回 409。GET 記錄按 maintenance_id 遞減排列，limit 1–100（預設 50）、cursor 為前頁 next_cursor；回傳 items 與 next_cursor。

錯誤格式沿用 alerts 的 error_code、message、details。常見新增錯誤：

| HTTP | error_code | 含義 |
|---|---|---|
| 404 | alert_not_found | 警示不存在 |
| 409 | invalid_status_transition | 不允許此警示狀態轉換 |
| 404 | equipment_category_not_found | 分類不存在 |
| 404 | equipment_unit_not_found | 實體器材不存在 |
| 409 | maintenance_record_not_allowed | 不在已知維護週期或尚未歸還 |
| 409 | maintenance_record_conflict | 時間已存在不同紀錄或不晚於最近保養 |
| 409 / 422 | invalid_service_time | 時間不符合實際租借或維護時間範圍 |
| 409 | user_identity_conflict | 本地身分對應衝突 |
| 422 | validation_error | 欄位格式不符 |
| 503 | database_unavailable | 資料庫操作失敗 |

## 風險評估

GET risk-assessment 回應 unit_id、category、unit_status、as_of、maintenance_cycle、maintenance_started_at、maintenance_id、last_serviced_at、calendar_days_since_service、usage_days_since_service、recent_damage、historical_max_damage、policy、level、reasons、missing、service_due、recommendation。

- Calendar days：距最後一次真實保養完成的完整 24 小時數。
- Usage days：以實際 checked_out / returned 事件時間為準；未歸還計至現在，裁切至最後保養後，重疊區間合併，總秒數除 86400 後向下取整。未取件預約不計。缺失、重複或矛盾事件造成無法判斷時回 null；不能用預約時間或 0 掩蓋未知。
- 損耗：最近一次檢查（時間、ID 遞減）與歷史最高損耗；風險等級只採計最近一次保養完成之後的檢查，保養後尚未複檢時仍採計全部歷史，因此僅登記保養不會降低等級。回應的 historical_max_damage 仍為全部歷史的最高值；不使用手填 usage_days_since_service 作為實際使用時間，也不因保養而刪除歷史損耗。
- 依 Phase 10.3 的 assess_risk：維護/退役或採計範圍內的損耗 >=2 為高風險；超過門檻或輕微損耗為中風險；完整資料且沒有上述情況時為低風險。只要必要輸入缺失，level 為 null、missing 說明原因；已知門檻超標仍可 service_due=true。門檻為嚴格大於，等於時尚不超標。
- 這是規則型評估，非故障機率或自動禁止出租決策。

## 保養提醒

POST alerts/scan 既有 overdue_created、overlap_created 保留，新增 service_due_created。僅非退役且有政策和真實保養基準的器材可產生 service_due；同一器材、同一保養 ID 只建立一次（含 resolved）。完成下一次保養後，超過門檻才可產生下一筆。損耗與保養警示不會自動解決，也不刪除；逾期與重疊警示的自動結案見下方。掃描與既有交易鎖共用，失敗全部回滾。

## 前端操作（Phase 10.7）

從管理概覽進入「風險管理」，使用既有登入狀態與同源 API：
- `#admin/risks`：異常總覽。四張卡片是全系統未解決警示的各類型總數，點選即篩選清單；清單預設只列未解決，可依類型／狀態／嚴重程度篩選。損耗與保養警示提供「處理這台器材」。嚴重程度不是器材風險等級。舊路徑 `#admin/risks/unresolved` 開啟同一頁。
- `#admin/risks/units`：器材狀況。具備庫存查看權限時列出器材，維護中的排在前面；否則依實體 ID 查詢。舊路徑 `#admin/risks/inspection` 開啟同一頁。
- `#admin/risks/units/{unit_id}`：單件器材處理頁，依「檢查 → 保養 → 複檢 → 恢復出租」突出下一步，其餘操作收在「其他操作」（標題列出內含表單）；同頁可處理該器材的未解決警示，並查看評估與歷史。下一步只是由已存紀錄推算的提示，所有寫入仍由後端驗證。缺少資料保留未知，不以 0 代替；新增紀錄必須確認已完成實際保養。
- `#admin/risks/policies`：查看、設定或刪除各型號的保養門檻；刪除後該型號不再產生保養提醒，既有警示與保養紀錄保留。不預填假資料或預設門檻。

頁面入口需 `view_risks`，管理操作另需 `manage_risks`，新增保養紀錄依 API 權限表要求；Owner 依既有角色規則操作。前端隱藏或停用控制項並非授權機制，後端須獨立檢查每個請求。禁止偽造身分欄位及自動重試寫入；寫入結果不明時，同一操作於當前 SPA 工作階段鎖定並提示先查詢核對。

原有租借、付款、維護檢查與器材釋出流程不變。本階段已有背景定期掃描（見上方 alerts/scan 說明），但沒有正式門檻設定、統計儀表板或 Google 試算表變更；正式數值由團隊依器材分類配置。

前端測試：在 frontend 目錄執行 `node --test tests/*.test.js` 與 `npm run build`。


## 驗收範圍

Phase 10.7 隔離後端、Django、前端及 305 項 HTTP E2E 檢查通過；使用真實 Django session 與模擬 Google Sheets，非正式資料。Alembic head 為 0006_maintenance_records，alembic check 無新操作；已驗證程式碼樹為 d7743d51633bea9d7a8ef0a9a63fa343b819d302。此記錄不代表真實 Sheets、真實金流或正式資料庫已升版。未來需對真實分類設定門檻、確認排程策略與正式操作權限。

Phase 12.7.5：維護週期與開始時間同實體器材回應；as_of 是伺服器評估當下的 UTC 時間，前端可重新 GET 後以台灣時間帶入秒級參考值，不代表已實際完成或自動寫入。完成時間合法性仍由後端判斷。

### Concurrent alert status updates

`PATCH /api/v1/alerts/{alert_id}` retains the SQLite `BEGIN IMMEDIATE`
transaction and existing transition rules. In local authentication mode the
session, account identity, active status and effective permissions are checked
again inside the write transaction before reading or changing the alert.
A revoked session returns 401; revoked permissions return 403. External
identity providers retain request-time authorization; this does not provide
atomic revocation across the external account service. No CAS, schema or
index change is required for this SQLite transaction strategy.
