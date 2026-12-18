"""Wind speed at hub height to wind farm capacity factor.

Steps, each one a small function:
1. Hub-height speed: power-law shear between the two BARRA-C2 model levels around the hub.
2. Air density at hub height from sea-level pressure, orography and hub-height temperature.
3. Density-corrected speed (IEC 61400-12-1): u * (rho / 1.225) ** (1/3).
4. Power curve of one turbine, built from its specific power (rated W per m2 of rotor).
   No manufacturer curve is needed, so any turbine with a public rating and rotor works.
5. Farm curve: the turbine curve smoothed with a Gaussian of speed spread
   sigma = 0.6 + 0.2 u (Staffell and Pfenninger 2016, Renewables.ninja). This stands in
   for the spread of wind over the farm and for sub-grid variability.
6. Losses (wakes, electrical, availability) as one factor.

Power is computed at every 20-minute step and averaged afterwards, because averaging the
speed first would bias the result through the curved power curve.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import xarray as xr

LEVELS = (50, 100, 150, 200, 250)  # m, BARRA-C2 20-minute model levels
RHO0 = 1.225  # kg m-3, standard air density
R_DRY, G = 287.05, 9.80665


@dataclass(frozen=True)
class Turbine:
    specific_power: float = 280.0  # W per m2; GE 5.5-158 is 5.5e6 / (pi * 79**2) = 280
    hub_height: float = 150.0  # m; AEMO's 2026 ISP assumes 150 m for new wind
    cut_in: float = 3.0  # m/s
    cut_out: float = 25.0  # m/s
    cp: float = 0.45  # peak power coefficient below rated

    def curve(self, u: np.ndarray) -> np.ndarray:
        """Per-unit output of one turbine at standard air density."""
        p = np.minimum(0.5 * RHO0 * self.cp * u**3 / self.specific_power, 1.0)
        return np.where((u >= self.cut_in) & (u < self.cut_out), p, 0.0)

    def farm_curve(self, u: np.ndarray) -> np.ndarray:
        """Turbine curve smoothed over speed with sigma = 0.6 + 0.2 u."""
        grid = np.arange(0.0, 40.0, 0.05)
        sigma = 0.6 + 0.2 * grid
        w = np.exp(-0.5 * ((grid[None, :] - grid[:, None]) / sigma[:, None]) ** 2)
        smooth = (w * self.curve(grid)[None, :]).sum(1) / w.sum(1)
        return np.interp(u, grid, smooth, right=0.0)


def levels_for(hub: float) -> tuple[int, int]:
    """The two BARRA-C2 levels used to reach the hub height."""
    if hub in LEVELS:
        return int(hub), int(hub)
    lo = max([z for z in LEVELS if z < hub], default=LEVELS[0])
    hi = min([z for z in LEVELS if z > hub], default=LEVELS[-1])
    if lo == hi:  # outside 50 to 250 m: extrapolate from the two nearest levels
        lo, hi = (LEVELS[0], LEVELS[1]) if hub < LEVELS[0] else (LEVELS[-2], LEVELS[-1])
    return lo, hi


def variables(hub: float) -> list[str]:
    lo, hi = levels_for(hub)
    zs = sorted({lo, hi})
    near = min(zs, key=lambda z: abs(z - hub))
    return [f"ua{z}m" for z in zs] + [f"va{z}m" for z in zs] + [f"ta{near}m", "psl"]


def hub_speed(ds: xr.Dataset, hub: float) -> xr.DataArray:
    lo, hi = levels_for(hub)
    speed = {z: np.hypot(ds[f"ua{z}m"], ds[f"va{z}m"]) for z in {lo, hi}}
    if lo == hi:
        return speed[lo]
    alpha = np.log(np.maximum(speed[hi], 0.1) / np.maximum(speed[lo], 0.1)) / np.log(hi / lo)
    return speed[lo] * (hub / lo) ** alpha.clip(-0.5, 1.0)


def hub_density(ds: xr.Dataset, orog: xr.DataArray, hub: float) -> xr.DataArray:
    """Ideal-gas density at hub height. Pressure: sea-level pressure lowered hypsometrically."""
    t = ds[[v for v in ds if v.startswith("ta")][0]]
    z = orog + hub
    p = ds["psl"] * np.exp(-G * z / (R_DRY * (t + 0.0065 * z / 2)))
    return p / (R_DRY * t)


def capacity_factor(ds: xr.Dataset, orog: xr.DataArray, turbine: Turbine,
                    losses: float = 0.0, speed_scale: float = 1.0) -> xr.DataArray:
    """Capacity factor (0 to 1) at every time step and grid cell.

    speed_scale multiplies the hub-height speed. It is 1 for a blind trace and is fitted
    on calibration years when measured output exists (see calibrate.py).
    """
    u = hub_speed(ds, turbine.hub_height) * speed_scale
    u_eq = u * (hub_density(ds, orog, turbine.hub_height) / RHO0) ** (1 / 3)
    cf = xr.apply_ufunc(turbine.farm_curve, u_eq)
    return (cf * (1 - losses)).rename("cf")
