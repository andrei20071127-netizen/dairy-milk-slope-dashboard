from pathlib import Path
import numpy as np
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
data_dir = BASE_DIR / "data" / "weather_xinyi"   

SPECIAL_MISSING = {
    -999.1, -9.6, -999.6,
    -9.5, -999.5, -9995, -9999.5, 
    -9.7, -999.7, -9997, -9999.7,
    -9.8
}

def find_header_row(file_path, encoding = "utf-8"):
    """自動尋找以 "#" 開頭且包涵yyyymmddhh的標題列索引(0-based)"""
    with open(file_path, "r", encoding = encoding, errors = "replace") as f:
        for idx, line in enumerate(f):
            cleaned = line.replace("#", "").strip()
            if "yyyymmddhh" in cleaned and "TX01" in cleaned and "RH01" in cleaned:
                return idx
    raise ValueError(f"在{file_path.name}中找不到包含 yyyymmddhh, TX01, RH01 的標題列")

def clean_single_weather_csv(file_path, encoding = "utf-8"):
    """讀取單一氣象站CSV，自動對齊標題列、轉成時間並清理缺失及異常值"""
    header_idx = find_header_row(file_path, encoding = encoding) 
    df = pd.read_csv(file_path, skiprows=header_idx, encoding=encoding)

    df.columns = (
        df.columns.astype(str)
        .str.replace("#", "", regex = False)
        .str.strip()
    )


    # 確保只抓需要的欄位，避免不同檔案有多餘或順序不同的欄位
    needed_cols = [c for c in ["stno", "yyyymmddhh", "TX01", "RH01"] if c in df.columns]
    df = df[needed_cols].copy()
    df["source_file"] = file_path.name

    #時間轉換
    time_str = df["yyyymmddhh"].astype(str).str.strip()
    df["datetime"] = pd.to_datetime(time_str, format="%Y%m%d%H", errors = "coerce")

    #氣溫與相對濕度轉換
    for col in ["TX01", "RH01"]:
        val_str = df[col].astype(str).str.strip()
        df[col] = pd.to_numeric(val_str, errors="coerce")
    #清理 CODIS 特殊缺測值與物理範圍外的異常值
    df.loc[(df["TX01"].isin(SPECIAL_MISSING), "TX01")] = np.nan
    df.loc[(df["RH01"].isin(SPECIAL_MISSING), "RH01")] = np.nan

    df.loc[(df["TX01"] < -20) | (df["TX01"] > 50), "TX01"] = np.nan
    df.loc[(df["RH01"] <= 0) | (df["RH01"] > 100), "RH01"] = np.nan

    df_clean = (
        df.dropna(subset = ["datetime", "TX01", "RH01"])
        .sort_values("datetime")
        .reset_index(drop = True)
        .rename(columns={"TX01": "ext_temp", "RH01": "ext_rh"})
    )
    return df_clean

#抓出data中所有的csv檔 

csv_files = sorted(data_dir.glob("*.csv"))
print(f"共找到 {len(csv_files)} 個 CSV 檔：{[p.name for p in csv_files]}\n")

cleaned_weather_dfs = []
for f in csv_files:
    try:
        df_w = clean_single_weather_csv(f)
        print(f"{f.name} 清洗後 {len(df_w)} 筆（{df_w['datetime'].min()} ~ {df_w['datetime'].max()}）")
        cleaned_weather_dfs.append(df_w)
    except Exception as e:
        print(f"{f.name}處理失敗，原因：{e}")

if cleaned_weather_dfs:
    df_ext_all = pd.concat(cleaned_weather_dfs, ignore_index=True)
    df_ext_all = df_ext_all.sort_values("datetime").reset_index(drop = True)

    dup_count = df_ext_all.duplicated(subset = ["datetime"]).sum()
    print(f"\n發現重複時間點：{dup_count} 筆")

    df_ext_all = df_ext_all.drop_duplicates(subset=["datetime"]).reset_index(drop=True)
    print("=" * 50)
    print("氣象站整批合併完成！最終有效總筆數：", len(df_ext_all))
    print("整體最早時間：", df_ext_all["datetime"].min())
    print("整體最晚時間：", df_ext_all["datetime"].max())
    print(df_ext_all[["datetime", "ext_temp", "ext_rh", "source_file"]].head())