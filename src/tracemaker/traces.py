"""From 20-minute UTC capacity factors to AEMO-style half-hourly trace files.

Time conventions:
* BARRA-C2 20-minute values are instantaneous, stamped in UTC.
* NEM time is AEST (UTC+10, no daylight saving). AEMO half-hours are period-ending:
  column 01 is 00:00 to 00:30, column 48 is 23:30 to 24:00.
* A half-hour value is the trapezoid mean of the instants that bound it, on a 10-minute
  grid interpolated from the 20-minute values.

Reference years are financial years named by the year they end in: RefYear2011 holds
weather from 1 July 2010 to 30 June 2011.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

AEST = pd.Timedelta(hours=10)


def site_mean(cf: xr.DataArray, weights: xr.DataArray) -> pd.Series:
    """Weighted mean over grid cells. weights has dims (lat, lon) and sums to 1."""
    s = (cf * weights).sum(("lat", "lon")).to_series()
    s.index = pd.DatetimeIndex(s.index, name="time_utc")
    return s


def half_hourly(s: pd.Series) -> pd.Series:
    """Instantaneous UTC series to period-ending AEST half-hour means."""
    t = s.index
    fine = pd.date_range(t[0], t[-1], freq="10min")
    x = pd.Series(np.interp(fine.asi8, t.asi8, s.to_numpy()), index=fine)
    # Trapezoid over (T-30, T]: weights 1/2, 1, 1, 1/2 on the instants T-30, T-20, T-10, T.
    trap = (x.shift(3) / 2 + x.shift(2) + x.shift(1) + x / 2) / 3
    out = trap[(trap.index.minute % 30 == 0)].dropna()
    out.index = out.index + AEST
    out.index.name = "end_aest"
    return out


def financial_year(index: pd.DatetimeIndex) -> np.ndarray:
    """Financial year that each period-ending stamp belongs to, named by its end year."""
    start = index - pd.Timedelta(minutes=30)
    return np.where(start.month >= 7, start.year + 1, start.year)


def to_wide(s: pd.Series) -> pd.DataFrame:
    """Half-hourly series to AEMO's wide layout: Year, Month, Day, 01 .. 48."""
    start = s.index - pd.Timedelta(minutes=30)
    df = pd.DataFrame({"Year": start.year, "Month": start.month, "Day": start.day,
                       "p": start.hour * 2 + start.minute // 30 + 1, "v": s.to_numpy()})
    wide = df.pivot_table(index=["Year", "Month", "Day"], columns="p", values="v")
    wide.columns = [f"{c:02d}" for c in wide.columns]
    return wide.reset_index()


def write_reference_years(s: pd.Series, name: str, years: list[int], out: str | Path,
                          model_years: list[int] | None = None) -> list[Path]:
    """One CSV per reference year, named <name>_RefYear<year>.csv, 6 decimals like AEMO.

    With model_years, each file holds the reference year laid onto those model years, as in
    AEMO's ISP files; otherwise it holds the reference year on its own weather dates.
    """
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    fy = financial_year(s.index)
    paths = []
    for y in years:
        part = s[fy == y]
        if len(part) < 48 * 365:
            raise ValueError(f"Reference year {y} is incomplete: {len(part)} half-hours.")
        if model_years:
            part = onto_model_years(part, y, model_years)
        p = out / f"{name}_RefYear{y}.csv"
        to_wide(part).to_csv(p, index=False, float_format="%.6f")
        paths.append(p)
    return paths


def read_wide(path: str | Path) -> pd.Series:
    """Read an AEMO (or our) wide trace file back to a period-ending half-hourly series."""
    df = pd.read_csv(path)
    long = df.melt(id_vars=["Year", "Month", "Day"], var_name="p", value_name="v")
    start = pd.to_datetime(long[["Year", "Month", "Day"]]) + pd.to_timedelta(
        (long["p"].astype(int) - 1) * 30, unit="min")
    s = pd.Series(long["v"].to_numpy(), index=start + pd.Timedelta(minutes=30)).sort_index()
    s.index.name = "end_aest"
    return s


def onto_model_years(ref: pd.Series, ref_year: int, model_years: list[int]) -> pd.Series:
    """Lay one reference year onto later model (financial) years the way AEMO's ISP files do.

    Each model year is the reference year moved by the whole number of weeks nearest the
    calendar gap, so weekdays stay put. The day or two a 52-week shift leaves uncovered at
    either end of a model year are filled from the week next to it. Against AEMO's 2024 ISP
    files this reproduces about 92% of half-hours: AEMO sometimes changes the shift by a
    week partway through a model year and moves some other days, by rules it does not publish.
    """
    start = pd.Timestamp(f"{ref_year - 1}-07-01")
    parts = []
    for m in model_years:
        days = (pd.Timestamp(f"{m - 1}-07-01") - start).days
        weeks = round(days / 7)
        idx = pd.date_range(f"{m - 1}-07-01 00:30", f"{m}-07-01 00:00", freq="30min", name="end_aest")
        y = ref.shift(freq=pd.Timedelta(weeks=weeks)).reindex(idx)
        for k in (1, -1, 2, -2):  # fill the uncovered edge days
            y = y.fillna(ref.shift(freq=pd.Timedelta(weeks=weeks + k)).reindex(idx))
        parts.append(y)
    return pd.concat(parts)
