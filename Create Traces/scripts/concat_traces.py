import os
import re
import calendar
import pandas as pd
from datetime import datetime

# ---------- locate latest Trace_* folder ----------
TRACE_RE = re.compile(r"^Traces_(\d{2})(\d{2})(\d{4})(\d{2})(\d{2})$")

def latest_trace_folder(parent_dir: str) -> str | None:
    latest = None
    latest_dt = None
    for name in os.listdir(parent_dir):
        m = TRACE_RE.match(name)
        if not m: 
            continue
        d, M, y, h, mnt = map(int, m.groups())
        dt = datetime(y, M, d, h, mnt)
        if latest_dt is None or dt > latest_dt:
            latest_dt = dt
            latest = os.path.join(parent_dir, name)
    return latest

# ---------- AEMO rolling reference logic ----------
START_YEAR = 2021
END_YEAR   = 2052

# direct mapping (no rolling)
DIRECT_START_YEAR = {
    2021: 2022,      # 2021-22 → RefYear2022
    2022: 2023,      # 2022-23 → RefYear2023
    2023: 2024,      # 2023-24 → **force RefYear2024**, not 2018
}

# Rolling cycle starting at 2024-25; repeat this list modulo 13 past 2036-37
ROLLING_START_YEARS = [
    2019, 2020, 2021, 2022, 2023, 2015,
    2011, 2012, 2013, 2014, 2015, 2016, 2017
]

def reference_start_year_for_planning_year(year_start: int) -> int:
    """Given planning FY 'year_start' (e.g. 2024 for 2024-25),
    return the reference-year start (e.g. 2018 for 2018-19)."""
    if year_start in DIRECT_START_YEAR:
        return DIRECT_START_YEAR[year_start]
    # rolling from 2024-25 onward
    offset = (year_start - 2024) % len(ROLLING_START_YEARS)
    return ROLLING_START_YEARS[offset]

# ---------- leap-year-safe remapping ----------
def map_ts_to_planning_year(ts: pd.Timestamp, fy_start: int) -> pd.Timestamp:
    """Keep month, day, and time; change the year(s) to the planning FY."""
    new_year = fy_start if ts.month >= 7 else fy_start + 1
    return pd.Timestamp(
        year=new_year, month=ts.month, day=ts.day,
        hour=ts.hour, minute=ts.minute, second=ts.second, microsecond=ts.microsecond
    )

def remap_trace_to_finyear(df: pd.DataFrame, ref_start: int, target_start: int) -> pd.DataFrame:
    """Return df remapped to the target FY while preserving intraday resolution.
       - Drop Feb 29 if target is non-leap and reference is leap.
       - Insert Feb 29 (copied from Jul 1) if target is leap and reference is non-leap."""
    df = df.copy()
    df.index = pd.to_datetime(df.index)  # ensure DateTimeIndex
    df.sort_index(inplace=True)

    target_is_leap = calendar.isleap(target_start + 1)
    ref_is_leap = calendar.isleap(ref_start + 1)

    # 1) If target is non-leap, drop Feb 29 *before* mapping years to avoid invalid dates
    if ref_is_leap and not target_is_leap:
        df = df[~((df.index.month == 2) & (df.index.day == 29))]

    # 2) Map timestamps to the planning FY (keeps hours/minutes intact)
    mapped = df.copy()
    mapped.index = mapped.index.map(lambda t: map_ts_to_planning_year(t, target_start))

    # 3) If target is leap but reference is non-leap, synthesize Feb 29 by copying Jul 1
    if (not ref_is_leap) and target_is_leap:
        july1 = pd.Timestamp(year=target_start, month=7, day=1)
        day0 = mapped.index.normalize()[0]
        # Prefer true Jul 1; if not found for some reason, use first day's times-of-day
        source_day = july1 if (mapped.index.normalize() == july1).any() else day0
        src_block = mapped[mapped.index.normalize() == source_day]
        if not src_block.empty:
            feb29_date = pd.Timestamp(year=target_start + 1, month=2, day=29)
            feb29_block = src_block.copy()
            feb29_block.index = [
                feb29_date.replace(hour=t.hour, minute=t.minute, second=t.second, microsecond=t.microsecond)
                for t in src_block.index
            ]
            mapped = pd.concat([mapped, feb29_block]).sort_index()

    # 4) Clip exactly to the planning FY window [Jul 1, next Jul 1)
    start = pd.Timestamp(year=target_start, month=7, day=1)
    stop  = pd.Timestamp(year=target_start + 1, month=7, day=1)
    mapped = mapped[(mapped.index >= start) & (mapped.index < stop)]
    return mapped

# ---------- core processing ----------
FILE_RE = re.compile(r"^(?P<project>.+)_RefYear(?P<start>\d{4})\.csv$", re.IGNORECASE)

def build_grouped_for_tech(latest_dir: str, tech: str):
    in_dir  = os.path.join(latest_dir, tech)
    out_dir = os.path.join(os.path.dirname(latest_dir), tech)  # sibling 'solar' / 'wind' at parent
    os.makedirs(out_dir, exist_ok=True)

    # Discover projects from filenames
    projects = {}
    for fn in os.listdir(in_dir):
        m = FILE_RE.match(fn)
        if not m: 
            continue
        proj = m.group("project")
        refy = int(m.group("start"))
        projects.setdefault(proj, set()).add(refy)

    for proj, have_years in projects.items():
        parts = []
        for y in range(START_YEAR, END_YEAR):
            ref_start = reference_start_year_for_planning_year(y)
            src_name  = f"{proj}_RefYear{ref_start}.csv"
            src_path  = os.path.join(in_dir, src_name)
            if not os.path.exists(src_path):
                print(f"[{tech}] {proj}: missing {src_name} – skipping {y}-{str(y+1)[-2:]}")
                continue

            # Read: assume first column is timestamp, rest are data
            df = pd.read_csv(src_path) #, index_col=0, parse_dates=[0])

            # Remap to the target FY with leap-safe handling
            remapped = remap_trace_to_finyear(df, ref_start, y)
            parts.append(remapped)

        if not parts:
            print(f"[{tech}] {proj}: no data produced.")
            continue

        out = pd.concat(parts)
        out_path = os.path.join(out_dir, f"{proj}_RefYear4006.csv")
        # out['Year'] = pd.date_range("2021-07-01", "2052-06-30", freq="D").year
        out.to_csv(out_path,index=False)
        print(f"[{tech}] Saved {out_path}")

# ---------- run ----------
if __name__ == "__main__":
    PARENT_DIR = "../"  # set this
    latest = latest_trace_folder(PARENT_DIR)
    if not latest:
        raise SystemExit("No Trace_* folder found.")
    for tech in ("solar", "wind"):
        build_grouped_for_tech(latest, tech)
