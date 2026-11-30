from pathlib import Path
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

# 沿用專案既有模組（依實際檔名調整）
from data_cleaning import clean_single_internal_excel
from weather_alignment import clean_single_weather_csv

try:
  from thi_analysis import cal_thi
except ImportError:
  from thi_analysis import calc_thi as cal_thi

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
WEATHER_DIR = DATA_DIR / "weather_xinyi"
OUT_DIR = BASE_DIR / "output_charts"
OUT_DIR.mkdir(exist_ok=True)


def load_all_internal_thi(data_dir: Path) -> pd.DataFrame:
  files = sorted([
      p
      for p in data_dir.rglob("*.xlsx")
      if not p.name.startswith("~$")
      and ("溫濕度" in p.name or "溫溼度" in p.name)
  ])
  frames = []
  for f in files:
    df = clean_single_internal_excel(f)
    if df is not None and not df.empty:
      frames.append(df)

  if not frames:
    raise FileNotFoundError(
        f"在 {data_dir} 找不到可讀取的溫濕度/溫溼度 .xlsx 檔案"
    )

  all_int = pd.concat(frames, ignore_index=True)
  all_int["datetime"] = pd.to_datetime(all_int["datetime"])
  all_int["thi"] = cal_thi(all_int["Temp"], all_int["RH"])
  all_int["year_month"] = all_int["datetime"].dt.to_period("M").astype(str)
  all_int["hour"] = all_int["datetime"].dt.hour
  return all_int


def load_all_external_thi(weather_dir: Path) -> pd.DataFrame:
  files = sorted(weather_dir.glob("*.csv"))
  frames = []
  for f in files:
    df = clean_single_weather_csv(f)
    if df is not None and not df.empty:
      frames.append(df)
  if not frames:
    return pd.DataFrame()
  all_ext = pd.concat(frames, ignore_index=True)
  all_ext["datetime"] = pd.to_datetime(all_ext["datetime"])
  if "Temp" in all_ext.columns and "RH" in all_ext.columns:
    all_ext["ext_thi"] = cal_thi(all_ext["Temp"], all_ext["RH"])
    all_ext["year_month"] = all_ext["datetime"].dt.to_period("M").astype(str)
    all_ext["hour"] = all_ext["datetime"].dt.hour
  return all_ext


def plot_monthly_24h_curves(
    all_int: pd.DataFrame, all_ext: pd.DataFrame = pd.DataFrame()
):
  plt.rcParams["font.sans-serif"] = [
      "PingFang TC",
      "Heiti TC",
      "Noto Sans CJK TC",
      "Arial Unicode MS",
  ]
  plt.rcParams["axes.unicode_minus"] = False

  months = sorted(all_int["year_month"].dropna().unique())
  n_months = len(months)
  ncols = 4
  nrows = int(np.ceil(n_months / ncols))

  int_hourly = (
      all_int.groupby(["year_month", "hour"], as_index=False)["thi"]
      .mean()
      .rename(columns={"thi": "int_thi_mean"})
  )

  has_ext = (
      not all_ext.empty
      and "ext_thi" in all_ext.columns
      and "year_month" in all_ext.columns
  )
  if has_ext:
    ext_hourly = (
        all_ext.groupby(["year_month", "hour"], as_index=False)["ext_thi"]
        .mean()
        .rename(columns={"ext_thi": "ext_thi_mean"})
    )
    merged = pd.merge(
        int_hourly, ext_hourly, on=["year_month", "hour"], how="left"
    )
  else:
    merged = int_hourly.copy()
    merged["ext_thi_mean"] = np.nan

  fig, axes = plt.subplots(
      nrows, ncols, figsize=(16, 3.6 * nrows), sharex=True, sharey=True
  )
  axes = np.array(axes).reshape(-1)

  for idx, ym in enumerate(months):
    ax = axes[idx]
    sub = merged[merged["year_month"] == ym].sort_values("hour")

    # 標示 10:00~15:00 日間核心高溫區間
    ax.axvspan(10, 15, color="#FFD6D6", alpha=0.35, label="10–15時")

    # 熱緊迫門檻參考線（72 溫和、78 中度）
    ax.axhline(
        72, color="#E69F00", linestyle=":", linewidth=1.1, label="THI 72"
    )
    ax.axhline(
        78, color="#D55E00", linestyle="--", linewidth=1.2, label="THI 78"
    )

    # 舍內逐時平均 THI 曲線
    ax.plot(
        sub["hour"],
        sub["int_thi_mean"],
        marker="o",
        markersize=3.2,
        linewidth=2.0,
        color="#0072B2",
        label="舍內 THI",
    )

    # 外部測站逐時平均 THI（若有對齊資料）
    if has_ext and sub["ext_thi_mean"].notna().any():
      ax.plot(
          sub["hour"],
          sub["ext_thi_mean"],
          linestyle="--",
          linewidth=1.3,
          color="#666666",
          alpha=0.85,
          label="信義外站 THI",
      )

    ax.set_title(f"{ym}", fontsize=11, fontweight="bold")
    ax.set_xticks([0, 6, 12, 18, 23])
    ax.set_ylim(55, 88)
    ax.grid(True, linestyle="--", alpha=0.25)

  # 隱藏多餘空白子圖
  for j in range(n_months, len(axes)):
    axes[j].axis("off")

  # 統一圖例放最上方
  handles, labels = axes[0].get_legend_handles_labels()
  fig.legend(
      handles,
      labels,
      loc="upper center",
      ncol=5,
      frameon=True,
      bbox_to_anchor=(0.5, 0.99),
  )
  fig.suptitle(
      "各月份 24 小時平均 THI 曲線（含 THI 72 / 78 門檻與 10:00–15:00 時段）",
      fontsize=14,
      fontweight="bold",
      y=1.03,
  )
  fig.text(0.5, -0.01, "小時（0–23 時）", ha="center", fontsize=11)
  fig.text(-0.01, 0.5, "平均 THI", va="center", rotation="vertical", fontsize=11)

  plt.tight_layout(rect=[0.01, 0.01, 1, 0.94])
  out_path = OUT_DIR / "monthly_24h_thi_curves.png"
  plt.savefig(out_path, dpi=220, bbox_inches="tight")
  print("已儲存個別月份 24 小時 THI 曲線圖：", out_path)
  plt.show()


if __name__ == "__main__":
  df_int = load_all_internal_thi(DATA_DIR)
  df_ext = load_all_external_thi(WEATHER_DIR)
  plot_monthly_24h_curves(df_int, df_ext)