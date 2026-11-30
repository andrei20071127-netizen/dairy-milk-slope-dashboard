import numpy as np
import pandas as pd
from data_cleaning import clean_single_internal_excel
from weather_alignment import clean_single_weather_csv
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
data_dir = BASE_DIR / "data"
weather_dir = data_dir / "weather_xinyi"

def cal_thi(temp_c: pd.Series, rh_pct: pd.Series) -> pd.Series:
    """計算乳牛的溫濕度指數THI(T為攝氏溫度, rh_percentage = 相對濕度)"""
    tf = 1.8 * temp_c + 32.0
    return  tf - (0.55-0.0055 * rh_pct) * (tf - 58.0)

def classify_thi(thi_series: pd.Series) -> pd.Series:
    """<72無熱緊迫、72-78 溫和、78-89 中度、>=89 嚴重"""
    conditions = [
        thi_series < 72,
        (thi_series >= 72) & (thi_series < 78),
        (thi_series >= 78) & (thi_series < 89),
        thi_series >= 89,
        ]
    choices = [
        "無熱緊迫",
        "溫和熱緊迫",
        "中度熱緊迫",
        "重度熱緊迫" , 
     ]
    return pd.Series(np.select(conditions, choices, default="未分類"), index=thi_series.index)
#批次讀取、合併牛舍內的檔案
xlsx_files = sorted(data_dir.glob("*.xlsx"))
internal_dfs = [clean_single_internal_excel(f) for f in xlsx_files]
df_internal_all = (
    pd.concat(internal_dfs, ignore_index=True)
    .sort_values("datetime")
    .drop_duplicates(subset=["datetime"])
    .reset_index(drop=True)
)

#批次讀取信義站（外面測站）的資料
csv_files = sorted(weather_dir.glob("*.csv"))
weather_dfs = [clean_single_weather_csv(f) for f in csv_files]
df_ext_all = (
    pd.concat(weather_dfs, ignore_index=True)
    .sort_values("datetime")
    .drop_duplicates(subset=["datetime"])
    .reset_index(drop=True)
)    


#計算THI與分級
df_internal_all["thi_internal"] = cal_thi(df_internal_all["Temp"], df_internal_all["RH"])
df_internal_all["thi_level_internal"] = classify_thi(df_internal_all["thi_internal"])

df_ext_all["thi_external"] = cal_thi(df_ext_all["ext_temp"], df_ext_all["ext_rh"])
df_ext_all["thi_level_external"] = classify_thi(df_ext_all["thi_external"])

print("內部THI等級分布：")
print(df_internal_all["thi_level_internal"].value_counts(dropna=False))
print("\n外部 THI 等級分布：")
print(df_ext_all["thi_level_external"].value_counts(dropna=False))


# 標記是否處於「溫和＋中度熱緊迫」（THI >= 72）與「中度熱緊迫」（78 <= THI < 89）
df_internal_all["is_stress_72_plus"] = df_internal_all["thi_internal"] >= 72
df_internal_all["is_moderate_78_89"] = (
    (df_internal_all["thi_internal"] >= 78) & (df_internal_all["thi_internal"] < 89)
)
df_internal_all["year_month"] = df_internal_all["datetime"].dt.to_period("M")
df_internal_all["hour"] = df_internal_all["datetime"].dt.hour

df_ext_all["is_stress_72_plus"] = df_ext_all["thi_external"] >= 72
df_ext_all["is_moderate_78_89"] = (
    (df_ext_all["thi_external"] >= 78) & (df_ext_all["thi_external"] < 89)
)
df_ext_all["year_month"] = df_ext_all["datetime"].dt.to_period("M")
df_ext_all["hour"] = df_ext_all["datetime"].dt.hour


# ==========================================
# 目標 1：每月「溫和＋中度熱緊迫」佔比變化（找升溫與退場轉折點）
# ==========================================
monthly_int = (
    df_internal_all.groupby("year_month", as_index=True)
    .agg(
        int_count=("thi_internal", "count"),
        int_thi_mean=("thi_internal", "mean"),
        int_stress_ratio=("is_stress_72_plus", "mean"),
    )
)

monthly_ext = (
    df_ext_all.groupby("year_month", as_index=True)
    .agg(
        ext_count=("thi_external", "count"),
        ext_thi_mean=("thi_external", "mean"),
        ext_stress_ratio=("is_stress_72_plus", "mean"),
    )
)

monthly_summary = monthly_int.join(monthly_ext, how="outer")
monthly_summary["int_stress_pct"] = (monthly_summary["int_stress_ratio"] * 100).round(1)
monthly_summary["ext_stress_pct"] = (monthly_summary["ext_stress_ratio"] * 100).round(1)
# 月與月之間「溫和＋中度佔比」的變動量（百分點），用來輔助看轉折跳升/跳水點
monthly_summary["int_mom_diff_pct"] = monthly_summary["int_stress_pct"].diff().round(1)
monthly_summary["ext_mom_diff_pct"] = monthly_summary["ext_stress_pct"].diff().round(1)

print("=== 1. 每月「溫和＋中度熱緊迫 (THI >= 72)」佔比與月增減 ===")
print(
    monthly_summary[[
        "int_thi_mean", "int_stress_pct", "int_mom_diff_pct",
        "ext_thi_mean", "ext_stress_pct", "ext_mom_diff_pct",
    ]]
)


# ==========================================
# 目標 2：24 小時日內時段剖面（中度熱緊迫佔比 + 內外 THI 落差）
# ==========================================
hourly_int = (
    df_internal_all.groupby("hour", as_index=True)
    .agg(
        int_thi_mean=("thi_internal", "mean"),
        int_mod_ratio=("is_moderate_78_89", "mean"),
    )
)

hourly_ext = (
    df_ext_all.groupby("hour", as_index=True)
    .agg(
        ext_thi_mean=("thi_external", "mean"),
        ext_mod_ratio=("is_moderate_78_89", "mean"),
    )
)

# 將內部資料對齊到最近的外站觀測時間（容許前後 30 分鐘內），計算逐筆內外差值
df_int_sorted = df_internal_all.sort_values("datetime").dropna(subset=["datetime", "thi_internal"])
df_ext_sorted = df_ext_all.sort_values("datetime").dropna(subset=["datetime", "thi_external"])

df_aligned = pd.merge_asof(
    df_int_sorted[["datetime", "hour", "thi_internal"]],
    df_ext_sorted[["datetime", "thi_external"]],
    on="datetime",
    direction="nearest",
    tolerance=pd.Timedelta("30min"),
).dropna(subset=["thi_external"])

df_aligned["thi_diff_int_minus_ext"] = df_aligned["thi_internal"] - df_aligned["thi_external"]

hourly_diff = (
    df_aligned.groupby("hour", as_index=True)
    .agg(
        aligned_n=("thi_diff_int_minus_ext", "count"),
        diff_mean=("thi_diff_int_minus_ext", "mean"),
        diff_median=("thi_diff_int_minus_ext", "median"),
    )
)

hourly_profile = hourly_int.join(hourly_ext).join(hourly_diff)
hourly_profile["int_mod_pct"] = (hourly_profile["int_mod_ratio"] * 100).round(1)
hourly_profile["ext_mod_pct"] = (hourly_profile["ext_mod_ratio"] * 100).round(1)
hourly_profile["int_thi_mean"] = hourly_profile["int_thi_mean"].round(2)
hourly_profile["ext_thi_mean"] = hourly_profile["ext_thi_mean"].round(2)
hourly_profile["diff_mean"] = hourly_profile["diff_mean"].round(2)
hourly_profile["diff_median"] = hourly_profile["diff_median"].round(2)

print("\n=== 2. 24 小時日內剖面（中度熱緊迫佔比 78<=THI<89 與 內外 THI 差值） ===")
print(
    hourly_profile[[
        "int_mod_pct", "ext_mod_pct",
        "int_thi_mean", "ext_thi_mean",
        "diff_mean", "diff_median", "aligned_n",
    ]]
)


# 1. 篩選出「10:00 到 15:00」時段（含 10, 11, 12, 13, 14, 15 點）
df_int_10_15 = df_internal_all[
    df_internal_all["datetime"].dt.hour.between(10, 15)
].copy()
df_int_10_15["date"] = df_int_10_15["datetime"].dt.date
df_int_10_15["is_mod_78_89"] = (
    (df_int_10_15["thi_internal"] >= 78) & (df_int_10_15["thi_internal"] < 89)
)
df_int_10_15["is_stress_72_plus"] = df_int_10_15["thi_internal"] >= 72

# 估算每筆紀錄代表幾小時（自動依同日相鄰時間差中位數推估，若無法推估則預設 1 小時）
time_diffs = (
    df_int_10_15.sort_values("datetime")
    .groupby("date")["datetime"]
    .diff()
    .dt.total_seconds()
    .div(3600)
)
step_hours = float(time_diffs[(time_diffs > 0) & (time_diffs <= 6)].median())
if pd.isna(step_hours) or step_hours <= 0:
    step_hours = 1.0

df_int_10_15["est_hours"] = step_hours

# 2. 彙總「單日 10:00–15:00」每日表現
daily_10_15 = (
    df_int_10_15.groupby("date", as_index=True)
    .agg(
        records=("thi_internal", "count"),
        thi_mean_10_15=("thi_internal", "mean"),
        thi_max_10_15=("thi_internal", "max"),
        mod_ratio_10_15=("is_mod_78_89", "mean"),
        mod_est_hours=("is_mod_78_89", lambda s: round(float(s.sum() * step_hours), 2)),
        stress72_est_hours=("is_stress_72_plus", lambda s: round(float(s.sum() * step_hours), 2)),
    )
)
daily_10_15["thi_mean_10_15"] = daily_10_15["thi_mean_10_15"].round(2)
daily_10_15["thi_max_10_15"] = daily_10_15["thi_max_10_15"].round(2)
daily_10_15["mod_pct_10_15"] = (daily_10_15["mod_ratio_10_15"] * 100).round(1)

daily_10_15.index = pd.to_datetime(daily_10_15.index)

print(f"推估單筆取樣間隔約 {step_hours:.2f} 小時")
print("\n=== 4 月每日（10:00–15:00）明細 ===")
print(daily_10_15.loc["2026-04-01":"2026-04-30", [
    "thi_mean_10_15", "thi_max_10_15", "mod_pct_10_15", "mod_est_hours", "stress72_est_hours"
]])

print("\n=== 10 月每日（10:00–15:00）明細 ===")
print(daily_10_15.loc["2026-10-01":"2026-10-31", [
    "thi_mean_10_15", "thi_max_10_15", "mod_pct_10_15", "mod_est_hours", "stress72_est_hours"
]])