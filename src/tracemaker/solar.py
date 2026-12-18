"""Irradiance to solar farm capacity factor with pvlib.

BARRA-C2 20-minute variables used: rsdsdir and rsdsdif (direct and diffuse on the
horizontal, instantaneous), tas (2 m air temperature) and uas, vas (10 m wind).
Direct normal irradiance is rsdsdir / cos(zenith), only while the sun is above 3 degrees.

Two layouts, after AEMO's resource types: SAT (single-axis tracking, north-south axis,
with backtracking) and FFP (fixed flat plate, facing north, tilted at the latitude).
Output is per unit of inverter (AC) capacity, so a DC/AC ratio above 1 clips at 1.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
import pvlib

VARIABLES = ["rsdsdir", "rsdsdif", "tas", "uas", "vas"]


@dataclass(frozen=True)
class Plant:
    layout: str = "SAT"  # "SAT" or "FFP"
    dc_ac: float = 1.3
    gcr: float = 0.33  # ground coverage ratio of tracker rows
    max_angle: float = 60.0  # tracker limit, degrees
    gamma: float = -0.0035  # power change per kelvin of cell temperature
    dc_losses: float = 0.10  # soiling, mismatch, wiring, degradation
    inverter_eff: float = 0.98


def capacity_factor(w: pd.DataFrame, lat: float, lon: float, altitude: float,
                    plant: Plant = Plant()) -> pd.Series:
    """w: DataFrame indexed by UTC instants with the VARIABLES columns. Returns AC capacity factor."""
    t = pd.DatetimeIndex(w.index).tz_localize("UTC")
    sun = pvlib.solarposition.get_solarposition(t, lat, lon, altitude)
    cosz = np.cos(np.radians(sun["apparent_zenith"].to_numpy()))
    dhi = w["rsdsdif"].clip(lower=0).to_numpy()
    dni = np.where(sun["apparent_elevation"] > 3, w["rsdsdir"].clip(lower=0) / np.maximum(cosz, 0.05), 0.0)
    ghi = dhi + dni * np.maximum(cosz, 0)

    if plant.layout == "SAT":
        trk = pvlib.tracking.singleaxis(sun["apparent_zenith"], sun["azimuth"], axis_tilt=0,
                                        axis_azimuth=0, max_angle=plant.max_angle,
                                        backtrack=True, gcr=plant.gcr)
        tilt, azimuth = trk["surface_tilt"].fillna(0), trk["surface_azimuth"].fillna(0)
    elif plant.layout == "FFP":
        tilt, azimuth = abs(lat), 0.0  # southern hemisphere: face north
    else:
        raise ValueError(f"Unknown layout {plant.layout!r}; use SAT or FFP.")

    poa = pvlib.irradiance.get_total_irradiance(
        tilt, azimuth, sun["apparent_zenith"], sun["azimuth"], dni, ghi, dhi,
        dni_extra=pvlib.irradiance.get_extra_radiation(t), airmass=pvlib.atmosphere.get_relative_airmass(sun["apparent_zenith"]),
        model="perez", albedo=0.2)["poa_global"].fillna(0).clip(lower=0)

    wind = np.hypot(w["uas"].to_numpy(), w["vas"].to_numpy())
    cell = pvlib.temperature.faiman(poa, w["tas"].to_numpy() - 273.15, wind)
    dc = poa / 1000 * (1 + plant.gamma * (cell - 25)) * (1 - plant.dc_losses)  # per unit of DC
    ac = np.minimum(dc * plant.dc_ac * plant.inverter_eff, 1.0)
    return pd.Series(np.asarray(ac, dtype=float), index=w.index, name="cf")
