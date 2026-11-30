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


def build_daily_night_heat(data_dir: Path) -> pd.DataFrame:
  files = sorted([
      p
      for p in data_dir.rglob("*.xlsx")
      if not p.name.startswith("~$")
      and ("溫濕度" in p.name or "溫溼度" in p.name)
  ])
  frames = [clean_single_internal_excel(f) for f in files]
  frames = [f for f in frames if f is not None and not f.empty]
  if not frames:
    raise FileNotFoundError(f"在 {data_dir} 找不到溫濕度 Excel 檔")

  df = pd.concat(frames, ignore_index=True)
  df["datetime"] = pd.to_datetime(df["datetime"])
  df["thi"] = cal_thi(df["Temp"], df["RH"])
  df["date"] = df["datetime"].dt.normalize()
  df["hour"] = df["datetime"].dt.hour

  # 1) 全日與 10:00~15:00 指標
  day_stats = df.groupby("date", as_index=False).agg(
      day_thi_mean=("thi", "mean"),
      day_thi_max=("thi", "max"),
      day_mod_pct=("thi", lambda s: (s >= 78).mean() * 100),
  )

  # 2) 18:00 以後夜間熱累積（18:00 ~ 23:59）
  night_df = df[df["hour"] >= 18].copy()
  night_stats = night_df.groupby("date", as_index=False).agg(
      night_thi_mean_18plus=("thi", "mean"),
      night_mild_pct_18plus=("thi", lambda s: (s >= 72).mean() * 100),
      night_mod_pct_18plus=("thi", lambda s: (s >= 78).mean() * 100),
      night_sev_pct_18plus=("thi", lambda s: (s >= 89).mean() * 100),
  )

  # 3) 隔日清晨最低 THI（00:00 ~ 05:59）用於計算夜間降溫幅度
  dawn_df = df[df["hour"] < 6].copy()
  dawn_stats = dawn_df.groupby("date", as_index=False).agg(
      dawn_thi_min=("thi", "min")
  )
  # 將 t+1 日清晨最低 THI 對齊回 t 日
  dawn_stats["date"] = dawn_stats["date"] - pd.Timedelta(days=1)

  daily_heat = day_stats.merge(night_stats, on="date", how="left").merge(
      dawn_stats, on="date", how="left"
  )
  daily_heat["night_cooling_drop"] = (
      daily_heat["day_thi_max"] - daily_heat["dawn_thi_min"]
  )
  return daily_heat.sort_values("date").reset_index(drop=True)


def plot_herd_night_heat_and_slope(
    daily_herd: pd.DataFrame, daily_heat: pd.DataFrame
):
  # t 日夜間熱累積 -> 影響 t+1 日乳量斜率
  heat_shifted = daily_heat.copy()
  heat_shifted["target_milk_date"] = heat_shifted["date"] + pd.Timedelta(days=1)

  m = pd.merge(
      daily_herd,
      heat_shifted,
      left_on="date",
      right_on="target_milk_date",
      how="inner",
      suffixes=("", "_prev_heat"),
  )
  # 僅保留相鄰日間隔為 1 天的有效斜率
  valid = m[
      (m["herd_day_gap"] == 1)
      & m["mean_slope_per_day"].notna()
      & m["night_mod_pct_18plus"].notna()
  ].copy()

  fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 5.8))

  # --- 左圖：散佈圖 + 線性回歸斜率 ---
  x = valid["night_mod_pct_18plus"].values
  y = valid["mean_slope_per_day"].values
  ax1.scatter(
      x, y, alpha=0.65, color="#0072B2", edgecolors="white", s=45, label="每日觀測值"
  )
  ax1.axhline(0, color="#888888", linestyle="--", linewidth=1)

  if len(valid) >= 3 and np.std(x) > 0:
    slope, intercept = np.polyfit(x, y, 1)
    r_val = np.corrcoef(x, y)[0, 1]
    x_line = np.linspace(x.min(), x.max(), 100)
    ax1.plot(
        x_line,
        slope * x_line + intercept,
        color="#D55E00",
        linewidth=2.2,
        label=f"趨勢線 (斜率={slope:.4f}, r={r_val:.2f})",
    )

  ax1.set_title(
      "全群：前日 18:00 後熱緊迫佔比 vs. 隔日乳量斜率",
      fontsize=12,
      fontweight="bold",
  )
  ax1.set_xlabel("前一日 18:00 後中度熱緊迫佔比 (THI ≥ 78, %)", fontsize=10.5)
  ax1.set_ylabel("隔日全群每頭平均乳量斜率 (kg/頭/天)", fontsize=10.5)
  ax1.grid(True, linestyle="--", alpha=0.25)
  ax1.legend(loc="best")

  # --- 右圖：夜間熱累積分級箱型圖 ---
  bins = [-0.1, 0.1, 25, 60, 100.1]
  labels = ["無\n(0%)", "低\n(0–25%)", "中\n(25–60%)", "高\n(>60%)"]
  valid["night_stress_tier"] = pd.cut(
      valid["night_mod_pct_18plus"], bins=bins, labels=labels
  )

  grouped_data = [
      valid.loc[valid["night_stress_tier"] == lbl, "mean_slope_per_day"].values
      for lbl in labels
  ]
  non_empty_data = [g for g in grouped_data if len(g) > 0]
  non_empty_labels = [
      f"{lbl}\n(n={len(g)})"
      for lbl, g in zip(labels, grouped_data)
      if len(g) > 0
  ]

  bp = ax2.boxplot(
    non_empty_data,
    tick_labels=non_empty_labels,
    patch_artist=True,
    showmeans=True,
    meanprops=dict(
        marker="D",
        markeredgecolor="black",
        markerfacecolor="#E69F00",
        markersize=6,
    ),
)
  colors = ["#A8DADC", "#FFE5B4", "#FFB4A2", "#E5989B"]
  for patch, c in zip(bp["boxes"], colors[: len(non_empty_data)]):
    patch.set_facecolor(c)
    patch.set_alpha(0.75)

  ax2.axhline(0, color="#888888", linestyle="--", linewidth=1)
  ax2.set_title(
      "全群：不同夜間熱累積程度下的隔日乳量斜率分布",
      fontsize=12,
      fontweight="bold",
  )
  ax2.set_xlabel("前一日 18:00 後中度熱緊迫佔比分級", fontsize=10.5)
  ax2.set_ylabel("隔日每頭平均乳量斜率 (kg/頭/天)", fontsize=10.5)
  ax2.grid(True, axis="y", linestyle="--", alpha=0.25)

  plt.tight_layout()
  out_file = CHART_DIR / "herd_night_heat_vs_slope.png"
  plt.savefig(out_file, dpi=220, bbox_inches="tight")
  print("已儲存全群夜間熱累積與乳量斜率圖：", out_file)
  plt.show()
  return valid


def plot_individual_night_heat_and_slope(
    milk_panel: pd.DataFrame, daily_heat: pd.DataFrame
):
  heat_shifted = daily_heat.copy()
  heat_shifted["target_milk_date"] = heat_shifted["date"] + pd.Timedelta(days=1)

  m = pd.merge(
      milk_panel,
      heat_shifted,
      left_on="date",
      right_on="target_milk_date",
      how="inner",
  )
  valid = m[
      (m["day_gap"] == 1)
      & m["milk_slope_per_day"].notna()
      & m["night_mod_pct_18plus"].notna()
  ].copy()
  valid["牛号"] = valid["牛号"].astype(str)

  # 計算每頭牛：夜間熱緊迫佔比每增加 10%，隔日乳量斜率的線性變化（kg/天）
  cow_records = []
  for cow_id, g in valid.groupby("牛号"):
    if len(g) < 15 or g["night_mod_pct_18plus"].std() == 0:
      continue
    slope_per_pct, _ = np.polyfit(
        g["night_mod_pct_18plus"], g["milk_slope_per_day"], 1
    )
    high_night = g[g["night_mod_pct_18plus"] >= 50]["milk_slope_per_day"].mean()
    zero_night = g[g["night_mod_pct_18plus"] == 0]["milk_slope_per_day"].mean()
    cow_records.append({
        "牛号": cow_id,
        "n_days": len(g),
        "mean_milk": g["daily_milk"].mean(),
        "slope_per_10pct_night": slope_per_pct * 10,
        "slope_zero_night": zero_night,
        "slope_high_night": high_night,
    })

  cow_df = (
      pd.DataFrame(cow_records)
      .sort_values("slope_per_10pct_night")
      .reset_index(drop=True)
  )
  if cow_df.empty:
    print("警告：重疊的連續日期資料不足，無法計算個別牛隻敏感度。")
    return cow_df

  fig, (ax1, ax2) = plt.subplots(
      1, 2, figsize=(15, max(6.5, len(cow_df) * 0.28))
  )

  # --- 左圖：各頭牛對夜間熱累積的斜率敏感度排行 ---
  bar_colors = [
      "#D55E00" if v < 0 else "#009E73" for v in cow_df["slope_per_10pct_night"]
  ]
  ax1.barh(
      cow_df["牛号"],
      cow_df["slope_per_10pct_night"],
      color=bar_colors,
      alpha=0.85,
  )
  ax1.axvline(0, color="#444444", linewidth=1)
  ax1.set_title(
      "個別牛隻：夜間熱緊迫每增 10% 對隔日乳量斜率之影響",
      fontsize=11.5,
      fontweight="bold",
  )
  ax1.set_xlabel("隔日乳量斜率變化 (kg/天 / 每+10%夜間熱緊迫)", fontsize=10)
  ax1.set_ylabel("牛號", fontsize=10)
  ax1.grid(True, axis="x", linestyle="--", alpha=0.25)

  # --- 右圖：最敏感的前 8 頭牛（無夜間熱緊迫 vs. 高夜間熱累積 ≥50%）---
  top_cows = cow_df.head(8).copy()
  y_pos = np.arange(len(top_cows))
  h = 0.36
  ax2.barh(
      y_pos - h / 2,
      top_cows["slope_zero_night"],
      height=h,
      color="#4EA8DE",
      label="無夜間熱緊迫日 (0%)",
  )
  ax2.barh(
      y_pos + h / 2,
      top_cows["slope_high_night"],
      height=h,
      color="#E76F51",
      label="高夜間熱累積日 (≥50%)",
  )
  ax2.axvline(0, color="#444444", linewidth=1)
  ax2.set_yticks(y_pos)
  ax2.set_yticklabels([
      f"{r['牛号']} (均乳{r['mean_milk']:.1f}kg)" for _, r in top_cows.iterrows()
  ])
  ax2.invert_yaxis()
  ax2.set_title(
      "最敏感前 8 頭牛：無 vs. 高夜間熱累積之隔日乳量斜率",
      fontsize=11.5,
      fontweight="bold",
  )
  ax2.set_xlabel("隔日乳量斜率 (kg/天)", fontsize=10)
  ax2.grid(True, axis="x", linestyle="--", alpha=0.25)
  ax2.legend(loc="best")

  plt.tight_layout()
  out_file = CHART_DIR / "individual_night_heat_slopes.png"
  plt.savefig(out_file, dpi=220, bbox_inches="tight")
  print("已儲存個別牛隻夜間熱累積斜率圖：", out_file)
  plt.show()
  return cow_df


if __name__ == "__main__":
  daily_heat = build_daily_night_heat(DATA_DIR)
  daily_herd = pd.read_csv(
      MILK_OUT_DIR / "milk_daily_herd.csv", parse_dates=["date"]
  )
  milk_panel = pd.read_csv(
      MILK_OUT_DIR / "milk_panel_individual.csv", parse_dates=["date"]
  )

  print(
      "微氣候日期範圍：",
      daily_heat["date"].min().date(),
      "~",
      daily_heat["date"].max().date(),
  )
  print(
      "乳量資料日期範圍：",
      daily_herd["date"].min().date(),
      "~",
      daily_herd["date"].max().date(),
  )

  merged_valid = plot_herd_night_heat_and_slope(daily_herd, daily_heat)
  print("有效重疊連續天數：", len(merged_valid))
  cow_summary = plot_individual_night_heat_and_slope(milk_panel, daily_heat)
  if not cow_summary.empty:
    print("\n=== 對夜間熱累積最敏感的前 5 頭牛 ===")
    print(cow_summary.head(5).to_string(index=False))