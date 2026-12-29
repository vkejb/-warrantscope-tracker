# EXP-104 · 20260922–20261211 · retrospective discovery

在 stock-strategy 下以 python3.11 -B -m regime_labels_v01.run NEW_DIR 重現。snapshot.json 固定兩市公告區間、逐日 Top30 當沖名單摘錄與原回應 SHA-256。重新取證另用 python3.11 -B -m regime_labels_v01.acquire NEW_FILE。53 個封存交易日含部分行情日，10/23 依交易日曆剔除。原始資料雜湊見 manifest 和 snapshot。無新策略或試驗。

|生效日|標籤與依據|
|---|---|
|08/10|處置新制 [TWSE](https://www.twse.com.tw/staticFiles/news/news/tsecnews/8a8216d69f96ff79019fc7089eee00c8.pdf)／[TPEx 證櫃視字11500051351](https://www.tpex.org.tw/storage/eb_data/11508/11500051351.html)。上櫃跨期按 5/7 營業日調整，變更交易方法、分盤、管理股票有例外。兩市分開取公告起訖，含首尾日，不自行推估延長。|
|11/09|FSC 202611060002，regime 0→1，借券上限 30→3%，融券保證金 90→130%。|
|11/20|[GL004361](https://law.fsc.gov.tw/LawContent.aspx?id=GL004361)，regime 2，借券上限 1%，前一交易日收跌至少 3.5% 限平盤下，續跌續限。|
|11/23|[GL004362](https://law.fsc.gov.tw/LawContent.aspx?id=GL004362)、[GL004365](https://law.fsc.gov.tw/LawContent.aspx?id=GL004365)，regime 3，融券與借券全面限平盤下，保證金 150%。一般投資人，排除造市避險例外。無預設退場日。|
|11/24|依 Muse 12/12 交接，維持率 130→120%，與融券保證金分欄。|
|12/07|[零股新制](https://www.twse.com.tw/staticFiles/news/news/tsecnews/8a8216d69fc76da001a01eac64f70177.pdf) PRE→POST。注意股放寬日 UNKNOWN。|

prev_close 與跌幅按官方日曆、前兩交易日未還原收盤計算，無前值不遞補，除權息等特殊基準須另核。convert 欄只指適用限價且低於前收的未沖銷現券賣出。無禁令不推定允許。daytrade_listed 為盤後名單，先賣暫停另列。處置 NO 僅代表公告區間未命中。帳戶資格、盤前可得性、現券平盤下均 UNKNOWN。G1 仍須排除零股污染。

signals 與 short_labels 分列歷史 SHORT 入選訊號與已計分情境，來源間可能重疊，勿加總績效。原損益占比按來源分母，零分母 NA。每日封存前可用 python3.11 -B -m regime_labels_v01.run seal LOCAL.json NEW_LOCAL.json 補制度欄位，再沿用既有 hash 收據。按 regime_id、oddlot_regime、maintenance_pct、disposition_regime 分層，確認門檻分開。制度異動時先更新標籤版本。

錄製缺口建議補總買量、總賣量、累計成交量、整零股板別、試撮旗標、五檔交易所時間、各量單位、漲跌停價與處置公告可得時間。

R-032 登記於 2026-12-16。extreme_day 取 YES／NO／UNKNOWN，附當日資料來源雜湊、可得時間及預註冊規格。門檻未核定或資料不足時為 UNKNOWN。只作 G5 分層，任何旗標都不排除主要終點、不得改進出場。
