# 帳號服務（Django）

本服務由帳號分支 `ee2ea24` 匯入，已完成與 React / FastAPI 租借管理的 Phase 9 帳號整合。帳號及權限仍由 Google Sheets 保存；Django session 使用獨立 SQLite，租借業務使用 FastAPI 的 SQLite。

- 整合架構、啟動設定、安全限制與驗證紀錄：[INTEGRATION.md](INTEGRATION.md)。
- 租借 API 與權限：[API](../docs/rental/API.md)、[PERMISSIONS](../docs/rental/PERMISSIONS.md)。
- 預設 `compose.yaml` 不需 Google 憑證；啟用帳號另加 `compose.account.yaml`。
- 已完成模擬 Sheets 的跨服務驗證及完整回歸；真實 Sheets 尚待團隊授權後驗收。
- 真實試算表 ID、帳密、Service Account JSON、服務 token、Django secret 及 setup token 不應保存在 Git、截圖或測試輸出。
- 若曾於舊文件或共享紀錄揭露可用帳密，請由帳號負責人更換密碼，並檢查實際存取權限。

## 開發使用

在專案根目錄依 INTEGRATION.md 設定所需環境變數，再啟動選用的三服務 Compose。請勿直接把 Django 獨立開發伺服器當作整合後的瀏覽器入口。

正式 Sheets 資料結構為 `Users`、`AdminPermissions`、`PasswordResetTokens`（大小寫及複數一致）。連接真實資料前應核對欄位、建立經授權的測試副本，不要自行初始化或修改組員的共享試算表。

本版為本機開發與團隊整合用途，不宣稱已達正式上線環境的安全、可用性或容量要求。
