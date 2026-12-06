from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from backend.cow_audit import build_cow_audit
from backend.microclimate import ANALYSIS_END, ANALYSIS_START


BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_INPUT = BASE_DIR / "output_milk" / "milk_panel_individual.csv"
DEFAULT_OUTPUT = BASE_DIR / "output_milk" / "cow_11025_extreme_value_audit.csv"
REPORT_COLUMNS = [
    "cow_id", "date", "daily_milk", "yesterday_milk",
    "session_1_milk", "session_2_milk", "source_file",
    "flags", "possible_causes",
]


def main() -> None:
  parser = argparse.ArgumentParser(
      description="檢核牛號 11025 的原始日乳量極端值；不自動清洗資料。"
  )
  parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
  parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
  args = parser.parse_args()

  if not args.input.exists():
    parser.error(f"找不到輸入檔：{args.input}")
  panel = pd.read_csv(args.input, encoding="utf-8-sig")
  panel["date"] = pd.to_datetime(panel["date"], errors="coerce")
  panel = panel[
      panel["date"].between(
          ANALYSIS_START.normalize(), ANALYSIS_END.normalize()
      )
  ]
  audit = pd.DataFrame(
      build_cow_audit(panel, "11025"), columns=REPORT_COLUMNS
  )
  args.output.parent.mkdir(parents=True, exist_ok=True)
  audit.to_csv(args.output, index=False, encoding="utf-8-sig")
  print(f"牛號 11025 候選異常：{len(audit)} 筆")
  print(f"報表：{args.output}")
  if audit.empty:
    print("指定分析年度內沒有觸發候選異常規則的記錄。")


if __name__ == "__main__":
  main()
