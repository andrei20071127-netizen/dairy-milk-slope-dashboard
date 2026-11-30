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


def load_daily_thi_summary(data_dir: Path) -> pd.DataFrame:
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

  day_df = df.groupby("date", as_index=False).agg(
      day_thi_mean=("thi", "mean"),
      day_mod_pct=("thi", lambda s: (s >= 78).mean() * 100),
  )
  night_df = (
      df[df["hour"] >= 18]
      .groupby("date", as_index=False)
      .agg(night_mod_pct_18plus=("thi", lambda s: (s >= 78).mean() * 100))
  )
  return day_df.merge(night_df, on="date", how="left").sort_values("date")


def plot_herd_timeline(daily_herd: pd.DataFrame, daily_thi: pd.DataFrame):
  m = pd.merge(daily_herd, daily_thi, on="date", how="left").sort_values("date")
  valid_slope = m[m["herd_day_gap"] == 1]

  fig, (ax1, ax2) = plt.subplots(
      2, 1, figsize=(15, 8.2), sharex=True, gridspec_kw={"height_ratios": [1.3, 1]}
  )

  # 上圖：全群每頭平均乳量 + 7日滾動平均 + 前日高夜間熱累積底色標記
  ax1.plot(
      m["date"],
      m["herd_mean_milk"],
      color="#0072B2",
      linewidth=1.5,
      alpha=0.85,
      label="每日每頭平均乳量 (kg/頭)",
  )
  ma7 = m["herd_mean_milk"].rolling(7, min_periods=1).mean()
  ax1.plot(
      m["date"],
      ma7,
      color="#003B5C",
      linewidth=2.3,
      label="7 日滾動平均乳量",
  )

  # 標示前一日 18:00 後中度熱緊迫佔比 > 50% 的日期（影響當日表現）
  high_night_dates = m.loc[
      m["night_mod_pct_18plus"].shift(1) > 50, "date"
  ]
  for d in high_night_dates:
    ax1.axvspan(
        d - pd.Timedelta(hours=12),
        d + pd.Timedelta(hours=12),
        color="#FFB4A2",
        alpha=0.22,
    )

  ax1.set_title(
      "全群乳量走勢與每日斜率變化（粉紅底色：前晚 18:00 後中度熱緊迫 > 50%）",
      fontsize=13,
      fontweight="bold",
  )
  ax1.set_ylabel("每頭平均乳量 (kg/頭)", fontsize=11)
  ax1.grid(True, linestyle="--", alpha=0.25)
  ax1.legend(loc="upper right")

  # 下圖：每日乳量斜率（正斜率=上升、負斜率=下降）
  pos = valid_slope[valid_slope["mean_slope_per_day"] >= 0]
  neg = valid_slope[valid_slope["mean_slope_per_day"] < 0]
  ax2.bar(
      pos["date"],
      pos["mean_slope_per_day"],
      width=0.8,
      color="#2A9D8F",
      alpha=0.8,
      label="斜率 > 0（較前日上升）",
  )
  ax2.bar(
      neg["date"],
      neg["mean_slope_per_day"],
      width=0.8,
      color="#E76F51",
      alpha=0.8,
      label="斜率 < 0（較前日下降）",
  )
  ax2.axhline(0, color="#444444", linewidth=1)
  ax2.set_ylabel("每日乳量斜率\n(kg/頭/天)", fontsize=11)
  ax2.set_xlabel("日期", fontsize=11)
  ax2.grid(True, linestyle="--", alpha=0.25)
  ax2.legend(loc="upper right")

  plt.tight_layout()
  out_path = CHART_DIR / "herd_milk_slope_timeline.png"
  plt.savefig(out_path, dpi=220, bbox_inches="tight")
  print("已儲存全群乳量與斜率時間序列圖：", out_path)
  plt.show()


def plot_individual_timeline(milk_panel: pd.DataFrame, top_n: int = 6):
  df = milk_panel.copy()
  df["牛号"] = df["牛号"].astype(str)

  # 挑選資料筆數最多且平均乳量最高的前 top_n 頭代表牛
  cow_stats = (
      df.groupby("牛号", as_index=False)
      .agg(n_days=("date", "count"), mean_milk=("daily_milk", "mean"))
      .sort_values(["mean_milk", "n_days"], ascending=[False, False])
  )
  selected_cows = cow_stats.head(top_n)["牛号"].tolist()

  ncols = 2
  nrows = int(np.ceil(len(selected_cows) / ncols))
  fig, axes = plt.subplots(nrows, ncols, figsize=(15, 3.6 * nrows), sharex=True)
  axes = np.array(axes).reshape(-1)

  for idx, cow_id in enumerate(selected_cows):
    ax = axes[idx]
    sub = df[df["牛号"] == cow_id].sort_values("date")
    valid = sub[sub["day_gap"] == 1]

    ax.plot(
        sub["date"],
        sub["daily_milk"],
        color="#264653",
        linewidth=1.4,
        label="日乳量 (kg)",
    )
    ax.axhline(0, color="#888888", linewidth=0.6)

    ax_r = ax.twinx()
    ax_r.plot(
        valid["date"],
        valid["milk_slope_per_day"],
        color="#E76F51",
        linewidth=0.9,
        alpha=0.65,
        linestyle="-",
        label="日斜率 (kg/天)",
    )
    ax_r.axhline(0, color="#E76F51", linestyle=":", linewidth=0.8, alpha=0.6)
    ax_r.set_ylabel("斜率", color="#E76F51", fontsize=9)
    ax_r.tick_params(axis="y", colors="#E76F51", labelsize=8.5)

    avg_m = sub["daily_milk"].mean()
    ax.set_title(
        f"牛號 {cow_id}（平均日乳量 {avg_m:.1f} kg）",
        fontsize=11,
        fontweight="bold",
    )
    ax.set_ylabel("日乳量 (kg)", fontsize=9.5)
    ax.grid(True, linestyle="--", alpha=0.25)

  for j in range(len(selected_cows), len(axes)):
    axes[j].axis("off")

  fig.suptitle(
      f"代表性個別乳牛（前 {len(selected_cows)} 高產牛）日乳量與每日斜率走勢",
      fontsize=13.5,
      fontweight="bold",
      y=1.01,
  )
  plt.tight_layout()
  out_path = CHART_DIR / "individual_milk_slope_timeline.png"
  plt.savefig(out_path, dpi=220, bbox_inches="tight")
  print("已儲存個別乳牛乳量與斜率時間序列圖：", out_path)
  plt.show()


if __name__ == "__main__":
  daily_herd = pd.read_csv(
      MILK_OUT_DIR / "milk_daily_herd.csv", parse_dates=["date"]
  )
  milk_panel = pd.read_csv(
      MILK_OUT_DIR / "milk_panel_individual.csv", parse_dates=["date"]
  )
  daily_thi = load_daily_thi_summary(DATA_DIR)

  plot_herd_timeline(daily_herd, daily_thi)
  plot_individual_timeline(milk_panel, top_n=6)