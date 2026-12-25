# 牌河、規則與排行榜

牌河四家統一每行六張，縮小列間距。3D 手牌先在座位本地直立，再繞牌桌轉向，牌背朝向中央，左右位置與玩家資訊一致。

規則在主界面與對局中皆可開啟，提供基本規則、報聽、扣打三個分頁。規則文字依現有 legal、settle 和 fsm 的行為整理。繁中、簡中及英文分別位於 `client/src/rules/zh-Hant`、`zh-Hans`、`en`，每個分頁獨立一份 Markdown。修改後需重新建置前端。

英文畫面中的槓使用 Quad。舊牌譜的英文 Kong 或 Kan 名稱在顯示時轉換，既有通訊欄位及資料格式仍可讀取。

## 最大和牌排行榜

- 預設納入所有已保存且已完成對局中的真人和牌紀錄，包含練習、自訂及段位對戰。機器人未列入使用者排名。
- 以和牌番種總分 `final_score` 由高至低排序，包含報聽番種，未乘支付倍率。同一玩家可有多筆上榜。
- 「僅段位對戰」只保留 `matchmaking`。「不考慮加時」排除加時和牌，仍保留觸發加時的首家常規和牌。兩者預設不選，可同時使用。
- 最多顯示前 100 筆，每頁 20 筆、最多 5 頁。變更篩選後回到第 1 頁。
- 新牌譜保存公開事件的時間戳，同分時按達成時間先後排序。觸發加時的首家以加時開始時間為準。歷史牌譜沒有逐手時間戳，以對局完成時間及牌譜記錄順序決定先後，無法還原不存在的精確時間。
- 伺服器啟動時建立 `leaderboard_wins` 並補入舊紀錄，新的完整對局保存時在同一交易寫入排名資料。重複保存不會重複上榜。

查詢端點為 `GET /api/leaderboard/winning-hands`，參數為 `page`、`ranked_only`、`exclude_overtime`。端點只回傳和牌時已公開的牌面與番種，不提供完整私人牌譜。

## 驗證

從專案根目錄執行 `py -m pytest server/tests/test_leaderboard.py server/tests/test_auth_lobby.py server/tests/test_progression.py -q`。

前端執行 `npm run build --prefix client`、`npm run test:community --prefix client` 和 `npm run test:table3d --prefix client`。瀏覽器測試使用本機 Chrome，規則和排行榜的畫面測試以模擬 API 回應驗證，資料排序與篩選另由後端資料庫及 HTTP 測試驗證。
