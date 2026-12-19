# 系統整合

版本三使用 React、FastAPI 與 SQLite。React 透過 Vite 將 /api 請求代理至 FastAPI；登入、註冊、登出、密碼重設、帳號管理和權限管理均由 FastAPI 實作，帳號與租借資料共用 SQLite。

## 身分與權限

- 使用者以 Email 登入，使用者名稱可重複。
- FastAPI 以 SQLite 的 users、roles、auth_sessions 和 admin_permissions 驗證身分與授權。
- Session 以 HttpOnly Cookie 傳遞；非安全方法驗證瀏覽器 Origin。
- Customer、Admin、Owner 的角色和管理權限由後端逐次檢查，前端顯示狀態不作為授權依據。
- Owner 由命令列工具建立；升級角色時會清空舊權限與登入 Session。
- 忘記密碼使用一次性 6 位大寫英數驗證碼，驗證碼顯示在 backend terminal。

## 主要入口

- 瀏覽器帳號頁面：#account，包含註冊、登入、帳戶資料及密碼操作。
- FastAPI 帳號 API：/api/v1/auth。
- 管理頁面：React hash routes，例如 #admin/accounts、#account/permissions。
- SQLite Schema 以 SQLAlchemy models 與 Alembic migrations 為準，參見 [資料庫文件](../DATABASE.md)。