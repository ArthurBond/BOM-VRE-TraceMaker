"""Validate the wind trace maker at Goyder South Wind Farm (SA) against public data.

    uv run python validation/goyder_south.py [--ref ~/Work/trace-reference]

Inputs, all public (see validation/README.md for where each comes from):
  osm/goyder_south_turbines_osm.csv      turbine positions mapped in OpenStreetMap
  aemo-isp-2024/wind/Goyder_South_RefYear*.csv   AEMO 2024 ISP traces (Open-ISP mirror)
  aemo-isp-2026/wind/Goyder_South_RefYear*.csv   AEMO 2026 ISP traces, if downloaded
  nem/goyder_5min.parquet                5-minute unit SCADA, UIGF and dispatch, GSWF1A + GSWF1B1
  barra-cache/                           BARRA-C2 downloads (made on first run)

Rules: the speed scale and loss factor are fitted on the calibration year only and every
score is reported on the later, held-out months. The AEMO traces are compared, never fitted.
Writes validation/results/goyder_south.json (scores and chart data).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from tracemaker import barra, cli, traces, wind

CAL = ("2024-08-13", "2025-06-30")  # calibration: rest of FY2025, from the first turbine count
VAL = ("2025-07-01", "2026-08-31")  # held out: FY2026 and July-August 2026 (BARRA-C2 ends there)
TURBINE_MW = 5.5  # GE 5.5-158; 38 + 37 turbines make the 209 + 203 MW registrations
MIN_TURBINES = 15  # skip half-hours with fewer turbines available than this
LAGS = range(-6, 7)  # half-hours, for the timing check


def scores(model: pd.Series, obs: pd.Series) -> dict:
    m, o = model.align(obs, join="inner")
    ok = m.notna() & o.notna()
    m, o = m[ok], o[ok]
    daily = pd.DataFrame({"m": m, "o": o}).resample("D").mean().dropna()
    return {"n": int(len(m)), "mean_model": float(m.mean()), "mean_obs": float(o.mean()),
            "bias": float(m.mean() - o.mean()), "rmse": float(np.sqrt(((m - o) ** 2).mean())),
            "corr": float(np.corrcoef(m, o)[0, 1]), "corr_daily": float(daily.corr().iloc[0, 1])}


def lag_scan(model: pd.Series, obs: pd.Series) -> dict:
    """Correlation with the model shifted by k half-hours. The peak should be at 0."""
    return {k: float(model.shift(k).corr(obs)) for k in LAGS}


def duration(s: pd.Series, n: int = 101) -> list[float]:
    return [round(float(x), 4) for x in np.quantile(s.dropna(), np.linspace(1, 0, n))]


def load_scada(ref: Path) -> pd.DataFrame:
    """Half-hourly farm output, turbines available and a dispatch-cap flag.

    Output is measured per available turbine: SCADA MW / (5.5 MW x turbines available).
    The turbine count (ELAV in INTERMITTENT_GEN_SCADA) takes out the commissioning ramp
    and turbine outages, so what is left to compare is the weather.
    """
    d = pd.read_parquet(ref / "nem" / "goyder_5min.parquet")
    wide = d.pivot_table(index="settlementdate", columns="duid",
                         values=["scada_mw", "uigf_mw", "semidispatchcap"], aggfunc="first")
    g = pd.read_parquet(ref / "nem" / "goyder_gen_scada.parquet")
    elav = g.pivot_table(index="run_datetime", columns="duid", values="elements_available", aggfunc="first")
    farm = pd.DataFrame({
        "scada": wide["scada_mw"].sum(axis=1, min_count=2),
        "uigf": wide["uigf_mw"].sum(axis=1, min_count=2),
        "capped": wide["semidispatchcap"].max(axis=1),
    })
    farm["turbines"] = elav.sum(axis=1, min_count=2).reindex(farm.index, method="ffill", limit=6)
    limit = g.pivot_table(index="run_datetime", columns="duid", values="local_limit_mw", aggfunc="first")
    farm["limit"] = limit.sum(axis=1, min_count=2).reindex(farm.index, method="ffill", limit=6)
    # 5-minute intervals ending T-25 .. T make the half-hour ending T.
    r = farm.resample("30min", label="right", closed="right")
    hh = r.agg({"scada": "mean", "uigf": "mean", "capped": "max", "turbines": "min", "limit": "min"})
    hh["limited"] = hh["limit"] < 0.98 * TURBINE_MW * hh.turbines  # a local limit below the turbines' rating
    hh["full"] = r["scada"].count() == 6
    hh["cf"] = hh.scada / (TURBINE_MW * hh.turbines)
    hh["uigf_cf"] = hh.uigf / (TURBINE_MW * hh.turbines)
    return hh


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", default="~/Work/trace-reference")
    ap.add_argument("--hub-height", type=float, default=150.0)
    a = ap.parse_args()
    ref = Path(a.ref).expanduser()
    out = Path(__file__).parent / "results"
    out.mkdir(exist_ok=True)

    tb = pd.read_csv(ref / "osm" / "goyder_south_turbines_osm.csv")
    cache = barra.Cache(ref / "barra-cache")
    turbine = wind.Turbine(hub_height=a.hub_height)
    raw = cli.wind_series(list(tb.lat), list(tb.lon), barra.months("2010-06", "2026-08"),
                          cache, turbine, losses=0.0, speed_scale=1.0)
    res: dict = {"turbines_mapped": len(tb), "hub_height": a.hub_height,
                 "specific_power": turbine.specific_power, "calibration": CAL, "validation": VAL}

    # --- Against SCADA -------------------------------------------------------------
    hh = load_scada(ref).loc[CAL[0]:VAL[1]]
    usable = hh.full & (hh.turbines >= MIN_TURBINES)
    clean = hh[usable & (hh.capped == 0) & ~hh.limited]  # not capped by dispatch or a local limit
    obs = clean.cf.clip(upper=1.0)
    res["scada"] = {"capacity_mw": 412.0, "turbine_mw": TURBINE_MW, "min_turbines": MIN_TURBINES,
                    "half_hours": int(usable.sum()), "uncurtailed_half_hours": int(len(clean)),
                    "capped_share": float((hh[usable].capped > 0).mean()),
                    "limited_share": float(hh[usable].limited.mean()),
                    "mean_cf_uncurtailed": float(obs.mean())}

    def fit(scale: float) -> tuple[float, float]:
        m = cli.wind_series(list(tb.lat), list(tb.lon), barra.months("2024-07", "2025-06"), cache,
                            turbine, 0.0, scale)
        mm, oo = m.align(obs.loc[CAL[0]:CAL[1]], join="inner")
        k = float((mm * oo).sum() / (mm * mm).sum())  # least-squares output factor
        return float(((k * mm - oo) ** 2).mean()), k

    grid = np.round(np.arange(0.85, 1.151, 0.01), 2)
    fits = {s: fit(s) for s in grid}
    best = min(fits, key=lambda s: fits[s][0])
    k = fits[best][1]
    res["fit"] = {"speed_scale": float(best), "output_factor": k, "losses": 1 - k}
    calibrated = cli.wind_series(list(tb.lat), list(tb.lon), barra.months("2010-06", "2026-08"),
                                 cache, turbine, 1 - k, float(best))
    blind = raw * 0.9  # the CLI default: 10 % losses, no speed scale
    v = slice(*VAL)
    res["scada"]["blind"] = scores(blind.loc[v], obs.loc[v])
    res["scada"]["calibrated"] = scores(calibrated.loc[v], obs.loc[v])
    res["scada"]["calibrated_vs_uigf"] = scores(calibrated.loc[v], hh[usable].uigf_cf.clip(upper=1).loc[v])
    res["scada"]["lag_scan"] = lag_scan(calibrated.loc[v], obs.loc[v])
    mv, ov = calibrated.loc[v].align(obs.loc[v], join="inner")
    res["scada"]["duration"] = {"model": duration(mv), "obs": duration(ov)}
    mc, oc = calibrated.loc[CAL[0]:VAL[1]].align(obs, join="inner")
    month = pd.DataFrame({"model": mc, "obs": oc}).resample("MS").mean()
    res["scada"]["monthly"] = {str(i.date())[:7]: [round(r.model, 4), round(r.obs, 4)] for i, r in month.iterrows()}
    # Chart sample: the held-out fortnight (starting on a Monday) with the fewest capped half-hours.
    have = obs.loc[v].resample("D").count()
    starts = [d for d in have.index if d.dayofweek == 0 and d + pd.Timedelta(days=14) <= have.index[-1]]
    first = max(starts, key=lambda d: have.loc[d:d + pd.Timedelta(days=13)].sum())
    wk = pd.DataFrame({"model": calibrated, "obs": obs}).loc[first + pd.Timedelta(minutes=30):first + pd.Timedelta(days=14)]
    res["scada"]["sample_fortnight"] = {"time": [str(t) for t in wk.index], "model": wk.model.round(4).tolist(),
                                        "obs": [None if pd.isna(x) else round(x, 4) for x in wk.obs]}

    print("fit:", res["fit"], flush=True)
    # --- Against AEMO ISP traces ----------------------------------------------------
    for isp in ("aemo-isp-2026", "aemo-isp-2024"):
        files = sorted((ref / isp / "wind").glob("Goyder_South_RefYear*.csv"))
        if not files:
            continue
        rows, dur = {}, None
        for f in files:
            y = int(f.stem[-4:])
            aemo = traces.read_wide(f)
            first = aemo[traces.financial_year(aemo.index) == traces.financial_year(aemo.index).min()]
            ours = calibrated[traces.financial_year(calibrated.index) == y]
            if len(ours) < 17000:
                continue
            # AEMO lays the reference year onto later model years in whole weeks, so weekdays
            # stay put. Find the week shift that maps its first model year onto the weather dates.
            best_shift, best_r = None, -2.0
            for weeks in range(-60, 600):
                shift = pd.Timedelta(weeks=weeks)
                moved = first.shift(freq=-shift)
                if moved.index[0] > ours.index[-1] or moved.index[-1] < ours.index[0]:
                    continue
                a2, o2 = moved.align(ours, join="inner")
                if len(a2) < 17000:
                    continue
                r = a2.corr(o2)
                if r > best_r:
                    best_shift, best_r = shift, r
            if best_shift is None:
                print(f"{isp} {y}: no overlap found (ours {ours.index[0]} to {ours.index[-1]}, {ours.isna().sum()} gaps)")
                continue
            mapped = first.shift(freq=-best_shift)
            # A month where AEMO's trace stops following the weather (correlation under 0.3)
            # means AEMO filled it from other data. Flag those months and score without them.
            both = pd.DataFrame({"o": ours, "a": mapped}).dropna()
            monthly = both.groupby(both.index.to_period("M")).apply(lambda x: x.o.corr(x.a))
            filled = [str(m) for m, r in monthly.items() if r < 0.3 and len(both.loc[str(m)]) > 1000]
            keep = ~both.index.to_period("M").astype(str).isin(filled)
            rows[y] = scores(both.o[keep], both.a[keep]) | {
                "shift_days": best_shift.days, "filled_months": filled,
                "lag_scan": lag_scan(both.o[keep], both.a[keep])}
            if y == 2019:
                m2, a2 = ours.align(mapped, join="inner")
                dur = {"ours": duration(m2), "aemo": duration(a2)}
        if rows:
            res[isp] = {"years": rows, "duration_2019": dur,
                        "mean_corr": float(np.mean([r["corr"] for r in rows.values()])),
                        "mean_bias": float(np.mean([r["bias"] for r in rows.values()]))}

    (out / "goyder_south.json").write_text(json.dumps(res, indent=1, default=str))
    print(json.dumps({k: v for k, v in res.items() if k not in ("aemo-isp-2024", "aemo-isp-2026")} |
                     {"scada": {k: v for k, v in res["scada"].items()
                                if k not in ("duration", "monthly", "sample_fortnight")}},
                     indent=1, default=str))
    for isp in ("aemo-isp-2026", "aemo-isp-2024"):
        if isp in res:
            print(isp, "mean corr", round(res[isp]["mean_corr"], 3), "mean bias", round(res[isp]["mean_bias"], 4))
            for y, r in res[isp]["years"].items():
                print(" ", y, {k: round(v, 3) if isinstance(v, float) else v for k, v in r.items()})


if __name__ == "__main__":
    main()
