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


def get_milk_price_season(month: int) -> str:
  """台灣生乳乳價季別分組（可依實驗室定義調整月份）。"""
  if month in (12, 1, 2, 3):
    return "冷季 (12–3月)"
  if month in (6, 7, 8, 9):
    return "熱季 (6–9月)"
  return "涼季 (4–5, 10–11月)"


def normalize_date_col(df: pd.DataFrame, col: str = "date") -> pd.Series:
  """將日期欄位轉為無時區、歸零時分秒的 Timestamp，避免合併時型別或時間戳不一致。"""
  dt = pd.to_datetime(df[col])
  if getattr(dt.dt, "tz", None) is not None:
    dt = dt.dt.tz_localize(None)
  return dt.dt.normalize()


def build_daily_night_heat(data_dir: Path) -> pd.DataFrame:
  """彙整每日 18:00 後夜間熱累積指標（以熱累積發生日 heat_date 為主鍵）。"""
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
  df["heat_date"] = df["datetime"].dt.normalize()
  df["hour"] = df["datetime"].dt.hour

  night_df = df[df["hour"] >= 18].copy()
  night_stats = night_df.groupby("heat_date", as_index=False).agg(
      night_thi_mean_18plus=("thi", "mean"),
      night_mod_pct_18plus=("thi", lambda s: (s >= 78).mean() * 100),
      night_mild_pct_18plus=("thi", lambda s: (s >= 72).mean() * 100),
  )
  return night_stats.sort_values("heat_date").reset_index(drop=True)


def analyze_drop_probability(
    daily_herd: pd.DataFrame,
    milk_panel: pd.DataFrame,
    daily_heat: pd.DataFrame,
):
  """量化前日 18:00 後夜間熱累積對隔日乳量下降機率的影響，並按乳價三季交叉分析。"""
  # 前一日 (heat_date = t) 的夜間熱累積 -> 對應隔日 (milk_date = t + 1) 的乳量斜率
  heat_shifted = daily_heat.copy()
  heat_shifted["heat_date"] = normalize_date_col(heat_shifted, "heat_date")
  heat_shifted["milk_date"] = heat_shifted["heat_date"] + pd.Timedelta(days=1)
  heat_cols = [
      "milk_date",
      "heat_date",
      "night_thi_mean_18plus",
      "night_mod_pct_18plus",
      "night_mild_pct_18plus",
  ]
  heat_for_merge = heat_shifted[heat_cols].drop_duplicates(subset=["milk_date"])

  bins = [-0.1, 0.1, 60.0, 100.1]
  tier_labels = [
      "無夜間熱緊迫\n(0%)",
      "部分夜間熱緊迫\n(0–60%)",
      "持續夜間熱累積\n(>60%)",
  ]
  season_order = ["冷季 (12–3月)", "涼季 (4–5, 10–11月)", "熱季 (6–9月)"]

  # --- 1. 全群層級合併 ---
  herd_df = daily_herd.copy()
  herd_df["milk_date"] = normalize_date_col(herd_df, "date")
  herd_df = herd_df.drop(columns=["date"], errors="ignore")

  herd_m = pd.merge(herd_df, heat_for_merge, on="milk_date", how="inner")
  herd_valid = herd_m[
      (herd_m["herd_day_gap"] == 1)
      & herd_m["mean_slope_per_day"].notna()
      & herd_m["night_mod_pct_18plus"].notna()
  ].copy()

  herd_valid["night_tier"] = pd.cut(
      herd_valid["night_mod_pct_18plus"], bins=bins, labels=tier_labels
  )
  herd_valid["season"] = herd_valid["milk_date"].dt.month.map(
      get_milk_price_season
  )
  herd_valid["is_drop"] = herd_valid["mean_slope_per_day"] < 0
  herd_valid["is_sharp_drop"] = herd_valid["mean_slope_per_day"] < -0.5

  herd_summary = (
      herd_valid.groupby("night_tier", observed=False)
      .agg(
          n_days=("milk_date", "count"),
          drop_prob_pct=("is_drop", lambda s: s.mean() * 100),
          sharp_drop_prob_pct=("is_sharp_drop", lambda s: s.mean() * 100),
          mean_slope=("mean_slope_per_day", "mean"),
          mean_drop_when_neg=(
              "mean_slope_per_day",
              lambda s: s[s < 0].mean() if (s < 0).any() else 0.0,
          ),
      )
      .reset_index()
  )

  # --- 2. 個別牛隻層級合併 ---
  ind_df = milk_panel.copy()
  ind_df["milk_date"] = normalize_date_col(ind_df, "date")
  ind_df = ind_df.drop(columns=["date"], errors="ignore")

  ind_m = pd.merge(ind_df, heat_for_merge, on="milk_date", how="inner")
  ind_valid = ind_m[
      (ind_m["day_gap"] == 1)
      & ind_m["milk_slope_per_day"].notna()
      & ind_m["night_mod_pct_18plus"].notna()
  ].copy()

  ind_valid["night_tier"] = pd.cut(
      ind_valid["night_mod_pct_18plus"], bins=bins, labels=tier_labels
  )
  ind_valid["season"] = ind_valid["milk_date"].dt.month.map(
      get_milk_price_season
  )
  ind_valid["is_drop"] = ind_valid["milk_slope_per_day"] < 0
  ind_valid["is_sharp_drop"] = ind_valid["milk_slope_per_day"] < -1.0

  ind_summary = (
      ind_valid.groupby("night_tier", observed=False)
      .agg(
          n_cow_days=("milk_date", "count"),
          ind_drop_prob_pct=("is_drop", lambda s: s.mean() * 100),
          ind_sharp_drop_pct=("is_sharp_drop", lambda s: s.mean() * 100),
          ind_mean_slope=("milk_slope_per_day", "mean"),
      )
      .reset_index()
  )

  # --- 3. 乳價三季 × 夜間熱累積 交叉統計 ---
  season_summary = (
      ind_valid.groupby(["season", "night_tier"], observed=False)
      .agg(
          n_cow_days=("milk_date", "count"),
          drop_prob_pct=("is_drop", lambda s: s.mean() * 100),
          mean_slope=("milk_slope_per_day", "mean"),
      )
      .reset_index()
  )

  print("\n=== 【全群層級】前日 18:00 後熱累積 vs. 隔日乳量下降機率 ===")
  print(herd_summary.to_string(index=False))

  print("\n=== 【個別牛隻日次】前日 18:00 後熱累積 vs. 隔日乳量下降機率 ===")
  print(ind_summary.to_string(index=False))

  print("\n=== 【乳價三季交叉】不同季節與夜間熱累積下的個體日次下降機率 ===")
  print(season_summary.to_string(index=False))

  # --- 繪圖：雙聯量化長條圖 ---
  fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14.5, 5.8))

  x = np.arange(len(herd_summary))
  w = 0.35
  b1 = ax1.bar(
      x - w / 2,
      herd_summary["drop_prob_pct"],
      width=w,
      color="#4EA8DE",
      label="隔日下降機率 (斜率 < 0)",
  )
  b2 = ax1.bar(
      x + w / 2,
      herd_summary["sharp_drop_prob_pct"],
      width=w,
      color="#E76F51",
      label="隔日明顯下降機率 (斜率 < -0.5 kg/頭/天)",
  )
  ax1.axhline(50, color="#888888", linestyle="--", linewidth=1, label="50% 基準線")

  for bar in b1:
    h = bar.get_height()
    ax1.text(
        bar.get_x() + bar.get_width() / 2,
        h + 1.2,
        f"{h:.1f}%",
        ha="center",
        va="bottom",
        fontsize=9.5,
        fontweight="bold",
    )
  for bar in b2:
    h = bar.get_height()
    ax1.text(
        bar.get_x() + bar.get_width() / 2,
        h + 1.2,
        f"{h:.1f}%",
        ha="center",
        va="bottom",
        fontsize=9.5,
        color="#B5381C",
        fontweight="bold",
    )

  ax1.set_xticks(x)
  ax1.set_xticklabels([
      f"{r['night_tier']}\n(n={r['n_days']}天)"
      for _, r in herd_summary.iterrows()
  ])
  ax1.set_ylim(0, 85)
  ax1.set_ylabel("隔日乳量下降發生機率 (%)", fontsize=11)
  ax1.set_title(
      "全群：夜間熱累積越高，隔日乳量下滑機率變化",
      fontsize=12,
      fontweight="bold",
  )
  ax1.grid(True, axis="y", linestyle="--", alpha=0.25)
  ax1.legend(loc="upper left")

  piv = (
      season_summary.pivot(
          index="season", columns="night_tier", values="drop_prob_pct"
      )
      .reindex(season_order)
  )
  piv_n = (
      season_summary.pivot(
          index="season", columns="night_tier", values="n_cow_days"
      )
      .reindex(season_order)
      .fillna(0)
  )

  x2 = np.arange(len(season_order))
  w2 = 0.25
  tier_colors = ["#8ECAE6", "#FFB703", "#FB8500"]
  for idx, col in enumerate(piv.columns):
    vals = piv[col].values
    counts = piv_n[col].values
    bars = ax2.bar(
        x2 + (idx - 1) * w2,
        vals,
        width=w2,
        color=tier_colors[idx],
        label=str(col).replace("\n", " "),
    )
    for b, v, cnt in zip(bars, vals, counts):
      if pd.notna(v) and cnt > 0:
        ax2.text(
            b.get_x() + b.get_width() / 2,
            v + 1.0,
            f"{v:.1f}%\n(n={int(cnt)})",
            ha="center",
            va="bottom",
            fontsize=8.2,
        )

  ax2.axhline(50, color="#888888", linestyle="--", linewidth=1)
  ax2.set_xticks(x2)
  ax2.set_xticklabels(season_order, fontsize=10.5)
  ax2.set_ylim(0, 85)
  ax2.set_ylabel("個體牛隻隔日下降機率 (%)", fontsize=11)
  ax2.set_title(
      "乳價三季 × 夜間熱累積：個體牛隻隔日下降機率對比",
      fontsize=12,
      fontweight="bold",
  )
  ax2.grid(True, axis="y", linestyle="--", alpha=0.25)
  ax2.legend(loc="upper left", fontsize=8.8)

  plt.tight_layout()
  out_path = CHART_DIR / "night_heat_drop_probability.png"
  plt.savefig(out_path, dpi=220, bbox_inches="tight")
  print("\n已儲存隔日乳量下降機率量化圖：", out_path)
  plt.show()


if __name__ == "__main__":
  daily_heat = build_daily_night_heat(DATA_DIR)
  daily_herd = pd.read_csv(
      MILK_OUT_DIR / "milk_daily_herd.csv", parse_dates=["date"]
  )
  milk_panel = pd.read_csv(
      MILK_OUT_DIR / "milk_panel_individual.csv", parse_dates=["date"]
  )
  analyze_drop_probability(daily_herd, milk_panel, daily_heat)