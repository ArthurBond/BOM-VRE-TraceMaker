"""Write the results page (static HTML with inline SVG charts) from validation/results/*.json.

    uv run python validation/page.py --out ~/Work/arthurbond-site/bom-traces
"""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path

HERE = Path(__file__).parent
REPO = "https://github.com/ArthurBond/BOM-VRE-TraceMaker"
# Checked with the dataviz skill's validator on the #0d242b surface: each pair that shares a chart passes.
C = {"model": "#3b9ae0", "obs": "#cf8a25", "aemo": "#d8649f", "grid": "#29434b", "muted": "#9db3b3"}


def pct(x: float, d: int = 1) -> str:
    return f"{100 * x:.{d}f}%"


def line_chart(series: list[tuple[str, list[float], str, str]], xlabels: list[tuple[int, str]],
               title: str, w: int = 960, h: int = 300, ymax: float = 1.0, ylabel: str = "Capacity factor",
               tips: list[str] | None = None) -> str:
    """series: (name, values, colour, dash). Values are 0..ymax."""
    l, r, t, b = 52, 30, 14, 34
    n = max(len(v) for _, v, _, _ in series)
    x = lambda i: l + (w - l - r) * i / max(n - 1, 1)
    y = lambda v: t + (h - t - b) * (1 - v / ymax)
    out = [f'<div class="chart" tabindex="0" role="region" aria-label="{html.escape(title)} (scrolls sideways)"><svg viewBox="0 0 {w} {h}" role="img" aria-label="{html.escape(title)}">']
    for k in range(0, 5):
        v = ymax * k / 4
        out.append(f'<line x1="{l}" x2="{w - r}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="g"/>'
                   f'<text x="{l - 8}" y="{y(v) + 4:.1f}" class="ax" text-anchor="end">{pct(v, 0)}</text>')
    for i, lab in xlabels:
        out.append(f'<text x="{x(i):.1f}" y="{h - 10}" class="ax" text-anchor="middle">{html.escape(lab)}</text>')
    for name, vals, col, dash in series:
        runs, run = [], []  # a gap (None) breaks the line
        for i, v in enumerate(vals):
            if v is None:
                runs, run = runs + [run], []
            else:
                run.append(f"{x(i):.1f},{y(v):.1f}")
        for seg in runs + [run]:
            if len(seg) > 1:
                out.append(f'<polyline points="{" ".join(seg)}" fill="none" stroke="{col}" stroke-width="2"'
                           f'{f" stroke-dasharray={chr(34)}{dash}{chr(34)}" if dash else ""} stroke-linejoin="round"/>')
    if tips:  # hover: one invisible column per point, with a native tooltip
        step = (w - l - r) / max(n - 1, 1)
        for i, tip in enumerate(tips):
            vals = "; ".join(f"{nm} {pct(v[i])}" for nm, v, _, _ in series if i < len(v) and v[i] is not None)
            out.append(f'<rect x="{x(i) - step / 2:.1f}" y="{t}" width="{step:.2f}" height="{h - t - b}" class="hit">'
                       f'<title>{html.escape(tip)}: {vals}</title></rect>')
    out.append(f'<text x="14" y="{t + (h - t - b) / 2}" class="ax" transform="rotate(-90 14 {t + (h - t - b) / 2})" text-anchor="middle">{ylabel}</text>')
    out.append("</svg></div>")
    return "\n".join(out)


def legend(items: list[tuple[str, str, str]]) -> str:
    return '<p class="legend">' + "".join(
        f'<span><i style="border-color:{c};border-top-style:{"dashed" if d else "solid"}"></i>{html.escape(n)}</span>'
        for n, c, d in items) + "</p>"


def row(cells: list[str], head: bool = False) -> str:
    tag = "th" if head else "td"
    return "<tr>" + "".join(f"<{tag}>{c}</{tag}>" for c in cells) + "</tr>"


def month_name(iso: str) -> str:
    y, m = iso[:4], int(iso[5:7])
    return ["January", "February", "March", "April", "May", "June", "July", "August",
            "September", "October", "November", "December"][m - 1] + " " + y


def build(res: dict) -> str:
    s = res["scada"]
    cal, blind = s["calibrated"], s["blind"]
    fit = res["fit"]
    fort = s["sample_fortnight"]
    import datetime as dt
    stamp = [dt.datetime.fromisoformat(t) for t in fort["time"]]
    days = [(i, f"{t.day} {t:%b}") for i, t in enumerate(stamp) if t.hour == 12 and t.minute == 0 and (t - stamp[0]).days % 2 == 0]
    span = f"{stamp[0].day} {stamp[0]:%B} to {(stamp[-1] - dt.timedelta(minutes=30)).day} {stamp[-1] - dt.timedelta(minutes=30):%B %Y}"
    hero = line_chart([("Observed", fort["obs"], C["obs"], ""), ("Trace", fort["model"], C["model"], "")],
                      days, f"Half-hourly capacity factor, {span}: trace against measured output",
                      tips=[f"{t - dt.timedelta(minutes=30):%a %-d %b %H:%M} to {t:%H:%M}" for t in stamp])

    months = list(s["monthly"])
    mlab = [(i, f"{['Jan','Jul'][m[5:7] == '07']} {m[:4]}") for i, m in enumerate(months) if m[5:7] in ("01", "07")]
    monthly = line_chart([("Observed", [v[1] for v in s["monthly"].values()], C["obs"], ""),
                          ("Trace", [v[0] for v in s["monthly"].values()], C["model"], "")],
                         mlab, "Monthly mean capacity factor, trace against measured output", h=260, ymax=0.6,
                         tips=[month_name(m + "-01") for m in months])

    q = list(range(0, 101, 25))
    dur = line_chart([("Observed", s["duration"]["obs"], C["obs"], ""), ("Trace", s["duration"]["model"], C["model"], "")],
                     [(i, f"{i}%") for i in q], "Duration curves of half-hourly capacity factor, held-out months", h=260,
                     tips=[f"Above this {i}% of the time" for i in range(101)])

    aemo_html = ""
    for isp, label in (("aemo-isp-2026", "AEMO 2026 ISP"), ("aemo-isp-2024", "AEMO 2024 ISP")):
        if isp not in res:
            continue
        a = res[isp]
        rows = "".join(row([f"{int(y) - 1}–{str(y)[2:]}{'*' if r.get('filled_months') else ''}", f'{r["corr"]:.2f}', f'{r["corr_daily"]:.2f}',
                            pct(r["mean_model"]), pct(r["mean_obs"])]) for y, r in a["years"].items())
        filled = {y: r["filled_months"] for y, r in a["years"].items() if r.get("filled_months")}
        filled_note = "".join(
            f" In reference year {int(y) - 1}–{str(y)[2:]} (marked *), AEMO's trace stops following the weather from "
            f"{month_name(m[0] + '-01')} to {month_name(m[-1] + '-01')}, so AEMO probably filled those months from other "
            "data; they are left out of that year's scores." for y, m in filled.items())
        d = a.get("duration_2019")
        dchart = ""
        if d:
            dchart = (line_chart([("AEMO", d["aemo"], C["aemo"], "6 4"), ("This trace", d["ours"], C["model"], "")],
                                 [(i, f"{i}%") for i in q], f"Duration curves, reference year 2018–19: this trace and the {label} trace", w=680, h=260)
                      + legend([("This trace", C["model"], ""), (f"{label}", C["aemo"], "6 4")]))
        aemo_html = f"""
<h2>Against AEMO's own trace</h2>
<p>AEMO publishes a trace for Goyder South in the {label}. AEMO lays each reference year onto later
calendar years so that weekdays line up; the script finds that shift by correlation and maps it back
to the real weather dates. Across {len(a["years"])} reference years the mean half-hourly correlation is
<strong>{a["mean_corr"]:.2f}</strong>, and this trace's mean capacity factor is
{abs(a["mean_bias"]) * 100:.1f} percentage points {"above" if a["mean_bias"] > 0 else "below"} AEMO's.
Nothing was fitted to AEMO's trace. In every year the best match is with this trace moved half an hour earlier,
so AEMO's half-hours are probably stamped about 15 minutes earlier than the measured data; the gain is small (about 0.003 in correlation).{filled_note}
AEMO calibrates its traces to measured output with a different method and its own losses, so the levels need not agree.</p>
{dchart}
<div class="scroll"><table>
<caption>Each reference year (July to June): this trace against {label}</caption>
{row(["Reference year", "Correlation, half-hourly", "Correlation, daily", "Mean, this trace", f"Mean, {label}"], True)}
{rows}
</table></div>"""

    sc = s
    return f"""<!doctype html>
<html lang="en-AU">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Wind traces from BARRA-C2, checked against a real wind farm · Arthur Bond</title>
<meta name="description" content="An open-source wind and solar trace maker built on the Bureau of Meteorology's BARRA-C2 reanalysis, checked against Goyder South Wind Farm's measured output and AEMO's ISP traces.">
<link rel="canonical" href="https://arthurbond.com/bom-traces/">
<style>
@font-face {{ font-family: Archivo; src: url(/archivo.woff2) format("woff2"); font-weight: 100 900; font-stretch: 62% 125%; font-display: swap; }}
:root {{ color-scheme: dark; --bg: #07171d; --panel: #0d242b; --text: #eef2ee; --muted: {C["muted"]}; --rule: {C["grid"]};
  --model: {C["model"]}; --obs: {C["obs"]}; --aemo: {C["aemo"]}; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: var(--bg); color: var(--text); font: 400 1.0625rem/1.6 Archivo, system-ui, sans-serif; }}
main {{ max-width: 62rem; margin: 0 auto; padding: 1.5rem clamp(1rem, 4vw, 2.5rem) 5rem; }}
.prose {{ max-width: 42rem; }}
a {{ color: var(--aemo); text-underline-offset: .18em; }}
a:focus-visible {{ outline: 2px solid var(--obs); outline-offset: 3px; border-radius: 2px; }}
.home {{ display: inline-block; margin-bottom: 3rem; color: var(--muted); }}
h1 {{ font-size: clamp(2.1rem, 5.5vw, 3.6rem); font-weight: 720; font-stretch: 112%; line-height: 1.05; letter-spacing: -.02em; margin: 0 0 1.2rem; max-width: 21ch; }}
h2 {{ font-size: 1.5rem; font-weight: 650; font-stretch: 108%; margin: 3.5rem 0 .8rem; }}
.lead {{ font-size: 1.25rem; line-height: 1.5; color: #dbe5e3; }}
figure {{ margin: 2rem 0 0; }}
figure.hero {{ background: var(--panel); border-radius: 14px; padding: 1.2rem 1rem .6rem; margin-top: 2.5rem; }}
figcaption {{ color: var(--muted); font-size: .95rem; margin-top: .4rem; }}
svg {{ width: 100%; height: auto; display: block; }}
.chart {{ overflow-x: auto; }}
.chart:focus-visible {{ outline: 2px solid var(--obs); outline-offset: 3px; }}
@media (max-width: 40rem) {{ .chart svg {{ min-width: 36rem; }} }}
svg .g {{ stroke: var(--rule); stroke-width: 1; }}
svg .hit {{ fill: transparent; }}
svg .hit:hover {{ fill: rgba(238, 242, 238, .07); }}
svg .ax {{ fill: var(--muted); font: 12px Archivo, system-ui, sans-serif; }}
.legend {{ display: flex; flex-wrap: wrap; gap: .4rem 1.6rem; margin: .6rem 0 0; color: var(--muted); font-size: .95rem; }}
.legend i {{ display: inline-block; width: 1.6rem; border-top: 3px solid; vertical-align: middle; margin-right: .5rem; }}
.scores {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(10.5rem, 1fr)); gap: 1rem 2rem; margin: 1.6rem 0 0; }}
.scores div {{ border-top: 2px solid var(--model); padding-top: .6rem; }}
.scores b {{ display: block; font-size: 2rem; font-weight: 650; font-stretch: 105%; line-height: 1.2; }}
.scores span {{ color: var(--muted); font-size: .95rem; }}
.scroll {{ overflow-x: auto; margin-top: 1.4rem; }}
table {{ border-collapse: collapse; min-width: 34rem; font-size: .98rem; font-variant-numeric: tabular-nums; }}
caption {{ text-align: left; color: var(--muted); padding-bottom: .5rem; }}
th, td {{ text-align: right; padding: .4rem .9rem; border-bottom: 1px solid var(--rule); }}
th:first-child, td:first-child {{ text-align: left; padding-left: 0; }}
th {{ font-weight: 600; color: var(--muted); }}
pre {{ background: var(--panel); border-radius: 10px; padding: 1rem 1.2rem; overflow-x: auto; font-size: .92rem; line-height: 1.5; }}
code {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }}
ol li, ul li {{ margin: .4rem 0; }}
.small {{ color: var(--muted); font-size: .95rem; }}
</style>
</head>
<body>
<main>
<a class="home" href="/">Arthur Bond</a>
<div class="prose">
<h1>Wind traces from BARRA-C2, checked against a real wind farm</h1>
<p class="lead">Grid models need to know how much a wind or solar farm would have produced in every
half-hour of past weather. I built an open-source tool that makes those traces from the Bureau of
Meteorology's 4 km BARRA-C2 reanalysis, in the same file layout as AEMO's Integrated System Plan.
Here it is tested on Goyder South Wind Farm near Burra, South Australia, using only public data.</p>
</div>

<figure class="hero">
{hero}
{legend([("Measured output (AEMO SCADA, both stages)", C["obs"], ""), ("Trace from BARRA-C2", C["model"], "")])}
<figcaption>Two weeks of held-out data, {span}. Neither the weather nor these weeks were used to tune the trace.
Gaps in the measured line are half-hours when AEMO's dispatch was capping the farm, which the comparison leaves out.</figcaption>
</figure>

<div class="scores">
<div><b>{cal["corr"]:.2f}</b><span>correlation, half-hourly, held-out months</span></div>
<div><b>{cal["corr_daily"]:.2f}</b><span>correlation of daily means</span></div>
<div><b>{cal["bias"] * 100:+.1f} pts</b><span>bias in mean capacity factor ({pct(cal["mean_model"])} trace, {pct(cal["mean_obs"])} measured)</span></div>
<div><b>{pct(cal["rmse"])}</b><span>root mean square error, half-hourly</span></div>
<div><b>{s["calibrated_vs_uigf"]["corr"]:.2f}</b><span>correlation with AEMO's estimate of available output (UIGF), capped half-hours included</span></div>
</div>

<div class="prose">
<h2>How well it matches</h2>
<p>The scores above compare the trace with Goyder South's measured output from
{month_name(res["validation"][0])} to {month_name(res["validation"][1])}, {sc["calibrated"]["n"]:,} half-hours in all.
Two numbers were fitted on {month_name(res["calibration"][0])} to {month_name(res["calibration"][1])} alone: a wind speed scale of {fit["speed_scale"]:.2f} and
a loss factor of {pct(fit["losses"])}. Without them, using the tool's defaults, the half-hourly correlation is
{blind["corr"]:.2f} and the bias is {blind["bias"] * 100:+.1f} points. The fit moves the level of the trace;
the timing comes straight from the weather.</p>
<p>Leaving out capped half-hours is a selection: they cluster in windy, low-price periods. AEMO also publishes the UIGF,
its own 5-minute estimate of what the farm could have produced, for every half-hour including capped ones. Against the
UIGF the held-out correlation is {s["calibrated_vs_uigf"]["corr"]:.2f} over {s["calibrated_vs_uigf"]["n"]:,} half-hours,
and the trace's mean is {abs(s["calibrated_vs_uigf"]["bias"]) * 100:.1f} points {"above" if s["calibrated_vs_uigf"]["bias"] > 0 else "below"} it.
The UIGF is a forecast, not a measurement, so it is a second check rather than the truth.</p>
</div>
<figure>
{monthly}
{legend([("Measured", C["obs"], ""), ("Trace", C["model"], "")])}
<figcaption>Monthly means over the calibration year and the held-out months, uncapped half-hours only.</figcaption>
</figure>
<figure>
{dur}
{legend([("Measured", C["obs"], ""), ("Trace", C["model"], "")])}
<figcaption>Share of half-hours (across) above each capacity factor (up), held-out months, uncapped half-hours only.</figcaption>
</figure>
<div class="prose">
<p class="small">Measured output is AEMO's 5-minute SCADA for units GSWF1A and GSWF1B1, averaged to half-hours and divided by
5.5 MW times the number of turbines available at the time, which AEMO also publishes. That takes out the long commissioning
ramp (the farm did not reach all 75 turbines until mid-2025) and turbine outages, leaving the weather. Half-hours when dispatch
capped either unit ({pct(sc["capped_share"], 0)} of them) or a local limit held the farm below its turbines' rating
({pct(sc["limited_share"], 0)}) are left out, so curtailment is not counted as a weather miss:
{sc["uncurtailed_half_hours"]:,} of {sc["half_hours"]:,} half-hours remain. The correlation peaks at zero lag, so the timing is right.</p>
{aemo_html}

<h2>How a trace is made</h2>
<ol>
<li>Read wind at 150 m, air temperature at 150 m and sea-level pressure from BARRA-C2 every 20 minutes, for the
4 km grid cells under the {res["turbines_mapped"]} turbines mapped in OpenStreetMap. Only those cells are
downloaded, over OPeNDAP from NCI.</li>
<li>Correct the wind speed for air density, then turn it into power with a curve built from the turbine's rating
and rotor size ({res["specific_power"]:.0f} W per square metre for the GE 5.5-158), smoothed for the spread of
wind across a farm.</li>
<li>Average the power, not the wind, into AEST half-hours that end on the hour and half-hour, and write one file per
reference year (July to June) with columns Year, Month, Day, 01 to 48, as AEMO does.</li>
</ol>
<p>Solar traces use pvlib with BARRA-C2's direct and diffuse sunlight, for single-axis tracking or fixed panels.</p>

<h2>Run it yourself</h2>
<pre><code>git clone {REPO}
cd BOM-VRE-TraceMaker
uv run tracemaker wind --lat -33.79 --lon 138.94 --years 2011-2025 --name Goyder_South
uv run tracemaker solar --lat -33.60 --lon 138.90 --years 2011-2025 --name Burra_SAT</code></pre>
<p>Code, tests and the validation script are on <a href="{REPO}">GitHub</a>.</p>

<h2>Data and credits</h2>
<p class="small">Weather: Bureau of Meteorology (2023), BARRA2 (version 1), NCI Australia,
<a href="https://doi.org/10.25914/1X6G-2V48">doi:10.25914/1X6G-2V48</a>, licensed
<a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>; Su et al. (2025), Journal of Southern Hemisphere
Earth Systems Science 75, ES25032. Output and capacity: AEMO NEMWEB and MMSDM. AEMO ISP traces from AEMO
(2024 ISP traces via the Open-ISP data mirror). Turbine positions © OpenStreetMap contributors (ODbL).
Built with public data only; nothing here comes from my employer. Views are my own.</p>
</div>
</main>
</body>
</html>
"""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    res = json.loads((HERE / "results" / "goyder_south.json").read_text())
    out = Path(a.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(build(res))
    print(out / "index.html")


if __name__ == "__main__":
    main()
