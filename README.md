# 牛舍微氣候與乳量分析平台

## 啟動

使用專案既有 Python 環境與單一本機埠號 8000：

```sh
sh start.sh
```

預設監聽所有介面、使用連接埠 8000；若 8000 已被占用，腳本會明確停止並提示，不會終止其他程序。瀏覽器請使用本機可連線的位址與連接埠 8000。

若需使用 CWA Open Data 即時觀測與預報，先在啟動終端設定 API 授權碼及預報鄉鎮：

```sh
export CWA_API_KEY="你的 CWA Open Data 授權碼"
export CWA_FORECAST_LOCATION="臺北市"
sh start.sh
```

## 雲端部署（單一 HTTPS 網址）

專案提供 Render Blueprint [render.yaml](./render.yaml)，用同一個 Python/FastAPI 服務提供首頁、`/static/*` 前端資產、API 與唯讀 `/reports/*` 報表。Render 會提供 HTTPS 與 `PORT`；健康檢查使用 `/health`。等效啟動命令如下：

```sh
uvicorn backend.main:app --host 0.0.0.0 --port "$PORT" --proxy-headers
```

### 環境變數與資料路徑

| 環境變數 | 必要性／預設 | 雲端路徑與用途 |
|---|---|---|
| `PORT` | 部署平台提供 | Uvicorn 監聽連接埠；不要在 Render 上自行固定。 |
| `DATA_DIR` | 有預設值 `data/` | 牛舍逐時 XLSX、`weather_xinyi/` CWA 月檔；可設為部署環境掛載的絕對路徑。 |
| `MILK_DIR` | 有預設值 `output_milk/` | 至少須有 `milk_daily_herd.csv`；個體檢視另需 `milk_panel_individual.csv`，摘要可用 `summary_for_demo.json`。 |
| `REPORT_DIR` | 固定為 `public_reports/`；Render Blueprint 同值 | 唯讀掛載到 `/reports/`，僅允許讀取 JSON；不得改指向私有資料目錄。 |
| `CHART_DIR` | 有預設值 `output_charts/` | 研究圖表的唯讀 `/charts/` 來源目錄。 |
| `FRONTEND_DIR` | 有預設值 `frontend/` | `index.html`、`app.js`、`styles.css` 及其他前端資產。 |
| `DHI_DIR` | 預設為 `$DATA_DIR/dhi/` | Render 持久磁碟或其他私有掛載的 DHI Excel 搜尋目錄；相對路徑以專案根目錄為基準。 |
| `DATABASE_URL` | PostgreSQL 必要 | 只從環境變數讀取；Render Postgres、Supabase、Neon 均可使用 `postgresql://...`。依服務商要求在連線字串加 `?sslmode=require`。 |
| `DHI_2025_PATH`、`DHI_2026_PATH` | 選用 | 個別 DHI Excel 檔案或其資料夾；未設定時，依年份在 `DHI_DIR`、`$DATA_DIR/dhi/`、`$MILK_DIR/dhi/`、`$DATA_DIR/` 與本機 `Downloads/` 搜尋。 |
| `CWA_API_KEY` | 選用 | CWA 即時觀測／預報授權碼；只在部署平台的 Secret 設定，不要提交到版本庫。 |
| `CWA_FORECAST_LOCATION` | 選用 | CWA 預報縣市名稱；只有無法從測站資料辨識縣市時才需指定。 |
| `CORS_ALLOWED_ORIGINS` | 選用，預設空白 | 僅在前端與 API 使用不同來源時設定，以逗號分隔完整來源（scheme、host、必要時含 port）；同源部署不需啟用跨來源存取。 |

相對資料路徑以專案根目錄為基準。Render 免費方案的檔案系統不適合作為持久化上傳磁碟。

雲端未掛載 `MILK_DIR`／`DHI_DIR` 私有檔案時，`/api/overview-summary` 會回傳 `available: false`、`reason: cloud_storage_not_mounted` 與 `missing_files`，不會阻斷首頁其他請求；依賴乳量／DHI 檔案的明細、session 與預測 API 會回傳結構化 HTTP 503，並指出需掛載的資料目錄。前端以提示條顯示可用功能，不會把此狀態當成首頁初始化失敗。PostgreSQL 稽核與 Step 4 API 不依賴這些私有檔案。

### PostgreSQL、離線 ETL 與唯讀 API

線上 `/api/audit/summary`、`/api/audit/records`、`/api/thi/step4` 只查 PostgreSQL，不即時解析 DHI Excel，也不回傳全量 records。ETL 在受控的本機環境讀取 `public_reports/thi_step4_latest.json`、Step 4 CSV 與本機 audit JSON（預設 `/tmp/audit_body.json`）；若沒有 audit JSON，則讀取 `output_milk/milk_model_predictions.csv` 和同目錄的稽核摘要 CSV。所有非有限數值會轉為 SQL `NULL`／JSON `null`，寫入以單一交易和 `ON CONFLICT` 安全重跑。

本次資料庫 schema 僅涵蓋上述 audit 與 Step 4 API；其他既有 API（例如 `/api/yield-residuals`、歷史乳量查詢）仍有原本的私有 `DATA_DIR`／`MILK_DIR` 檔案依賴，且部分分析路徑會在收到請求時才讀取 DHI。若 Render 仍要提供這些舊功能，需另外配置不在 Git 工作樹中的私有資料掛載；不得把資料複製進 `/reports/` 或提交到版本庫。

先複製 `.env.example` 為 `.env`，並填入資料庫連線字串；不要把 `.env` 或真實連線字串提交到版本庫。從專案根目錄依序執行：

```sh
set -a
. ./.env
set +a
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/schema.sql
.venv-2/bin/python scripts/etl_to_postgres.py --dry-run
.venv-2/bin/python scripts/etl_to_postgres.py
```

若稽核 JSON 不在預設位置，可指定來源，例如：

```sh
.venv-2/bin/python scripts/etl_to_postgres.py --audit-json /path/to/audit_body.json --dry-run
```

部署完成且 ETL 匯入資料後，可驗證新 API 及報表端點（PUT 應回 HTTP 405）：

```sh
curl -i https://dairy-milk-slope-dashboard.onrender.com/health
curl -i https://dairy-milk-slope-dashboard.onrender.com/api/audit/summary
curl -i 'https://dairy-milk-slope-dashboard.onrender.com/api/audit/records?cow_id=11232&page=1&limit=50'
curl -i https://dairy-milk-slope-dashboard.onrender.com/api/thi/step4
curl -i -X PUT https://dairy-milk-slope-dashboard.onrender.com/reports/test.json
```

`output_milk/`、`output_charts/` 與 `data/dhi/` 已加入忽略規則；已追蹤的檔案從 Git 索引取消追蹤但保留在本機。`/reports/` 只服務 `public_reports/` 下的 JSON，`PUT`／其他寫入方法不開放。

### 公開部署前人工檢查

1. **脫敏與授權**：確認個體牛號、日期、產乳量、DHI 與任何可回推牧場身分的欄位都已獲准公開或適當去識別化；前端 API 本身也會回傳個體資料，不能只檢查靜態報表。
2. **報表可見範圍**：`/reports/` 僅服務 `public_reports/` 的 JSON 檔；僅放入逐檔審核核准的公開報表，確認內容不含原始資料或秘密。
3. **檔案體積**：檢查 Git 部署內容及各資料目錄總量是否符合平台建置、儲存與請求限制；不要把大型或敏感原始活頁簿直接提交到公開版本庫。
4. **Secret 與 API**：在平台設定 CWA 金鑰及私有檔案路徑；檢查 `/api/*` 的回應及 `/reports/*` 實際可讀檔案，不要假設 CORS 是存取控制或身份驗證。
5. **冷啟動**：免費方案閒置後可能休眠；首次 HTTPS 請求（包含首頁或 API）可能需等待服務喚醒。展示前可先手動開啟部署網址的 `/health` 暖機；這不會保證免費服務持續常駐。

## 前端分頁操作

- **核心一**：選擇全群或牛號、日期範圍與乳價季別，按「查詢歷史明細」後才載入可收合的逐日表格。個體區間無資料時會顯示該牛實際可用日期範圍，避免誤認為全群資料故障。
- **核心二**：沿用核心一最近一次成功查詢的歷史區間；可單獨調整牧場頭數與基準乳價。
- **核心三**：歷史走勢需選擇個體牛隻，只畫該牛實測乳量。已移除忽略個體差異的全群平均預測圖與摘要卡；防洩漏後的全群斜率模型保留作內部短期趨勢參考與模型驗證，不作個體預測呈現。CWA 外站資料只作微氣候對照，不調整乳量推估或觸發牛舍熱警戒。
- 未來巡視清單結合最新可用的個體 LMM 殘差、殘差 THI 關聯、個體乳量斜率與資料品質；DHI／DIM 無法對齊或資料過舊時明確標示待核對，不推定個體生理狀態。
- 核心三另有獨立「未來乳量預警串接情境測試」專區，支援正常波動、熱緊迫、乳量下滑及資料缺漏情境。該專區不會更動既有 `/api/forecast` 或核心三原巡視清單；未來內部資料來源選項尚未開放。
- **專家深度模式**：包含預測模型係數及 95% CI 圖、個體 LMM 期望乳量／殘差曲線、19 項可用 THI 指標各自的 L0–L7 殘差關聯圖，以及 AM/PM 日期層級乳量關聯。每一指標的 L0–L7 統計皆可展開查看；探索性多重比較未作校正，不能據此判定因果。

測站固定為 CWA 網頁站碼 `C0AC7`（Open Data 觀測站碼為 `C0AC70`；[測站頁面](https://www.cwa.gov.tw/V8/C/W/OBS_Station.html?ID=C0AC7)）。週預報使用 `F-D0047-091` 縣市資料集，預設由測站觀測的縣市自動選取；若 API 無法回傳測站位置，請設定 CWA 預報的正式縣市名稱（例如 `臺北市`）。預報時段跨午夜時會按重疊小時切分到兩個日期，再以有效涵蓋時數加權日均；預報圖 tooltip 會標示各日實際涵蓋時數，最後一天可能只有部分日期時數。觀測快取 1 小時、預報快取 6 小時；網路失敗時回傳快取並標示過期狀態。沒有 API key 或快取時，平台仍可顯示歷史資料與趨勢基線，但不會把基線假稱為天氣預報。

## 分析範圍與欄位假設

- 分析日期固定為 **2025-11-01 至 2026-10-31**；範圍外的乳量、舍內感測與外站逐時資料會排除。分析期第一筆乳量斜率不引用 2025-10-31 的資料。
- 舍內 XLSX 預期有 `Time`、`Temp`、`RH` 欄，時間頻率為逐時；每筆有效觀測計 1 小時。缺測不插補，且會中斷最長連續時數。
- 夜間採 18:00–翌日 06:00，夜晚以 18:00 所在日期標記。THI 使用既有溫濕度指數公式；門檻為 72、78，夜間散熱門檻為 THI < 68。
- CWA 歷史月檔讀取 `data/weather_xinyi/*.csv` 的 Multifield Hourly 格式，配對本地時間後計算舍內減外站的 ΔTemp、ΔRH、ΔTHI 和 24 小時平均日內曲線。
- 前 7 日偏差使用當日前七個曆日的有效乳量平均（至少 3 筆）；冷季基準為個體於 12、1、2、3 月的分析期平均乳量。
- DHI 檔案使用「場內編號、胎次、天數、採樣日期、最近分娩日期」欄位。載入器依欄位辨識工作表，也容許標題列前有少量說明列及常見中／英文欄名；缺欄或活頁簿無法讀取時，LMM API 會回報原因而不輸出部分資料。DIM 只在相同胎次／分娩日期的 DHI 已觀測採樣日期窗內推算；窗外、跨胎次或資料不一致時保留空值。Render 請將私有來源掛載到 `DHI_DIR` 或設定 `DHI_2025_PATH`、`DHI_2026_PATH`；來源活頁簿不需提交到版本庫。
- DHI 對齊後，以每日平均牛舍 THI < 68 的觀測訓練隨機截距 LMM：固定效果為 DIM、DIM²、胎次，牛號為隨機截距；模型期望乳量外推至可對齊個體日，乳量殘差為實際乳量減期望乳量。統計以 NumPy 實作 REML，不需安裝 `statsmodels`。殘差／THI 關聯是熱負荷、應激與未納入因素的綜合描述，不能解讀為單一因果。
- AM/PM 依原始擠乳時間 `<12:00` / `≥12:00` 分類，不依欄位順序猜測；關聯分析先彙整成日期層級平均，PM 配同日熱負荷、AM 配前一晚熱負荷。

## 前後能力對照與分析邊界

- **之前能用**：2025-11-01～2026-10-31 的基礎分析與防呆查詢（37 頭牛、去重後 8,824 筆個體日、8,750 筆有效乳量）、舍內外微氣候對照、既有閾值與模擬預警管線。
- **之前不能用／受限**：缺 2026-11 以後最新牛舍溫濕度與乳量資料；缺胎次、DIM 與泌乳期資訊，早期多用群體摘要；缺乾乳、停乳、移群與健康紀錄；舊 `roll7_slope` 含當日資料；以 CWA 日均推估 THI 超額時數可能低估熱負荷。
- **本次更新**：DHI 對齊後僅在可確認採樣窗內推算 DIM；舒適期 LMM 估計期望乳量與殘差；`roll7_slope` 僅用預測日前資料；模擬將 LMM 自然泌乳變化與合成情境額外變化分欄。基準仍截至 2026-10-31，沒有較新實測資料。
- **關聯結果**：19 項 THI 指標各自比較 L0–L7。最大絕對相關為 THI≥72 最長連續時數 L5，r=+0.1287（n=301 日期）；最負向熱負荷關聯為夜間 THI≥78 時數 L7，r=-0.0150（n=299）。目前最強關聯仍弱且為正向；不能解讀為熱負荷降低乳量或具因果效果。152 項指標／滯後比較是探索性結果，尚未作多重比較校正。
- **個體 AM/PM**：以原始擠乳時間 `<12:00` 為 AM、`≥12:00`（含 12:00）為 PM；同牛同日同時段重複資料先平均，再取同日各牛平均。PM 配同日 THI≥72 超額；AM 配前夜（前一日 18:00–翌日 06:00）THI≥78 超額。此次彙整為 17,329 個牛日時段列、684 個日期／時段平均；PM r=-0.3902（n=338 日），AM r=-0.4202（n=336 日），皆為日期層級描述性關聯，未控制個體泌乳階段與重複量測差異。
- 11025 極端值核查僅標記候選異常，不自動清洗。可由 `/api/cow-audit/11025` 取得，或輸出 CSV：

```sh
.venv-2/bin/python -m backend.audit_cow_11025
```

預設報表為 `output_milk/cow_11025_extreme_value_audit.csv`。

## 未來乳量預警情境模擬

平台分析與模擬基準固定截至 **2026-10-31**；尚未把 2026-11 起的資料納入此分析基準或接成牛舍內部即時串流。既有模型仍提供內部全群趨勢參考與驗證指標，但不顯示全群平均乳量曲線或預測卡片；模擬資料則是合成測試資料，兩者都不是即時個體預警。CWA 外站資料只作微氣候對照，不是牛舍內部實測或乳量預測標準。

### API 與前端操作

模擬資料由 FastAPI 即時產生，不再依賴靜態 JSON。核心三的獨立模擬專區會呼叫：

```text
GET /api/simulation/forecast?source=simulation&scenario=all&days=7&seed=42
```

- `scenario` 可用 `all`、`normal`、`heat_stress`、`milk_drop`、`data_gap`；`days` 為 1–7；相同 `seed` 可重現相同情境。
- 模擬推估日期從系統明日開始；若乳量基準日晚於明日，則從基準日後一天開始。基準日與推估日之間的未觀測區間會在個體圖上明確標示，不補造歷史資料。
- `source=model` 會包裝既有全群模型推估；缺少個體逐時 THI 對齊資料時，提醒明確標示資料不足，不以日均值替代逐時熱負荷。
- `source=barn_feed` 保留為未來牛舍內部自動串接介面，目前 API 回覆 503，前端選項停用；未知來源或情境回覆 400。
- 模擬以個體截至基準日的最近乳量記錄作基準，基準乳量低於 5 kg/頭者排除；未來乳量、斜率、溫度、濕度與 THI 為可重現合成資料。輸出共用欄位含 `is_simulated`、`baseline_date`、`forecast_date`、`cow_id`、乳量與斜率、24 小時逐時 THI、有效時數、對齊狀態、預警等級、觸發原因及建議。
- 若基準日前一日乳量及 DHI/DIM 可對齊，模擬另以舒適期 LMM 投影自然泌乳變化，並將該變化與合成情境額外變化分開；目前真實資料截至 2026-10-31，而模擬起日依系統日期推算，兩者間有未觀測空窗，因此目前不具備可用的最新個體生理基線，不會跨空窗外推。
- 前端在獨立專區呈現歷史實測實線與情境預測虛線、基準日、逐時 THI 門檻、觸發點及可篩選的預警清單；不會混入或覆寫核心三既有模型預測與巡視清單。

### 模擬預警判讀

- 夜間 THI < 68 為較佳散熱恢復條件；最長連續低於 68 少於 4 小時，視為夜間散熱不足線索。
- 日間 THI ≥ 72 或 ≥ 78 各自累積達 6 小時，分別觸發基礎或高熱警戒。
- 乳量斜率 ≤ -0.2 kg/頭/天列為觀察；≤ -0.5 為下滑追查提醒；≤ -0.6 為高風險線索。有效感測少於 18 小時、夜間有效感測不足或個體乳量基準與全群基準未對齊時，優先標示「情境待核對／資料不足」，不把缺測當成低熱負荷。
- 現場建議包含通風、噴霧、供水、飼料採食、健康狀態，以及乾乳／停乳／移群紀錄核對。門檻用於情境測試與巡視，不取代牧場 SOP 或專業判斷。

### 資料洩漏修正與模型指標

「近 7 日平均斜率」已改為只使用預測日期之前的資料（先 `.shift(1)` 再計算滾動平均），避免把當日答案納入特徵。基準共 37 頭牛、8,824 筆個體日、8,750 筆有效乳量；DHI 對齊 7,321 個體日，其中 7,294 筆可計算殘差。舒適期 LMM 使用 2,148 筆訓練資料、涵蓋 31 頭牛；每日平均 THI>78 的殘差樣本 n=2,545。殘差 THI 關聯以日期平均個體殘差避免把同日共享氣象重複計成獨立日期。

防洩漏後斜率模型有效訓練列 n=328；時間序列測試集 MAE=0.5553 kg/頭/天、方向準確率=59.1%；同一測試集零變化基準 MAE=0.5696 kg/頭/天；係數診斷 R²=0.14626。Lag 1 -0.3657、Lag 2 -0.1093、近 7 日平均斜率 -0.3365、熱季指標 +0.1154。模型僅略優於零變化基準，預測能力有限。已移除常數／共線的舍內外 THI 落差權重；CWA 外站不作乳量預測輸入。相關不代表因果，價值換算僅供估算。

### 報告／簡報說明草稿

> 我們原本能用截至 2026 年 10 月 31 日的基礎分析、防呆查詢、舍內外微氣候對照、閾值與模擬預警流程；當時沒有 DHI 個體資訊與 LMM 乳量殘差，近期斜率亦有當日資料洩漏。現在已將 DHI 胎次與 DIM 對齊至可確認的個體日，並以 THI<68 舒適期 LMM 估計期望乳量和殘差；未知或跨胎次日期不硬猜。斜率特徵改為只用預測日前資料，並移除 THI 落差預測權重。資料仍缺乾乳、停乳、移群及健康紀錄，外站 CWA 只作微氣候對照；乳量殘差是熱負荷、應激與未納入因素的綜合反映，不能作單一因果判定。

完整門檻速查與簡報稿另見 [乳量預警模擬串接_報告簡報稿.md](./docs/乳量預警模擬串接_報告簡報稿.md)。

## 主要 API 與驗證

- `/api/overview`：年度內歷史明細、乳量偏差、熱負荷指標及所選個體的可用資料日期範圍。
- `/api/overview-summary`：核心一初始顯示所需的日期範圍與微氣候摘要，不載入歷史明細列。
- `/api/heat-metrics`：每日與跨日夜間 THI 指標。
- `/api/yield-residuals`：DHI 對齊、舒適期 LMM、期望乳量／殘差及各 THI 指標 L0–L7 關聯、樣本數與關聯摘要。
- `/api/audit/summary`：從 PostgreSQL 讀取 Step 3 稽核卡片、狀態分布與摘要排行。
- `/api/audit/records`：從 PostgreSQL 讀取篩選／分頁的逐牛模型紀錄；`limit` 最大 200。
- `/api/thi/step4`：回傳 legacy、cleaned_all、core_herd 三組最佳 Lag 和排除影響，並標示 `exploratory_only: true`。
- `/api/microclimate-comparison`：CWA 月檔與舍內資料的 ΔTemp、ΔRH、ΔTHI 日內曲線。
- `/api/session-analysis`：AM/PM 資料結構、日期層級配對點及迴歸統計。
- `/api/weather`、`/api/forecast`：CWA 天氣狀態與既有 1–7 日全群斜率趨勢模型；預測端點不接受外站資料、不回傳天氣對照權重，前端不呈現全群平均乳量曲線。
- `/api/simulation/forecast`：獨立模擬預警資料與資料來源切換；支援 `source=simulation|model|barn_feed`、`scenario=all|normal|heat_stress|milk_drop|data_gap`、`days=1..7`、`seed`。
- `/api/forecast` 另回傳多變量預測模型係數、係數 95% CI、p-value 與模型 R²；常數／共線項會標示不可估。
- `/api/cow-audit/11025`：牛號 11025 原始值異常候選。

執行單元測試：

```sh
.venv-2/bin/python -m unittest discover -s tests -v
```

測試涵蓋 PDF 情境 A–D（夜間 THI≥78 超額累積分別為 12、12、42、24 THI-unit-hours）、跨日夜間、年度邊界、乳量偏差及 CWA 資料解析。

### Step 2 個體模型健檢

Step 1 產出的 `milk_panel_individual.csv` 提供 `segment_id` 與異常標記。模型只用 `THI < 68` 且 `is_outlier_modeling == False` 的列訓練；另以同一舒適期資料比較納入全部列的結果。Quadratic REML 的隨機截距群組為牛號×胎次×分段，不估全域胎次固定跳階；舊 `/api/yield-residuals` 欄位維持不變，新模型記錄中的 `expected_yield`／`yield_residual` 則相容映射到 `pred_quad`／`residual_quad`，並保留 `_quad`、`_wood` 專屬欄位。

Wood 曲線以 NumPy 對數線性最小平方估計，檢查正參數與 30–100 天理論峰值；分段至少需 10 筆、2 筆 DIM<30 及 4 個不同 DIM 才直接擬合。未達條件或參數越界時，改用同胎次群體曲線及個體舒適期截距；群體 Wood 曲線不可用時使用同胎次 DIM 平均乳量的低階多項式。隨機斜率對照為依分段 DIM 中心化估計、以群體斜率變異收縮的個體線性修正。健檢 `model_diff_rmse` 是舒適期 `pred_quad` 與 `pred_wood` 的 RMS 差；`mad_zero_ratio` 是分段中任一 MAD=0 旗標的列比例，採 ≥0.5 為紅燈。舒適期擬合指標為樣本內診斷，非交叉驗證結果。

重新產生三份排行與完整模型列：

```sh
.venv-2/bin/python -m backend.milk_model_audit
```

輸出位於 `output_milk/comfort_rmse_top10.csv`、`output_milk/model_diff_rmse_top10.csv`、`output_milk/cross_parity_missing_early_cows.csv` 與 `output_milk/milk_model_audit_todo.csv`；另寫出 `milk_model_health_summary.csv` 與供後續稽核使用的 `milk_model_predictions.csv`。

### Step 3 前後端雙曲線與二維稽核

Step 3 卡片和分布由 `/api/audit/summary` 載入；個體紀錄由 `/api/audit/records` 依牛號、segment、日期、核心牛群、fit_status 篩選並分頁，避免首載傳輸完整明細。圖表使用目前頁面的記錄，排行仍可匯出 CSV 或 JSON。

`fit_status` 獨立表示模型擬合稽核：`OK`、`WARN`、`FAIL` 或無舒適期樣本的 `NA_NO_COMFORT`；`fit_method`、`fallback_used`、`fallback_reason` 則說明曲線來源及退回原因。核心牛群定義為分析期間至少 250 個有效乳量紀錄日，並不要求同一 segment 連續滿 250 天。燈號僅代表模型擬合與稽核情形，不是牛隻健康診斷；AM/PM 班次錯置檢核維持停用。API 輸出會將缺值序列化為 `null`，不允許 `NaN` 或無限值。

### Step 4 環境 THI × 乳量殘差對照

Step 4 讀取 Step 3 的 `output_milk/milk_model_predictions.csv`，以 `yield_residual` 作舊版相容基準；新模型殘差依 `fit_method` 選取 `residual_quad`、`residual_wood` 或 `residual_wood_random_slope`。新主分析排除 Step 1 outlier、`fit_status=FAIL` 與 `NA_NO_COMFORT`；後者保留在母體筆數稽核，但不進回歸。另提供全體／`is_core_250d`、OK+WARN／僅 OK 與「排除牛號 11232 及 Step 1 outlier」對照。

使用 `.venv-2/bin/python -m backend.thi_model_comparison` 產生報表。分析盤點並沿用 `backend.yield_residuals.EXPOSURE_COLUMNS` 的日／夜 THI 均值、最大值、72／78 門檻時數、連續時數、百分比、超額累積及夜間低於 68 的連續時數；補算夜間 THI 均值／最大值及 `thi_analysis.py` 使用的內／外 THI 舊別名。亦以相同門檻計算 CWA 參考站指標，並明確與牛舍內部曝露分開。月增減、分類等級與感測器觀測數會列入指標清單，但不當作日 Lag 迴歸變數。Lag 0–7 以結果日期減 Lag 的日曆日期精確配對，不移值、不插補；夜間指標依 18:00–翌日 05:59 並歸到夜晚開始日，少於 4 筆夜間觀測時夜間均值／最大值留空。

輸出包含 `thi_old_new_comparison`、`thi_all_vs_core_lag_comparison`、`thi_ok_vs_ok_warn_sensitivity`、`thi_residual_by_stratum`、`thi_indicator_inventory`、`thi_exclusion_impact` 的 CSV／JSON，以及 `thi_step4_summary.md`。回歸係數的 p 值採日期叢集穩健標準誤；Pearson p 值採雙側 t 近似。所有關聯與差異僅供探索性／描述性判讀，不代表因果。
