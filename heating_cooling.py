from pathlib import Path
import matplotlib.pyplot as plt
import numpy as np
from thi_analysis import hourly_profile

# 設定中文字體（相容 Mac 與一般環境）
plt.rcParams["font.sans-serif"] = ["PingFang TC", "Heiti TC", "Noto Sans CJK TC", "Arial Unicode MS"]
plt.rcParams["axes.unicode_minus"] = False

# 確保 hour 為 0~23 欄位
hp = hourly_profile.reset_index().sort_values("hour")
hours = hp["hour"].values

fig, (ax1, ax2) = plt.subplots(
    2, 1, figsize=(11, 7.5), sharex=True, gridspec_kw={"height_ratios": [1.35, 1]}
)

# --- 上圖：24 小時中度熱緊迫佔比（呈現升溫快、散熱慢） ---
ax1.axvspan(5, 10, color="#FFE5B4", alpha=0.35, label="快速升溫期 (06–10時)")
ax1.axvspan(10, 15, color="#FFADAD", alpha=0.35, label="日間高峰期 (10–15時)")
ax1.axvspan(15, 23, color="#BDE0FE", alpha=0.25, label="傍晚緩步退潮期 (15–23時)")

ax1.plot(hours, hp["int_mod_pct"], marker="o", linewidth=2.5, color="#D62828", label="牛舍內部中度熱緊迫佔比 (%)")
ax1.plot(hours, hp["ext_mod_pct"], marker="s", linestyle="--", linewidth=1.8, color="#457B9D", label="信義外站中度熱緊迫佔比 (%)")

# 標註最低點與最高峰
min_idx = hp["int_mod_pct"].idxmin()
ax1.annotate(
    f"全天低谷 {hp.loc[min_idx, 'int_mod_pct']:.1f}%\n(05:00)",
    xy=(hp.loc[min_idx, "hour"], hp.loc[min_idx, "int_mod_pct"]),
    xytext=(2.2, 26),
    arrowprops=dict(arrowstyle="->", color="#333333"),
    fontsize=9.5,
    fontweight="bold",
)
ax1.annotate(
    "高峰 45.8%\n(11:00–12:00)",
    xy=(11.5, 45.8),
    xytext=(12.8, 46.5),
    arrowprops=dict(arrowstyle="->", color="#D62828"),
    fontsize=9.5,
    fontweight="bold",
    color="#9B2226",
)

ax1.set_title("牛舍微氣候 24 小時日內節奏：上午快速升溫、午後緩步退潮與內外落差", fontsize=13, fontweight="bold", pad=12)
ax1.set_ylabel("中度熱緊迫佔比 (%)\n(78 ≤ THI < 89)", fontsize=10.5)
ax1.set_ylim(15, 52)
ax1.grid(True, linestyle=":", alpha=0.5)
ax1.legend(loc="upper left", ncol=2, fontsize=9)

# --- 下圖：內外 THI 差值中位數 (diff_median) ---
colors = ["#E76F51" if (6 <= h <= 11 or 17 <= h <= 19) else "#2A9D8F" for h in hours]
bars = ax2.bar(hours, hp["diff_median"], color=colors, alpha=0.85, width=0.68)
ax2.axhline(0, color="#333333", linewidth=1)

for bar, val in zip(bars, hp["diff_median"]):
    if not np.isnan(val):
        ax2.text(
            bar.get_x() + bar.get_width() / 2,
            val + 0.03,
            f"+{val:.2f}",
            ha="center",
            va="bottom",
            fontsize=8,
        )

ax2.set_ylabel("內外 THI 差值中位數\n(ΔTHI = 舍內 - 外站)", fontsize=10.5)
ax2.set_xlabel("一天小時區間 (0–23 時)", fontsize=10.5)
ax2.set_xticks(range(0, 24))
ax2.set_ylim(0, 1.42)
ax2.grid(True, linestyle=":", alpha=0.5)
ax2.text(
    0.5, 1.24,
    "橘色柱狀：早晨蓄熱升溫落差高峰 (06–11時, 最高 +1.17) 與傍晚餘熱滯留 (17–19時, +0.91)",
    fontsize=9,
    color="#9B2226",
    fontweight="bold",
)

plt.tight_layout()

# 若在 VS Code 本機執行可存檔；在 Colab 也會直接顯示
try:
    out_file = Path(__file__).resolve().parent / "diurnal_heating_cooling.png"
    plt.savefig(out_file, dpi=220)
    print("圖表已儲存至：", out_file)
except NameError:
    plt.savefig("diurnal_heating_cooling.png", dpi=220)

plt.show()
