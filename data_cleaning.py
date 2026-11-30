from pathlib import Path
import pandas as pd

#這個程式把全部月份讀取+清洗成一個完整的牛舍內部資料集，方便後續計算 THI
#找出這支程式的所在路徑，方便後續讀取資料檔案
BASE_DIR = Path(__file__).resolve().parent
data_dir = BASE_DIR / "data"

def clean_single_internal_excel(file_path, sheet_name=0):
    """讀取單一月份的Excel檔案，轉成時間、排序、處理0.0異常值"""
    df_internal = pd.read_excel(file_path, sheet_name=sheet_name)
    df = df_internal.copy()
    df["source_file"] = file_path.name  #紀錄來源檔案名稱


    #檢查、強制把Temp、RH轉為數字
    for col in ["Temp", "RH"]:
        non_numeric_mask = pd.to_numeric(df[col], errors="coerce").isna() & df[col].notna()
        if non_numeric_mask.any():
            bad_vals = df.loc[non_numeric_mask, col].unique().tolist()
            print(f"{file_path.name}的{col}欄位發現非數值字串：{bad_vals}")
        df[col] = pd.to_numeric(df[col], errors="coerce")
                            
    #轉為標準時間格式並由舊到新排序
    df["datetime"] = pd.to_datetime(df["Time"])
    df = df.sort_values("datetime").reset_index(drop=True)

    zero_mask = (df["Temp"] == 0.0) & (df["RH"] == 0.0)
    df.loc[zero_mask, ["Temp", "RH"]] = float("nan")

    df_clean = df.dropna(subset=["datetime", "Temp", "RH"]).reset_index(drop=True)
    return df_clean

# 抓出 data/ 底下所有非暫存ㄉㄚ.xlsx檔並依檔名排序
xlsx_files = sorted([
    p for p in data_dir.glob("*.xlsx")
    if not p.name.startswith("~$")
])

print(f"共找到 {len(xlsx_files)} 個 Excel 檔案：")

# 逐一清洗每個月份的資料，並印出清洗後的有效筆數、最早時間、最晚時間
cleaned_dfs = []
for f in xlsx_files:
    try:
        df_part = clean_single_internal_excel(f, sheet_name=0)
        print(f"清洗後有效筆數：{len(df_part)}，最早時間：{df_part['datetime'].min()}，最晚時間：{df_part['datetime'].max()}")
        cleaned_dfs.append(df_part)
    except Exception as e:
        print(f"處理檔案 {f.name} 時發生錯誤：{e}")

# 合併成所有月份成完整牛舍內部資料，並依時間排序
if cleaned_dfs:
    df_internal_all = pd.concat(cleaned_dfs, ignore_index=True)
    df_internal_all = df_internal_all.sort_values("datetime").reset_index(drop=True)

    dup_count = df_internal_all.duplicated(subset=["datetime"]).sum()
    print(f"\n發現跨越的時間重複筆數：{len(df_internal_all)}")

    df_internal_all = df_internal_all.drop_duplicates(subset=["datetime"]).reset_index(drop=True)

    print("=" * 50)
    print("整批合併完成！最終有效總筆數：", len(df_internal_all))
    print("整體最早時間：", df_internal_all["datetime"].min())
    print("整體最晚時間：", df_internal_all["datetime"].max())
    print("\n合併後前 5 筆：")
    print(df_internal_all[["datetime", "Temp", "RH", "source_file"]].head())