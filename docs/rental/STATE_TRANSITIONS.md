# 租借管理狀態轉換規格

適用版本：`feature/rental-management` Phase 10.7（核心租借狀態沿用 `ecf5ba9`），SQLite migration `0006_maintenance_records`。依實際 Model、Service 和 Router 整理；配合 [API.md](API.md)、[PERMISSIONS.md](PERMISSIONS.md) 閱讀。

## 1. 狀態的層級

| 模型 | 欄位 | 負責 |
|---|---|---|
| Booking | status | 整筆預約、付款、取消及完成 |
| Rental | status | 每件實體器材的租借與交接 |
| Payment | status | 各筆金流交易紀錄 |
| EquipmentUnit | unit_status | 實體器材的維護／退役狀態 |
| Inspection | inspection_result | 某次檢查結果，並非器材狀態 |

Booking 可包含多筆 Rental 及 Payment；每筆 Rental 對應一件 EquipmentUnit。狀態不能互相取代，資料庫 CHECK 限制只驗證合法值，並不單獨保證合法轉換與跨表一致性。

## 2. Booking

### 2.1 合法狀態

| 值 | 意義 | 本版寫入能力 |
|---|---|---|
| pending_payment | 待付款 | 建立預約 |
| payment_verifying | 金流核對中 | 本版未提供進入此狀態流程；內部確認服務可接受 |
| confirmed | 已確認 | 內部付款確認 |
| cancel_requested | 已提出取消申請 | 本人取消 API |
| cancel_rejected | 取消申請遭拒 | 尚無寫入流程 |
| refunding | 退款處理中 | 尚無寫入流程 |
| canceled | 已取消 | 未付款安全取消 |
| expired | 付款期限已過且安全釋放 | 寫入流程可安全過期；讀取也可計算顯示狀態 |
| completed | 全部器材已歸還 | 管理端歸還 |

### 2.2 已實際實作的狀態圖

```mermaid
stateDiagram-v2
    [*] --> pending_payment: 建立預約
    pending_payment --> confirmed: 可信付款確認
    payment_verifying --> confirmed: 可信付款確認
    pending_payment --> canceled: 安全取消
    pending_payment --> expired: 安全過期
    confirmed --> cancel_requested: 本人申請
    confirmed --> completed: 全部已借出後歸還
```

payment_verifying 的入口尚未實作；圖中的付款確認是內部 service，不是公開 API。cancel_rejected、refunding 無本版實作轉換，因此不畫假箭頭。借出不改 Booking.status。

### 2.3 轉換條件

| 起點 | 終點 | 入口 | 條件與副作用 |
|---|---|---|---|
| 新建 | pending_payment | POST /api/v1/bookings | Customer、有效時段及庫存；所有 Rental 建為 pending；付款期限 now + 15 分鐘；不建立付款紀錄 |
| pending_payment | confirmed | confirm_booking_payment | 既存 pending Payment、金流資料吻合、未過期限（期限 null 不觸發逾期條件）、所有 Rental pending、重新驗證器材；Payment paid，Rental confirmed |
| payment_verifying | confirmed | confirm_booking_payment | 同上，但不以原付款期限阻擋此核對中狀態；入口仍須可信金流驗證 |
| pending_payment | canceled | 本人 cancel | 全部 Rental pending、付款無需核對、期限尚未到或 null；Rental canceled，建立事件 |
| pending_payment | expired | 本人 cancel / expire_pending_bookings | 非空 Rental 全 pending、付款無需核對、非 null 期限且 <= now；Rental canceled，建立事件 |
| confirmed | cancel_requested | 本人 cancel | 所有 Rental confirmed；不改 Rental 或 Payment，不釋放庫存，不建立 canceled 事件 |
| confirmed | completed | 管理端 return | 全部 Rental checked_out，確認器材分配一致；Rental returned、非退役器材開始新維護週期 |

本人 cancel 先確認資料歸屬、非空 Rental、沒有 checked_out/returned；已 canceled、expired、cancel_requested 時在基本條件通過後直接回傳，不重複寫入。其他不允許狀態或不一致資料回 409。取消申請並不表示取消審核或退款完成。

## 3. Rental

| 值 | 意義 |
|---|---|
| pending | 待付款，預約器材 |
| confirmed | 付款確認，等待實際交接 |
| checked_out | 實際借出，尚未歸還 |
| returned | 已歸還 |
| canceled | 已取消或安全逾期釋放 |

```mermaid
stateDiagram-v2
    [*] --> pending: 建立預約
    pending --> confirmed: 確認付款
    pending --> canceled: 安全取消或過期
    confirmed --> checked_out: 整筆借出
    checked_out --> returned: 整筆歸還
```

- 目前沒有 confirmed → canceled 的審核／退款流程，也沒有部分借出、部分歸還或換器材流程。
- 借出：Booking 維持 confirmed，恰有一筆 paid Payment（amount 符合、paid_at 存在、provider_trade_no 非空），其他 Payment 皆 failed/expired；所有 Rental confirmed、實體器材 available、不能有重複分配、其他未還借出或重疊有效預約。每筆 start_at <= now < end_at。全部更新 checked_out 並建立事件。
- 已全部 checked_out 的重複借出：先驗證 Booking 及付款後回傳現有結果，不重複建立事件；不重新執行正常首次借出的時段檢查。
- 歸還：Booking confirmed，全部 Rental checked_out；驗證分配無重複及實體器材存在。不要求再次核對付款或達到租期終點。now > end_at 為逾期歸還，等於 end_at 不算逾期歸還；不自動計算額外費用。全筆完成，建立 returned 事件。
- 已 completed 且全部 returned 重複歸還：回傳目前結果，不增加事件或維護週期。

## 4. Payment

| 值 | 意義 | 本版寫入狀態 |
|---|---|---|
| pending | 待付款／確認 | Model 預設；沒有付款建立 API |
| paid | 付款確認 | 內部 confirm_booking_payment |
| failed | 付款失敗 | 允許值；無寫入流程 |
| expired | 付款逾期 | 允許值；無寫入流程 |
| refunding | 退款進行中 | 允許值；無寫入流程 |
| refunded | 已退款 | 允許值；無寫入流程 |
| refund_failed | 退款失敗 | 允許值；無寫入流程 |

```mermaid
stateDiagram-v2
    pending --> paid: 可信付款確認
```

其餘狀態不應被前端或其他模組直接指定。Model 預設 provider=ecpay、payment_type=credit，不代表已完成 ECPay 整合。

### 4.1 付款確認（內部服務）

`confirm_booking_payment(db, booking_id, payment_id, verified_amount, provider_trade_no)` 須由完成真實金流驗證的可信後端呼叫。

1. 驗證金額為 0 至 SQLite 整數上限的嚴格整數，交易編號為非空白、最多 100 字元；去頭尾空白。
2. 取得寫入鎖後查 Booking 及其 Payment；Payment 必須屬於該 Booking。
3. verified_amount、Payment.amount、Booking.total_amount 必須一致。
4. 既有 provider_trade_no 不得不一致；同一 provider 的交易編號不可被其他 Payment 使用。
5. 必須有 Rental；首次確認僅允許 Booking pending_payment/payment_verifying、Payment pending、全部 Rental pending。
6. pending_payment 的非 null 期限到達即拒絕確認；payment_verifying 可在原期限後進行可信核對。
7. 其他 Payment 如有 paid/refunding/refunded/refund_failed，拒絕重複付款；此處並非禁止其他 pending 紀錄。
8. 重新驗證分配的器材存在、available、不重複、租期尚未結束、沒有其他有效重疊或逾期未還／重疊借出。
9. Payment → paid，寫入 provider_trade_no 及伺服器 now 作為 paid_at；Booking → confirmed；全部 Rental → confirmed，各新增 confirmed 事件。單一交易提交。

重複通知：前置金額、交易編號等檢查仍須通過；既有 Payment paid、交易編號吻合、paid_at 存在，且 Booking confirmed（所有 Rental confirmed 或 checked_out）或 Booking completed（全部 returned），才回傳現有結果，不重複建立事件。不代表任意 canceled/expired/refunding 等情境都能直接接受晚到付款。

注意：付款確認允許其他 pending Payment 存在，但借出要求其他付款均 failed/expired；這類情況應由金流整合核對，不能直接借出或擅自修改付款狀態。

## 5. EquipmentUnit 與 Inspection

| unit_status | 意義 |
|---|---|
| available | 本身可供分配；不保證某時段有庫存 |
| maintenance | 維護中，不可供新預約分配 |
| retired | 退役，不得恢復出租 |

```mermaid
stateDiagram-v2
    [*] --> available: 新增器材
    available --> maintenance: 手動維護或歸還
    maintenance --> maintenance: 歸還時重開週期
    maintenance --> available: 本週期最新檢查通過並 release
    available --> retired: 手動退役
    maintenance --> retired: 手動退役
```

- PATCH status：相同狀態直接回傳、不增週期；retired 不可改其他狀態；maintenance → available 一律拒絕（需 release），即使已有檢查。
- 手動變更前檢查所有未完成 Rental（confirmed、checked_out 或不符合安全過期條件的 pending）；有則拒絕。此規則與新預約的時段重疊檢查不同。
- 新增器材預設 available、maintenance_cycle=0、maintenance_started_at=null。
- enter_maintenance 增加 maintenance_cycle 並設定 UTC 維護開始時間；有效維護週期若非重啟，不重複增加。歸還呼叫 restart_cycle=True，即使已 maintenance 也開新週期；retired 保持原狀態。
- 手動退役清空 maintenance_started_at，保留週期及歷史檢查。週期上限為 SQLite 整數最大值，不可溢位。
- 借出不會將 unit_status 改成 rented 或 checked_out；實際占用由 Rental 表示。

### 5.1 檢查與恢復出租

Inspection.inspection_result 為 passed / failed；damage_level 為 0–3 的整數，passed 只能搭配 0/1。檢查是歷史紀錄，不是直接將器材改為 available 的動作。

```mermaid
flowchart TD
    A[維護中的器材] --> B[建立本週期檢查]
    B --> C{最新檢查合格}
    C -->|否| D[維持維護]
    D --> B
    C -->|是| E[獨立 release 請求]
    E --> F{週期、時間及借出檢查}
    F -->|通過| G[恢復 available]
    F -->|拒絕| D
```

| 動作 | 條件／結果 |
|---|---|
| POST inspections | 器材 maintenance、無 checked_out、週期 >=1、維護開始時間存在且不晚於 now；若傳 rental_id 須存在、屬該器材且 returned；伺服器寫 inspector_id、inspected_at、maintenance_cycle |
| GET inspections | 可查歷史檢查，包括退役器材；依時間、ID 遞減 |
| POST release | maintenance、無 checked_out、有效週期及開始時間；選全部檢查中最新（時間 DESC、ID DESC），必須與當前週期一致、開始時間 <= inspected_at <= now、passed、damage_level 0/1 |
| release 成功 | 改 available、清空 maintenance_started_at，保留 maintenance_cycle 及檢查歷史 |

不可選較早的通過檢查覆蓋最新失敗；來自前一維護週期的通過紀錄不能放行。舊檢查 maintenance_cycle 可為 null，不可用以證明新週期完成。release 已 available 的器材回 409；不同於重複 PATCH 相同狀態。

release 與檢查只阻擋實際 checked_out，不等同手動改狀態的全部未完成租借檢查；未來 confirmed 的預約可在器材完成檢查後保留。恢復狀態後仍需正常時段可用性及借出檢查。

## 6. 可租占用與安全過期

### 6.1 正常時段

使用半開區間 [start_at, end_at)：已有租借 start_at < 查詢 end_at 且已有 end_at > 查詢 start_at 時才重疊。相接區間允許；實際借出仍須無其他尚未歸還的實體交接。

可分配候選只有 unit_status=available。以下任一成立即排除：

- Booking 為 pending_payment、payment_verifying、confirmed、cancel_requested、cancel_rejected、refunding，且不符合安全過期，Rental 為 pending/confirmed/checked_out，且區間重疊。
- Rental checked_out 且 end_at <= now（所有新時段都阻擋）。
- Rental checked_out 且區間重疊，即使 Booking 狀態異常也阻擋。

public availability 是只讀估算，不保留庫存。建立預約在寫入交易內重新驗證，付款確認與借出也各自重新檢查。

### 6.2 安全過期條件（全部成立）

- Booking.status = pending_payment。
- payment_deadline_at 非 null 且 <= now。
- 至少一筆 Rental，全部 pending。
- 沒有 Payment，或所有 Payment 都為 failed / expired。

pending、paid、refunding、refunded、refund_failed 及其他不屬安全集合的付款狀態阻擋自動過期與直接未付款取消。期限 null 保守維持占用；未通過安全條件不得僅依倒數時間釋放。payment_verifying 不會自動過期。

### 6.3 顯示狀態 vs 實際寫入

| 情境 | 行為 |
|---|---|
| GET 本人／管理員訂單 | 計算有效狀態；安全逾期時 Booking 顯示 expired、原 pending Rental 顯示 canceled；不寫資料庫或新增事件 |
| GET availability | 安全逾期不再阻擋庫存；不寫資料庫 |
| 管理員狀態篩選 | expired / pending_payment 依有效狀態 |
| 建立新預約 | 既有寫入交易內 expire_pending_bookings，安全逾期寫 Booking expired、Rental canceled 和事件；新預約若失敗，過期更新亦回滾 |
| 本人 cancel | 符合安全條件且已到期，實際寫 expired 與 canceled Rental；未到期則 canceled Booking |

目前未見獨立排程器或 HTTP 批次過期 API，不能宣稱期限一到資料庫便自動改寫。已知 deadline 不能代替伺服器狀態；前端倒數只供顯示。

## 7. 跨表一致性與事件

| 成功流程 | Booking | Rental | Payment | EquipmentUnit |
|---|---|---|---|---|
| 建立預約 | pending_payment | pending | 不建立 | available，不改 |
| 安全付款確認 | confirmed | confirmed | 指定付款 paid | 不改 |
| 未付款取消 | canceled | canceled | 不改，須無需核對 | 不改 |
| 安全過期 | expired | canceled | 不改，須無需核對 | 不改 |
| 已確認訂單申請取消 | cancel_requested | confirmed | 不改 | 不改、仍占用 |
| 借出 | confirmed | checked_out | 不改、驗證 paid | available、不改 |
| 歸還 | completed | returned | 不改 | 非退役器材 maintenance；退役不改 |
| 建立檢查 | 不改 | 不改 | 不改 | maintenance，不改 |
| 恢復出租 | 不改 | 不改 | 不改 | available |

表格描述正常成功路徑，不推論所有既有歷史資料必然符合；遇不一致應拒絕或核對。

RentalEvent 允許 confirmed、checked_out、returned、canceled。付款確認、首次借出、首次歸還、安全取消／過期每件 Rental 建立對應事件；建立待付款預約、僅提出取消申請、只讀顯示過期、檢查和 release 不新增此類事件。事件時間由伺服器產生，notes 為備註（可含操作人 ID 或歸還逾期提示），不是完整金流或帳號稽核。

寫入以 transaction_service.begin_write_transaction 及 service 控制提交／回滾（SQLite 寫入鎖）；狀態檢查及資料修改在同一交易內。任一件租借失敗不應留下部分狀態或部分事件。不得從 UI、SQL 手工更新或另一個模組自行複製轉換規則來繞過既有服務。

## 8. 尚待整合的流程

- 建立付款、金流通知驗證、付款失敗／逾期寫入、進入 payment_verifying 的核對流程。
- 取消審核、取消拒絕、退款發起／成功／失敗及相關庫存釋放政策。
- 修改租借、延長租期、換器材、部分交接。
- 風險警示已整合；逾期歸還同交易記錄 overdue，不自動收費。後端會定期自動掃描風險（預設每 300 秒）。

以上均為未完成契約，不為其虛構 API 或合法轉換。整合時需以團隊確定的金流與帳號契約設計狀態、權限、交易、重放處理與測試。

## 9. 回歸驗證清單

- [ ] 付款期限邊界（相等）、付款需核對、只讀有效過期及取消原子性。
- [ ] 併發預約不超賣，半開區間邊界正確。
- [ ] 付款金額、交易編號、重複通知、晚到付款及器材衝突拒絕。
- [ ] 借出時段邊界、未歸還器材、整筆失敗回滾及重複借出。
- [ ] 早還／逾期、重複歸還、退役器材及新維護週期。
- [ ] 舊週期、最新失敗檢查、時戳異常、損壞級別、未還借出及 release 競態。
- [ ] 資料庫 migration 升降版及外鍵／資料一致性。

參考來源：backend/app/models.py、services/rental_service.py、availability_service.py、payment_guard_service.py、payment_confirmation_service.py、equipment_unit_service.py、inspection_service.py、maintenance_service.py、transaction_service.py，以及對應 router/schema。既有測試見 backend/tests 的 booking、availability、checkout、return、payment_confirmation、inspection、maintenance 系列。本次僅文件核對，未重新執行測試。


## 10. 警示與保養紀錄

Alert.status：open → investigating → resolved，亦可 open → resolved；相同狀態重送允許，resolved 不可重開。警示狀態與 Booking、Rental、Payment、EquipmentUnit 狀態互相獨立。

逾期歸還及損壞檢查可在租借交易中建立警示。新增保養完成紀錄並不改變 maintenance 狀態或 maintenance_cycle；仍須依本次維護週期最新有效檢查執行 release，不能用保養紀錄替代檢查。警示 resolved 亦不會放行器材。完整限制見 [RISKS.md](RISKS.md)。
