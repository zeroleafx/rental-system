# 風險管理與異常檢核模組｜使用與串接說明

負責人：Darksalvor｜分支：`feature/risks`

## 1. 目前功能與進度

已建立租借逾期、預約衝突、器材損耗、保養風險判斷、異常警示管理介面及獨立測試。

**目前為獨立模組，API 已撰寫，但尚未接入正式資料庫、會員權限及主網站。** 以下為現有程式的候選串接規格，待組員共同確認。

## 2. 如何預覽

在專案根目錄、`feature/risks` 分支下啟動 Docker：

```sh
docker compose up --build -d
```

開啟 [風險管理預覽頁](http://localhost:5173/src/risks-preview/index.html)。預覽使用模擬資料，重新整理後會重置，不會寫入正式資料庫。

## 3. API 串接規格

採用 FastAPI、JSON 格式與 `/api/v1` 前綴。以下路由尚未註冊至主系統，正式使用時須具有管理員權限。

| Method | API | 用途 | 成功狀態碼 |
| --- | --- | --- | --- |
| POST | `/api/v1/inspections` | 新增器材檢查紀錄 | 201 |
| GET | `/api/v1/alerts` | 取得異常警示清單 | 200 |
| PATCH | `/api/v1/alerts/{alert_id}` | 更新警示狀態 | 200 |

新增檢查紀錄的 JSON 範例：

```json
{
  "unit_id": 1,
  "rental_id": 12,
  "inspected_at": "2026-12-07T12:00:00Z",
  "damage_level": 2,
  "notes": "鏡頭外觀損傷",
  "usage_days_since_service": 30
}
```

成功回傳上述欄位及 `inspection_id`。查詢警示回傳 JSON 陣列，每筆包含 `alert_id`、`unit_id`、`rental_id`、`alert_type`、`severity`、`status`、`message`、`created_at`。更新警示時傳入 `{"status":"resolved"}`，成功回傳更新後的完整警示；允許的狀態轉換須另行確認。

## 4. 資料庫與資料格式

| 資料表 | 需要的欄位 | 用途 |
| --- | --- | --- |
| `equipment_units` | `unit_id` | 實體器材識別 |
| `rentals` | `rental_id`, `unit_id`, `end_at`, `status` | 租借關聯及逾期判斷 |
| `inspections` | `inspection_id` 與上述檢查 JSON 欄位 | 儲存檢查紀錄 |
| `alerts` | 上述警示回傳欄位 | 儲存異常警示 |

- ID 為正整數；檢查的 `rental_id` 可為 null，警示的 `unit_id`、`rental_id` 可為 null。非空關聯 ID 必須對應真實紀錄。
- `damage_level` 為 0～3 的整數，達 2 以上須人工檢查；使用天數為非負整數，`notes` 最多 2000 字元。
- API 時間採含時區的 ISO 8601；SQLite 日期時間以 UTC 儲存。
- 租借逾期：`status = checked_out` 且目前時間晚於 `end_at`。
- 異常類型：`overlap`、`overdue`、`damage`、`service_due`。
- 警示狀態：`open`、`investigating`、`resolved`；`severity` 為字串，正式嚴重度與狀態轉換規則待確認。

`inspections`、`alerts` 的模型已在 `backend/app/risk_models.py` 建立，仍需由資料庫負責人統整 Alembic migration。`unit_id` 是實體器材 ID，不是商品型號 ID。

## 5. 各組員需要配合的事項

| 模組 | 串接需求 |
| --- | --- |
| 資料庫 | 確認上述資料表、欄位、外鍵及 migration |
| 會員 | 確認正式登入、`Authorization: Bearer <access_token>` 及 FastAPI 管理員驗證函式 `require_admin`；未登入 401、無權限 403 |
| 器材／租借 | 提供租借及保養資料；租借交易結束後以 `record_overlap()` 回報衝突，協調 `scan_overdue()` 排程與 `record_service_risk()` 呼叫方式 |
| 首頁／整合 | 在 `backend/app/main.py` 註冊 `create_risks_router(require_admin=..., policy=...)`；在 `frontend/src/main.jsx` 接入風險管理頁面，提供正式 `auth.token` 與 `transitions` |

風險模組負責檢核、紀錄與警示，不直接變更器材狀態、租借狀態或預約結果。保養門檻、警示嚴重度、狀態轉換與列表上限需共同確認；不可將測試權限或預覽資料當作正式設定。

## 6. 主要程式位置

| 檔案 | 用途 |
| --- | --- |
| `backend/app/routers/risks.py` | API 路由 |
| `backend/app/schemas/risks.py` | JSON 資料格式與驗證 |
| `backend/app/risk_models.py` | 資料表模型 |
| `backend/app/services/risk_service.py`、`risk_rules.py` | 異常處理與判斷規則 |
| `frontend/src/services/risksApi.js` | 前端 API 呼叫 |
| `frontend/src/pages/risks/RiskManagementPage.js` | 風險管理畫面 |
| `backend/tests/test_risks.py`、`frontend/tests/risks.test.mjs` | 模組測試 |

**下一步：** 確認共同規格 → 整合資料庫與會員 → 註冊正式 API 與前端入口 → 全系統測試。如需變更介面或欄位，請先與相關模組負責人協調。
