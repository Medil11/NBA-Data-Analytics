"""Rebuild data/ in one command: Kaggle injuries + nba_api game logs, then check the salary files.

Usage: python get_data.py   (safe to re-run: files already in data/ are kept)
"""
import os, runpy, shutil, sys

import kagglehub

os.makedirs("data", exist_ok=True)

# 1. Injured-list placements (Pro Sports Transactions, via Kaggle). Public dataset, no Kaggle login needed.
if not os.path.exists("data/injuries_kaggle.csv"):
    src = kagglehub.dataset_download("loganlauton/nba-injury-stats-1951-2023")
    shutil.copy(os.path.join(src, "NBA Player Injury Stats(1951 - 2023).csv"), "data/injuries_kaggle.csv")
    print("injuries -> data/injuries_kaggle.csv")

# 2. Player and team game logs, 2010-11 to 2022-23 (nba.com via nba_api, ~1 min).
runpy.run_path("fetch_games.py")

# 3. Salaries are not redistributed (HoopsHype terms), so they cannot be downloaded here: only checked.
missing = [f"data/salaries_{y}.csv" for y in range(2018, 2023) if not os.path.exists(f"data/salaries_{y}.csv")]
if missing:
    sys.exit("Missing salary files (see README, 'Data'): " + ", ".join(missing))
print("data/ is complete")
