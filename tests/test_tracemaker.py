import numpy as np
import pandas as pd
import pytest
import xarray as xr

from tracemaker import barra, cli, solar, traces, wind


def test_turbine_curve_shape():
    t = wind.Turbine()
    u = np.array([0, 2.9, 3.0, 6, 9, 12, 20, 24.9, 25, 30])
    p = t.curve(u)
    assert p[0] == p[1] == 0 and p[2] > 0
    assert np.all(np.diff(p[2:8]) >= 0)  # rises to rated
    assert p[5] == p[6] == 1.0 and p[8] == p[9] == 0  # rated, then cut-out


def test_farm_curve_is_smoother_and_never_above_one():
    t = wind.Turbine()
    u = np.linspace(0, 30, 601)
    f = t.farm_curve(u)
    assert f.max() <= 1 and f.min() >= 0
    assert f[np.searchsorted(u, 2.5)] > 0  # spread reaches below cut-in
    assert f[np.searchsorted(u, 10)] < t.curve(np.array([10.0]))[0]  # rounded knee


def test_higher_specific_power_gives_less_output_at_moderate_wind():
    assert wind.Turbine(specific_power=400).curve(np.array([8.0]))[0] < wind.Turbine(specific_power=250).curve(np.array([8.0]))[0]


@pytest.mark.parametrize("hub,levels", [(150, (150, 150)), (120, (100, 150)), (40, (50, 100)), (300, (200, 250))])
def test_levels_for_hub(hub, levels):
    assert wind.levels_for(hub) == levels


def test_hub_speed_follows_power_law_between_levels():
    ds = xr.Dataset({"ua100m": ("time", [8.0]), "va100m": ("time", [0.0]),
                     "ua150m": ("time", [9.0]), "va150m": ("time", [0.0])})
    u = float(wind.hub_speed(ds, 120)[0])
    alpha = np.log(9 / 8) / np.log(1.5)
    assert u == pytest.approx(8 * 1.2**alpha)


def test_density_is_near_standard_at_sea_level_and_15c():
    ds = xr.Dataset({"ta150m": ("time", [288.15 - 0.0065 * 150]), "psl": ("time", [101325.0])})
    rho = float(wind.hub_density(ds, xr.DataArray(0.0), 150)[0])
    assert rho == pytest.approx(1.225 * np.exp(-150 / 8000), rel=0.01)


def test_half_hourly_is_aest_period_ending_and_keeps_a_constant():
    t = pd.date_range("2020-06-30 13:00", "2020-07-01 16:00", freq="20min")  # UTC
    s = traces.half_hourly(pd.Series(0.4, index=t))
    assert np.allclose(s, 0.4)
    assert s.index[0] == pd.Timestamp("2020-06-30 23:30")  # 13:30 UTC + 10 h, first full half-hour
    assert (s.index.minute % 30 == 0).all()


def test_half_hourly_puts_a_ramp_in_the_right_interval():
    t = pd.date_range("2020-01-01 00:00", "2020-01-01 03:00", freq="20min")
    s = traces.half_hourly(pd.Series(np.arange(len(t)) * 20.0, index=t))  # value = minutes since 00:00 UTC
    # The period ending 11:00 AEST is 00:30 to 01:00 UTC, whose mean minute is 45.
    assert s[pd.Timestamp("2020-01-01 11:00")] == pytest.approx(45)


def test_wide_layout_round_trip_and_reference_years(tmp_path):
    idx = pd.date_range("2010-07-01 00:30", "2011-07-01 00:00", freq="30min")
    s = pd.Series(np.random.default_rng(1).random(len(idx)), index=idx)
    (p,) = traces.write_reference_years(s, "Test", [2011], tmp_path)
    assert p.name == "Test_RefYear2011.csv"
    df = pd.read_csv(p)
    assert list(df.columns[:4]) == ["Year", "Month", "Day", "01"] and df.columns[-1] == "48"
    assert len(df) == 365 and (df.iloc[0, :3].tolist() == [2010, 7, 1])
    back = traces.read_wide(p)
    assert np.allclose(back.to_numpy(), s.round(6).to_numpy())
    assert back.index.equals(s.index)


def test_financial_year_boundary():
    idx = pd.DatetimeIndex(["2010-07-01 00:00", "2010-07-01 00:30", "2011-06-30 23:30", "2011-07-01 00:00"])
    assert traces.financial_year(idx).tolist() == [2010, 2011, 2011, 2011]


def test_parse_years_and_months_for():
    assert cli.parse_years("2011-2013,2015") == [2011, 2012, 2013, 2015]
    m = cli.months_for([2011, 2012])
    assert m[0] == (2010, 6) and m[-1] == (2012, 6)


def test_cell_index_and_box():
    assert barra.cell_index(barra.LAT0, barra.LON0) == (0, 0)
    i, j = barra.cell_index(-33.79, 138.94)
    assert abs(barra.LAT0 + i * barra.STEP + 33.79) <= 0.02
    with pytest.raises(ValueError):
        barra.cell_index(0.0, 138.0)
    box = barra.Box.around([-33.79, -33.70], [138.90, 139.00])
    assert box.i1 - box.i0 >= 3 and box.j1 - box.j0 >= 3


def test_cell_weights_sum_to_one():
    box = barra.Box.around([-33.79, -33.79, -33.70], [138.9, 138.9, 139.0])
    w = cli.cell_weights([-33.79, -33.79, -33.70], [138.9, 138.9, 139.0], box)
    assert float(w.sum()) == pytest.approx(1) and float(w.max()) == pytest.approx(2 / 3)


def test_solar_is_zero_at_night_and_clips_at_noon():
    t = pd.date_range("2020-12-21 00:00", "2020-12-21 23:40", freq="20min")  # UTC; noon AEST = 02:00 UTC
    hour_aest = (t.hour + 10) % 24
    sun = np.clip(np.sin((hour_aest - 6) / 13 * np.pi), 0, None)
    w = pd.DataFrame({"rsdsdir": 900 * sun, "rsdsdif": 100 * sun, "tas": 298.0, "uas": 2.0, "vas": 0.0}, index=t)
    cf = solar.capacity_factor(w, -33.8, 139.0, 400, solar.Plant())
    assert cf[hour_aest == 0].max() == 0
    assert 0.9 <= cf.max() <= 1.0
    assert cf.max() == pytest.approx(1.0)  # DC/AC 1.3 clips on a clear summer noon


@pytest.mark.live
def test_live_one_month_point():
    box = barra.Box.around([-33.79], [138.94], margin=0)
    da = barra._read("ua150m", "20min", 2024, 2, box)
    assert da.sizes["time"] == 29 * 72 and np.isfinite(da).all()


def test_model_years_keep_weekdays_and_fill_every_half_hour():
    idx = pd.date_range("2010-07-01 00:30", "2011-07-01 00:00", freq="30min")
    s = pd.Series(np.arange(len(idx), dtype=float), index=idx)
    m = traces.onto_model_years(s, 2011, [2022, 2023, 2025])
    assert m.notna().all() and len(m) == 17520 * 3  # none of these three years has a 29 February
    # 1 July 2021 is a Thursday, as was 1 July 2010: an exact 574-week shift.
    assert m[pd.Timestamp("2021-07-01 00:30")] == s[pd.Timestamp("2010-07-01 00:30")]
    t = pd.Timestamp("2022-09-14 12:00")
    src = t - pd.Timedelta(weeks=round((pd.Timestamp("2022-07-01") - pd.Timestamp("2010-07-01")).days / 7))
    assert m[t] == s[src] and t.dayofweek == src.dayofweek


def test_model_years_reproduce_most_of_aemos_layout():
    """AEMO's 2024 ISP file repeats its first model year over 2022-2055. The week-shift rule
    reproduces about 92% of its half-hours; AEMO moves some days by rules it does not publish."""
    from pathlib import Path
    f = Path("~/Work/trace-reference/aemo-isp-2024/wind/Goyder_South_RefYear2017.csv").expanduser()
    if not f.exists():
        pytest.skip("AEMO reference file not on this machine")
    aemo = traces.read_wide(f)
    days = round((pd.Timestamp("2021-07-01") - pd.Timestamp("2016-07-01")).days / 7) * 7
    ref = aemo["2021-07-01 00:30":"2022-07-01 00:00"].shift(freq=-pd.Timedelta(days=days))
    years = sorted(set(traces.financial_year(aemo.index)))
    ours = traces.onto_model_years(ref, 2017, years)
    a, o = aemo.align(ours, join="inner")
    exact = (a - o).abs() < 1e-6
    assert len(a) == len(aemo)
    assert exact.mean() > 0.88
    assert exact.groupby(traces.financial_year(a.index)).mean().min() > 0.4
