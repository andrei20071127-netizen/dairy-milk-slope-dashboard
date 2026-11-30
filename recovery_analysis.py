from pathlib import Path
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from data_cleaning import clean_single_internal_excel

try:
  from thi_analysis import cal_thi
except ImportError:
  from thi_analysis import calc_thi as cal_thi

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
MILK_OUT_DIR = BASE_DIR / "output_milk"
CHART_DIR = BASE_DIR / "output_charts"
CHART_DIR.mkdir(exist_ok=True)

plt.rcParams["font.sans-serif"] = [
    "PingFang TC",
    "Heiti TC",
    "Noto Sans CJK TC",
    "Arial Unicode MS",
]
plt.rcParams["axes.unicode_minus"] = False


def normalize_date_col(df: pd.DataFrame, col: str = "date") -> pd.Series:
  dt = pd.to_datetime(df[col])
  if getattr(dt.dt, "tz", None) is not None:
    dt = dt.dt.tz_localize(None)
  return dt.dt.normalize()


def load_daily_night_heat(data_dir: Path) -> pd.DataFrame:
  files = sorted([
      p
      for p in data_dir.rglob("*.xlsx")
      if not p.name.startswith("~$")
      and ("溫濕度" in p.name or "溫溼度" in p.name)
  ])
  frames = [clean_single_internal_excel(f) for f in files]
  frames = [f for f in frames if f is not None and not f.empty]
  if not frames:
    return pd.DataFrame(columns=["date"])

  df = pd.concat(frames, ignore_index=True)
  df["datetime"] = pd.to_datetime(df["datetime"])
  df["thi"] = cal_thi(df["Temp"], df["RH"])
  df["date"] = df["datetime"].dt.normalize()
  df["hour"] = df["datetime"].dt.hour

  night_df = df[df["hour"] >= 18].copy()
  return (
      night_df.groupby("date", as_index=False)
      .agg(
          night_thi_mean_18plus=("thi", "mean"),
          night_mod_pct_18plus=("thi", lambda s: (s >= 78).mean() * 100),
      )
      .sort_values("date")
      .reset_index(drop=True)
  )


def compute_herd_recovery(
    daily_herd: pd.DataFrame, daily_heat: pd.DataFrame
) -> pd.DataFrame:
  """以全群『明顯下降日（斜率 < -0.5 kg/頭/天）』為起點，追蹤 Lag 1~3 的斜率、累計變化與回穩天數。"""
  herd = daily_herd.copy()
  herd["date"] = normalize_date_col(herd, "date")
  herd = herd.sort_values("date").reset_index(drop=True)

  if not daily_heat.empty:
    heat = daily_heat.copy()
    heat["date"] = normalize_date_col(heat, "date")
    herd = herd.merge(heat, on="date", how="left")
  else:
    herd["night_mod_pct_18plus"] = np.nan

  # 建立連續日索引對齊 t+1, t+2, t+3
  idx_map = herd.set_index("date")
  events = []

  drop_days = herd[
      (herd["herd_day_gap"] == 1) & (herd["mean_slope_per_day"] < -0.5)
  ]
  for _, row in drop_days.iterrows():
    t0 = row["date"]
    base_milk = row["herd_mean_milk"]
    prev_night_heat = idx_map.loc[t0 - pd.Timedelta(days=1), "night_mod_pct_18plus"] if (t0 - pd.Timedelta(days=1)) in idx_map.index else np.nan
    heat_regime = (
        "前晚高夜間熱累積 (>60%)"
        if pd.notna(prev_night_heat) and prev_night_heat > 60
        else "非高夜間熱累積 (≤60%)"
    )

    rec = {
        "event_date": t0,
        "event_slope": row["mean_slope_per_day"],
        "heat_regime": heat_regime,
    }
    recovered_lag = np.nan
    for k in (1, 2, 3):
      tk = t0 + pd.Timedelta(days=k)
      if tk in idx_map.index:
        mk = idx_map.loc[tk, "herd_mean_milk"]
        sk = idx_map.loc[tk, "mean_slope_per_day"]
        rec[f"lag{k}_slope"] = sk
        rec[f"lag{k}_cum_diff"] = mk - base_milk if pd.notna(mk) and pd.notna(base_milk) else np.nan
        if np.isnan(recovered_lag) and pd.notna(mk) and pd.notna(base_milk) and mk >= base_milk:
          recovered_lag = k
      else:
        rec[f"lag{k}_slope"] = np.nan
        rec[f"lag{k}_cum_diff"] = np.nan

    rec["days_to_recover_milk"] = recovered_lag if not np.isnan(recovered_lag) else 4.0  # 4 代表 >3 天未回到事件日水準
    events.append(rec)

  return pd.DataFrame(events)


def plot_recovery_analysis(events_df: pd.DataFrame):
  if events_df.empty:
    print("沒有符合條件的下降事件可做 Lag 1~3 分析。")
    return

  lag_cols = ["lag1_slope", "lag2_slope", "lag3_slope"]
  cum_cols = ["lag1_cum_diff", "lag2_cum_diff", "lag3_cum_diff"]

  overall_slope = [events_df[c].mean() for c in lag_cols]
  overall_cum = [events_df[c].mean() for c in cum_cols]

  print(f"\n=== 全群明顯下降事件（斜率 < -0.5，共 {len(events_df)} 次）Lag 1~3 回復摘要 ===")
  summary_tbl = pd.DataFrame({
      "lag": ["Lag +1", "Lag +2", "Lag +3"],
      "mean_slope_kg_per_day": [round(v, 3) for v in overall_slope],
      "cum_milk_diff_from_event_kg": [round(v, 3) for v in overall_cum],
  })
  print(summary_tbl.to_string(index=False))

  by_regime = events_df.groupby("heat_regime", as_index=False).agg(
      n_events=("event_date", "count"),
      lag1_slope=("lag1_slope", "mean"),
      lag2_slope=("lag2_slope", "mean"),
      lag3_slope=("lag3_slope", "mean"),
      avg_recovery_days=("days_to_recover_milk", "mean"),
  )
  print("\n=== 依『前晚夜間熱累積』分組之 Lag 1~3 斜率與平均回復天數（4.0 表示 >3 天）===")
  print(by_regime.to_string(index=False))

  fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14.5, 5.6))

  x = np.arange(3)
  labels = ["Lag +1\n(隔日)", "Lag +2\n(後 2 日)", "Lag +3\n(後 3 日)"]

  # 左圖：Lag 1~3 平均斜率（分前晚高夜間熱累積 vs 非高熱累積）
  for regime, color, marker in [
      ("前晚高夜間熱累積 (>60%)", "#E76F51", "o"),
      ("非高夜間熱累積 (≤60%)", "#0072B2", "s"),
  ]:
    sub = events_df[events_df["heat_regime"] == regime]
    if not sub.empty:
      means = [sub[c].mean() for c in lag_cols]
      ax1.plot(x, means, marker=marker, linewidth=2.2, color=color, label=f"{regime} (n={len(sub)})")
      for xi, mv in zip(x, means):
        if pd.notna(mv):
          ax1.text(xi, mv + 0.03, f"{mv:+.2f}", ha="center", va="bottom", fontsize=9, fontweight="bold", color=color)

  ax1.axhline(0, color="#555555", linestyle="--", linewidth=1)
  ax1.set_xticks(x)
  ax1.set_xticklabels(labels)
  ax1.set_ylabel("平均單日乳量斜率 (kg/頭/天)", fontsize=11)
  ax1.set_title("下降事件後 Lag 1～3 每日斜率回復軌跡", fontsize=12, fontweight="bold")
  ax1.grid(True, linestyle="--", alpha=0.25)
  ax1.legend(loc="best")

  # 右圖：Lag 1~3 相對下降日的累計乳量變化 (kg/頭)
  ax2.plot(x, overall_cum, marker="D", linewidth=2.4, color="#2A9D8F", label="全事件平均累計乳量變化")
  for xi, cv in zip(x, overall_cum):
    if pd.notna(cv):
      ax2.text(xi, cv + 0.03, f"{cv:+.2f} kg", ha="center", va="bottom", fontsize=9.5, fontweight="bold", color="#1D6F65")

  ax2.axhline(0, color="#555555", linestyle="--", linewidth=1)
  ax2.set_xticks(x)
  ax2.set_xticklabels(labels)
  ax2.set_ylabel("相對下降日累計乳量變化 (kg/頭)", fontsize=11)
  ax2.set_title("下降事件後 Lag 1～3 產能累計回復情形", fontsize=12, fontweight="bold")
  ax2.grid(True, linestyle="--", alpha=0.25)
  ax2.legend(loc="best")

  plt.tight_layout()
  out_path = CHART_DIR / "production_recovery_lag1_3.png"
  plt.savefig(out_path, dpi=220, bbox_inches="tight")
  print("\n已儲存產能回復 Lag 1~3 分析圖：", out_path)
  plt.show()


if __name__ == "__main__":
  daily_herd = pd.read_csv(MILK_OUT_DIR / "milk_daily_herd.csv", parse_dates=["date"])
  daily_heat = load_daily_night_heat(DATA_DIR)
  ev_df = compute_herd_recovery(daily_herd, daily_heat)
  plot_recovery_analysis(ev_df)