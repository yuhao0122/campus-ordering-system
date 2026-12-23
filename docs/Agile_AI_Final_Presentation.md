---
marp: true
paginate: true
lang: zh-TW
style: |
  section { font-family: "Microsoft JhengHei", sans-serif; font-size: 29px; color: #163249; border-top: 12px solid #00877c; }
  h1, strong { color: #006e66; }
  h1 { font-size: 42px; }
  table { font-size: 25px; }
  a { color: #156090; }
---

# COS 校園點餐系統｜Agile + AI

## 兩家店一起結帳，其中一家突然暫停接單，怎麼辦？

**整批保留購物車，兩家都不扣庫存。** 恢復營業後，學生再送出一次即可分店建單。

GitHub Issue → 驗收條件 → pytest 與瀏覽器驗收 → PR → 人工合併

- AI 撰寫跨功能回歸測試，檢查訂單、庫存與營收。
- yuhao0122 提交整合版本，blacktea380 合併 [PR #30](https://github.com/yuhao0122/campus-ordering-system/pull/30)。

<!--
0:00–0:45｜開場
假設我買了便當和飲料，選完餐才發現便當店暫停接單。如果系統偷偷幫我訂了飲料，我重試時就可能再買一次。這個情境讓我們把「商家能暫停接單」拆成前端提示、後端檢查和資料庫驗收。今天會沿著這一筆購物車，說明我們怎麼用 GitHub 追蹤需求、用 AI 補測試，以及哪些判斷需要組員確認。
-->

---

# Sprint 3｜六則需求，三次主線整合

| 學生或商家的需求 | GitHub Issues | 合併成果 |
|---|---|---|
| 還剩幾份？多久能取餐？ | [#21](https://github.com/yuhao0122/campus-ordering-system/issues/21) · [#22](https://github.com/yuhao0122/campus-ordering-system/issues/22) | [#26](https://github.com/yuhao0122/campus-ordering-system/pull/26) 預估時間、限量庫存 |
| 誰能領餐？取消後怎麼退款？ | [#19](https://github.com/yuhao0122/campus-ordering-system/issues/19) · [#20](https://github.com/yuhao0122/campus-ordering-system/issues/20) | [#29](https://github.com/yuhao0122/campus-ordering-system/pull/29) 取餐碼、取消與模擬退款 |
| 現在能接單嗎？今天賣多少？ | [#23](https://github.com/yuhao0122/campus-ordering-system/issues/23) · [#24](https://github.com/yuhao0122/campus-ordering-system/issues/24) | [#30](https://github.com/yuhao0122/campus-ordering-system/pull/30) 營業狀態、營運儀表板 |

**6 / 6 Issues 已關閉**　·　[查看需求紀錄](https://github.com/yuhao0122/campus-ordering-system/issues?q=is%3Aissue+is%3Aclosed+%22Sprint+3%22)

整合時修正重複扣庫存的風險。雞肉飯一份 NT$80，建單、付款、退款後，庫存依序為 **4 → 4 → 5** 份，起始為 5 份。

<!--
0:45–1:45｜主圖用 GitHub Issues 篩選畫面，保留編號與 Closed 狀態。若有正式 Sprint Board，可換成看板截圖。
前面幾版已經能註冊、點餐和追蹤備餐進度。Sprint 3 的六個需求看起來可以各自開發，實際上卻會改到同一筆訂單。舉例來說，商品限量五份，建單已經保留了一份，付款如果再扣一次，商家就只能賣出四份。整合 FrontUI 和主線時，我們統一在建單時扣庫存，取消時回補。瀏覽器驗收也檢查了退款後營收從八十元回到零。這就是把三組功能一起驗收的原因。
-->

---

# US-05｜暫停新單，既有訂單照常取餐

[Issue #23](https://github.com/yuhao0122/campus-ordering-system/issues/23)　商家希望忙碌時暫停接單，並繼續完成已接的訂單。

| 驗收情境 | 實際結果 |
|---|---|
| 結帳前其中一店暫停 | 後端整批拒絕，兩店庫存維持 **4、8** |
| 恢復營業後再送出 | 拆成兩單，庫存變成 **3、7** |
| 付款後商家打烊 | 舊單可備餐，錯碼拒絕，正確碼可取餐 |

[AI 回歸測試](https://github.com/yuhao0122/campus-ordering-system/blob/06bdf72/integration/tests/test_sprint3_integration_ai.py) → [PR #30 差異](https://github.com/yuhao0122/campus-ordering-system/pull/30/files) → [blacktea380 合併 9cd8350](https://github.com/yuhao0122/campus-ordering-system/commit/9cd8350)

**審查紀錄**　PR 列出組員驗收步驟，GitHub 未列出正式 Review。

<!--
1:45–3:30｜保留約 25 秒展示 Issue、測試、PR 與合併紀錄。表中庫存來自 Playwright，勿與單元測試資料混用。
這則 Story 的主角是商家，但最容易出錯的地方在學生的購物車。菜單開著的時候，商家隨時能更改狀態。只把加入購物車的按鈕關掉，擋不住先前加好的商品。因此在 codex/frontui-integration 分支整合時，後端在建單交易裡重新讀取各店狀態，先找出不能接單的店，全部檢查通過才開始拆單。
請看測試 test_split_checkout_pause_refund_and_pickup。它先加兩家店的商品，再讓其中一家暫停。測試除了要求出現暫停接單的訊息，也直接查資料庫，確認訂單數為零。恢復營業後再用同一把結帳鍵重送，必須回傳原本的批次。最後讓第二家店打烊，確認已付款的學生仍能領餐。
PR #30 列出八個衝突檔案，並要求組員優先檢查跨店結帳、舊單和退款。Git 紀錄顯示 yuhao0122 提交 06bdf72，blacktea380 合併。測試和實作在同一筆整合提交，無法據此證明先紅後綠，也沒有具名核准意見可展示。
-->

---

# 測試品質｜退款與午夜邊界，哪組測試抓得到？

**Sprint 3 整合驗收共 66 項通過。** 以下另針對 `backend/dashboard.py` 做小型實驗。

| pytest 測試組 | 案例數 | 可執行行覆蓋率 | 抓到的變異 |
|---|---:|---:|---:|
| AI 跨功能整合 | 2 | 48 / 65（73.8%） | 1 / 4（25%） |
| 儀表板專項，作者未標註 | 4 | 55 / 65（84.6%） | 4 / 4（100%） |

**關鍵差異**　把「明天零點以前」改成「包含明天零點」，會把隔天的 NT$500 算進今天。只有專項測試偵測到這個錯誤。

[整合驗收](https://github.com/yuhao0122/campus-ordering-system/blob/06bdf72/integration/docs/dashboard-acceptance.md)　·　[日期與退款測試](https://github.com/yuhao0122/campus-ordering-system/blob/06bdf72/integration/tests/test_dashboard.py)

<!--
3:30–4:40｜依序指向 1/4 與 4/4。
六十六項全過，還有什麼可能漏掉？我們在獨立副本中一次故意改錯一個條件，再看哪些測試會失敗。把已付款改成未付款，兩組都會發現。但如果只拿掉退款過濾，跨店測試裡的退款訂單同時也被取消，仍然會被另一個條件擋住。儀表板專項測試把這兩種狀態拆開，才看得出差異。同樣的道理也適用在午夜邊界。測量說明（備查）｜基準 9cd8350，pytest 9.2.0。用 Python dis.findlinestarts 遞迴列出各 code object 的正行號並去重，以 sys.settrace 記錄執行行，取交集計算。這是自訂行覆蓋率，未測分支覆蓋率。分別執行 integration/tests/test_sprint3_integration_ai.py 和 test_dashboard.py。手動變異依序將 paid 改為 unpaid、以 1=1 取代 f.refunded_at IS NULL、將下界 >= 改成 >、上界 < 改成 <=。每次從原版重新修改一處，兩檔合跑，失敗案例數依序為 3、2、2、1。依失敗檔案計算各組 Mutation Score。
這四個變異只針對營收查詢，不能外推到全系統。專項測試沒有可靠的撰寫者標記，因此這裡比較的是測試範圍。
-->

---

# 結帳重構｜讓主流程看得出交易順序

[原始函式](https://github.com/yuhao0122/campus-ordering-system/blob/9cd8350/backend/models.py#L362-L418) 同時驗證購物車、拆單、扣庫存、寫入明細。

| Code Smell | 工作區採用 Extract Function |
|---|---|
| Long Method，驗證混入交易流程 | `_validate_checkout` |
| Deep Nesting，逐店再逐項檢查庫存 | `_reserve_and_record_item` |
| Mixed Levels of Abstraction，拆單流程夾雜 SQL | `_create_merchant_order` |

```diff
- created.append((order_id, merchant_id, total))
- for item in items:
-     stock = item["stock"]
+ created.append(_create_merchant_order(db, session_token, batch_id, merchant_id, items))
```

**完整 pytest**　重構前重跑 66 / 66 通過 → 工作區重構後 66 / 66 通過。

<!--
4:40–5:55｜Diff 為節錄，完整變更可用 git diff HEAD 針對 backend/models.py 查看。
先看原本的兩層迴圈。每家店要計算金額並建立訂單，每項商品還要判斷是否限量、是否足夠，接著才寫入明細。現在外層只看到建立一張商家訂單，往下一層才看得到扣庫存。這次抽取函式的重點是交易邊界仍由外層控制，第二家失敗時第一家也要回滾。原版首次跑有一項學生訂單歷史測試遇到 SQLite 唯讀錯誤，換新暫存目錄後 66 項全過（49.69 秒）。工作區副本 66 項全過（50.66 秒）。三種問題都來自同一段程式。工作區尚未提交，沒有足夠資訊把它歸為人工或 AI 獨立完成。
-->

---

# AI 協作｜跨店流程通了，還要單獨驗證退款

**AI 測試的盲點**　取消和退款同時發生，讓漏掉退款條件的錯誤仍能通過。拆開兩種狀態後，專項測試就能抓到它。

| GitHub 統計範圍 | 已建立 | 已合併 | 關閉未合併 |
|---|---:|---:|---:|
| [全專案 PR](https://github.com/yuhao0122/campus-ordering-system/pulls?q=is%3Apr) | 12 | 10 | 2 |
| Sprint 3（#25–#30） | 6 | 4 | 2 |

[#25](https://github.com/yuhao0122/campus-ordering-system/pull/25) 的儀表板經 [#27](https://github.com/yuhao0122/campus-ordering-system/pull/27) 整合，[#28](https://github.com/yuhao0122/campus-ordering-system/pull/28) 的取餐與退款經 [#29](https://github.com/yuhao0122/campus-ordering-system/pull/29) 修正後納入。兩件都不能直接算作 AI 遭拒。

**比較 Waterfall 與 Agile 時，請追蹤同一條規則從哪份需求出發、在哪次測試被驗證，以及誰決定合併。**

<!--
5:55–7:00｜結尾
製作備註（不上投影片）｜故事編號採 GitHub Sprint 3，與早期 docs/user-stories.md 不同。若有團隊原始紀錄，可補正式看板、各 Sprint 範圍、先失敗的測試、具名 Review、人工與 AI 各一次重構的 Diff、人工測試歸屬、模型與 Prompt、Agent PR 分類及工時。PR #30 的 51.18 秒是測試執行時間。
這次最有用的 AI 成果，是把學生下單、商家打烊、退款和取餐串成一條可以反覆執行的測試。不過這條流程仍漏掉了單獨退款的情況。人要決定哪些狀態值得分開驗，也要檢查不同分支對同一筆庫存的處理是否一致。兩件沒有直接合併的 PR，內容後來都進了整合版本。若只看關閉數字，就會誤解團隊的決策。現有紀錄沒有逐件標註 Agent 身分或節省工時，所以我們用能重現的測試差異說明 AI 的貢獻。對照 Waterfall 時，可以用同一條退款規則，比較兩種流程在哪個階段發現錯誤。
-->
