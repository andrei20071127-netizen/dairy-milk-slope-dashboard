import pandas as pd

xlsx_path = "data/202511月溫溼度.xlsx"
sheet_name = 0  # 也可改成特定工作表名稱，例如 "泌乳牛區1 (C1_Node_1)-16"

df_internal = pd.read_excel(xlsx_path, sheet_name=sheet_name)

df_internal["datetime"] = pd.to_datetime(df_internal["Time"])

df_internal = df_internal.sort_values("datetime").reset_index(drop = True)

# 1. 先看看有多少筆 Temp 或 RH 為 0.0（異常缺失）
zero_mask = (df_internal["Temp"] == 0.0) & (df_internal["RH"] == 0.0)
print("疑似異常缺失（Temp 與 RH 皆為 0.0）筆數：", zero_mask.sum())

# 2. 將異常的 0.0 轉為 NaN（標準空值）
df_internal.loc[zero_mask, ["Temp", "RH"]] = float("nan")

# 3. 針對後續要算 THI 的資料，移除 Temp 或 RH 為空值的列
df_clean = df_internal.dropna(subset=["datetime", "Temp", "RH"]).reset_index(drop=True)
print("清洗後有效筆數：", len(df_clean))
print("清洗後最早時間：", df_clean["datetime"].min())
print("清洗後最晚時間：", df_clean["datetime"].max())