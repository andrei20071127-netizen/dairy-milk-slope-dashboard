import json
from pathlib import Path
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import streamlit as st

st.set_page_config(
    page_title="牛群乳量斜率、微氣候落差與模擬預警 DEMO",
    layout="wide",
)

plt.rcParams["font.sans-serif"] = [
    "PingFang TC",
    "Heiti TC",
    "Noto Sans CJK TC",
    "Arial Unicode MS",
]
plt.rcParams["axes.unicode_minus"] = False

BASE_DIR = Path(__file__).resolve().parent
MILK_OUT_DIR = BASE_DIR / "output_milk"
CHART_DIR = BASE_DIR / "output_charts"


def get_season(month: int) -> str:
  if month in (12, 1, 2, 3):
    return "冷季 (12–3月)"
  if month in (6, 7, 8, 9):
    return "熱季 (6–9月)"
  return "涼季 (4–5, 10–11月)"


def translate_milk_delta(
    delta_milk_per_cow_kg: float,
    herd_size: int,
    effective_price_per_kg: float,
    milk_density: float = 1.03,
) -> dict[str, float]:
  total_kg = delta_milk_per_cow_kg * herd_size
  value_ntd = total_kg * effective_price_per_kg
  total_ml = (total_kg / milk_density) * 1000.0
  return {
      "total_kg": total_kg,
      "value_ntd": value_ntd,
      "bottles_936ml": total_ml / 936.0,
      "bottles_1000ml": total_ml / 1000.0,
      "cups_250ml": total_ml / 250.0,
  }


@st.cache_data
def load_data():
  herd_path = MILK_OUT_DIR / "milk_daily_herd.csv"
  panel_path = MILK_OUT_DIR / "milk_panel_individual.csv"
  summary_path = MILK_OUT_DIR / "summary_for_demo.json"

  herd = (
      pd.read_csv(herd_path, parse_dates=["date"])
      if herd_path.exists()
      else pd.DataFrame()
  )
  panel = (
      pd.read_csv(panel_path, parse_dates=["date"])
      if panel_path.exists()
      else pd.DataFrame()
  )
  summary = (
      json.loads(summary_path.read_text(encoding="utf-8"))
      if summary_path.exists()
      else {}
  )

  if not herd.empty:
    herd["date"] = pd.to_datetime(herd["date"]).dt.normalize()
    herd["season"] = herd["date"].dt.month.map(get_season)
    herd = herd.sort_values("date").reset_index(drop=True)

  if not panel.empty:
    panel["date"] = pd.to_datetime(panel["date"]).dt.normalize()
    panel["牛号"] = panel["牛号"].astype(str)
    panel["season"] = panel["date"].dt.month.map(get_season)
    panel = panel.sort_values(["牛号", "date"]).reset_index(drop=True)

  return herd, panel, summary


herd_df, panel_df, summary_data = load_data()

st.title("🐄 牛群乳量變化、舍內外微氣候落差與模擬預警 DEMO")
st.caption("分層展示：淺層看舍內外差值與牛奶價值 → 中層看趨勢與模擬預警 → 深層看既有分析圖表")

if herd_df.empty or panel_df.empty:
  st.error(
      "找不到 output_milk/milk_daily_herd.csv 或"
      " output_milk/milk_panel_individual.csv，請先確認前處理輸出檔案是否存在。"
  )
  st.stop()

# --- 側邊欄篩選與經濟假設 ---
st.sidebar.header("一、 篩選條件")
min_d = herd_df["date"].min().date()
max_d = herd_df["date"].max().date()
date_range = st.sidebar.date_input(
    "日期區間", value=(min_d, max_d), min_value=min_d, max_value=max_d
)

season_options = [
    "全部季節",
    "冷季 (12–3月)",
    "涼季 (4–5, 10–11月)",
    "熱季 (6–9月)",
]
selected_season = st.sidebar.selectbox("乳價季別", season_options)

cow_list = sorted(panel_df["牛号"].unique().tolist())
selected_cow = st.sidebar.selectbox("重點檢視牛號", cow_list)

st.sidebar.header("二、 牛奶產值與日常換算假設")
default_assump = summary_data.get("assumptions", {})
herd_size = st.sidebar.number_input(
    "在群泌乳牛頭數（頭）",
    min_value=1,
    max_value=2000,
    value=int(default_assump.get("herd_size", 40)),
    step=5,
)
base_price = st.sidebar.number_input(
    "基準乳價（元/kg）",
    min_value=10.0,
    max_value=100.0,
    value=float(default_assump.get("milk_price_per_kg", 34.0)),
    step=0.5,
)
season_mult_map = default_assump.get(
    "season_price_multiplier",
    {
        "冷季 (12–3月)": 0.96,
        "涼季 (4–5, 10–11月)": 1.00,
        "熱季 (6–9月)": 1.06,
    },
)
density = float(default_assump.get("milk_density_kg_per_l", 1.03))

if isinstance(date_range, (tuple, list)):
  if len(date_range) == 2:
    start_dt, end_dt = pd.to_datetime(date_range[0]), pd.to_datetime(
        date_range[1]
    )
  elif len(date_range) == 1:
    start_dt = end_dt = pd.to_datetime(date_range[0])
  else:
    start_dt, end_dt = pd.to_datetime(min_d), pd.to_datetime(max_d)
else:
  start_dt = end_dt = pd.to_datetime(date_range)

h_date_sub = herd_df[
    (herd_df["date"] >= start_dt) & (herd_df["date"] <= end_dt)
].copy()
p_date_sub = panel_df[
    (panel_df["date"] >= start_dt) & (panel_df["date"] <= end_dt)
].copy()

# 檢查日期區間與選擇的乳價季別是否相符
season_mismatch = False
date_seasons = (
    sorted(h_date_sub["season"].dropna().unique().tolist())
    if not h_date_sub.empty
    else []
)
if selected_season != "全部季節":
  h_sub = h_date_sub[h_date_sub["season"] == selected_season].copy()
  p_sub = p_date_sub[p_date_sub["season"] == selected_season].copy()
  if not h_date_sub.empty and h_sub.empty:
    season_mismatch = True
else:
  h_sub = h_date_sub
  p_sub = p_date_sub

# ==========================================
# 第一層（淺層）：乳量升降快報、舍內外差值與日常牛奶價值
# ==========================================
st.subheader("一、 淺層總覽：乳量升降、舍內外落差與日常牛奶價值")

if season_mismatch:
  st.error(
      f"⚠️ 日期區間（{start_dt.date()} ～ {end_dt.date()}，所屬季別為"
      f" {'、'.join(date_seasons)}）與目前選擇的「{selected_season}」不符，"
      "此區間內沒有該季別的資料。請改選對應季別，或將「乳價季別」切回「全部季節」。"
  )

valid_h = h_sub[h_sub["herd_day_gap"] == 1].copy()
rise_ratio = (
    (valid_h["mean_slope_per_day"] > 0).mean() * 100
    if not valid_h.empty
    else 0.0
)
drop_ratio = (
    (valid_h["mean_slope_per_day"] < 0).mean() * 100
    if not valid_h.empty
    else 0.0
)
avg_milk = h_sub["herd_mean_milk"].mean() if not h_sub.empty else np.nan
avg_slope = (
    valid_h["mean_slope_per_day"].mean() if not valid_h.empty else np.nan
)

c1, c2, c3, c4 = st.columns(4)
c1.metric(
    "區間每頭平均乳量",
    f"{avg_milk:.2f} kg/頭" if pd.notna(avg_milk) else "無資料",
)
c2.metric(
    "平均每日乳量斜率",
    f"{avg_slope:+.3f} kg/頭/天" if pd.notna(avg_slope) else "無資料",
)
c3.metric(
    "乳量上升天數佔比 (斜率>0)",
    f"{rise_ratio:.1f}%" if not valid_h.empty else "無資料",
)
c4.metric(
    "乳量下降天數佔比 (斜率<0)",
    f"{drop_ratio:.1f}%" if not valid_h.empty else "無資料",
)

# 1A. 氣象站 vs. 牛舍內部落差卡（專業＋白話）
micro = summary_data.get("microclimate_comparison", {})
st.markdown("#### 🌡️ 氣象站 vs. 牛舍內部溫濕度／THI 落差")
if micro.get("available"):
  st.info(micro.get("plain_summary", ""))
  if micro.get("has_station_comparison") and micro.get("delta"):
    delta = micro["delta"]
    barn = micro.get("barn", {})
    station = micro.get("station", {})
    m1, m2, m3, m4 = st.columns(4)
    m1.metric(
        "平均氣溫差 (舍內 − 氣象站)", f"{delta.get('temp_diff_c', 0):+.2f} °C"
    )
    m2.metric(
        "平均 THI 差 (舍內 − 氣象站)", f"{delta.get('thi_diff', 0):+.2f}"
    )
    night_diff = delta.get("night_18plus_thi_diff")
    m3.metric(
        "18:00 後夜間 THI 差",
        f"{night_diff:+.2f}" if night_diff is not None else "無資料",
    )
    m4.metric("逐時對齊時數", f"{delta.get('aligned_hours', 0):,} 小時")

    with st.expander("查看專業數值對照表（牛舍內部 vs. 外部氣象站）"):
      comp_df = pd.DataFrame({
          "指標": [
              "平均氣溫 (°C)",
              "平均相對濕度 (%)",
              "平均 THI",
              "THI ≥ 78 時間佔比 (%)",
              "18:00 後平均 THI",
              "18:00 後 THI ≥ 78 佔比 (%)",
          ],
          "牛舍內部": [
              barn.get("temp_mean"),
              barn.get("rh_mean"),
              barn.get("thi_mean"),
              barn.get("thi_ge_78_pct"),
              barn.get("night_18plus_thi_mean"),
              barn.get("night_18plus_thi_ge_78_pct"),
          ],
          "外部氣象站": [
              station.get("temp_mean"),
              station.get("rh_mean"),
              station.get("thi_mean"),
              station.get("thi_ge_78_pct"),
              station.get("night_18plus_thi_mean"),
              station.get("night_18plus_thi_ge_78_pct"),
          ],
      })
      st.dataframe(comp_df, use_container_width=True, hide_index=True)
else:
  st.warning(
      "尚未找到 summary_for_demo.json 的微氣候比對資料，請先執行"
      " value_and_microclimate_summary.py。"
  )

# 1B. 乳量變化 → 產值與日常牛奶價值換算（圖表化呈現）
st.markdown("#### 🥛 乳量變化、預估產值與日常牛奶價值換算")
active_season_key = (
    selected_season
    if selected_season != "全部季節"
    else (date_seasons[0] if date_seasons else "涼季 (4–5, 10–11月)")
)
eff_price = base_price * float(season_mult_map.get(active_season_key, 1.0))

has_drop_days = not valid_h.empty and (valid_h["mean_slope_per_day"] < 0).any()
neg_slope = (
    float(
        valid_h.loc[valid_h["mean_slope_per_day"] < 0, "mean_slope_per_day"].mean()
    )
    if has_drop_days
    else np.nan
)

val_avg = translate_milk_delta(
    float(avg_slope) if pd.notna(avg_slope) else 0.0,
    int(herd_size),
    eff_price,
    density,
)
val_drop = translate_milk_delta(
    float(neg_slope) if pd.notna(neg_slope) else 0.0,
    int(herd_size),
    eff_price,
    density,
)

v1, v2, v3, v4 = st.columns(4)
v1.metric(
    "區間平均日變化全群乳量",
    f"{val_avg['total_kg']:+.1f} kg/天" if pd.notna(avg_slope) else "無資料",
    f"約 {val_avg['value_ntd']:+,.0f} 元/天" if pd.notna(avg_slope) else None,
)
v2.metric(
    "下滑日平均單日全群跌幅",
    f"{val_drop['total_kg']:+.1f} kg/天" if has_drop_days else "無下滑日",
    f"約 {val_drop['value_ntd']:+,.0f} 元/天" if has_drop_days else None,
)
v3.metric(
    "下滑日約當 936 mL 瓶數",
    f"{abs(val_drop['bottles_936ml']):.0f} 瓶/天" if has_drop_days else "—",
    (
        f"1,000 mL 約 {abs(val_drop['bottles_1000ml']):.0f} 瓶"
        if has_drop_days
        else None
    ),
)
v4.metric(
    "下滑日約當 250 mL 杯數",
    f"{abs(val_drop['cups_250ml']):.0f} 杯/天" if has_drop_days else "—",
    f"套用乳價 {eff_price:.1f} 元/kg",
)

if not season_mismatch and not valid_h.empty:
  st.caption(
      f"💡 白話重點（{herd_size} 頭牛、季別乳價 {eff_price:.1f} 元/kg）："
      + (
          f"乳量下滑日單日約少 {abs(val_drop['total_kg']):.1f} kg"
          f"（產值約 NT$ {abs(val_drop['value_ntd']):,.0f}），"
          f"相當於約 {abs(val_drop['bottles_936ml']):.0f} 瓶（936 mL）"
          f"或 {abs(val_drop['cups_250ml']):.0f} 杯（250 mL）鮮奶原料。"
          if has_drop_days
          else "此區間內沒有乳量下滑日，乳量走勢相對平穩或回升。"
      )
  )

  # 用圖表取代純文字方塊呈現日常牛奶單位換算
  fig_val, (ax_u, ax_m) = plt.subplots(
      1, 2, figsize=(12.5, 3.3), gridspec_kw={"width_ratios": [1.4, 1]}
  )
  unit_labels = ["936 mL 瓶裝", "1,000 mL 瓶裝", "250 mL 杯裝"]
  avg_units = [
      abs(val_avg["bottles_936ml"]),
      abs(val_avg["bottles_1000ml"]),
      abs(val_avg["cups_250ml"]),
  ]
  drop_units = [
      abs(val_drop["bottles_936ml"]) if has_drop_days else 0.0,
      abs(val_drop["bottles_1000ml"]) if has_drop_days else 0.0,
      abs(val_drop["cups_250ml"]) if has_drop_days else 0.0,
  ]

  y_pos = np.arange(len(unit_labels))
  bar_h = 0.35
  ax_u.barh(
      y_pos - bar_h / 2,
      avg_units,
      height=bar_h,
      color="#457B9D",
      label="區間平均日變化量級",
  )
  ax_u.barh(
      y_pos + bar_h / 2,
      drop_units,
      height=bar_h,
      color="#E76F51",
      label="乳量下滑日單日跌幅量級",
  )
  ax_u.set_yticks(y_pos)
  ax_u.set_yticklabels(unit_labels)
  ax_u.invert_yaxis()
  ax_u.set_xlabel("約當數量（瓶／杯／天）")
  ax_u.set_title("日常牛奶包裝換算對照")
  ax_u.grid(True, axis="x", linestyle="--", alpha=0.25)
  ax_u.legend(loc="lower right", fontsize=8.5)

  val_labels = ["區間平均日產值", "下滑日單日產值"]
  val_amounts = [
      val_avg["value_ntd"],
      val_drop["value_ntd"] if has_drop_days else 0.0,
  ]
  val_colors = ["#2A9D8F" if v >= 0 else "#E76F51" for v in val_amounts]
  ax_m.bar(val_labels, val_amounts, color=val_colors, width=0.45)
  ax_m.axhline(0, color="#444444", linewidth=1)
  ax_m.set_ylabel("預估產值變化 (NT$/天)")
  ax_m.set_title(f"產值影響（乳價 {eff_price:.1f} 元/kg）")
  ax_m.grid(True, axis="y", linestyle="--", alpha=0.25)

  plt.tight_layout()
  st.pyplot(fig_val)
  plt.close(fig_val)

# 升降排行
valid_p = p_sub[p_sub["day_gap"] == 1]
if not valid_p.empty:
  cow_rank = (
      valid_p.groupby("牛号", as_index=False)
      .agg(
          平均日乳量_kg=("daily_milk", "mean"),
          平均日斜率=("milk_slope_per_day", "mean"),
          下降天數佔比_pct=("milk_slope_per_day", lambda s: (s < 0).mean() * 100),
      )
      .sort_values("平均日斜率")
  )
  col_l, col_r = st.columns(2)
  with col_l:
    st.markdown("**📉 區間內平均斜率偏低（較常下滑）的牛隻排行**")
    st.dataframe(
        cow_rank.head(6).round(
            {"平均日乳量_kg": 1, "平均日斜率": 3, "下降天數佔比_pct": 1}
        ),
        use_container_width=True,
        hide_index=True,
    )
  with col_r:
    st.markdown("**📈 區間內平均斜率較高（回升／成長較穩）的牛隻排行**")
    st.dataframe(
        cow_rank.tail(6)
        .sort_values("平均日斜率", ascending=False)
        .round({"平均日乳量_kg": 1, "平均日斜率": 3, "下降天數佔比_pct": 1}),
        use_container_width=True,
        hide_index=True,
    )

st.divider()

# ==========================================
# 第二層（中層）：互動趨勢 ＋ 模擬預警系統
# ==========================================
st.subheader("二、 中層互動：乳量走勢、模擬預警與未來串接預留")

tab_herd, tab_cow, tab_alert = st.tabs([
    "全群乳量與斜率",
    f"個別牛號（{selected_cow}）",
    "🚨 模擬預警系統（門檻測試）",
])

with tab_herd:
  if not h_sub.empty:
    fig, (ax1, ax2) = plt.subplots(
        2,
        1,
        figsize=(13, 6.0),
        sharex=True,
        gridspec_kw={"height_ratios": [1.3, 1]},
    )
    ax1.plot(
        h_sub["date"],
        h_sub["herd_mean_milk"],
        color="#0072B2",
        linewidth=1.5,
        label="每日每頭平均乳量",
    )
    ax1.plot(
        h_sub["date"],
        h_sub["herd_mean_milk"].rolling(7, min_periods=1).mean(),
        color="#003B5C",
        linewidth=2.2,
        label="7 日均線",
    )
    ax1.set_ylabel("平均乳量 (kg/頭)")
    ax1.grid(True, linestyle="--", alpha=0.25)
    ax1.legend(loc="upper right")

    if not valid_h.empty:
      ax2.bar(
          valid_h.loc[valid_h["mean_slope_per_day"] >= 0, "date"],
          valid_h.loc[valid_h["mean_slope_per_day"] >= 0, "mean_slope_per_day"],
          width=0.8,
          color="#2A9D8F",
          label="上升 (斜率>0)",
      )
      ax2.bar(
          valid_h.loc[valid_h["mean_slope_per_day"] < 0, "date"],
          valid_h.loc[valid_h["mean_slope_per_day"] < 0, "mean_slope_per_day"],
          width=0.8,
          color="#E76F51",
          label="下降 (斜率<0)",
      )
    ax2.axhline(0, color="#444444", linewidth=1)
    ax2.set_ylabel("每日斜率 (kg/頭/天)")
    ax2.grid(True, linestyle="--", alpha=0.25)
    ax2.legend(loc="upper right")
    st.pyplot(fig)
    plt.close(fig)
  else:
    st.info("目前篩選條件下無全群乳量資料。")

with tab_cow:
  c_sub = p_sub[p_sub["牛号"] == selected_cow].sort_values("date")
  if not c_sub.empty:
    fig, (ax1, ax2) = plt.subplots(
        2,
        1,
        figsize=(13, 6.0),
        sharex=True,
        gridspec_kw={"height_ratios": [1.3, 1]},
    )
    ax1.plot(
        c_sub["date"],
        c_sub["daily_milk"],
        color="#264653",
        linewidth=1.6,
        label=f"{selected_cow} 日乳量 (kg)",
    )
    ax1.plot(
        c_sub["date"],
        c_sub["daily_milk"].rolling(7, min_periods=1).mean(),
        color="#2A9D8F",
        linewidth=2.0,
        label="7 日均線",
    )
    ax1.set_ylabel("日乳量 (kg)")
    ax1.grid(True, linestyle="--", alpha=0.25)
    ax1.legend(loc="upper right")

    vc = c_sub[c_sub["day_gap"] == 1]
    ax2.bar(
        vc.loc[vc["milk_slope_per_day"] >= 0, "date"],
        vc.loc[vc["milk_slope_per_day"] >= 0, "milk_slope_per_day"],
        width=0.8,
        color="#2A9D8F",
        label="上升",
    )
    ax2.bar(
        vc.loc[vc["milk_slope_per_day"] < 0, "date"],
        vc.loc[vc["milk_slope_per_day"] < 0, "milk_slope_per_day"],
        width=0.8,
        color="#E76F51",
        label="下降",
    )
    ax2.axhline(0, color="#444444", linewidth=1)
    ax2.set_ylabel("每日斜率 (kg/天)")
    ax2.grid(True, linestyle="--", alpha=0.25)
    ax2.legend(loc="upper right")
    st.pyplot(fig)
    plt.close(fig)
  else:
    st.info("此篩選條件下該牛號無資料。")

with tab_alert:
  st.markdown("#### 模擬預警門檻測試（依全群每日乳量斜率模擬）")
  a_col1, a_col2 = st.columns(2)
  slope_threshold = a_col1.slider(
      "單日斜率警戒門檻 (kg/頭/天，低於此值視為偏弱／下滑)",
      min_value=-2.0,
      max_value=0.0,
      value=-0.5,
      step=0.05,
  )
  consec_days = a_col2.slider(
      "連續符合警戒門檻天數（1＝單日觸發，2＝連續 2 天）",
      min_value=1,
      max_value=4,
      value=1,
      step=1,
  )

  if not valid_h.empty:
    sim_df = valid_h.sort_values("date").copy()
    is_below = sim_df["mean_slope_per_day"] <= slope_threshold
    consec_count = is_below.groupby((~is_below).cumsum()).cumsum()
    sim_df["alert_triggered"] = consec_count >= consec_days
    sim_df["next_day_slope"] = sim_df["mean_slope_per_day"].shift(-1)

    triggered = sim_df[sim_df["alert_triggered"]]
    n_trig = int(len(triggered))
    next_avg = (
        float(triggered["next_day_slope"].dropna().mean())
        if (n_trig > 0 and triggered["next_day_slope"].notna().any())
        else np.nan
    )

    k1, k2, k3 = st.columns(3)
    k1.metric("模擬觸發預警天數", f"{n_trig} 天")
    k2.metric(
        "觸發後隔日平均斜率",
        f"{next_avg:+.3f} kg/頭/天" if pd.notna(next_avg) else "無後續資料",
    )
    latest_status = (
        "🔴 警示（符合門檻）"
        if (not sim_df.empty and bool(sim_df.iloc[-1]["alert_triggered"]))
        else "🟢 正常／留意"
    )
    k3.metric("區間最後一日模擬狀態", latest_status)

    if n_trig > 0:
      st.dataframe(
          triggered[[
              "date",
              "herd_mean_milk",
              "mean_slope_per_day",
              "next_day_slope",
          ]]
          .tail(10)
          .sort_values("date", ascending=False)
          .round({
              "herd_mean_milk": 2,
              "mean_slope_per_day": 3,
              "next_day_slope": 3,
          }),
          use_container_width=True,
          hide_index=True,
      )
    else:
      st.info("目前門檻條件下沒有觸發模擬預警，可試著調高門檻或降低連續天數。")

  st.caption(
      "📌 預留擴充區：未來串接外部氣象站爬蟲與逐時 THI 預報後，"
      "可將「未來高夜間熱累積預報」與「乳量斜率／Lag 1～3 回復」合併成提前 1～3 天預警。"
  )

st.divider()

# ==========================================
# 第三層（深層）：既有分析圖庫整合
# ==========================================
st.subheader("三、 深層分析：既有研究圖表對照")

gallery_items = [
    ("24 小時日內節奏與內外落差", "diurnal_heating_cooling.png"),
    ("各月份 24 小時 THI 曲線", "monthly_24h_thi_curves.png"),
    ("全群乳量走勢與每日斜率", "milk_slope.png"),
    ("個別牛隻夜間熱累積敏感度", "individual_cattle.png"),
    ("乳量下滑機率與乳價季別", "乳量下滑機率、乳價.png"),
    ("下降後 Lag 1～3 回復軌跡", "乳量下降後的回復軌跡.png"),
]

available_imgs = []
for title, fname in gallery_items:
  p = CHART_DIR / fname
  if p.exists():
    available_imgs.append((title, p))
known_names = {fname for _, fname in gallery_items}
if CHART_DIR.exists():
  for p in sorted(CHART_DIR.glob("*.png")):
    if p.name not in known_names:
      available_imgs.append((p.stem, p))

if available_imgs:
  chosen_title = st.selectbox(
      "選擇要檢視的分析圖表", [t for t, _ in available_imgs]
  )
  chosen_path = dict(available_imgs)[chosen_title]
  st.image(str(chosen_path), caption=chosen_title, use_container_width=True)
else:
  st.info("目前尚未在 output_charts/ 找到圖檔。")