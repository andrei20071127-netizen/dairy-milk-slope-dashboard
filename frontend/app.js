let currentRecords = [];
let sortKey = "date";
let sortAsc = true;
let scaleChart = null;
let historyTrendChart = null;
let simulationMilkChart = null;
let simulationThiChart = null;
let yieldResidualChart = null;
let yieldResidualSensitivityChart = null;
let inspectChart = null;
let barnDiurnalChart = null;
let forecastCoefficientChart = null;
let milkModelAuditChart = null;
let sessionModelCharts = { PM: null, AM: null };
let yieldResidualAssociationCharts = [];
let operationsData = { priority_cows: [] };
let nightHeatByMilkDate = {};
let inspectRecords = [];
let inspectWindowDate = null;
let trendRecords = [];
let lastHistoryParams = null;
let historyQueried = false;
let historyTrendClickHandler = null;
let latestForecastData = null;
let latestForecastParams = null;
let forecastRequestId = 0;
let latestSimulationData = null;
let simulationRequestId = 0;
let yieldResidualData = null;
let milkModelAuditData = null;
let thiStep4Data = null;
let milkAuditRecordsPage = { items: [], total: 0, page: 1, limit: 200 };
let expandedSimulationCowIds = new Set();

function switchPage(pageId, btnEl) {
  document.querySelectorAll(".page-section").forEach((el) => el.classList.remove("active"));
  document.querySelectorAll(".tab-btn").forEach((el) => el.classList.remove("active"));
  document.getElementById(pageId).classList.add("active");
  btnEl.classList.add("active");

  setTimeout(() => {
    resizeCharts();
    if (pageId === "page-core3") {
      if (!latestForecastData) executeForecast();
      if (!latestSimulationData) loadSimulationForecast();
    }
    if (pageId === "page-expert") {
      if (!yieldResidualData) loadYieldResiduals();
      if (!milkModelAuditData) loadMilkModelAudit();
    }
  }, 50);
}

function resizeCharts() {
  [
    scaleChart,
    historyTrendChart,
    simulationMilkChart,
    simulationThiChart,
    yieldResidualChart,
    yieldResidualSensitivityChart,
    inspectChart,
    barnDiurnalChart,
    forecastCoefficientChart,
    milkModelAuditChart,
    ...yieldResidualAssociationCharts,
    ...Object.values(sessionModelCharts),
  ].forEach((chart) => chart?.resize());
}

function showError(msg) {
  const el = document.getElementById("alert-banner");
  el.textContent = msg;
  el.classList.remove("hidden");
}

function showStatusNotice(msg) {
  const el = document.getElementById("cloud-storage-banner");
  el.textContent = msg;
  el.classList.remove("hidden");
}

function showCloudStorageNotice() {
  showStatusNotice(
    "雲端目前未掛載乳量／DHI 私有檔案，核心資料庫與微氣候統計仍可正常檢視"
  );
}

function clearStatusNotice() {
  document.getElementById("cloud-storage-banner").classList.add("hidden");
}

function clearError() {
  const el = document.getElementById("alert-banner");
  el.classList.add("hidden");
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[char]);
}

async function initCowOptions() {
  const cowIds = new Set();
  let primaryError = null;
  try {
    const data = await fetchJson("/api/cows");
    (data.cows || []).forEach((cow) => {
      const cowId = String(cow ?? "").trim();
      if (cowId) cowIds.add(cowId);
    });
  } catch (error) {
    primaryError = error;
    console.warn("從 /api/cows 載入牛號失敗，改查詢稽核資料", error);
  }

  if (!cowIds.size) {
    const fallbackResults = await Promise.allSettled([
      fetchJson("/api/audit/summary"),
      fetchJson("/api/audit/records?page=1&limit=200"),
    ]);
    const addCowIds = (rows) => {
      if (!Array.isArray(rows)) return;
      rows.forEach((row) => {
        const cowId = String(row?.cow_id ?? "").trim();
        if (cowId) cowIds.add(cowId);
      });
    };
    fallbackResults.forEach((result) => {
      if (result.status !== "fulfilled") return;
      const data = result.value;
      addCowIds(data.items);
      addCowIds(data.health_summary);
      addCowIds(data.comfort_rmse_top10);
      addCowIds(data.model_diff_rmse_top10);
      addCowIds(data.cross_parity_missing_early_cows);
    });
  }

  ["history-cow-select", "trend-cow-select"].forEach((id) => {
    const select = document.getElementById(id);
    cowIds.forEach((cow) => {
      const option = document.createElement("option");
      option.value = cow;
      option.textContent = `牛號 ${cow}`;
      select.appendChild(option);
    });
    if (!cowIds.size) {
      const option = document.createElement("option");
      option.value = "";
      option.disabled = true;
      option.textContent = "目前沒有可用牛號";
      select.appendChild(option);
    }
  });
}

async function fetchJson(url) {
  const response = await fetch(url);
  const text = await response.text();
  if (!response.ok) {
    let data;
    try {
      data = text.trim() ? JSON.parse(text) : null;
    } catch {
      data = null;
    }
    const detail = typeof data?.detail === "string"
      ? data.detail
      : data?.detail?.message;
    const message = data?.error?.message || detail || data?.message;
    throw new Error(message || `請求失敗（HTTP ${response.status}）。`);
  }
  if (!text.trim()) {
    throw new Error(`伺服器回傳空白內容（HTTP ${response.status}）。`);
  }
  try {
    return JSON.parse(text);
  } catch {
    throw new Error(`伺服器回應不是有效 JSON（HTTP ${response.status}）。`);
  }
}

function showRetryError(target, error, retry) {
  target.replaceChildren();
  const message = document.createElement("span");
  message.textContent = `載入失敗：${error.message} `;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "secondary-btn";
  button.textContent = "重試";
  button.addEventListener("click", retry);
  target.append(message, button);
}

async function loadCore1Summary() {
  const [summaryResult, weatherResult] = await Promise.allSettled([
    fetchJson("/api/overview-summary"),
    fetchJson("/api/weather"),
  ]);
  if (summaryResult.status === "fulfilled") {
    const data = summaryResult.value;
    renderMicroclimateSummary(data.microclimate || {});
    if (data.reason === "cloud_storage_not_mounted") {
      showCloudStorageNotice();
    } else if (data.available !== false) {
      clearStatusNotice();
    }
  } else {
    console.error("載入乳量總覽摘要失敗", summaryResult.reason);
    document.getElementById("micro-summary").textContent =
      `乳量總覽暫時無法載入：${summaryResult.reason.message}`;
  }

  if (weatherResult.status === "fulfilled") {
    renderStationWeatherStatus(weatherResult.value);
  } else {
    console.error("載入外站天氣失敗", weatherResult.reason);
    renderStationWeatherStatus({
      observation: { warning: weatherResult.reason.message },
      forecast: { warning: weatherResult.reason.message },
    });
  }
}

function historyParamsFromControls(prefix, includeSeason = false) {
  const params = {
    cow_id: document.getElementById(`${prefix}-cow-select`).value,
    start_date: document.getElementById(`${prefix}-start-date`).value,
    end_date: document.getElementById(`${prefix}-end-date`).value,
  };
  if (includeSeason) {
    params.season = document.getElementById("history-season-select").value;
  }
  return params;
}

function paramsToQuery(params) {
  return new URLSearchParams(
    Object.entries(params).filter(([, value]) => value != null && value !== "")
  );
}

async function queryHistory() {
  const button = document.querySelector("#page-core1 .history-controls button");
  const params = historyParamsFromControls("history", true);
  const context = document.getElementById("context-badge");
  const targetLabel = params.cow_id === "ALL"
    ? "全群每日平均"
    : `個別牛號：${params.cow_id}`;
  currentRecords = [];
  historyQueried = false;
  lastHistoryParams = null;
  renderTable();
  context.textContent =
    `目前檢視：${targetLabel} ｜ 日期區間：${params.start_date} ～ ${params.end_date} ｜ 季別篩選：${params.season} ｜ 查詢中`;
  if (params.start_date > params.end_date) {
    context.textContent = `目前檢視：${targetLabel} ｜ 日期區間無效，舊資料已清除。`;
    showError("歷史查詢起始日不能晚於結束日。");
    return;
  }
  button.disabled = true;
  clearError();
  try {
    const result = await fetchJson(`/api/overview?${paramsToQuery(params)}`);
    lastHistoryParams = { ...params };
    historyQueried = true;
    document.getElementById("history-prompt").hidden = true;
    document.getElementById("table-filter").value = "";
    const details = document.getElementById("history-results");
    details.hidden = false;
    details.open = true;
    renderCore1(result);
    await refreshValueSimulation();
  } catch (error) {
    currentRecords = [];
    historyQueried = false;
    lastHistoryParams = null;
    renderTable();
    showRetryError(context, error, queryHistory);
  } finally {
    button.disabled = false;
  }
}

async function refreshValueSimulation() {
  if (!historyQueried || !lastHistoryParams) {
    document.getElementById("value-plain-text").textContent =
      "請先在核心一選定歷史區間並查詢，再進行牛奶價值模擬。";
    return;
  }
  const params = {
    ...lastHistoryParams,
    herd_size: document.getElementById("herd-size").value,
    base_price: document.getElementById("base-price").value,
  };
  const button = document.querySelector("#page-core2 .value-controls button");
  button.disabled = true;
  try {
    const data = await fetchJson(`/api/overview?${paramsToQuery(params)}`);
    renderCore2(data, params.herd_size);
    document.getElementById("value-range-note").textContent =
      `沿用核心一查詢區間：${data.applied_range.start} ～ ${data.applied_range.end} ｜ ` +
      `${data.applied_range.target_label} ｜ 季別：${data.applied_range.season}`;
  } catch (error) {
    showRetryError(
      document.getElementById("value-range-note"),
      error,
      refreshValueSimulation
    );
  } finally {
    button.disabled = false;
  }
}

function renderCore1(data) {
  const range = data.applied_range || {};
  currentRecords = data.records || [];
  document.getElementById("context-badge").textContent =
    `目前檢視：${range.target_label || "全群每日平均"} ｜ 日期區間：${range.start} ～ ${range.end} ｜ 季別篩選：${range.season}` +
    historyAvailabilityNote(data, currentRecords);

  renderMicroclimateSummary(data.microclimate || {});
  renderTable();
}

function historyAvailabilityNote(data, records) {
  if (records.length) return "";
  const requested = data.applied_range;
  const selectedRange = requested
    ? `所選區間 ${requested.start}～${requested.end}`
    : "所選區間";
  const range = data.available_data_range;
  if (!range) {
    return ` ｜ ${selectedRange}沒有紀錄；此檢視對象在載入的乳量資料中沒有有效紀錄。`;
  }
  return ` ｜ ${selectedRange}沒有紀錄；此檢視對象完整資料範圍為 ${range.start}～${range.end}（${range.record_count} 筆）。`;
}

function renderMicroclimateSummary(micro) {
  const delta = micro.delta || {};
  document.getElementById("micro-summary").textContent =
    micro.plain_summary || "尚無微氣候摘要說明";

  const kpis = [
    { label: "平均氣溫差 (舍內 − 氣象站)", val: delta.temp_diff_c != null ? `${delta.temp_diff_c >= 0 ? "+" : ""}${delta.temp_diff_c} °C` : "—" },
    { label: "平均 THI 差 (舍內 − 氣象站)", val: delta.thi_diff != null ? `${delta.thi_diff >= 0 ? "+" : ""}${delta.thi_diff}` : "—" },
    { label: "18:00 後夜間 THI 差", val: delta.night_18plus_thi_diff != null ? `${delta.night_18plus_thi_diff >= 0 ? "+" : ""}${delta.night_18plus_thi_diff}` : "—" },
    { label: "外站相對濕度差", val: delta.rh_diff_pct_pts != null ? `${delta.rh_diff_pct_pts >= 0 ? "+" : ""}${delta.rh_diff_pct_pts} 個百分點` : "—" },
  ];
  document.getElementById("micro-kpis").innerHTML = kpis
    .map((k) => `<div class="kpi-item"><div class="kpi-label">${k.label}</div><div class="kpi-val">${k.val}</div></div>`)
    .join("");
}

function renderStationWeatherStatus(weather) {
  const target = document.getElementById("station-weather-status");
  const observation = weather?.observation || {};
  const current = observation.data || {};
  const forecast = weather?.forecast || {};
  const forecastRows = Array.isArray(forecast.data) ? forecast.data : [];
  const currentText = observation.data
    ? `外站觀測 ${current.observed_at || "時間未知"}：${current.temperature_c ?? "—"}°C、RH ${current.relative_humidity_pct ?? "—"}%。`
    : `目前沒有可用的 CWA 外站觀測：${observation.warning || "無資料"}。`;
  const forecastText = forecastRows.length
    ? `外站預報可用 ${forecastRows.length} 日，僅供舍內外微氣候情境對照。`
    : `外站預報不可用：${forecast.warning || "無資料"}。`;
  target.textContent =
    `${currentText} ${forecastText} 外站資料不代表牛舍實測 THI，不進入乳量模型或預警評分。`;
}

async function loadOperations() {
  const context = document.getElementById("operations-context");
  context.textContent = "正在依目前推估條件整理預防性巡視名單…";
  try {
    operationsData = await fetchJson("/api/operations");
    renderOperations();
  } catch (error) {
    context.textContent = `未來巡視清單更新失敗：${error.message}`;
    document.getElementById("operations-tbody").innerHTML =
      `<tr><td colspan="5">請確認個體乳量資料與 API 後重試。</td></tr>`;
  }
}

function renderOperations() {
  const forecast = latestForecastData;
  const forecastRows = forecast?.forecasts || [];
  const params = latestForecastParams || {};
  const horizon = forecastRows.length || Number(params.horizon_days || 0);
  const forecastContext = forecast?.forecast_context || {};
  const yieldBaseline = operationsData.yield_baseline || {};
  const heatAssociation = yieldBaseline.strongest_negative_heat_association;
  const exposureLabels = {
    thi_mean: "每日平均 THI",
    thi_max: "每日最高 THI",
    thi72_hours: "THI≥72 時數",
    thi72_excess_unit_hours: "THI≥72 超額累積",
    thi78_hours: "THI≥78 時數",
    thi78_excess_unit_hours: "THI≥78 超額累積",
    night_thi72_excess_unit_hours: "夜間 THI≥72 超額累積",
    night_thi78_excess_unit_hours: "夜間 THI≥78 超額累積",
  };
  const heatSummary = heatAssociation
    ? `歷史最負向熱負荷關聯：${exposureLabels[heatAssociation.exposure] || heatAssociation.exposure} ` +
      `L${heatAssociation.lag_days}，r=${heatAssociation.correlation}（n=${heatAssociation.n_days} 日期）。`
    : "目前沒有足夠日期估計負向 THI／殘差關聯。";
  document.getElementById("operations-context").textContent =
    `模型參考基準截至 ${forecastContext.milk_data_as_of || "—"}（未來 ${horizon} 天情境）。` +
    `個體 LMM 基準可用 ${operationsData.priority_cows.filter((cow) => cow.yield_residual_kg != null).length} 頭；` +
    `${heatSummary} ` +
    `${yieldBaseline.reason || "殘差關聯僅供探索性排序，不代表因果。"}`;

  const filter = document.getElementById("operations-filter").value;
  const cows = (operationsData.priority_cows || [])
    .map((cow) => {
      const sensitivity = cow.heat_residual_correlation == null
        ? null : Number(cow.heat_residual_correlation);
      const sensitivityScore = sensitivity != null && Number.isFinite(sensitivity)
        ? Math.min(1.5, Math.max(0, -sensitivity) * 5)
        : 0;
      const slope = cow.slope_per_day == null ? null : Number(cow.slope_per_day);
      const trendScore = slope != null && Number.isFinite(slope)
        ? (slope <= -0.6 ? 1.2 : slope <= -0.2 ? 0.6 : 0)
        : 0;
      const residualZ = cow.yield_residual_z == null
        ? null : Number(cow.yield_residual_z);
      const residualScore = residualZ != null && Number.isFinite(residualZ)
        ? Math.min(2, Math.max(0, -residualZ))
        : 0;
      const riskScore = residualScore + sensitivityScore + trendScore;
      const riskLevel = cow.data_quality_flags?.length
        ? "情境待核對"
        : residualZ != null && residualZ <= -2 && slope != null && slope < 0
          ? "高風險"
          : (
            (residualZ != null && residualZ <= -1)
            || (slope != null && slope <= -0.5)
            || sensitivityScore >= 1
          ) ? "中度留意" : "低度留意";
      const flags = cow.data_quality_flags || [];
      const recommendation = riskLevel === "情境待核對"
        ? "資料品質待核對；先確認乳量日期、健康與乾乳／移群紀錄，再依場內 SOP 巡視"
        : riskLevel === "高風險"
        ? "優先巡視採食與飲水；確認風扇、噴淋及飲水槽，依場內 SOP 處置"
        : riskLevel === "中度留意"
          ? "巡檢風扇、噴淋與供水；追蹤採食、反芻及乳量趨勢"
          : "按例確認通風、飲水槽清潔與供水，留意乳量變化";
      return {
        ...cow,
        riskScore,
        riskLevel,
        recommendation: flags.length
          ? `資料異常／缺漏待核查：${flags.join("、")}。${recommendation}`
          : recommendation,
      };
    })
    .filter((cow) => {
    if (filter === "high") return cow.riskLevel === "高風險";
      if (filter === "medium") return cow.riskLevel === "中度留意";
    if (filter === "sensitive") return cow.heat_residual_correlation != null;
    if (filter === "drop") return cow.daily_drop_alert;
    if (filter === "data-quality") return cow.data_quality_flags?.length > 0;
    return true;
  })
    .sort((a, b) => b.riskScore - a.riskScore);
  document.getElementById("operations-count").textContent =
    `顯示 ${cows.length} 頭｜高風險 ${cows.filter((cow) => cow.riskLevel === "高風險").length} 頭`;
  document.getElementById("operations-tbody").innerHTML = cows.length
    ? cows.map((cow) => {
      const sensitivity = cow.heat_residual_correlation == null
        ? "THI 殘差關聯資料不足"
        : `${cow.heat_exposure_metric} L${cow.heat_exposure_lag_days}：r=${cow.heat_residual_correlation}，` +
          `β=${cow.heat_residual_slope_kg_per_unit} kg／單位（n=${cow.heat_sensitivity_observations}）`;
      const slope = cow.slope_per_day;
      const trend = slope == null
        ? "趨勢資料不足"
        : `斜率 ${slope > 0 ? "+" : ""}${slope} kg/頭/天${cow.daily_drop_alert ? "（下滑）" : ""}`;
      const residual = cow.yield_residual_kg == null
        ? "個體 LMM 殘差：未對齊"
        : `LMM 殘差 ${cow.yield_residual_kg > 0 ? "+" : ""}${cow.yield_residual_kg} kg/頭 ` +
          `（${cow.residual_date}，z=${cow.yield_residual_z ?? "—"}）`;
      const riskClass = cow.riskLevel === "高風險"
        ? "risk-high"
        : cow.riskLevel === "中度留意"
          ? "risk-medium"
          : cow.riskLevel === "情境待核對" ? "risk-unknown" : "risk-low";
      const evidence = cow.reasons?.length
        ? cow.reasons.join("、")
        : cow.daily_drop_alert ? "最新單日乳量斜率達下滑追查門檻"
          : "依乳量趨勢與歷史關聯排序";
      return `<tr>
        <td>${escapeHtml(cow.cow_id)}</td>
        <td>${escapeHtml(cow.date)} ｜ ${trend}<br><small>${escapeHtml(residual)}</small></td>
        <td>${sensitivity}</td>
        <td><span class="risk-pill ${riskClass}">${cow.riskLevel}</span>${cow.data_quality_flags?.length ? `<br><small>資料異常／缺漏待核查</small>` : ""}</td>
        <td><strong>觸發：</strong>${escapeHtml(evidence)}<br><strong>建議：</strong>${escapeHtml(cow.recommendation)}</td>
      </tr>`;
    }).join("")
    : `<tr><td colspan="5">目前沒有符合此篩選條件的牛隻。</td></tr>`;
}

function sortBy(key) {
  if (sortKey === key) sortAsc = !sortAsc;
  else {
    sortKey = key;
    sortAsc = true;
  }
  renderTable();
}

function renderTable() {
  const q = (document.getElementById("table-filter").value || "").trim().toLowerCase();
  const rows = currentRecords
    .filter((r) => {
      const slope = r.slope;
      const statusText = typeof slope === "number" && slope <= -0.5 && r.day_gap === 1
        ? "明顯下滑"
        : (typeof slope === "number" && slope < 0 ? "下降" : "平穩回升");
      return !q || `${r.date} ${r.season} ${r.target} ${statusText}`.toLowerCase().includes(q);
    })
    .sort((a, b) => {
      const va = a[sortKey] ?? "";
      const vb = b[sortKey] ?? "";
      if (va < vb) return sortAsc ? -1 : 1;
      if (va > vb) return sortAsc ? 1 : -1;
      return 0;
    });

  document.getElementById("table-count").textContent =
    rows.length === currentRecords.length
      ? `共 ${rows.length} 筆`
      : `顯示 ${rows.length} / ${currentRecords.length} 筆`;
  document.getElementById("records-tbody").innerHTML = rows.length ? rows
    .map((r) => {
      const slope = r.slope;
      const isDrop = typeof slope === "number" && slope <= -0.5 && r.day_gap === 1;
      const badge = isDrop
        ? "🔴 單日明顯下滑"
        : (r.day_gap > 1
          ? "🟡 跨日平均，需留意"
          : (typeof slope === "number" && slope < 0 ? "🟡 微幅下降" : "🟢 平穩／回升"));
      const gapText = r.day_gap == null
        ? "無前次紀錄"
        : `${r.day_gap} 天${r.day_gap === 1 ? "" : "（日均）"}`;
      const deviationText = (value) => value == null
        ? "—"
        : `${value > 0 ? "+" : ""}${value} kg`;
      return `<tr class="${isDrop ? "row-drop" : ""}">
        <td>${r.date}</td>
        <td>${escapeHtml(r.target)}</td>
        <td>${r.season}</td>
        <td>${r.milk ?? "—"}</td>
        <td>${slope != null ? `${slope >= 0 ? "+" : ""}${slope} kg/頭/天` : "—"}</td>
        <td>${gapText}${r.prev_date ? `<br><small>前次：${r.prev_date}</small>` : ""}</td>
        <td>${r.thi72_hours ?? "—"} h</td>
        <td>${r.thi72_pct == null ? "—" : `${r.thi72_pct}%`}</td>
        <td>${r.thi72_longest_hours ?? "—"} h</td>
        <td>${r.thi72_excess_unit_hours ?? "—"}</td>
        <td>${r.thi78_hours ?? "—"} h</td>
        <td>${r.thi78_pct == null ? "—" : `${r.thi78_pct}%`}</td>
        <td>${r.thi78_longest_hours ?? "—"} h</td>
        <td>${r.thi78_excess_unit_hours ?? "—"}</td>
        <td>${r.night_thi_below68_longest_hours ?? "—"} h</td>
        <td>${r.night_thi78_pct == null ? "—" : `${r.night_thi78_pct}%`}</td>
        <td>${r.valid_observations ?? "—"}/24 h / ${r.night_observations ?? "—"}/12 h</td>
        <td>${deviationText(r.milk_deviation_7d)}</td>
        <td>${deviationText(r.milk_deviation_cold_season)}</td>
        <td>${badge}</td>
      </tr>`;
    })
    .join("")
    : `<tr><td colspan="20">${currentRecords.length ? "沒有符合篩選條件的資料。" : "目前查詢區間沒有歷史明細。"}</td></tr>`;
}

function renderCore2(data, herdSize) {
  const drop = data.drop_day_impact;
  const cardsEl = document.getElementById("value-cards");

  if (!drop) {
    document.getElementById("value-plain-text").textContent = "目前篩選區間內沒有乳量下滑日，全群產量維持平穩。";
    cardsEl.innerHTML = "";
    if (scaleChart) scaleChart.clear();
    return;
  }

  document.getElementById("value-plain-text").textContent =
    `當牧場發生「乳量下滑日」時，以飼養 ${herdSize} 頭泌乳牛、套用乳價 ${data.effective_price_per_kg} 元/kg 計算，單日減少的鮮奶量與日常包裝對照如下：`;

  const packCards = [
    { icon: "⚖️", title: "全群單日減產重量", num: `${Math.abs(drop.total_kg)} kg`, sub: `平均每頭減少 ${Math.abs(drop.slope_per_cow)} kg` },
    { icon: "💰", title: "單日生乳產值減少", num: `NT$ ${Math.abs(drop.value_ntd).toLocaleString()}`, sub: `依當季乳價 ${data.effective_price_per_kg} 元/kg 估算` },
    { icon: "🥛", title: "相當於家庭號鮮奶（936 mL）", num: `${Math.abs(drop.bottles_936ml)} 瓶`, sub: "超市常見大瓶裝鮮奶" },
    { icon: "🥤", title: "相當於早餐杯裝鮮奶（250 mL）", num: `${Math.abs(drop.cups_250ml)} 杯`, sub: "約等於一班學生的早餐鮮奶量" },
  ];
  cardsEl.innerHTML = packCards
    .map(
      (c) => `
      <div class="pack-card">
        <div class="pack-icon">${c.icon}</div>
        <div class="pack-title">${c.title}</div>
        <div class="pack-number">${c.num}</div>
        <div class="pack-sub">${c.sub}</div>
      </div>`
    )
    .join("");

  const scales = data.scale_comparison || [];
  if (!scaleChart) scaleChart = echarts.init(document.getElementById("scale-chart"));
  scaleChart.setOption({
    tooltip: { trigger: "axis" },
    legend: { data: ["單日減產金額 (NT$)", "相當於 936 mL 瓶數"] },
    xAxis: { type: "category", data: scales.map((s) => `${s.herd_size} 頭牧場`) },
    yAxis: [
      { type: "value", name: "金額 (NT$)" },
      { type: "value", name: "瓶數 (瓶)" },
    ],
    series: [
      { name: "單日減產金額 (NT$)", type: "bar", data: scales.map((s) => s.loss_ntd), itemStyle: { color: "#1b6b52" } },
      { name: "相當於 936 mL 瓶數", type: "line", yAxisIndex: 1, data: scales.map((s) => s.loss_bottles_936), itemStyle: { color: "#d97706" } },
    ],
  });
}

async function queryTrendHistory() {
  const button = document.querySelector("#page-core3 .history-controls button");
  const params = historyParamsFromControls("trend");
  if (!params.cow_id) {
    showError("歷史走勢請先選擇個體牛隻；全群平均乳量圖已移除。");
    return;
  }
  if (params.start_date > params.end_date) {
    showError("歷史走勢起始日不能晚於結束日。");
    return;
  }
  button.disabled = true;
  clearError();
  try {
    const data = await fetchJson(`/api/overview?${paramsToQuery(params)}`);
    trendRecords = data.records || [];
    inspectRecords = [];
    inspectWindowDate = null;
    document.getElementById("trend-context").textContent =
      `${data.applied_range.target_label} ｜ ${data.applied_range.start} ～ ${data.applied_range.end}` +
      historyAvailabilityNote(data, trendRecords);
    renderHistoryTrendChart(trendRecords);
    const picker = document.getElementById("inspect-date");
    picker.disabled = trendRecords.length === 0;
    if (trendRecords.length) {
      picker.min = trendRecords[0].date;
      picker.max = trendRecords[trendRecords.length - 1].date;
      picker.value = trendRecords[trendRecords.length - 1].date;
      await loadInspectWindow(picker.value);
    } else {
      picker.value = "";
      document.getElementById("inspect-kpis").innerHTML = "";
      document.getElementById("inspect-gap-note").textContent =
        "所選區間沒有可用乳量紀錄。";
      if (inspectChart) inspectChart.clear();
    }
  } catch (error) {
    showRetryError(
      document.getElementById("trend-context"),
      error,
      queryTrendHistory
    );
  } finally {
    button.disabled = false;
  }
}

function renderHistoryTrendChart(records) {
  const dates = records.map((record) => record.date);
  if (!historyTrendChart) {
    historyTrendChart = echarts.init(
      document.getElementById("history-trend-chart")
    );
  }
  historyTrendChart.setOption({
    title: records.length
      ? { show: false }
      : { text: "所選區間沒有乳量紀錄", left: "center", top: "middle" },
    tooltip: { trigger: "axis" },
    dataZoom: [{ type: "inside" }, { type: "slider" }],
    xAxis: { type: "category", data: dates },
    yAxis: { type: "value", name: "乳量 (kg/頭)", scale: true },
    series: [{
      name: "實測乳量",
      type: "line",
      data: records.map((record) => record.milk),
      smooth: true,
      connectNulls: false,
      itemStyle: { color: "#1b6b52" },
    }],
  }, { notMerge: true });

  const chartRenderer = historyTrendChart.getZr();
  if (historyTrendClickHandler) {
    chartRenderer.off("click", historyTrendClickHandler);
  }
  historyTrendClickHandler = (event) => {
    const coordinate = historyTrendChart.convertFromPixel(
      { xAxisIndex: 0, yAxisIndex: 0 },
      [event.offsetX, event.offsetY]
    );
    if (!coordinate) return;
    const clickedDate = dates[Math.round(coordinate[0])];
    if (!clickedDate) return;
    const picker = document.getElementById("inspect-date");
    picker.value = clickedDate;
    renderSingleDateInspect();
  };
  chartRenderer.on("click", historyTrendClickHandler);
}

async function executeForecast() {
  const button = document.querySelector("#page-core3 .forecast-controls button");
  const refreshButton = document.getElementById("refresh-operations-button");
  const horizon = Number(document.getElementById("forecast-horizon").value);
  if (!Number.isInteger(horizon) || horizon < 1 || horizon > 7) {
    showError("推估天數必須是 1 至 7 的整數。");
    return;
  }
  button.disabled = true;
  refreshButton.disabled = true;
  clearError();
  const requestId = ++forecastRequestId;
  try {
    const params = { horizon_days: horizon };
    const data = await fetchJson(`/api/forecast?${paramsToQuery(params)}`);
    if (requestId !== forecastRequestId) return;
    latestForecastData = data;
    latestForecastParams = params;
    renderFutureForecast(data);
    await loadOperations();
  } catch (error) {
    if (requestId === forecastRequestId) {
      showRetryError(
        document.getElementById("future-forecast-note"),
        error,
        executeForecast
      );
    }
  } finally {
    if (requestId === forecastRequestId) {
      button.disabled = false;
      refreshButton.disabled = false;
    }
  }
}

function renderFutureForecast(data) {
  const forecasts = data.forecasts || [];
  const forecastContext = data.forecast_context || {};
  document.getElementById("future-forecast-note").textContent =
    `短期斜率模型運算已完成（${forecasts.length} 天），僅保留作內部趨勢參考，不顯示忽略個體差異的全群平均乳量圖表或卡片。` +
    `乳量資料截至 ${forecastContext.milk_data_as_of || "—"}（${forecastContext.milk_data_age_days ?? "—"} 天前）。`;
  updateExpertModelMetrics(data);
}

function onSimulationSourceChange() {
  const isSimulation = document.getElementById("simulation-source").value === "simulation";
  document.getElementById("simulation-scenario-control").classList.toggle(
    "hidden",
    !isSimulation
  );
  loadSimulationForecast();
}

async function loadSimulationForecast() {
  const button = document.getElementById("simulation-run-button");
  const days = Number(document.getElementById("simulation-days").value);
  const seed = Number(document.getElementById("simulation-seed").value);
  const source = document.getElementById("simulation-source").value;
  if (!Number.isInteger(days) || days < 1 || days > 7) {
    showError("模擬推估天數必須是 1 至 7 的整數。");
    return;
  }
  if (!Number.isInteger(seed) || seed < 0) {
    showError("重現種子必須是 0 或以上的整數。");
    return;
  }
  const params = { source, days, seed };
  if (source === "simulation") {
    params.scenario = document.getElementById("simulation-scenario").value;
  }
  const requestId = ++simulationRequestId;
  button.disabled = true;
  clearError();
  document.getElementById("simulation-status").textContent = "正在載入預警測試資料…";
  try {
    const data = await fetchJson(`/api/simulation/forecast?${paramsToQuery(params)}`);
    if (requestId !== simulationRequestId) return;
    latestSimulationData = data;
    expandedSimulationCowIds.clear();
    renderSimulationForecast(data);
  } catch (error) {
    if (requestId !== simulationRequestId) return;
    latestSimulationData = null;
    document.getElementById("simulation-status").textContent =
      `情境資料載入失敗：${error.message}`;
    document.getElementById("simulation-assumption").textContent = "";
    document.getElementById("simulation-alerts-tbody").innerHTML =
      `<tr><td colspan="6">無法載入資料；請確認 API 與來源設定後重試。</td></tr>`;
    simulationMilkChart?.clear();
    simulationThiChart?.clear();
  } finally {
    if (requestId === simulationRequestId) button.disabled = false;
  }
}

function renderSimulationForecast(data) {
  const records = data.records || [];
  const labels = data.scenario_labels || {};
  const isSimulated = data.is_simulated === true;
  const thresholds = data.alert_thresholds || {};
  const physiology = data.physiological_projection || {};
  const forecastDates = [...new Set(records.map((record) => record.forecast_date))].sort();
  document.getElementById("simulation-status").textContent = isSimulated
    ? `模擬推估／情境測試｜真實乳量基準日 ${data.baseline_date}｜模擬推估 ${forecastDates[0] || "—"} 起，共 ${forecastDates.length} 天｜所有未來值為合成情境，並非已發生紀錄或即時預警。`
    : `既有模型全群推估｜乳量基準日 ${data.baseline_date}｜推估 ${forecastDates[0] || "—"} 起，共 ${forecastDates.length} 天｜非即時觀測；沒有與個體乳量對齊的逐時 THI，因此個體熱負荷預警列為資料不足。`;
  document.getElementById("simulation-assumption").textContent =
    `${data.assumption || ""} 夜間散熱門檻 THI<${thresholds.night_recovery_thi_below ?? 68}；` +
    `日間 THI≥${thresholds.basic_heat_thi ?? 72}／${thresholds.high_heat_thi ?? 78} ` +
    `分別累積達 ${thresholds.basic_heat_hours ?? 6}／${thresholds.high_heat_hours ?? 6} 小時才觸發熱警戒；` +
    `有效感測至少 ${thresholds.minimum_sensor_hours ?? 18} 小時、夜間有效感測至少 ` +
    `${thresholds.minimum_night_sensor_hours ?? 4} 小時，且乳量基準日需對齊。`;
  document.getElementById("simulation-physiology-note").textContent =
    `${physiology.reason || "沒有可用的個體 LMM 生理基線。"} ` +
    `可計算個體數：${physiology.available_cows ?? 0}。` +
    "LMM 自然泌乳變化與合成情境額外變化分欄呈現；合成熱負荷不代表實測效果或因果。";
  const historyByCow = data.history_baseline_by_cow || [];
  const cowSelect = document.getElementById("simulation-chart-cow");
  const selectedCow = cowSelect.value;
  cowSelect.innerHTML = historyByCow.length
    ? historyByCow.map((item) =>
        `<option value="${escapeHtml(item.cow_id)}">牛號 ${escapeHtml(item.cow_id)}</option>`
      ).join("")
    : '<option value="">無可繪製的個體基準</option>';
  cowSelect.value = historyByCow.some((item) => item.cow_id === selectedCow)
    ? selectedCow
    : historyByCow[0]?.cow_id || "";
  renderSimulationMilkChart(data, labels);
  renderSimulationThiChart(data, labels);
  renderSimulationAlerts();
}

function onSimulationCowChange() {
  if (latestSimulationData) {
    renderSimulationMilkChart(
      latestSimulationData,
      latestSimulationData.scenario_labels || {}
    );
  }
}

function renderSimulationMilkChart(data, labels) {
  if (!data) return;
  const records = data.records || [];
  if (!simulationMilkChart) {
    simulationMilkChart = echarts.init(
      document.getElementById("simulation-milk-chart")
    );
  }
  const cowId = document.getElementById("simulation-chart-cow").value;
  const history = (data.history_baseline_by_cow || [])
    .find((item) => item.cow_id === cowId)?.records || [];
  if (!cowId || data.source === "model" || !history.length) {
    simulationMilkChart.clear();
    simulationMilkChart.setOption({
      title: {
        text: data.source === "model"
          ? "全群模型不是個體生理基準，故不繪製群體平均乳量圖"
          : "沒有可用的個體歷史乳量資料",
        left: "center",
        top: "middle",
        textStyle: { color: "#5b6b64", fontSize: 14, fontWeight: "normal" },
      },
    });
    return;
  }
  const groups = new Map();
  records.filter((record) => String(record.cow_id) === cowId).forEach((record) => {
    const key = record.scenario || "model";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(record);
  });
  const forecastDates = [...new Set(
    records
      .filter((record) => String(record.cow_id) === cowId)
      .map((record) => record.forecast_date)
  )].sort();
  const baselineDate = data.baseline_date;
  const firstForecastDate = forecastDates[0];
  const hasUnobservedGap = baselineDate && firstForecastDate &&
    (Date.parse(`${firstForecastDate}T00:00:00Z`) -
      Date.parse(`${baselineDate}T00:00:00Z`)) / 86400000 > 1;
  const gapLabel = hasUnobservedGap ? "未觀測資料區間" : null;
  const dates = [
    ...history.map((item) => item.date),
    ...(gapLabel ? [gapLabel] : []),
    ...forecastDates,
  ];
  const palette = ["#d97706", "#dc2626", "#2563eb", "#7c3aed"];
  const series = [{
    name: `牛號 ${cowId} 個體實測`,
    type: "line",
    data: [
      ...history.map((item) => item.milk_kg),
      ...(gapLabel ? [null] : []),
      ...forecastDates.map(() => null),
    ],
    connectNulls: false,
    itemStyle: { color: "#1b6b52" },
    lineStyle: { width: 3, color: "#1b6b52" },
    markLine: {
      silent: true,
      symbol: ["none", "none"],
      label: { formatter: "實測基準日" },
      lineStyle: { type: "dashed", color: "#64748b" },
      data: data.baseline_date ? [{ xAxis: data.baseline_date }] : [],
    },
  }];
  [...groups.entries()].forEach(([scenario, rows], index) => {
    const label = scenario === "model"
      ? "既有模型全群推估"
      : labels[scenario] || scenario;
    const daily = rows.sort((a, b) =>
      a.forecast_date.localeCompare(b.forecast_date)
    );
    series.push({
      name: `${label}｜牛號 ${cowId}`,
      type: "line",
      data: [
        ...new Array(Math.max(0, history.length - 1)).fill(null),
        history.at(-1)?.milk_kg ?? null,
        ...(gapLabel ? [null] : []),
        ...forecastDates.map((day) =>
          daily.find((row) => row.forecast_date === day)?.predicted_milk_kg ?? null
        ),
      ],
      connectNulls: false,
      smooth: true,
      lineStyle: { type: "dashed", width: 2, color: palette[index % palette.length] },
      itemStyle: { color: palette[index % palette.length] },
      markPoint: {
        symbolSize: 44,
        data: daily.filter((item) => item.warning_level !== "正常／觀察").map((item) => ({
          name: item.warning_level,
          coord: [item.forecast_date, item.predicted_milk_kg],
          value: item.warning_level,
          itemStyle: {
            color: item.warning_level === "高風險預警" ? "#dc2626" : "#d97706",
          },
        })),
      },
    });
  });
  simulationMilkChart.setOption({
    tooltip: {
      trigger: "axis",
      formatter: (items) => {
        const day = items[0]?.axisValue || "";
        if (day === gapLabel) {
          return `${day}<br>${baselineDate} 至 ${firstForecastDate} 之間沒有新增實測資料`;
        }
        const detail = records.find((row) =>
          String(row.cow_id) === cowId && row.forecast_date === day
        );
        return [
          day,
          ...items.map((item) =>
            `${item.marker}${item.seriesName}：${item.value ?? "—"}`
          ),
          detail
            ? `DIM 生理變化 ${detail.expected_natural_change_kg ?? "未估"} kg；` +
              `${detail.scenario_component_label} ${detail.scenario_extra_change_kg ?? "—"} kg`
            : "",
        ].filter(Boolean).join("<br>");
      },
    },
    legend: { data: series.map((item) => item.name) },
    grid: { left: 70, right: 35, bottom: 55 },
    dataZoom: [{ type: "inside" }, { type: "slider" }],
    xAxis: { type: "category", data: dates },
    yAxis: { type: "value", name: "個體乳量 (kg)", scale: true },
    series,
  }, { notMerge: true });
}

function renderSimulationThiChart(data, labels) {
  const records = data.records || [];
  if (!simulationThiChart) {
    simulationThiChart = echarts.init(
      document.getElementById("simulation-thi-chart")
    );
  }
  const firstDate = [...new Set(records.map((record) => record.forecast_date))].sort()[0];
  const firstDay = records.filter((record) => record.forecast_date === firstDate);
  const groups = new Map();
  firstDay.forEach((record) => {
    const key = record.scenario || "model";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(record);
  });
  const palette = ["#d97706", "#dc2626", "#2563eb", "#7c3aed"];
  const series = [...groups.entries()].map(([scenario, rows], index) => {
    const values = Array.from({ length: 24 }, (_, hour) => {
      const observed = rows
        .map((row) => row.thi_hourly?.[hour])
        .filter((value) => value != null && Number.isFinite(Number(value)))
        .map(Number);
      return observed.length
        ? observed.reduce((sum, value) => sum + value, 0) / observed.length
        : null;
    });
    const label = scenario === "model"
      ? "既有模型（無逐時 THI）"
      : labels[scenario] || scenario;
    const markers = [];
    const high = values.findIndex((value) => value != null && value >= 78);
    const moderate = values.findIndex((value) => value != null && value >= 72);
    if (moderate >= 0) markers.push({ coord: [moderate, values[moderate]], name: "THI≥72 觸發" });
    if (high >= 0) markers.push({ coord: [high, values[high]], name: "THI≥78 觸發" });
    return {
      name: label,
      type: "line",
      connectNulls: false,
      data: values,
      lineStyle: { type: "dashed", width: 2, color: palette[index % palette.length] },
      itemStyle: { color: palette[index % palette.length] },
      markPoint: { symbolSize: 48, data: markers },
      ...(index === 0 ? {
        markLine: {
          silent: true,
          symbol: ["none", "none"],
          data: [
            { yAxis: 68, name: "夜間散熱 68" },
            { yAxis: 72, name: "基礎警戒 72" },
            { yAxis: 78, name: "高熱警戒 78" },
          ],
          label: { formatter: (item) => item.name },
          lineStyle: { type: "dashed", color: "#64748b" },
        },
      } : {}),
    };
  });
  if (!series.length || !series.some((item) => item.data.some((value) => value != null))) {
    simulationThiChart.clear();
    document.getElementById("simulation-assumption").textContent +=
      " 此資料來源沒有逐時 THI，熱負荷圖不會以日均值補造逐時曲線。";
    return;
  }
  simulationThiChart.setOption({
    tooltip: {
      trigger: "axis",
      formatter: (items) => [
        `${firstDate} ${String(items[0]?.axisValue ?? "").padStart(2, "0")}:00`,
        ...items.map((item) => `${item.marker}${item.seriesName}：${item.value ?? "缺測"}`),
      ].join("<br>"),
    },
    legend: { data: series.map((item) => item.name) },
    grid: { left: 65, right: 35, bottom: 42 },
    xAxis: {
      type: "category",
      data: Array.from({ length: 24 }, (_, hour) => String(hour).padStart(2, "0")),
      name: "時段",
    },
    yAxis: { type: "value", name: "THI", scale: true },
    series,
  }, { notMerge: true });
}

function renderSimulationAlerts() {
  const data = latestSimulationData;
  const tbody = document.getElementById("simulation-alerts-tbody");
  const count = document.getElementById("simulation-alert-count");
  if (!data) return;
  const view = document.getElementById("simulation-alert-view").value;
  const filter = document.getElementById("simulation-alert-filter").value;
  const rank = {
    "高風險預警": 3,
    "中度提醒": 2,
    "情境待核對／資料不足": 1,
    "正常／觀察": 0,
  };
  const matchesFilter = (record) => {
    if (filter === "abnormal") return record.warning_level !== "正常／觀察";
    if (filter === "high") return record.warning_level === "高風險預警";
    if (filter === "medium") return record.warning_level === "中度提醒";
    if (filter === "insufficient") return record.warning_level === "情境待核對／資料不足";
    if (filter === "normal") return record.warning_level === "正常／觀察";
    return true;
  };
  const compareRecords = (a, b) =>
    (rank[b.warning_level] ?? 0) - (rank[a.warning_level] ?? 0) ||
    a.forecast_date.localeCompare(b.forecast_date) ||
    String(a.scenario || "").localeCompare(String(b.scenario || ""));
  const renderRecordRow = (record) => {
    const label = record.scenario
      ? data.scenario_labels?.[record.scenario] || record.scenario
      : "既有模型全群";
    const riskClass = record.warning_level === "高風險預警"
      ? "risk-high"
      : record.warning_level === "中度提醒"
        ? "risk-medium"
        : record.warning_level === "正常／觀察" ? "risk-low" : "risk-unknown";
    const slope = record.predicted_slope_kg_per_day;
    const thiSummary = `有效 ${record.valid_sensor_hours}/24h；THI≥72 ${record.thi72_hours}h；` +
      `THI≥78 ${record.thi78_hours}h；夜間 THI<68 最長連續 ` +
      `${record.night_thi_below68_max_consecutive_hours ?? "—"}h`;
    const naturalChange = record.expected_natural_change_kg == null
      ? "生理變化未估（DHI／DIM 不可用）"
      : `LMM 自然泌乳變化 ${record.expected_natural_change_kg > 0 ? "+" : ""}${record.expected_natural_change_kg} kg`;
    const scenarioChange = record.scenario_extra_change_kg == null
      ? "情境額外變化未拆分"
      : `${record.scenario_component_label}：${record.scenario_extra_change_kg > 0 ? "+" : ""}${record.scenario_extra_change_kg} kg`;
    const reasons = (record.trigger_reasons || []).map(escapeHtml).join("；") || "—";
    return `<tr>
      <td>${escapeHtml(label)}</td>
      <td>${escapeHtml(record.cow_id)}<br>${escapeHtml(record.forecast_date)}</td>
      <td>${record.predicted_milk_kg ?? "—"} kg/頭<br>斜率 ${slope > 0 ? "+" : ""}${slope ?? "—"} kg/頭/天<br><small>${escapeHtml(naturalChange)}<br>${escapeHtml(scenarioChange)}</small></td>
      <td>${thiSummary}</td>
      <td><span class="risk-pill ${riskClass}">${escapeHtml(record.warning_level)}</span>${record.data_quality_flags?.length ? `<br><small>${record.data_quality_flags.map(escapeHtml).join("；")}</small>` : ""}</td>
      <td><strong>觸發：</strong>${reasons}<br><strong>建議：</strong>${escapeHtml(record.recommended_actions)}</td>
    </tr>`;
  };

  if (view === "daily") {
    document.getElementById("simulation-alerts-thead").innerHTML =
      "<tr><th>情境</th><th>牛號／推估日</th><th>預測乳量／斜率</th><th>THI 熱負荷</th><th>預警等級</th><th>觸發原因／現場建議</th></tr>";
    document.getElementById("simulation-alert-view-note").textContent =
      "逐筆顯示每頭牛每日、各模擬情境的原始預警結果；可用篩選器只看異常或待核對紀錄。";
    const rows = [...(data.records || [])]
      .filter(matchesFilter)
      .sort(compareRecords);
    const highCount = rows.filter((record) => record.warning_level === "高風險預警").length;
    count.textContent = `顯示 ${rows.length} 筆｜高風險 ${highCount} 筆`;
    tbody.innerHTML = rows.length
      ? rows.map(renderRecordRow).join("")
      : '<tr><td colspan="6">目前沒有符合此篩選條件的紀錄。</td></tr>';
    return;
  }

  document.getElementById("simulation-alerts-thead").innerHTML =
    "<tr><th>牛號</th><th>區間最高／代表性預警</th><th>狀況天數（情境分開，可重疊）</th><th>代表數值</th><th>現場檢查建議</th><th>逐日明細</th></tr>";
  document.getElementById("simulation-alert-view-note").textContent =
    "各情境天數分開計算，可跨情境重疊，不代表同一現實日同時發生；斜率下滑是追查線索，若資料不足，整體等級仍以資料不足為準。";
  const cowGroups = new Map();
  (data.records || []).forEach((record) => {
    const cowId = String(record.cow_id);
    if (!cowGroups.has(cowId)) cowGroups.set(cowId, []);
    cowGroups.get(cowId).push(record);
  });
  const thresholds = data.alert_thresholds || {};
  const dropThreshold = Number(thresholds.milk_slope_drop_kg_per_day ?? -0.5);
  const summarizeDays = (records) => new Set(
    records.map((record) => record.forecast_date)
  ).size;
  const summaries = [...cowGroups.entries()].map(([cowId, records]) => {
    const representative = [...records].sort(compareRecords)[0];
    const dailyValues = (key) => records
      .map((record) => Number(record[key]))
      .filter(Number.isFinite);
    const milkValues = dailyValues("predicted_milk_kg");
    const slopeValues = dailyValues("predicted_slope_kg_per_day");
    const dates = {
      highHeat: summarizeDays(records.filter((record) =>
        record.scenario === "heat_stress" &&
        record.warning_level === "高風險預警" &&
        Number(record.thi78_hours) >= Number(thresholds.high_heat_hours ?? 6)
      )),
      milkDrop: summarizeDays(records.filter((record) =>
        record.scenario === "milk_drop" &&
        Number(record.predicted_slope_kg_per_day) <= dropThreshold
      )),
      insufficient: summarizeDays(records.filter((record) =>
        record.warning_level === "情境待核對／資料不足"
      )),
      normal: summarizeDays(records.filter((record) =>
        record.scenario === "normal" &&
        record.warning_level === "正常／觀察"
      )),
      medium: summarizeDays(records.filter((record) =>
        record.warning_level === "中度提醒"
      )),
    };
    const recommendedActions = representative?.recommended_actions || "依例巡查並核對現場紀錄。";
    return {
      cowId,
      records: records.sort(compareRecords),
      representative,
      dates,
      lowestMilk: milkValues.length ? Math.min(...milkValues) : null,
      highestMilk: milkValues.length ? Math.max(...milkValues) : null,
      mostNegativeSlope: slopeValues.length ? Math.min(...slopeValues) : null,
      recommendedActions,
    };
  }).filter((summary) => summary.records.some(matchesFilter))
    .sort((a, b) =>
      (rank[b.representative?.warning_level] ?? 0) -
        (rank[a.representative?.warning_level] ?? 0) ||
      a.cowId.localeCompare(b.cowId)
    );

  const highCowCount = summaries.filter((summary) =>
    summary.records.some((record) => record.warning_level === "高風險預警")
  ).length;
  count.textContent = `顯示 ${summaries.length} 頭｜區間含高風險 ${highCowCount} 頭`;
  tbody.innerHTML = summaries.length
    ? summaries.map((summary, index) => {
      const { cowId, records, representative, dates } = summary;
      const expanded = expandedSimulationCowIds.has(cowId);
      const riskClass = representative?.warning_level === "高風險預警"
        ? "risk-high"
        : representative?.warning_level === "中度提醒"
          ? "risk-medium"
          : representative?.warning_level === "正常／觀察" ? "risk-low" : "risk-unknown";
      const milkRange = summary.lowestMilk == null
        ? "乳量範圍 —"
        : `乳量 ${summary.lowestMilk.toFixed(2)}–${summary.highestMilk.toFixed(2)} kg/頭`;
      const slopeText = summary.mostNegativeSlope == null
        ? "最顯著斜率 —"
        : `最負斜率 ${summary.mostNegativeSlope > 0 ? "+" : ""}${summary.mostNegativeSlope.toFixed(3)} kg/頭/天`;
      return `<tr class="simulation-cow-summary-row">
        <td><strong>${escapeHtml(cowId)}</strong><br><small>${records.length} 筆情境／逐日紀錄</small></td>
        <td><span class="risk-pill ${riskClass}">${escapeHtml(representative?.warning_level || "資料不足")}</span><br><small>代表：${escapeHtml(representative?.scenario ? data.scenario_labels?.[representative.scenario] || representative.scenario : "既有模型全群")}</small></td>
        <td>高熱 ${dates.highHeat} 天；乳量下滑 ${dates.milkDrop} 天；資料不足 ${dates.insufficient} 天；正常 ${dates.normal} 天${dates.medium ? `；中度提醒 ${dates.medium} 天` : ""}</td>
        <td>${slopeText}<br>${milkRange}</td>
        <td>${escapeHtml(summary.recommendedActions)}</td>
        <td><button type="button" class="secondary-btn simulation-detail-toggle" data-cow-key="${escapeHtml(cowId)}" aria-expanded="${expanded}" aria-controls="simulation-cow-detail-${index}" onclick="toggleSimulationCowDetails(this)">${expanded ? "收合" : "展開"}逐日明細</button></td>
      </tr>
      <tr id="simulation-cow-detail-${index}" class="simulation-cow-detail-row" ${expanded ? "" : "hidden"}>
        <td colspan="6"><div class="simulation-cow-detail-wrap"><table>
          <thead><tr><th>情境</th><th>推估日</th><th>預測乳量／斜率</th><th>THI 熱負荷</th><th>預警等級／資料品質</th><th>觸發原因／現場建議</th></tr></thead>
          <tbody>${records.map(renderRecordRow).join("")}</tbody>
        </table></div></td>
      </tr>`;
    }).join("")
    : '<tr><td colspan="6">目前沒有符合此篩選條件的牛隻。</td></tr>';
}

function toggleSimulationCowDetails(button) {
  const cowId = button.dataset.cowKey;
  if (expandedSimulationCowIds.has(cowId)) expandedSimulationCowIds.delete(cowId);
  else expandedSimulationCowIds.add(cowId);
  renderSimulationAlerts();
}

function updateExpertModelMetrics(data) {
  document.getElementById("model-metrics").textContent =
    `使用模型：${data.model_name} ｜ 有效訓練樣本數：${data.training_samples} 天 ｜ ` +
    `測試集 MAE：${data.test_mae ?? "—"} kg/頭/天 ｜ ` +
    `零變化基準 MAE：${data.zero_change_baseline_mae ?? "—"} kg/頭/天 ｜ ` +
    `升降方向預測準確率：${data.direction_accuracy_pct != null ? `${data.direction_accuracy_pct}%` : "—"}`;
  document.getElementById("feature-weights-grid").innerHTML =
    (data.feature_importance || [])
      .map((item) => {
        const excluded = data.regression_diagnostics?.excluded_features || [];
        const notIndependentlyEstimated = excluded.includes(item.feature.replace(/ \(.*\)$/, ""));
        return `<div class="kpi-item"><div class="kpi-label">${escapeHtml(item.feature)}</div><div class="kpi-val">${item.weight >= 0 ? "+" : ""}${item.weight}</div>${notIndependentlyEstimated ? '<small class="muted-text">常數／共線，權重不可單獨解讀</small>' : ""}</div>`;
      })
      .join("");
  renderForecastCoefficientModel(data.regression_diagnostics);
}

function renderForecastCoefficientModel(diagnostics) {
  const summary = document.getElementById("forecast-coefficient-summary");
  const table = document.getElementById("forecast-coefficient-table");
  const chartElement = document.getElementById("forecast-coefficient-chart");
  if (!diagnostics?.available) {
    summary.textContent = diagnostics?.reason || "目前無可用係數推論資料。";
    table.innerHTML = "";
    if (forecastCoefficientChart) forecastCoefficientChart.clear();
    return;
  }

  const coefficients = diagnostics.coefficients || [];
  const plotRows = coefficients.filter(
    (item) => item.estimable && item.ci95 && item.coefficient != null
  );
  const pText = (value) => value == null ? "—" : Number(value).toExponential(2);
  summary.textContent =
    `訓練樣本 n=${diagnostics.n}｜R²=${diagnostics.r_squared ?? "—"}｜` +
    `${diagnostics.note || ""}`;
  table.innerHTML = `<table><thead><tr><th>模型項</th><th>係數 β</th><th>95% CI</th><th>p-value</th><th>模型 R²</th></tr></thead><tbody>${coefficients.map((item) => `
    <tr>
      <td>${escapeHtml(item.feature)}</td>
      <td>${item.coefficient ?? "不可估"}</td>
      <td>${item.ci95 ? `${item.ci95[0]} ～ ${item.ci95[1]}` : "不可估（常數／共線）"}</td>
      <td>${pText(item.p_value)}</td>
      <td>${diagnostics.r_squared ?? "—"}</td>
    </tr>`).join("")}</tbody></table>`;

  if (!forecastCoefficientChart) {
    forecastCoefficientChart = echarts.init(chartElement);
  }
  forecastCoefficientChart.setOption({
    tooltip: {
      trigger: "axis",
      formatter: (items) => {
        const index = items[0]?.dataIndex;
        const item = plotRows[index];
        if (!item) return "";
        return [
          escapeHtml(item.feature),
          `β=${item.coefficient}`,
          `95% CI=${item.ci95[0]} ～ ${item.ci95[1]}`,
          `p=${pText(item.p_value)}；R²=${diagnostics.r_squared ?? "—"}；n=${diagnostics.n}`,
        ].join("<br/>");
      },
    },
    grid: { left: 190, right: 34, top: 20, bottom: 38 },
    xAxis: { type: "value", name: "迴歸係數 β" },
    yAxis: { type: "category", data: plotRows.map((item) => item.feature), inverse: true },
    series: [
      {
        name: "係數",
        type: "bar",
        data: plotRows.map((item) => item.coefficient),
        itemStyle: {
          color: (params) => params.value < 0 ? "#b45309" : "#1b6b52",
        },
        markLine: {
          symbol: ["none", "none"],
          data: [{ xAxis: 0 }],
          lineStyle: { type: "dashed", color: "#64748b" },
        },
      },
      {
        name: "95% CI",
        type: "custom",
        data: plotRows.map((item, index) => [
          item.ci95[0], item.coefficient, item.ci95[1], index,
        ]),
        encode: { x: [0, 1, 2], y: 3 },
        renderItem: (params, api) => {
          const low = api.coord([api.value(0), api.value(3)]);
          const high = api.coord([api.value(2), api.value(3)]);
          const center = api.coord([api.value(1), api.value(3)]);
          const cap = 5;
          return {
            type: "group",
            children: [
              { type: "line", shape: { x1: low[0], y1: center[1], x2: high[0], y2: center[1] }, style: { stroke: "#172b24", lineWidth: 2 } },
              { type: "line", shape: { x1: low[0], y1: center[1] - cap, x2: low[0], y2: center[1] + cap }, style: { stroke: "#172b24", lineWidth: 2 } },
              { type: "line", shape: { x1: high[0], y1: center[1] - cap, x2: high[0], y2: center[1] + cap }, style: { stroke: "#172b24", lineWidth: 2 } },
            ],
          };
        },
        tooltip: { show: false },
      },
    ],
  }, true);
}

function renderSingleDateInspect() {
  const targetDate = document.getElementById("inspect-date").value;
  if (!targetDate) return;
  if (inspectWindowDate !== targetDate) {
    loadInspectWindow(targetDate);
    return;
  }
  const records = inspectRecords;
  const idx = records.findIndex((r) => r.date === targetDate);
  const kpiBox = document.getElementById("inspect-kpis");

  if (idx === -1) {
    kpiBox.innerHTML = `<div class="kpi-item"><div class="kpi-label">提示</div><div class="kpi-val">所選日期無紀錄</div></div>`;
    document.getElementById("inspect-gap-note").textContent =
      "所選日期在目前檢視對象的歷史資料中沒有紀錄。";
    if (inspectChart) inspectChart.clear();
    return;
  }

  const center = records[idx];
  const dateMap = new Map(records.map((record) => [record.date, record]));
  const windowDates = Array.from({ length: 15 }, (_, index) => index - 7).map((offset) => {
    const date = new Date(`${targetDate}T00:00:00Z`);
    date.setUTCDate(date.getUTCDate() + offset);
    return date.toISOString().slice(0, 10);
  });
  const windowRecords = windowDates.map((date) => dateMap.get(date) || null);
  const windowHeat = windowDates.map(
    (date) => nightHeatByMilkDate[date]?.night_heat_pct ?? null
  );
  const gapNote = document.getElementById("inspect-gap-note");
  if (center.day_gap == null) {
    gapNote.textContent = "這筆紀錄沒有前次乳量資料，無法計算日均變化。";
  } else if (center.day_gap > 1) {
    gapNote.textContent =
      `本筆乳量與前次紀錄相隔 ${center.day_gap} 天（前次日期 ${center.prev_date || "未知"}）。圖中的變化值為跨期間日均，不是單日增減；請勿直接套用單日預警門檻。`;
  } else {
    gapNote.textContent =
      `本筆與前次紀錄相隔 1 天（前次日期 ${center.prev_date || "未知"}），變化值可視為日對日增減。圖中夜間熱緊迫比例來自所選乳量日期的前一晚。`;
  }

  kpiBox.innerHTML = [
    { label: "診斷日期與對象", val: `${center.date}（${center.target}）` },
    { label: "當日乳量", val: center.milk != null ? `${center.milk} kg` : "—" },
    { label: "乳量日均變化", val: center.slope != null ? `${center.slope >= 0 ? "+" : ""}${center.slope} kg/頭/天` : "—" },
    { label: "前次紀錄間隔", val: center.day_gap == null ? "無前次紀錄" : `${center.day_gap} 天` },
    {
      label: "前晚 THI ≥ 78 時段",
      val: windowHeat[7] == null ? "無有效感測資料" : `${windowHeat[7]}%`,
    },
    { label: "當夜 THI<68 最長降溫", val: center.night_thi_below68_longest_hours == null ? "—" : `${center.night_thi_below68_longest_hours} 小時` },
    { label: "前 7 日平均乳量偏差", val: center.milk_deviation_7d == null ? "—" : `${center.milk_deviation_7d > 0 ? "+" : ""}${center.milk_deviation_7d} kg` },
    { label: "所屬乳價季別", val: center.season },
  ]
    .map((k) => `<div class="kpi-item"><div class="kpi-label">${k.label}</div><div class="kpi-val">${k.val}</div></div>`)
    .join("");

  if (!inspectChart) inspectChart = echarts.init(document.getElementById("inspect-chart"));
  inspectChart.setOption({
    tooltip: { trigger: "axis" },
    legend: { data: ["每日乳量 (kg/頭)", "乳量日均變化 (kg/頭/天)", "前晚 THI ≥ 78 時段 (%)"] },
    xAxis: {
      type: "category",
      data: windowDates,
      axisLabel: {
        formatter: (date) => date === targetDate ? `{selected|${date.slice(5)}}` : date.slice(5),
        rich: { selected: { color: "#b45309", fontWeight: "bold" } },
      },
    },
    yAxis: [
      { type: "value", name: "乳量 (kg/頭)", scale: true },
      { type: "value", name: "日均變化 (kg/頭/天)" },
      { type: "value", name: "前晚熱時段 (%)", min: 0, max: 100, offset: 55 },
    ],
    grid: { right: 88 },
    series: [
      {
        name: "每日乳量 (kg/頭)",
        type: "line",
        data: windowRecords.map((record) => record?.milk ?? null),
        smooth: true,
        connectNulls: false,
        itemStyle: { color: "#1b6b52" },
      },
      {
        name: "乳量日均變化 (kg/頭/天)",
        type: "bar",
        yAxisIndex: 1,
        data: windowRecords.map((record) => ({
          value: record?.slope ?? null,
          itemStyle: { color: record?.slope < 0 ? "#dc2626" : "#2a9d8f" },
        })),
      },
      {
        name: "前晚 THI ≥ 78 時段 (%)",
        type: "line",
        yAxisIndex: 2,
        data: windowHeat,
        connectNulls: false,
        symbol: "emptyCircle",
        itemStyle: { color: "#d97706" },
        lineStyle: { type: "dashed", width: 2 },
      },
    ],
  });
}

async function loadInspectWindow(targetDate) {
  const date = new Date(`${targetDate}T00:00:00Z`);
  const start = new Date(date);
  const end = new Date(date);
  start.setUTCDate(start.getUTCDate() - 7);
  end.setUTCDate(end.getUTCDate() + 7);
  const clamp = (value) => value.toISOString().slice(0, 10);
  const qs = new URLSearchParams({
    cow_id: document.getElementById("trend-cow-select").value,
    season: "全部季節",
    start_date: clamp(start) < "2025-11-01" ? "2025-11-01" : clamp(start),
    end_date: clamp(end) > "2026-10-31" ? "2026-10-31" : clamp(end),
  });
  try {
    const data = await fetchJson(`/api/overview?${qs}`);
    inspectRecords = data.records || [];
    nightHeatByMilkDate = Object.fromEntries(
      inspectRecords.map((record) => [
        record.date,
        { night_heat_pct: record.night_thi78_pct },
      ])
    );
    inspectWindowDate = targetDate;
    renderSingleDateInspect();
  } catch (error) {
    inspectRecords = [];
    inspectWindowDate = null;
    document.getElementById("inspect-gap-note").textContent =
      `前後 7 日資料載入失敗：${error.message}`;
  }
}

window.addEventListener("resize", () => {
  resizeCharts();
});

(async function boot() {
  const results = await Promise.allSettled([
    initCowOptions(),
    loadCore1Summary(),
    loadResearchGallery(),
    loadExpertAnalytics(),
    loadModelMetrics(),
    loadMilkModelAudit(),
  ]);
  const failures = results.filter((result) => result.status === "rejected");
  if (failures.length) {
    failures.forEach((result) => {
      console.error("首頁區塊初始化失敗", result.reason);
    });
    if (document.getElementById("cloud-storage-banner").classList.contains("hidden")) {
      showStatusNotice("部分資料區塊暫時無法載入；其他已成功的資料仍可檢視。");
    }
  }
})();

async function loadModelMetrics() {
  try {
    const data = await fetchJson("/api/forecast?horizon_days=1");
    updateExpertModelMetrics(data);
  } catch (error) {
    document.getElementById("model-metrics").textContent =
      `模型驗證指標載入失敗：${error.message}`;
  }
}

async function loadYieldResiduals() {
  const note = document.getElementById("yield-residual-model-note");
  note.textContent = "正在載入 DHI 對齊與 LMM 乳量殘差分析…";
  try {
    yieldResidualData = await fetchJson("/api/yield-residuals");
    renderYieldResiduals();
  } catch (error) {
    showRetryError(note, error, loadYieldResiduals);
  }
}

async function loadMilkModelAudit() {
  const note = document.getElementById("milk-model-audit-note");
  note.textContent = "正在載入分段模型健檢與稽核資料…";
  try {
    const [summary, step4] = await Promise.all([
      fetchJson("/api/audit/summary"),
      fetchJson("/api/thi/step4"),
    ]);
    milkModelAuditData = summary;
    thiStep4Data = step4;
    renderMilkModelAudit();
    renderThiStep4();
    await loadAuditRecords(1);
  } catch (error) {
    showRetryError(note, error, loadMilkModelAudit);
  }
}

function renderMilkModelAudit() {
  if (!milkModelAuditData) return;
  const data = milkModelAuditData;
  const note = document.getElementById("milk-model-audit-note");
  if (!data.available) {
    note.textContent = data.reason || "目前沒有可用的模型稽核資料。";
    return;
  }
  note.textContent =
    `Quadratic 分段基線與 Wood 曲線並行；舒適期定義 ${data.comfort_threshold}。` +
    ` fit_status 評估擬合狀態，fit_method／Fallback 僅說明基線來源。`;

  const coverage = data.core_250d_coverage || {};
  const kpiItems = [
    ["250 天核心牛隻", `${coverage.core_cows ?? 0} / ${coverage.total_cows ?? 0} 頭`],
    ["核心牛群紀錄涵蓋", `${coverage.core_records ?? 0} / ${coverage.total_records ?? 0} 筆（${coverage.record_share == null ? "—" : `${(coverage.record_share * 100).toFixed(1)}%`}）`],
    ["AM/PM 錯置檢核", "停用"],
  ];
  document.getElementById("milk-model-audit-kpis").innerHTML = kpiItems.map(([label, value]) =>
    `<div class="kpi-item"><div class="kpi-label">${escapeHtml(label)}</div><div class="kpi-val">${escapeHtml(value)}</div></div>`
  ).join("");

  const renderCounts = (id, counts) => {
    document.getElementById(id).innerHTML = Object.entries(counts || {})
      .map(([label, count]) =>
        `<span class="audit-count"><strong>${escapeHtml(label)}</strong><span>${escapeHtml(count)}</span></span>`
      ).join("") || '<span class="muted-text">無資料</span>';
  };
  renderCounts("milk-fit-status-distribution", data.fit_status_distribution);
  renderCounts("milk-fit-method-distribution", data.fit_method_distribution);
  renderCounts("milk-fallback-reason-distribution", data.fallback_reason_distribution);

  const health = data.health_summary || [];
  renderMilkAuditTable("milk-fit-fail-list", health.filter((row) =>
    row.fit_status === "FAIL"
  ), ["cow_id", "segment_id", "fit_method", "fallback_reason", "comfort_mean_residual"]);
  renderMilkAuditTable(
    "milk-audit-rmse-ranking",
    data.comfort_rmse_top10 || [],
    ["cow_id", "segment_id", "comfort_rmse", "comfort_r2", "fit_status"]
  );
  renderMilkAuditTable(
    "milk-audit-diff-ranking",
    data.model_diff_rmse_top10 || [],
    ["cow_id", "segment_id", "model_diff_rmse", "fit_method", "fallback_used"]
  );
  renderMilkAuditTable(
    "milk-audit-cross-parity",
    data.cross_parity_missing_early_cows || [],
    ["cow_id", "parities", "segment_count", "crosses_parity", "missing_early_ramp_segments"]
  );
}

function renderThiStep4() {
  const container = document.getElementById("thi-step4-results");
  if (!thiStep4Data) return;
  const cohorts = {
    legacy: "舊版母體",
    cleaned_all: "清理後全體",
    core_herd: "核心牛群",
  };
  const rows = Object.entries(thiStep4Data.best_correlations || {});
  const table = rows.length
    ? `<table><thead><tr><th>群組</th><th>指標</th><th>最佳 Lag</th><th>n</th><th>Pearson r</th><th>Linear slope</th></tr></thead><tbody>${rows.map(([cohort, item]) =>
      `<tr><td>${escapeHtml(cohorts[cohort] || cohort)}</td><td>${escapeHtml(item.metric)}</td><td>${escapeHtml(item.lag_days)}</td><td>${escapeHtml(item.n)}</td><td>${escapeHtml(item.pearson_r)}</td><td>${escapeHtml(item.linear_slope)}</td></tr>`
    ).join("")}</tbody></table>`
    : '<p class="muted-text">尚無 Step 4 指標。</p>';
  const impact = thiStep4Data.exclusion_impact || {};
  const excluded = Array.isArray(impact.excluded_cows)
    ? impact.excluded_cows.join(", ")
    : "—";
  container.innerHTML = `<p class="data-gap-note">探索性結果，非因果結論。排除影響：${escapeHtml(excluded)}；最大 |Δr|=${escapeHtml(impact.max_abs_delta_r ?? "—")}，最大 |Δ係數|=${escapeHtml(impact.max_abs_delta_linear_coef ?? "—")}。</p>${table}`;
}

async function loadAuditRecords(page = 1) {
  const status = document.getElementById("milk-audit-records-status");
  status.textContent = "正在載入明細…";
  const params = new URLSearchParams({ page: String(page), limit: "200" });
  const cowId = document.getElementById("milk-audit-cow").value.trim();
  const segmentId = document.getElementById("milk-audit-segment").value.trim();
  const startDate = document.getElementById("milk-audit-date-start").value;
  const endDate = document.getElementById("milk-audit-date-end").value;
  const fitStatus = document.getElementById("milk-audit-fit-status").value;
  if (cowId) params.set("cow_id", cowId);
  if (segmentId) params.set("segment_id", segmentId);
  if (startDate) params.set("start_date", startDate);
  if (endDate) params.set("end_date", endDate);
  if (fitStatus) params.set("fit_status", fitStatus);
  if (document.getElementById("milk-audit-core").value === "core") {
    params.set("core_only", "true");
  }
  try {
    milkAuditRecordsPage = await fetchJson(`/api/audit/records?${params}`);
    status.textContent = "";
    renderMilkAuditTable(
      "milk-audit-records-table",
      milkAuditRecordsPage.items || [],
      ["date", "cow_id", "segment_id", "dim", "daily_milk", "fit_status", "is_outlier_modeling"],
      milkAuditRecordsPage.limit
    );
    renderAuditPagination();
    drawMilkModelAuditChart();
  } catch (error) {
    showRetryError(status, error, () => loadAuditRecords(page));
  }
}

function renderAuditPagination() {
  const container = document.getElementById("milk-audit-pagination");
  const { page, limit, total } = milkAuditRecordsPage;
  const pageCount = Math.max(1, Math.ceil(total / limit));
  const label = document.createElement("span");
  label.textContent = `第 ${page} / ${pageCount} 頁，共 ${total.toLocaleString()} 筆`;
  const previous = document.createElement("button");
  previous.type = "button";
  previous.className = "secondary-btn";
  previous.textContent = "上一頁";
  previous.disabled = page <= 1;
  previous.addEventListener("click", () => loadAuditRecords(page - 1));
  const next = document.createElement("button");
  next.type = "button";
  next.className = "secondary-btn";
  next.textContent = "下一頁";
  next.disabled = page >= pageCount;
  next.addEventListener("click", () => loadAuditRecords(page + 1));
  container.replaceChildren(previous, label, next);
}

function drawMilkModelAuditChart() {
  const data = milkModelAuditData;
  if (!data) return;
  const plotted = milkAuditRecordsPage.items || [];
  const chartElement = document.getElementById("milk-model-audit-chart");
  const chartNote = document.getElementById("milk-model-audit-chart-note");
  const cowId = document.getElementById("milk-audit-cow").value.trim();
  if (!cowId) {
    milkModelAuditChart?.clear();
    chartNote.textContent = "請輸入牛號以繪製個體曲線；明細可先瀏覽全體資料。";
    return;
  }
  chartNote.textContent = "";
  if (!milkModelAuditChart) milkModelAuditChart = echarts.init(chartElement);
  if (!plotted.length) {
    milkModelAuditChart.clear();
    chartElement.setAttribute("aria-label", "目前篩選條件沒有模型紀錄");
    return;
  }
  const dates = plotted.map((row) => row.date);
  const intervals = (predicate, color, label) => {
    const found = [];
    for (let index = 0; index < plotted.length;) {
      if (!predicate(plotted[index])) {
        index += 1;
        continue;
      }
      const first = index;
      while (index + 1 < plotted.length && predicate(plotted[index + 1])) index += 1;
      found.push([{
        xAxis: dates[first],
        name: label,
        itemStyle: { color },
        label: { show: true, formatter: label, color: "#475569", fontSize: 10 },
      }, { xAxis: dates[index] }]);
      index += 1;
    }
    return found;
  };
  const backgroundAreas = [
    ...intervals((row) => Number(row.thi_mean) < 68, "rgba(34, 197, 94, 0.10)", "舒適 THI<68"),
    ...intervals((row) => Number(row.thi_mean) >= 78, "rgba(239, 68, 68, 0.10)", "熱緊迫 THI≥78"),
  ];
  const gaps = plotted.filter((row) => Number(row.gap_days) >= 7)
    .map((row) => ({ xAxis: row.date, name: `分段 ${row.segment_id}` }));
  const recordByDate = new Map(plotted.map((row) => [row.date, row]));
  milkModelAuditChart.setOption({
    animation: false,
    tooltip: {
      trigger: "axis",
      formatter: (params) => {
        const row = recordByDate.get(String(params?.[0]?.axisValue));
        if (!row) return "";
        const values = params.map((item) =>
          `${item.marker}${escapeHtml(item.seriesName)}：${item.value?.[1] ?? item.value ?? "—"}`
        ).join("<br>");
        return `${escapeHtml(row.date)}｜牛號 ${escapeHtml(row.cow_id)}｜Segment ${escapeHtml(row.segment_id)}` +
          `<br>${values}<br>outlier_reason：${escapeHtml(row.outlier_reason || "—")}` +
          `<br>fit_status：${escapeHtml(row.fit_status || "—")}｜fit_method：${escapeHtml(row.fit_method || "—")}` +
          `<br>fallback_used：${escapeHtml(row.fallback_used)}｜fallback_reason：${escapeHtml(row.fallback_reason || "—")}`;
      },
    },
    legend: { data: ["實際乳量", "pred_quad", "pred_wood", "殘差", "建模排除點"] },
    grid: { left: 64, right: 64, top: 48, bottom: 74 },
    dataZoom: [{ type: "inside" }, { type: "slider" }],
    xAxis: { type: "category", data: dates, axisLabel: { hideOverlap: true } },
    yAxis: [
      { type: "value", name: "乳量 (kg)", scale: true },
      { type: "value", name: "殘差 (kg)", scale: true },
    ],
    series: [
      {
        name: "實際乳量", type: "line", connectNulls: false, showSymbol: false,
        data: plotted.map((row) => row.daily_milk),
        lineStyle: { color: "#2563eb", width: 2 },
        markArea: { silent: true, data: backgroundAreas },
        markLine: {
          silent: true, symbol: ["none", "none"], lineStyle: { color: "#dc2626", type: "dashed" },
          data: gaps,
        },
      },
      {
        name: "pred_quad", type: "line", connectNulls: false, showSymbol: false,
        data: plotted.map((row) => row.pred_quad),
        lineStyle: { color: "#16a34a", type: "dashed", width: 2 },
      },
      {
        name: "pred_wood", type: "line", connectNulls: false, showSymbol: false,
        data: plotted.map((row) => row.pred_wood),
        lineStyle: { color: "#c2410c", width: 2 },
      },
      {
        name: "殘差", type: "line", yAxisIndex: 1, connectNulls: false,
        showSymbol: false, data: plotted.map((row) => row.residual_quad),
        lineStyle: { color: "#eab308", width: 1.5 },
        markLine: { silent: true, symbol: ["none", "none"], data: [{ yAxis: 0 }] },
      },
      {
        name: "建模排除點", type: "scatter",
        data: plotted.flatMap((row) => row.is_outlier_modeling
          ? [[row.date, row.daily_milk]] : []),
        symbol: "circle", symbolSize: 9,
        itemStyle: { color: "#fff", borderColor: "#dc2626", borderWidth: 2 },
      },
    ],
  }, { notMerge: true });
}

function renderMilkAuditTable(containerId, rows, columns, limit = 30) {
  const container = document.getElementById(containerId);
  if (!rows?.length) {
    container.innerHTML = '<p class="muted-text">無符合資料</p>';
    return;
  }
  const shown = rows.slice(0, limit);
  container.innerHTML = `<table><thead><tr>${columns.map((key) =>
    `<th>${escapeHtml(key)}</th>`
  ).join("")}</tr></thead><tbody>${shown.map((row) =>
    `<tr>${columns.map((key) =>
      `<td>${escapeHtml(Array.isArray(row[key]) ? row[key].join(", ") : row[key] ?? "—")}</td>`
    ).join("")}</tr>`
  ).join("")}</tbody></table>` +
    (rows.length > limit ? `<p class="muted-text">顯示前 ${limit} 筆；完整資料可由上方匯出。</p>` : "");
}

function exportMilkModelAudit(format) {
  const key = document.getElementById("milk-audit-export-dataset").value;
  const rows = milkModelAuditData?.[key] || [];
  const content = format === "json"
    ? JSON.stringify(rows, null, 2)
    : `\uFEFF${toCsv(rows)}`;
  const blob = new Blob([content], {
    type: format === "json" ? "application/json;charset=utf-8" : "text/csv;charset=utf-8",
  });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `${key}.${format}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function toCsv(rows) {
  if (!rows.length) return "";
  const columns = [...new Set(rows.flatMap((row) => Object.keys(row)))];
  const cell = (value) => {
    const text = Array.isArray(value) ? value.join("|") :
      value && typeof value === "object" ? JSON.stringify(value) : String(value ?? "");
    return `"${text.replace(/"/g, '""')}"`;
  };
  return [columns.map(cell).join(","), ...rows.map((row) =>
    columns.map((column) => cell(row[column])).join(",")
  )].join("\r\n");
}

function renderYieldResiduals() {
  if (!yieldResidualData) return;
  const data = yieldResidualData;
  const note = document.getElementById("yield-residual-model-note");
  const kpis = document.getElementById("yield-residual-kpis");
  const associations = document.getElementById("yield-residual-associations");
  const records = data.records || [];
  const select = document.getElementById("yield-residual-cow-select");
  if (!data.available) {
    showRetryError(
      note,
      new Error(data.reason || data.error || "LMM 無法估計；請檢查 DHI 與舒適期資料。"),
      loadYieldResiduals,
    );
    kpis.innerHTML = "";
    associations.innerHTML = "";
    document.getElementById("yield-residual-association-summary").textContent = "";
    document.getElementById("yield-residual-association-grid").innerHTML = "";
    select.replaceChildren(new Option("目前沒有可用的個體資料", ""));
    select.disabled = true;
    yieldResidualAssociationCharts.forEach((chart) => chart.dispose());
    yieldResidualAssociationCharts = [];
    if (yieldResidualChart) yieldResidualChart.clear();
    if (yieldResidualSensitivityChart) yieldResidualSensitivityChart.clear();
    return;
  }

  const previousCow = select.value;
  const cowIds = [...new Set(records.map((row) => row.cow_id).filter(Boolean))]
    .sort((a, b) => String(a).localeCompare(String(b)));
  select.disabled = false;
  select.innerHTML = [
    '<option value="">選擇個體牛隻</option>',
    ...cowIds.map((cowId) =>
      `<option value="${escapeHtml(cowId)}">牛號 ${escapeHtml(cowId)}</option>`
    ),
  ].join("");
  select.value = cowIds.includes(previousCow) ? previousCow : cowIds[0] || "";
  const selectedCow = select.value;

  const overall = data.overall_residuals || {};
  const high = data.high_heat_residuals?.daily_mean_thi_gt_78 || {};
  const aligned = data.alignment_counts?.aligned || 0;
  const kpiItems = [
    ["舒適期訓練", `${data.training_samples} 筆／${data.training_cows} 頭`],
    ["可計算殘差", `${data.prediction_samples} 筆`],
    ["DHI 對齊個體日", `${aligned} 筆`],
    ["整體平均殘差", overall.mean == null ? "—" : `${overall.mean} kg/頭/天`],
    ["平均 THI>78 殘差", high.mean == null ? "無高熱樣本" : `${high.mean} kg/頭/天（n=${high.n}）`],
  ];
  kpis.innerHTML = kpiItems.map(([label, value]) =>
    `<div class="kpi-item"><div class="kpi-label">${escapeHtml(label)}</div><div class="kpi-val">${escapeHtml(value)}</div></div>`
  ).join("");

  const fixedEffects = (data.fixed_effects || [])
    .map((item) => `${item.term}=${item.estimate}`)
    .join("；");
  note.textContent =
    `${data.model}｜舒適期 ${data.comfort_threshold}｜訓練 n=${data.training_samples}，牛隻 ${data.training_cows} 頭｜` +
    `隨機截距變異=${data.random_intercept_variance}，殘差變異=${data.residual_variance}。固定效果：${fixedEffects}。` +
    ` ${data.dim_alignment_note}`;

  const exposureDefinitions = {
    thi_mean: ["每日平均 THI", "日內有效牛舍逐時 THI 平均，反映整體日熱負荷。"],
    thi_max: ["每日最高 THI", "當日有效逐時 THI 的最高值；對單一尖峰敏感。"],
    thi72_hours: ["THI≥72 時數", "當日逐時 THI 達 72 的有效時數。"],
    thi72_longest_hours: ["THI≥72 最長連續時數", "當日逐時 THI≥72 的最長連續區段。"],
    thi72_pct: ["THI≥72 時數比例", "THI≥72 時數占當日有效感測時數比例。"],
    thi72_excess_unit_hours: ["THI≥72 超額累積", "逐時加總 max(THI−72, 0)，單位 THI-unit-hours。"],
    thi78_hours: ["THI≥78 時數", "當日逐時 THI 達 78 的有效時數。"],
    thi78_longest_hours: ["THI≥78 最長連續時數", "當日逐時 THI≥78 的最長連續區段。"],
    thi78_pct: ["THI≥78 時數比例", "THI≥78 時數占當日有效感測時數比例。"],
    thi78_excess_unit_hours: ["THI≥78 超額累積", "逐時加總 max(THI−78, 0)，單位 THI-unit-hours。"],
    night_thi72_hours: ["夜間 THI≥72 時數", "18:00–翌日 06:00 夜間逐時 THI 達 72 的有效時數。"],
    night_thi72_longest_hours: ["夜間 THI≥72 最長連續時數", "夜間逐時 THI≥72 的最長連續區段。"],
    night_thi72_excess_unit_hours: ["夜間 THI≥72 超額累積", "夜間逐時加總 max(THI−72, 0)，單位 THI-unit-hours。"],
    night_thi72_pct: ["夜間 THI≥72 時數比例", "THI≥72 時數占該夜有效感測時數比例。"],
    night_thi78_hours: ["夜間 THI≥78 時數", "18:00–翌日 06:00 夜間逐時 THI 達 78 的有效時數。"],
    night_thi78_longest_hours: ["夜間 THI≥78 最長連續時數", "夜間逐時 THI≥78 的最長連續區段。"],
    night_thi78_excess_unit_hours: ["夜間 THI≥78 超額累積", "夜間逐時加總 max(THI−78, 0)，單位 THI-unit-hours。"],
    night_thi78_pct: ["夜間 THI≥78 時數比例", "THI≥78 時數占該夜有效感測時數比例。"],
    night_thi_below68_longest_hours: ["夜間 THI<68 最長連續時數", "18:00–翌日 06:00 連續 THI<68 最長時數，作為散熱恢復描述指標。"],
  };
  const strongest = data.strongest_association;
  const strongestNegative = data.strongest_negative_heat_association;
  const strongestText = strongest
    ? `最大 |r|：${exposureDefinitions[strongest.exposure]?.[0] || strongest.exposure} ` +
      `L${strongest.lag_days}，r=${strongest.correlation}（n=${strongest.n_days} 日期）。`
    : "目前沒有足夠日期估計可排序的 THI 關聯。";
  const negativeText = strongestNegative
    ? `最負向熱負荷關聯：${exposureDefinitions[strongestNegative.exposure]?.[0] || strongestNegative.exposure} ` +
      `L${strongestNegative.lag_days}，r=${strongestNegative.correlation}（n=${strongestNegative.n_days} 日期）。`
    : "目前沒有可估計的負向熱負荷關聯。";
  document.getElementById("yield-residual-association-summary").textContent =
    `${strongestText} ${negativeText} 這些是日期平均殘差的探索性相關，不代表影響或因果；` +
    `共比較 ${(data.associations || []).length} 個指標／滯後組合，未作多重比較校正，各指標有效日期數不同。`;
  associations.innerHTML = `
    <table>
      <thead><tr><th>THI 指標</th><th>滯後日數</th><th>有效日期 n</th><th>Pearson r</th><th>斜率（kg／單位）</th></tr></thead>
      <tbody>${(data.associations || []).map((item) => `
        <tr>
          <td>${escapeHtml(exposureDefinitions[item.exposure]?.[0] || item.exposure)}</td>
          <td>L${item.lag_days}</td><td>${item.n_days}</td>
          <td>${item.correlation ?? "—"}</td>
          <td>${item.slope_kg_per_exposure_unit ?? "—"}</td>
        </tr>`).join("")}</tbody>
    </table>`;
  renderYieldResidualAssociationCharts(
    data.associations || [],
    exposureDefinitions
  );
  renderIndividualHeatSensitivity(data);

  let plotted = records.filter((row) =>
    String(row.cow_id) === selectedCow
  );
  plotted = plotted.filter((row) => row.date).sort((a, b) =>
    a.date.localeCompare(b.date)
  );
  if (!yieldResidualChart) {
    yieldResidualChart = echarts.init(
      document.getElementById("yield-residual-chart")
    );
  }
  yieldResidualChart.setOption({
    tooltip: { trigger: "axis" },
    legend: { data: ["實際乳量", "期望乳量", "乳量殘差"] },
    dataZoom: [{ type: "inside" }, { type: "slider" }],
    xAxis: { type: "category", data: plotted.map((row) => row.date) },
    yAxis: [
      { type: "value", name: "乳量 (kg/頭)" },
      { type: "value", name: "殘差 (kg/頭)", scale: true },
    ],
    series: [
      {
        name: "實際乳量",
        type: "line",
        connectNulls: false,
        showSymbol: false,
        data: plotted.map((row) => row.daily_milk),
      },
      {
        name: "期望乳量",
        type: "line",
        connectNulls: false,
        showSymbol: false,
        data: plotted.map((row) => row.expected_yield),
        lineStyle: { type: "dashed" },
      },
      {
        name: "乳量殘差",
        type: "line",
        yAxisIndex: 1,
        connectNulls: false,
        showSymbol: false,
        data: plotted.map((row) => row.yield_residual),
        markLine: {
          silent: true,
          symbol: ["none", "none"],
          data: [{ yAxis: 0 }],
        },
      },
    ],
  }, { notMerge: true });
}

function renderYieldResidualAssociationCharts(associations, definitions) {
  const grid = document.getElementById("yield-residual-association-grid");
  yieldResidualAssociationCharts.forEach((chart) => chart.dispose());
  yieldResidualAssociationCharts = [];
  const byExposure = new Map();
  (associations || []).forEach((item) => {
    if (!byExposure.has(item.exposure)) byExposure.set(item.exposure, []);
    byExposure.get(item.exposure).push(item);
  });
  const metrics = Object.keys(definitions).filter((metric) =>
    byExposure.has(metric)
  );
  grid.innerHTML = metrics.map((metric) => `
    <article class="residual-association-card">
      <h4>${escapeHtml(definitions[metric][0])}</h4>
      <p class="muted-text">${escapeHtml(definitions[metric][1])}</p>
      <div id="residual-association-${metric}" class="residual-association-chart"></div>
    </article>
  `).join("");
  metrics.forEach((metric) => {
    const rows = [...byExposure.get(metric)].sort(
      (a, b) => a.lag_days - b.lag_days
    );
    const chart = echarts.init(
      document.getElementById(`residual-association-${metric}`)
    );
    chart.setOption({
      tooltip: {
        trigger: "axis",
        formatter: (items) => {
          const item = rows[items[0]?.dataIndex];
          return item
            ? `${escapeHtml(definitions[metric][0])} × L${item.lag_days}` +
              `<br/>Pearson r=${item.correlation ?? "—"}` +
              `<br/>斜率=${item.slope_kg_per_exposure_unit ?? "—"} kg／單位` +
              `<br/>有效日期 n=${item.n_days}`
            : "";
        },
      },
      grid: { left: 56, right: 20, top: 18, bottom: 44 },
      xAxis: {
        type: "category",
        data: rows.map((item) => `L${item.lag_days}`),
      },
      yAxis: {
        type: "value",
        name: "Pearson r",
        min: -1,
        max: 1,
      },
      series: [{
        name: "Pearson r",
        type: "line",
        data: rows.map((item) => item.correlation),
        connectNulls: false,
        showSymbol: true,
        symbolSize: 7,
        lineStyle: { color: "#356548", width: 2 },
        itemStyle: { color: "#356548" },
        markLine: {
          silent: true,
          symbol: ["none", "none"],
          lineStyle: { type: "dashed", color: "#64748b" },
          data: [{ yAxis: 0 }],
        },
      }],
    });
    yieldResidualAssociationCharts.push(chart);
  });
}

function renderIndividualHeatSensitivity(data) {
  const note = document.getElementById("individual-heat-sensitivity-note");
  const association = data.strongest_negative_heat_association;
  const rows = [...(data.individual_heat_sensitivities || [])]
    .filter((row) => row.correlation != null && row.n_days >= 15)
    .sort((a, b) => a.correlation - b.correlation)
    .slice(0, 20);
  if (!yieldResidualSensitivityChart) {
    yieldResidualSensitivityChart = echarts.init(
      document.getElementById("individual-heat-sensitivity-chart")
    );
  }
  if (!association || !rows.length) {
    note.textContent =
      "沒有足夠的個體日與負向熱負荷關聯可作探索性排序；不以原始斜率替代 LMM 殘差。";
    yieldResidualSensitivityChart.clear();
    return;
  }
  note.textContent =
    `每頭牛以個體殘差對 ${association.exposure} L${association.lag_days} 計算描述性 Pearson r；` +
    `顯示最多 20 頭且每頭至少 15 個配對日期（排序不代表因果或診斷）。`;
  yieldResidualSensitivityChart.setOption({
    tooltip: {
      trigger: "axis",
      formatter: (items) => {
        const row = rows[items[0]?.dataIndex];
        return row
          ? `牛號 ${escapeHtml(row.cow_id)}<br/>r=${row.correlation}` +
            `<br/>β=${row.slope_kg_per_exposure_unit} kg／單位` +
            `<br/>配對日期 n=${row.n_days}`
          : "";
      },
    },
    grid: { left: 72, right: 24, top: 16, bottom: 40 },
    xAxis: { type: "value", name: "Pearson r", min: -1, max: 1 },
    yAxis: {
      type: "category",
      inverse: true,
      data: rows.map((row) => `牛號 ${row.cow_id}`),
    },
    series: [{
      type: "bar",
      data: rows.map((row) => row.correlation),
      itemStyle: {
        color: (params) => params.value < 0 ? "#b45309" : "#356548",
      },
      markLine: {
        silent: true,
        symbol: ["none", "none"],
        data: [{ xAxis: 0 }],
      },
    }],
  }, { notMerge: true });
}

async function loadResearchGallery() {
  try {
    const data = await fetchJson("/api/research-gallery");

    const glossaryEl = document.getElementById("indicator-glossary");
    if (glossaryEl) {
      glossaryEl.innerHTML = (data.glossary || [])
        .map(
          (g) => `
          <div class="glossary-card">
            <div class="glossary-term">${g.term}</div>
            <div class="glossary-desc">${g.desc}</div>
          </div>`
        )
        .join("");
    }

    const container = document.getElementById("research-gallery");
    const charts = data.charts || [];
    if (!charts.length) {
      container.innerHTML = `<p class="muted-text">尚未找到已產生的分析圖表，請先執行分析腳本並確認輸出圖檔。</p>`;
      return;
    }
    container.innerHTML = charts
      .map(
        (c) => `
        <article class="gallery-card">
          <img src="${c.url}" alt="${c.title}" />
          <div class="gallery-body">
            <h4>${c.title}</h4>
            <div class="metric-pill">${c.metrics || ""}</div>
            <p class="chart-takeaway">${c.takeaway}</p>
            <dl class="chart-notes">
              <dt>圖表內容</dt><dd>${c.description || ""}</dd>
              <dt>判讀方式</dt><dd>${c.interpretation || ""}</dd>
              <dt>管理應用</dt><dd>${c.management_use || ""}</dd>
              <dt>研究注意事項</dt><dd>${c.research_use || ""}</dd>
            </dl>
          </div>
        </article>`
      )
      .join("");
  } catch (e) {
    const container = document.getElementById("research-gallery");
    if (container) showRetryError(container, e, loadResearchGallery);
  }
}

async function loadExpertAnalytics() {
  const targets = [
    ["/api/microclimate-comparison", "microclimate"],
    ["/api/cow-audit/11025", "audit"],
    ["/api/session-analysis", "sessions"],
  ];
  const results = await Promise.all(targets.map(async ([url, key]) => {
    try {
      const data = await fetchJson(url);
      return [key, data];
    } catch (error) {
      console.warn(`載入專家分析 ${url} 失敗`, error);
      return [key, { error: error.message }];
    }
  }));
  const data = Object.fromEntries(results);
  renderMicroclimateComparison(data.microclimate);
  renderCowAudit(data.audit);
  renderSessionAnalysis(data.sessions);
}

function renderMicroclimateComparison(data) {
  const note = document.getElementById("station-delta-note");
  const delta = data?.historical_delta || {};
  const metrics = [
    ["ΔTemp（°C）", delta.temp_diff_c],
    ["ΔRH（百分點）", delta.rh_diff_pct_pts],
    ["ΔTHI", delta.thi_diff],
    ["夜間 ΔTHI", delta.night_18plus_thi_diff],
  ];
  note.textContent = data?.station_diurnal_note ||
    "CWA C0AC7 外部站資料與牛舍感測器作比較。";
  document.getElementById("station-delta-kpis").innerHTML = metrics
    .map(([label, value]) => `<div class="kpi-item"><div class="kpi-label">${label}（舍內−外站）</div><div class="kpi-val">${value == null ? "—" : `${value > 0 ? "+" : ""}${value}`}</div></div>`)
    .join("");

  const diurnal = data?.barn_diurnal || [];
  if (diurnal.length) {
    if (!barnDiurnalChart) barnDiurnalChart = echarts.init(
      document.getElementById("barn-diurnal-chart")
    );
    barnDiurnalChart.setOption({
      tooltip: { trigger: "axis" },
      legend: { data: ["ΔTemp °C", "ΔRH 個百分點", "ΔTHI"] },
      grid: { left: 55, right: 120 },
      xAxis: { type: "category", data: diurnal.map((row) => `${row.hour}:00`) },
      yAxis: [
        { type: "value", name: "ΔTemp °C" },
        { type: "value", name: "ΔRH", position: "right", offset: 0 },
        { type: "value", name: "ΔTHI", position: "right", offset: 62 },
      ],
      series: [
        { name: "ΔTemp °C", type: "line", data: diurnal.map((row) => row.delta_temp_c), itemStyle: { color: "#2563eb" } },
        { name: "ΔRH 個百分點", type: "line", yAxisIndex: 1, data: diurnal.map((row) => row.delta_rh_pct_pts), itemStyle: { color: "#0f766e" } },
        { name: "ΔTHI", type: "line", yAxisIndex: 2, data: diurnal.map((row) => row.delta_thi), itemStyle: { color: "#b91c1c" } },
      ],
    }, true);
  }

}

function renderCowAudit(data) {
  const container = document.getElementById("cow-audit-report");
  if (!data || data.error) {
    container.textContent = data?.error || "報表載入失敗。";
    return;
  }
  const rows = data.records || [];
  if (!rows.length) {
    container.innerHTML = "<p class='muted-text'>指定年度內沒有牛號 11025 的候選異常；未列出的日子不代表已完成健康或設備核查。</p>";
    return;
  }
  container.innerHTML = `<table><thead><tr><th>日期</th><th>乳量 kg</th><th>昨日 kg</th><th>時段 1/2 kg</th><th>候選異常</th><th>可能原因</th><th>原始檔</th></tr></thead><tbody>${rows.map((row) => `<tr><td>${escapeHtml(row.date)}</td><td>${row.daily_milk ?? "—"}</td><td>${row.yesterday_milk ?? "—"}</td><td>${row.session_1_milk ?? "—"} / ${row.session_2_milk ?? "—"}</td><td>${escapeHtml((row.flags || []).join("；"))}</td><td>${escapeHtml((row.possible_causes || []).join("、"))}</td><td>${escapeHtml(row.source_file || "—")}</td></tr>`).join("")}</tbody></table>`;
}

function renderSessionAnalysis(data) {
  const note = document.getElementById("session-analysis-note");
  const target = document.getElementById("session-associations");
  if (!data || data.error || !data.available) {
    note.textContent = data?.reason || data?.error || "目前沒有可用雙時段資料。";
    target.innerHTML = "";
    Object.values(sessionModelCharts).forEach((chart) => chart?.clear());
    return;
  }
  note.textContent =
    `${data.time_basis} PM 配同日熱負荷，AM 配前一晚熱負荷。` +
    `${data.aggregation_note || ""} ${data.limitation_note || ""} ` +
    `資料結構：${data.structure}。`;
  target.innerHTML = (data.associations || []).map((item) => {
    const ci = item.slope_ci95
      ? `${item.slope_ci95[0]} ～ ${item.slope_ci95[1]}`
      : "樣本不足";
    const p = item.p_value == null ? "—" : Number(item.p_value).toExponential(2);
    return `<div class="kpi-item"><div class="kpi-label">${escapeHtml(item.session)}：${escapeHtml(item.exposure)}</div><div class="kpi-val">斜率 ${item.slope ?? "—"}</div><div>95% CI ${ci}<br/>R² ${item.r_squared ?? "—"}｜p ${p}｜n=${item.n}</div></div>`;
  }).join("");
  (data.associations || []).forEach(renderSessionRegressionChart);
}

function renderSessionRegressionChart(item) {
  const session = item.session;
  const container = document.getElementById(`session-${session}-chart`);
  const summary = document.getElementById(`session-${session}-model-summary`);
  if (!container) return;
  if (!sessionModelCharts[session]) {
    sessionModelCharts[session] = echarts.init(container);
  }
  const points = item.points || [];
  const p = item.p_value == null ? "—" : Number(item.p_value).toExponential(2);
  summary.textContent =
    `β=${item.slope ?? "—"}｜95% CI ${item.slope_ci95?.join(" ～ ") || "—"}｜` +
    `R²=${item.r_squared ?? "—"}｜p=${p}｜n=${item.n}`;
  if (!points.length) {
    sessionModelCharts[session].setOption({
      title: { text: "樣本不足，無可繪製的配對資料", left: "center", top: "middle" },
      xAxis: { show: false },
      yAxis: { show: false },
      series: [],
    }, true);
    return;
  }

  const xValues = points.map((point) => point.x);
  const xMin = Math.min(...xValues);
  const xMax = Math.max(...xValues);
  const span = Math.max(xMax - xMin, 1);
  const line = item.slope != null && item.intercept != null
    ? [
      [xMin, item.intercept + item.slope * xMin],
      [xMax, item.intercept + item.slope * xMax],
    ]
    : [];
  sessionModelCharts[session].setOption({
    tooltip: {
      trigger: "item",
      formatter: (params) => {
        const [x, y] = params.value;
        return `${escapeHtml(session)}<br/>熱負荷超額=${x}<br/>時段乳量=${y} kg`;
      },
    },
    grid: { left: 62, right: 24, top: 28, bottom: 60 },
    xAxis: {
      type: "value",
      name: "THI 超額 (unit-hours)",
      nameGap: 28,
      min: Math.min(0, xMin - span * 0.05),
      max: xMax + span * 0.05,
    },
    yAxis: { type: "value", name: `${session} 乳量 (kg)` },
    series: [
      {
        name: "日期平均觀測",
        type: "scatter",
        data: points.map((point) => [point.x, point.y]),
        symbolSize: 7,
        itemStyle: { color: "#2f6b4f", opacity: 0.65 },
      },
      ...(line.length ? [{
        name: "OLS 線性趨勢",
        type: "line",
        data: line,
        symbol: "none",
        lineStyle: { color: "#d97706", width: 3 },
      }] : []),
    ],
  }, true);
}