let currentRecords = [];
let sortKey = "date";
let sortAsc = true;
let scaleChart = null;
let historyTrendChart = null;
let futureForecastChart = null;
let weatherForecastChart = null;
let inspectChart = null;
let lagHeatmapChart = null;
let barnDiurnalChart = null;
let forecastCoefficientChart = null;
let sessionModelCharts = { PM: null, AM: null };
let operationsData = { priority_cows: [] };
let nightHeatByMilkDate = {};
let lagResponseData = null;
let inspectRecords = [];
let inspectWindowDate = null;
let trendRecords = [];
let lastHistoryParams = null;
let historyQueried = false;
let historyTrendClickHandler = null;
let latestForecastData = null;
let latestForecastParams = null;

function switchPage(pageId, btnEl) {
  document.querySelectorAll(".page-section").forEach((el) => el.classList.remove("active"));
  document.querySelectorAll(".tab-btn").forEach((el) => el.classList.remove("active"));
  document.getElementById(pageId).classList.add("active");
  btnEl.classList.add("active");

  setTimeout(() => {
    resizeCharts();
    if (pageId === "page-core3" && !latestForecastData) executeForecast();
  }, 50);
}

function resizeCharts() {
  [
    scaleChart,
    historyTrendChart,
    futureForecastChart,
    weatherForecastChart,
    inspectChart,
    lagHeatmapChart,
    barnDiurnalChart,
    forecastCoefficientChart,
    ...Object.values(sessionModelCharts),
  ].forEach((chart) => chart?.resize());
}

function showError(msg) {
  const el = document.getElementById("alert-banner");
  el.textContent = msg;
  el.classList.remove("hidden");
}

function clearError() {
  document.getElementById("alert-banner").classList.add("hidden");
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
  const data = await fetchJson("/api/cows");
  ["history-cow-select", "trend-cow-select"].forEach((id) => {
    const select = document.getElementById(id);
    (data.cows || []).forEach((cow) => {
      const option = document.createElement("option");
      option.value = cow;
      option.textContent = `牛號 ${cow}`;
      select.appendChild(option);
    });
  });
}

async function fetchJson(url) {
  const response = await fetch(url);
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || `請求失敗：${response.status}`);
  return data;
}

async function loadCore1Summary() {
  const data = await fetchJson("/api/overview-summary");
  renderMicroclimateSummary(data.microclimate || {});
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
  if (params.start_date > params.end_date) {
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
    showError(`歷史明細查詢失敗：${error.message}`);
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
    showError(`價值模擬更新失敗：${error.message}`);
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
  const range = data.available_data_range;
  if (!range) return " ｜ 此檢視對象目前沒有可用乳量資料。";
  return ` ｜ 所選區間沒有紀錄；此檢視對象資料範圍為 ${range.start}～${range.end}（${range.record_count} 筆）。`;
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
    showError(`現場清單更新失敗：${error.message}`);
  }
}

function renderOperations() {
  const forecast = latestForecastData;
  const forecastRows = forecast?.forecasts || [];
  const weatherMeta = forecast?.weather_forecast || {};
  const params = latestForecastParams || {};
  const thermalValues = forecastRows
    .map((item) => item.weather?.estimated_barn_thi)
    .filter((value) => value != null && Number.isFinite(Number(value)))
    .map(Number);
  const severeDays = thermalValues.filter((value) => value >= 78).length;
  const warmDays = thermalValues.filter((value) => value >= 72).length;
  const hasAlignedWeather = thermalValues.length > 0;
  const tempShift = Number(params.temp_shift_c || 0);
  const heatPressure = hasAlignedWeather
    ? Math.min(2, (severeDays / thermalValues.length) * 2 +
      (warmDays / thermalValues.length) * 0.75)
    : Math.max(0, tempShift) / 5;
  const horizon = forecastRows.length || Number(params.horizon_days || 0);
  const asOfDate = weatherMeta.milk_data_as_of || "—";
  const weatherContext = hasAlignedWeather
    ? `有 ${thermalValues.length} 天外站預報與乳量推估日期對齊（THI≥78 ${severeDays} 天、THI≥72 ${warmDays} 天）。`
    : `未取得與乳量推估日期對齊的外站熱負荷；${params.weather_basis === "cwa" ? "CWA 預報不作日期平移套用" : "目前依最新實測基準與氣溫情境排序"}。`;
  document.getElementById("operations-context").textContent =
    `推估基準資料截至 ${asOfDate}（推估未來 ${horizon} 天情境）。` +
    `以下為未來 ${horizon} 天預防性提醒線索；${weatherContext}` +
    `氣溫情境調整 ${tempShift > 0 ? "+" : ""}${tempShift}°C。`;

  const filter = document.getElementById("operations-filter").value;
  const cows = (operationsData.priority_cows || [])
    .map((cow) => {
      const sensitivity = cow.heat_sensitivity_per_10pct == null
        ? null
        : Number(cow.heat_sensitivity_per_10pct);
      const sensitivityScore = sensitivity != null && Number.isFinite(sensitivity)
        ? Math.min(2, Math.max(0, -sensitivity) / 0.3)
        : 0;
      const slope = cow.slope_per_day == null ? null : Number(cow.slope_per_day);
      const trendScore = slope != null && Number.isFinite(slope)
        ? (slope <= -0.5 ? 1.2 : slope <= -0.2 ? 0.6 : 0)
        : 0;
      const riskScore = heatPressure + heatPressure * sensitivityScore * 0.75 + trendScore;
      const riskLevel = !hasAlignedWeather && tempShift <= 0
        ? "情境待核對"
        : riskScore >= 2.5
          ? "高風險"
          : riskScore >= 0.8 ? "中度留意" : "低度留意";
      const flags = cow.data_quality_flags || [];
      const recommendation = riskLevel === "情境待核對"
        ? "外站熱負荷未對齊；先核對未來天氣，再按例巡查風扇、噴淋及供水"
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
    if (filter === "sensitive") return cow.heat_sensitivity_per_10pct != null;
    if (filter === "drop") return cow.daily_drop_alert;
    if (filter === "data-quality") return cow.data_quality_flags?.length > 0;
    return true;
  })
    .sort((a, b) => b.riskScore - a.riskScore);
  document.getElementById("operations-count").textContent =
    `顯示 ${cows.length} 頭｜高風險 ${cows.filter((cow) => cow.riskLevel === "高風險").length} 頭`;
  document.getElementById("operations-tbody").innerHTML = cows.length
    ? cows.map((cow) => {
      const sensitivity = cow.heat_sensitivity_per_10pct == null
        ? "資料不足"
        : `${cow.heat_sensitivity_per_10pct > 0 ? "+" : ""}${cow.heat_sensitivity_per_10pct} kg/頭/天／夜間熱增加 10%（n=${cow.sensitivity_observations}）`;
      const slope = cow.slope_per_day;
      const trend = slope == null
        ? "趨勢資料不足"
        : `斜率 ${slope > 0 ? "+" : ""}${slope} kg/頭/天${cow.daily_drop_alert ? "（下滑）" : ""}`;
      const riskClass = cow.riskLevel === "高風險"
        ? "risk-high"
        : cow.riskLevel === "中度留意"
          ? "risk-medium"
          : cow.riskLevel === "情境待核對" ? "risk-unknown" : "risk-low";
      return `<tr>
        <td>${escapeHtml(cow.cow_id)}</td>
        <td>${escapeHtml(cow.date)} ｜ ${trend}</td>
        <td>${sensitivity}</td>
        <td><span class="risk-pill ${riskClass}">${cow.riskLevel}</span>${cow.data_quality_flags?.length ? `<br><small>資料異常／缺漏待核查</small>` : ""}</td>
        <td>${escapeHtml(cow.recommendation)}</td>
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
        <td title="${escapeHtml(r.dim_parity_status || "尚未提供 DIM/Parity")}">${r.dim_adjusted_deviation == null ? "未校正" : deviationText(r.dim_adjusted_deviation)}</td>
        <td>${badge}</td>
      </tr>`;
    })
    .join("")
    : `<tr><td colspan="21">${currentRecords.length ? "沒有符合篩選條件的資料。" : "目前查詢區間沒有歷史明細。"}</td></tr>`;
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
    showError(`歷史走勢查詢失敗：${error.message}`);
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
  const tempShift = Number(document.getElementById("forecast-temp-shift").value);
  if (!Number.isInteger(horizon) || horizon < 1 || horizon > 7) {
    showError("推估天數必須是 1 至 7 的整數。");
    return;
  }
  if (!Number.isFinite(tempShift) || tempShift < -2 || tempShift > 5) {
    showError("氣溫情境調整範圍為 -2°C 至 +5°C。");
    return;
  }
  const params = {
    horizon_days: horizon,
    temp_shift_c: tempShift,
    weather_basis: document.getElementById("forecast-weather-basis").value,
  };
  button.disabled = true;
  refreshButton.disabled = true;
  clearError();
  try {
    const data = await fetchJson(`/api/forecast?${paramsToQuery(params)}`);
    latestForecastData = data;
    latestForecastParams = params;
    renderFutureForecast(data);
    await loadOperations();
  } catch (error) {
    showError(`未來乳量推估失敗：${error.message}`);
  } finally {
    button.disabled = false;
    refreshButton.disabled = false;
  }
}

function renderFutureForecast(data) {
  const baseline = data.history_baseline || [];
  const forecasts = data.forecasts || [];
  const weatherMeta = data.weather_forecast || {};
  const dates = [
    ...baseline.map((item) => item.date),
    ...forecasts.map((item) => item.date),
  ];
  const baselineMilk = [
    ...baseline.map((item) => item.milk_per_cow),
    ...new Array(forecasts.length).fill(null),
  ];
  const lastBaseline = baseline.at(-1)?.milk_per_cow ?? null;
  const predictionMilk = [
    ...new Array(Math.max(0, baseline.length - 1)).fill(null),
    ...(baseline.length ? [lastBaseline] : []),
    ...forecasts.map((item) => item.pred_milk_per_cow),
  ];
  const byDate = Object.fromEntries(forecasts.map((item) => [item.date, item]));

  if (!futureForecastChart) {
    futureForecastChart = echarts.init(
      document.getElementById("future-forecast-chart")
    );
  }
  futureForecastChart.setOption({
    tooltip: {
      trigger: "axis",
      formatter: (items) => {
        const day = items[0]?.axisValue || "";
        const forecast = byDate[day];
        if (!forecast) {
          const record = baseline.find((item) => item.date === day);
          return `${day}<br>實測乳量：${record?.milk_per_cow ?? "—"} kg/頭`;
        }
        return [
          day,
          `預估乳量：${forecast.pred_milk_per_cow} kg/頭`,
          `估計範圍：${forecast.milk_interval_low}–${forecast.milk_interval_high} kg/頭`,
          `預估斜率：${forecast.pred_slope > 0 ? "+" : ""}${forecast.pred_slope} kg/頭/天`,
          `減產風險：${forecast.risk_level}`,
          forecast.weather
            ? `牛舍估計 THI：${forecast.weather.estimated_barn_thi}`
            : "",
        ].filter(Boolean).join("<br>");
      },
    },
    legend: { data: ["最近 5 日實測", "預估乳量", "估計範圍上界", "估計範圍下界"] },
    dataZoom: [{ type: "inside" }, { type: "slider" }],
    xAxis: { type: "category", data: dates },
    yAxis: { type: "value", name: "乳量 (kg/頭)", scale: true },
    series: [
      {
        name: "最近 5 日實測",
        type: "line",
        data: baselineMilk,
        connectNulls: false,
        itemStyle: { color: "#1b6b52" },
      },
      {
        name: "預估乳量",
        type: "line",
        data: predictionMilk,
        connectNulls: false,
        smooth: true,
        lineStyle: { type: "dashed", width: 3 },
        itemStyle: { color: "#d97706" },
      },
      {
        name: "估計範圍上界",
        type: "line",
        data: [
          ...new Array(baseline.length).fill(null),
          ...forecasts.map((item) => item.milk_interval_high),
        ],
        connectNulls: false,
        symbol: "none",
        lineStyle: { type: "dotted", color: "#d97706" },
      },
      {
        name: "估計範圍下界",
        type: "line",
        data: [
          ...new Array(baseline.length).fill(null),
          ...forecasts.map((item) => item.milk_interval_low),
        ],
        connectNulls: false,
        symbol: "none",
        lineStyle: { type: "dotted", color: "#d97706" },
      },
    ],
  }, { notMerge: true });

  document.getElementById("future-forecast-note").textContent =
    `${weatherMeta.projection_note || ""} ${weatherMeta.weather_basis_note || ""} ` +
    `乳量資料截至 ${weatherMeta.milk_data_as_of || "—"}（${weatherMeta.milk_data_age_days ?? "—"} 天前）。` +
    `${data.prediction_interval_method || ""}`;
  document.getElementById("future-forecast-summary").innerHTML = forecasts
    .map((item) => {
      const riskClass = item.risk_level === "高風險"
        ? "risk-high"
        : item.risk_level === "中度留意" ? "risk-medium" : "risk-low";
      return `<article class="forecast-day-card">
        <h4>${escapeHtml(item.date)}</h4>
        <p>預估乳量：<strong>${item.pred_milk_per_cow} kg/頭</strong></p>
        <p>斜率變化：${item.pred_slope > 0 ? "+" : ""}${item.pred_slope} kg/頭/天</p>
        <p>推估範圍：${item.milk_interval_low}–${item.milk_interval_high} kg/頭</p>
        <p>減產風險：<span class="risk-pill ${riskClass}">${escapeHtml(item.risk_level)}</span></p>
        ${item.weather ? `<p>牛舍估計 THI：${item.weather.estimated_barn_thi}</p>` : ""}
      </article>`;
    })
    .join("");

  const futureWeather = (weatherMeta.daily_forecast || [])
    .filter((item) => item.date > (weatherMeta.as_of_date || ""));
  renderWeatherForecast(futureWeather, weatherMeta);
  updateExpertModelMetrics(data);
}

function updateExpertModelMetrics(data) {
  document.getElementById("model-metrics").textContent =
    `使用模型：${data.model_name} ｜ 有效訓練樣本數：${data.training_samples} 天 ｜ ` +
    `測試集 MAE：${data.test_mae ?? "—"} kg/頭 ｜ ` +
    `升降方向預測準確率：${data.direction_accuracy_pct != null ? `${data.direction_accuracy_pct}%` : "—"}`;
  document.getElementById("feature-weights-grid").innerHTML =
    (data.feature_importance || [])
      .map((item) => `<div class="kpi-item"><div class="kpi-label">${escapeHtml(item.feature)}</div><div class="kpi-val">${item.weight >= 0 ? "+" : ""}${item.weight}</div></div>`)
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

function renderWeatherForecast(rows, weatherMeta) {
  const note = document.getElementById("weather-forecast-note");
  if (!weatherForecastChart) {
    weatherForecastChart = echarts.init(
      document.getElementById("weather-forecast-chart")
    );
  }
  if (!rows.length) {
    weatherForecastChart.clear();
    note.textContent =
      `目前沒有可用的未來日期預報。來源：${weatherMeta.forecast_source || "CWA"}；` +
      `${weatherMeta.forecast_warning || "請確認 CWA_API_KEY 或快取狀態。"}`;
    return;
  }

  const risks = Object.fromEntries(
    rows.map((item) => [item.date, item.heat_risk_level])
  );
  const coverageHours = Object.fromEntries(
    rows.map((item) => [item.date, item.coverage_hours])
  );
  weatherForecastChart.setOption({
    tooltip: {
      trigger: "axis",
      formatter: (items) => {
        const values = items.map((item) =>
          `${item.marker}${item.seriesName}：${item.value ?? "—"}`
        );
        values.push(`牛舍 THI 情境：${risks[items[0]?.axisValue] || "—"}`);
        values.push(`當日預報涵蓋：${coverageHours[items[0]?.axisValue] ?? "—"} / 24 小時`);
        return [items[0]?.axisValue || "", ...values].join("<br>");
      },
    },
    legend: { data: ["外站預報溫度 (°C)", "外站預報相對濕度 (%)", "估計牛舍 THI"] },
    grid: { left: 58, right: 80, bottom: 45 },
    dataZoom: [{ type: "inside" }, { type: "slider" }],
    xAxis: { type: "category", data: rows.map((item) => item.date) },
    yAxis: [
      { type: "value", name: "溫度 (°C)", scale: true },
      { type: "value", name: "THI", scale: true },
      { type: "value", name: "濕度 (%)", min: 0, max: 100, offset: 55 },
    ],
    series: [
      {
        name: "外站預報溫度 (°C)",
        type: "line",
        smooth: true,
        data: rows.map((item) => item.temperature_c),
        itemStyle: { color: "#2563eb" },
      },
      {
        name: "外站預報相對濕度 (%)",
        type: "line",
        yAxisIndex: 2,
        smooth: true,
        data: rows.map((item) => item.relative_humidity_pct),
        itemStyle: { color: "#0891b2" },
      },
      {
        name: "估計牛舍 THI",
        type: "line",
        yAxisIndex: 1,
        smooth: true,
        data: rows.map((item) => item.estimated_barn_thi),
        itemStyle: { color: "#dc2626" },
        markLine: {
          silent: true,
          symbol: ["none", "none"],
          label: { show: false },
          data: [{ yAxis: 72 }, { yAxis: 78 }],
          lineStyle: { type: "dashed", color: "#9f1239" },
        },
      },
    ],
  });
  note.textContent =
    `CWA 來源 ${weatherMeta.forecast_source || "—"}，官方區間 ${weatherMeta.forecast_date_range?.start || "—"} ～ ${weatherMeta.forecast_date_range?.end || "—"}，` +
    `目前提供 ${weatherMeta.available_future_days ?? rows.length} 個未來日期；` +
    `估計舍內外 THI 差為 ${weatherMeta.barn_thi_delta_assumption ?? "—"}。` +
    (rows.length < 7 ? "官方可用未來日期不足 7 天，未對缺少日補值。 " : "") +
    (weatherMeta.forecast_stale ? ` 預報快取已過期。${weatherMeta.forecast_warning || ""}` : "");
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
  try {
    await initCowOptions();
    await Promise.all([
      loadCore1Summary(),
      loadResearchGallery(),
      loadExpertAnalytics(),
      loadModelMetrics(),
    ]);
  } catch (error) {
    showError(`平台初始載入失敗：${error.message}`);
  }
})();

async function loadModelMetrics() {
  try {
    const data = await fetchJson("/api/forecast?horizon_days=1&weather_basis=latest");
    updateExpertModelMetrics(data);
  } catch (error) {
    document.getElementById("model-metrics").textContent =
      `模型驗證指標載入失敗：${error.message}`;
  }
}
async function loadResearchGallery() {
  try {
    const res = await fetch("/api/research-gallery");
    const data = await res.json();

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
    console.warn("載入研究圖表失敗", e);
  }
}

async function loadExpertAnalytics() {
  const targets = [
    ["/api/lag-response", "lag"],
    ["/api/microclimate-comparison", "microclimate"],
    ["/api/weather", "weather"],
    ["/api/cow-audit/11025", "audit"],
    ["/api/session-analysis", "sessions"],
  ];
  const results = await Promise.all(targets.map(async ([url, key]) => {
    try {
      const response = await fetch(url);
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || `${url} 載入失敗`);
      return [key, data];
    } catch (error) {
      console.warn(`載入專家分析 ${url} 失敗`, error);
      return [key, { error: error.message }];
    }
  }));
  const data = Object.fromEntries(results);
  lagResponseData = data.lag;
  renderLagHeatmap();
  renderMicroclimateComparison(data.microclimate, data.weather);
  renderCowAudit(data.audit);
  renderSessionAnalysis(data.sessions);
}

function renderLagHeatmap() {
  const container = document.getElementById("lag-heatmap");
  if (!container || !lagResponseData || lagResponseData.error) return;
  if (!lagHeatmapChart) lagHeatmapChart = echarts.init(container);
  const outcome = "milk_deviation_7d";
  const labels = {
    thi72_hours: "THI≥72 時數",
    thi72_excess_unit_hours: "THI≥72 超額累積",
    thi78_hours: "THI≥78 時數",
    thi78_excess_unit_hours: "THI≥78 超額累積",
    night_thi_below68_longest_hours: "夜間 THI<68 降溫",
  };
  const rows = lagResponseData.results.filter((item) => item.outcome === outcome);
  const exposureNames = lagResponseData.exposures;
  const heatCells = rows
    .filter((item) => item.correlation != null)
    .map((item) => [item.lag, exposureNames.indexOf(item.exposure), item.correlation]);
  lagHeatmapChart.setOption({
    tooltip: {
      position: "top",
      formatter: (params) => {
        const [lag, exposureIndex] = params.data;
        const item = rows.find((row) =>
          row.lag === lag && row.exposure === exposureNames[exposureIndex]
        );
        if (!item) return "樣本不足或此指標沒有可用資料";
        const ci = item.slope_ci95
          ? `${item.slope_ci95[0]} ～ ${item.slope_ci95[1]}`
          : "—";
        const p = item.p_value == null ? "—" : Number(item.p_value).toExponential(2);
        return `${labels[item.exposure]} × L${item.lag}<br/>r=${item.correlation}<br/>斜率 95% CI=${ci}<br/>R²=${item.r_squared ?? "—"}；p=${p}；n=${item.n}`;
      },
    },
    grid: { left: 155, right: 24, top: 24, bottom: 60 },
    xAxis: { type: "category", data: lagResponseData.lags.map((lag) => `L${lag}`) },
    yAxis: { type: "category", data: exposureNames.map((name) => labels[name]) },
    visualMap: {
      min: -1,
      max: 1,
      calculable: true,
      orient: "horizontal",
      left: "center",
      bottom: 0,
      inRange: { color: ["#b91c1c", "#fffefa", "#15803d"] },
    },
    series: [{
      type: "heatmap",
      data: heatCells,
      label: {
        show: true,
        formatter: (params) => {
          const [lag, exposureIndex] = params.data;
          const item = rows.find((row) =>
            row.lag === lag && row.exposure === exposureNames[exposureIndex]
          );
          return item?.slope == null ? "—" : Number(item.slope).toPrecision(2);
        },
      },
      emphasis: { itemStyle: { shadowBlur: 10, shadowColor: "rgba(0,0,0,0.3)" } },
    }],
  }, true);

  const available = rows.filter((item) => item.correlation != null);
  if (!available.length) {
    document.getElementById("lag-model-summary").textContent =
      outcome === "dim_adjusted_deviation"
        ? "DIM/Parity 尚未提供，無法產生校正偏差的關聯；其餘偏差指標仍可分析。"
        : "目前樣本不足（每格至少 8 組有效日）或指標沒有變異。";
    return;
  }
  const best = [...available].sort(
    (a, b) => Math.abs(b.correlation) - Math.abs(a.correlation)
  )[0];
  document.getElementById("lag-model-summary").textContent =
    `|r| 最大為 ${labels[best.exposure]} × L${best.lag}：r=${best.correlation}、斜率 95% CI ${best.slope_ci95.join(" ～ ")}、R²=${best.r_squared}、p=${Number(best.p_value).toExponential(2)}、n=${best.n}。此為探索性關聯，未控制季節與個體重複量測。`;
}

function renderMicroclimateComparison(data, weather) {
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

  const observation = weather?.observation?.data;
  const forecast = weather?.forecast || {};
  const currentText = observation
    ? `C0AC7 ${observation.station_name || ""} 最新觀測 ${observation.observed_at || ""}：${observation.temperature_c ?? "—"}°C、RH ${observation.relative_humidity_pct ?? "—"}%。`
    : (weather?.observation?.warning || "目前無可用 CWA 即時觀測。");
  const forecastText = Array.isArray(forecast.data)
    ? ` 預報來源 ${forecast.source || "—"}，可用 ${forecast.data.length} 日。`
    : ` 預報不可用：${forecast.warning || "無資料"}`;
  document.getElementById("station-weather-status").textContent =
    `${currentText}${forecastText} ${data?.station_diurnal_note || ""}`;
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
  note.textContent = `${data.time_basis} PM 使用同日熱負荷、AM 使用前一晚熱負荷；本結果為日期層級平均關聯，不作因果解讀。資料結構：${data.structure}。`;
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