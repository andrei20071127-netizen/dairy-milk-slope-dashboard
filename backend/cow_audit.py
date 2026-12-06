from __future__ import annotations

from typing import Any

import pandas as pd


def build_cow_audit(panel: pd.DataFrame, cow_id: str = "11025") -> list[dict[str, Any]]:
  cow_column = next(
      (column for column in ("牛号", "牛號") if column in panel.columns),
      None,
  )
  if panel.empty or cow_column is None:
    return []
  rows = panel[panel[cow_column].astype(str) == str(cow_id)].copy()
  if rows.empty:
    return []

  rows["date"] = pd.to_datetime(rows["date"], errors="coerce")
  rows = rows.sort_values("date")
  results = []
  for _, row in rows.iterrows():
    milk = pd.to_numeric(row.get("daily_milk"), errors="coerce")
    previous = pd.to_numeric(row.get("昨天总奶量"), errors="coerce")
    session_1 = pd.to_numeric(row.get("今天的产量 1"), errors="coerce")
    session_2 = pd.to_numeric(row.get("今天的产量 2"), errors="coerce")
    rolling_mean = pd.to_numeric(row.get("7天的平均产量"), errors="coerce")
    flags = []
    causes = set()

    if pd.notna(milk) and milk <= 0:
      flags.append("乳量為零或負值")
      causes.update(["漏擠／停乳", "感測器或匯入異常"])
    if pd.notna(milk) and milk > 60:
      flags.append("日乳量高於 60 kg")
      causes.update(["感測器／單位或欄位異常", "需人工核對"])
    if pd.notna(session_1) and pd.notna(session_2):
      session_total = session_1 + session_2
      if (session_1 == 0) != (session_2 == 0):
        flags.append("單一擠乳時段為零")
        causes.update(["漏擠／資料漏列", "擠乳器或感測器異常"])
      if pd.notna(milk) and abs(milk - session_total) > 1.0:
        flags.append("日乳量與 AM/PM 時段加總差異 > 1 kg")
        causes.update(["欄位日期或擠乳時段對應錯位", "感測器／匯入異常"])
    if pd.notna(milk) and pd.notna(previous) and previous > 0:
      relative_change = (milk - previous) / previous
      if relative_change <= -0.4:
        flags.append("較昨日下降至少 40%")
        causes.update(["漏擠／擠乳資料缺漏", "健康或採食事件", "感測器異常"])
      elif relative_change >= 0.4:
        flags.append("較昨日上升至少 40%")
        causes.update(["補登／重複資料", "感測器或欄位異常"])
    if pd.notna(milk) and pd.notna(rolling_mean) and rolling_mean > 0:
      if milk < rolling_mean * 0.5 or milk > rolling_mean * 1.5:
        flags.append("偏離原始 7 日平均至少 50%")
        causes.update(["漏擠或重複紀錄", "健康事件", "感測器異常"])
      elif milk < rolling_mean * 0.7 or milk > rolling_mean * 1.3:
        flags.append("偏離原始 7 日平均至少 30%")
        causes.update([
            "漏擠或重複紀錄",
            "健康／採食事件",
            "泌乳階段或 DIM 變化（DIM 未提供）",
            "感測器異常",
        ])

    results.append({
        "cow_id": str(cow_id),
        "date": row["date"].strftime("%Y-%m-%d") if pd.notna(row["date"]) else None,
        "daily_milk": float(milk) if pd.notna(milk) else None,
        "yesterday_milk": float(previous) if pd.notna(previous) else None,
        "session_1_milk": float(session_1) if pd.notna(session_1) else None,
        "session_2_milk": float(session_2) if pd.notna(session_2) else None,
        "source_file": row.get("source_file"),
        "flags": flags,
        "possible_causes": sorted(causes),
    })
  return [row for row in results if row["flags"]]
