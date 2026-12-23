# COS 校園點餐系統

以 Flask、Jinja2 與 SQLite 實作的校園點餐 Demo。UI 採伺服器端渲染及 HTML 表單 POST；價格、商家、總額與付款狀態都由後端判定，不信任瀏覽器輸入。本專案只有模擬付款，不得用於真實金流或公開部署。

## Windows PowerShell 啟動

在 Repository 根目錄執行：

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m flask --app app init-db
.\.venv\Scripts\python.exe app.py
```

若舊版 `instance/campus_ordering.db` 已存在，`init-db` 會停止並提示 migration；保留資料的升級指令是：

```powershell
.\.venv\Scripts\python.exe -m flask --app app migrate-db
```

升級會保留舊商家、商品和訂單。沒有登入帳號的店家會暫停接單，商品會從菜單隱藏，既有未付款訂單也暫停付款。由本機管理者核對店家身分後，用下列指令查詢並建立該店的第一個帳號。請將範例中的 `1` 換成清單中的店家編號，`shop-01` 換成未使用的帳號。依提示輸入兩次 12–128 字元的密碼。

```powershell
.\.venv\Scripts\python.exe -m flask --app app unlinked-merchants
.\.venv\Scripts\python.exe -m flask --app app link-merchant 1 shop-01
```

完成後用新帳號登入即可管理原店商品和訂單。已綁定的店家無法重複綁定，網站註冊也不會認領同名店家。

不要直接刪除有需要保留資料的 DB。測試：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

## 頁面與表單

| Method | 路徑 | 用途／欄位 |
|---|---|---|
| GET | `/menu` | 商品菜單 |
| GET | `/cart` | 多商家購物車 |
| POST | `/cart/add` | `product_id`, `quantity` |
| POST | `/cart/update` | `product_id`, `quantity` |
| POST | `/cart/remove` | `product_id` |
| GET | `/checkout` | 結帳摘要與最近訂單 |
| GET | `/orders` | 我的訂單，顯示此學生帳號的所有訂單 |
| POST | `/orders/create` | `idempotency_key` |
| POST | `/payment/mock` | `order_id` |
| POST | `/orders/<id>/cancel` | 學生確認取消自己的待接單訂單，傳入 `confirm=yes` |
| POST | `/merchant/orders/<id>/cancel` | 商家確認取消本店尚未接單的訂單，傳入 `confirm=yes`。已付款時模擬全額退款並停用取餐碼。 |
| POST | `/merchant/orders/<id>/preparation` | 商家傳入 `target_status`，核銷另需 `pickup_code` |
| GET/POST | `/merchant/products` | 商品列表；新增欄位 `name`, `price` |
| POST | `/merchant/products/<id>/edit` | 編輯商品，欄位 `name`, `price` |
| POST | `/merchant/products/<id>/availability` | 上下架商品，欄位 `is_available` 為 0 或 1 |
| POST | `/merchant/minutes` | 設定本店預設備餐分鐘數 |
| POST | `/merchant/orders/<order_id>/minutes` | 調整備餐中訂單的總時長 |
| GET | `/merchant/orders` | 登入商家的訂單 |
| POST | `/merchant/business-status` | 本店切換營業狀態，`status` 可選 `open`、`paused` 或 `closed` |
| GET | `/merchant/dashboard` | 本店營運統計，`period` 可選 `today`、`week`、`month` 或 `custom`，自訂時另填 `start`、`end`（YYYY-MM-DD） |
| GET/POST | `/register` | 學生填學號，商家填商家帳號與店名，兩者皆需密碼與確認密碼 |
| GET/POST | `/login` | 學號或商家帳號與密碼 |
| POST | `/logout` | 結束登入 |

所有 POST 表單須帶 csrf_token。學生帳號以固定隨機 owner_token 關聯購物車、結帳批次與訂單。歷史匿名資料保留，無法由新帳號認領。商家註冊會建立新店，僅能管理自己的商品及備餐進度。學號與店家身分尚未經外部驗證。

## 商家營運儀表板

登入商家後由導覽列開啟。預設今日，近七日與近三十日均含今天。自訂日期含起訖日。統計依訂單建立時間，以台灣時間切日，資料庫時間採 UTC。營業額、訂單數、平均客單價與熱銷排行只計入已付款、未取消且未退款的訂單。訂單進度包含未付款訂單，已取消訂單獨立計數。熱銷排行依售出數量取前十名。

既有資料庫請先執行 `flask --app app migrate-db`。升級會保留既有資料，新增商家營業狀態並匯入 FrontUI 舊版取消與退款紀錄，可重複執行。儀表板使用 `orders.closed_reason` 及 `order_fulfillment.refunded_at`，已取消的退款訂單只計入已取消，逾期訂單不列入進度。

瀏覽器驗收可執行 `python -m integration.dashboard_demo`，使用暫存資料庫，測試帳號為 `demo-shop`，密碼為 `dashboard-demo-123`。結束程序即移除暫存資料。驗收紀錄見 [儀表板驗收](integration/docs/dashboard-acceptance.md)。

初始化不提供預設帳號、店家或商品。請先註冊商家並新增商品，再以學號註冊學生測試點餐。學號與商家帳號共用唯一登入名稱，英文字母不分大小寫。測試使用暫存資料庫，從註冊商家開始。

未設定環境變數 SECRET_KEY 時，每次啟動會產生新金鑰，需重新登入。登入限制為每個程序每 IP 一分鐘 10 次，成功後重設。

### 取餐時間與庫存

- 商家訂單頁可設定預設備餐時間（初始 15 分鐘，範圍 0–1440）。接單時可逐筆修改，備餐時調整的是自接單起算的總分鐘數。升級前已在備餐的訂單沒有接單時間，首次調整時才開始計時。畫面使用伺服器本機時間。延遲不會自動變成可取餐。
- 商品庫存留空代表不限量，0 代表售完。補貨時請填入補貨後的剩餘總數。手動下架的商品仍須重新上架。購物車不保留庫存，多店建單會一起成功或全部回滾。
- 新訂單建單後保留庫存 15 分鐘。期限內學生可取消自己的未付款訂單。到期後不能付款，下一次登入中的請求（包括訂單輪詢）會關閉逾期訂單。取消和逾期只回補一次曾扣除且目前仍限量的庫存。舊訂單不追溯扣庫存或套用期限。

商品下架後會從學生菜單隱藏，已加入購物車的下架商品需先移除才能結帳。訂單明細會保存下單時的商品名稱、單價及數量。學生登出後重新登入可找回購物車與訂單。

### 取餐與取消

既有資料庫先執行上方 `migrate-db`。升級會為已付款且尚未取餐的訂單補碼，可重複執行。

- 付款後，在「結帳」或「我的訂單」看每筆訂單的六位取餐碼，開頭的 0 也要輸入。商家標記可取餐後，向學生核對並輸入取餐碼。連錯 5 次需等 60 秒，成功後立即失效。
- 學生可在「結帳」或「我的訂單」、商家可在「商家訂單」展開「取消訂單」並確認。雙方都只能取消待接單訂單，接單後不得取消。各店拆單分別處理。取消時一併回補限量庫存，已付款時同步模擬全額退款並作廢取餐碼。
- 歷史交易保留原始付款及備餐欄位。以 `orders.closed_reason` 判斷取消與逾期，`order_fulfillment` 保存取消人、退款與核銷時間。資料庫使用 UTC，畫面顯示伺服器本機時間。

在連到同一份 SQLite 資料庫的裝置上，同一學生帳號共用購物車。若另一裝置修改內容或商家調整價格，請重新確認結帳頁的商品與金額。相同購物車內容重複送出只會建立一批訂單，重新加購相同商品則可再次結帳。

舊版 Demo 契約（登入與授權以本頁為準）見 `docs/ui-backend-contract.md`；後端整合摘要見 `integration/api-contract.md`。

## 商家營業狀態

既有資料庫先執行 `flask --app app migrate-db`。商家在商品管理頁切換營業中、暫停接單或已打烊。若購物車中有店家無法接單，整批保留且不扣庫存。原有店家預設營業中，未綁定帳號的店家仍停用。商品 stock 為 NULL 時不限量，設定數量後於建單時扣除。測試站學生帳號 S123 與測試商家使用相同測試密碼。
