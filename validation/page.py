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
C = {"model": "#7be0a0", "obs": "#ffc46b", "aemo": "#cbb0f5", "grid": "#29434b", "muted": "#9db3b3"}


def pct(x: float, d: int = 1) -> str:
    return f"{100 * x:.{d}f}%"


def line_chart(series: list[tuple[str, list[float], str, str]], xlabels: list[tuple[int, str]],
               title: str, w: int = 960, h: int = 300, ymax: float = 1.0, ylabel: str = "Capacity factor") -> str:
    """series: (name, values, colour, dash). Values are 0..ymax."""
    l, r, t, b = 52, 12, 14, 34
    n = max(len(v) for _, v, _, _ in series)
    x = lambda i: l + (w - l - r) * i / max(n - 1, 1)
    y = lambda v: t + (h - t - b) * (1 - v / ymax)
    out = [f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="{html.escape(title)}">']
    for k in range(0, 5):
        v = ymax * k / 4
        out.append(f'<line x1="{l}" x2="{w - r}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="g"/>'
                   f'<text x="{l - 8}" y="{y(v) + 4:.1f}" class="ax" text-anchor="end">{pct(v, 0)}</text>')
    for i, lab in xlabels:
        out.append(f'<text x="{x(i):.1f}" y="{h - 10}" class="ax" text-anchor="middle">{html.escape(lab)}</text>')
    for name, vals, col, dash in series:
        pts = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(vals) if v is not None)
        out.append(f'<polyline points="{pts}" fill="none" stroke="{col}" stroke-width="2"'
                   f'{f" stroke-dasharray={chr(34)}{dash}{chr(34)}" if dash else ""} stroke-linejoin="round"/>')
    out.append(f'<text x="14" y="{t + (h - t - b) / 2}" class="ax" transform="rotate(-90 14 {t + (h - t - b) / 2})" text-anchor="middle">{ylabel}</text>')
    out.append("</svg>")
    return "\n".join(out)


def legend(items: list[tuple[str, str, str]]) -> str:
    return '<p class="legend">' + "".join(
        f'<span><i style="border-color:{c};border-top-style:{"dashed" if d else "solid"}"></i>{html.escape(n)}</span>'
        for n, c, d in items) + "</p>"


def row(cells: list[str], head: bool = False) -> str:
    tag = "th" if head else "td"
    return "<tr>" + "".join(f"<{tag}>{c}</{tag}>" for c in cells) + "</tr>"


def build(res: dict) -> str:
    s = res["scada"]
    cal, blind = s["calibrated"], s["blind"]
    fit = res["fit"]
    fort = s["sample_fortnight"]
    days = [(i, fort["time"][i][5:10].replace("-", "/")[3:] + "/" + fort["time"][i][5:7])
            for i in range(0, len(fort["time"]), 96)]
    days = [(i, f'{int(t[8:10])} Jul') for i, t in ((i, fort["time"][i]) for i in range(0, len(fort["time"]), 96))]
    hero = line_chart([("Observed", fort["obs"], C["obs"], ""), ("Trace", fort["model"], C["model"], "")],
                      days, "Half-hourly capacity factor, 1 to 14 July 2025: trace against measured output")

    months = list(s["monthly"])
    mlab = [(i, m[2:4] + "/" + m[5:7] if m[5:7] in ("01", "07") else "") for i, m in enumerate(months)]
    mlab = [(i, f"{['Jan','Jul'][m[5:7] == '07']} {m[:4]}") for i, m in enumerate(months) if m[5:7] in ("01", "07")]
    monthly = line_chart([("Observed", [v[1] for v in s["monthly"].values()], C["obs"], ""),
                          ("Trace", [v[0] for v in s["monthly"].values()], C["model"], "")],
                         mlab, "Monthly mean capacity factor, trace against measured output", h=260, ymax=0.6)

    q = list(range(0, 101, 25))
    dur = line_chart([("Observed", s["duration"]["obs"], C["obs"], ""), ("Trace", s["duration"]["model"], C["model"], "")],
                     [(i, f"{i}% of time") for i in q], "Duration curves of half-hourly capacity factor, held-out months", h=260)

    aemo_html = ""
    for isp, label in (("aemo-isp-2026", "AEMO 2026 ISP"), ("aemo-isp-2024", "AEMO 2024 ISP")):
        if isp not in res:
            continue
        a = res[isp]
        rows = "".join(row([f"{int(y) - 1}–{str(y)[2:]}", f'{r["corr"]:.2f}', f'{r["corr_daily"]:.2f}',
                            pct(r["mean_model"]), pct(r["mean_obs"])]) for y, r in a["years"].items())
        d = a.get("duration_2019")
        dchart = ""
        if d:
            dchart = (line_chart([("AEMO", d["aemo"], C["aemo"], "6 4"), ("This trace", d["ours"], C["model"], "")],
                                 [(i, f"{i}% of time") for i in q], f"Duration curves, reference year 2018–19: this trace and the {label} trace", h=240)
                      + legend([("This trace", C["model"], ""), (f"{label}", C["aemo"], "6 4")]))
        aemo_html = f"""
<h2>Against AEMO's own trace</h2>
<p>AEMO publishes a trace for Goyder South in the {label}. AEMO lays each reference year onto later
calendar years so that weekdays line up; the script finds that shift by correlation and maps it back
to the real weather dates. Across {len(a["years"])} reference years the mean half-hourly correlation is
<strong>{a["mean_corr"]:.2f}</strong>, and this trace's mean capacity factor is
{abs(a["mean_bias"]) * 100:.1f} percentage points {"above" if a["mean_bias"] > 0 else "below"} AEMO's.
Nothing was fitted to AEMO's trace.</p>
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
h1 {{ font-size: clamp(2.1rem, 5.5vw, 3.6rem); font-weight: 720; font-stretch: 112%; line-height: 1.05; letter-spacing: -.02em; margin: 0 0 1.2rem; max-width: 16ch; }}
h2 {{ font-size: 1.5rem; font-weight: 650; font-stretch: 108%; margin: 3.5rem 0 .8rem; }}
.lead {{ font-size: 1.25rem; line-height: 1.5; color: #dbe5e3; }}
figure {{ margin: 2rem 0 0; }}
figure.hero {{ background: var(--panel); border-radius: 14px; padding: 1.2rem 1rem .6rem; margin-top: 2.5rem; }}
figcaption {{ color: var(--muted); font-size: .95rem; margin-top: .4rem; }}
svg {{ width: 100%; height: auto; display: block; }}
svg .g {{ stroke: var(--rule); stroke-width: 1; }}
svg .ax {{ fill: var(--muted); font: 12px Archivo, system-ui, sans-serif; }}
.legend {{ display: flex; flex-wrap: wrap; gap: .4rem 1.6rem; margin: .6rem 0 0; color: var(--muted); font-size: .95rem; }}
.legend i {{ display: inline-block; width: 1.6rem; border-top: 3px solid; vertical-align: middle; margin-right: .5rem; }}
.scores {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(13rem, 1fr)); gap: 1rem 2rem; margin: 1.6rem 0 0; }}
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
<figcaption>Two weeks of held-out data, 1 to 14 July 2025. Neither the weather nor these weeks were used to tune the trace.
Gaps are half-hours when AEMO's dispatch was capping the farm, which the comparison leaves out.</figcaption>
</figure>

<div class="scores">
<div><b>{cal["corr"]:.2f}</b><span>correlation, half-hourly, held-out months</span></div>
<div><b>{cal["corr_daily"]:.2f}</b><span>correlation of daily means</span></div>
<div><b>{cal["bias"] * 100:+.1f} pts</b><span>bias in mean capacity factor ({pct(cal["mean_model"])} trace, {pct(cal["mean_obs"])} measured)</span></div>
<div><b>{pct(cal["rmse"])}</b><span>root mean square error, half-hourly</span></div>
</div>

<div class="prose">
<h2>How well it matches</h2>
<p>The scores above compare the trace with Goyder South's measured output from
{res["validation"][0][:7].replace("-", "/")} to {res["validation"][1][:7].replace("-", "/")}, {sc["calibrated"]["n"]:,} half-hours in all.
Two numbers were fitted on {res["calibration"][0][:4]} alone: a wind speed scale of {fit["speed_scale"]:.2f} and
a loss factor of {pct(fit["losses"])}. Without them, using the tool's defaults, the half-hourly correlation is
{blind["corr"]:.2f} and the bias is {blind["bias"] * 100:+.1f} points. The fit moves the level of the trace;
the timing comes straight from the weather.</p>
</div>
<figure>
{monthly}
{legend([("Measured", C["obs"], ""), ("Trace", C["model"], "")])}
<figcaption>Monthly means over the calibration year and the held-out months, uncapped half-hours only.</figcaption>
</figure>
<figure>
{dur}
{legend([("Measured", C["obs"], ""), ("Trace", C["model"], "")])}
<figcaption>Share of half-hours above each capacity factor, held-out months.</figcaption>
</figure>
<div class="prose">
<p class="small">Measured output is the sum of AEMO's 5-minute SCADA for units GSWF1A and GSWF1B1 ({sc["capacity_mw"]:.0f} MW),
averaged to half-hours. Half-hours when either unit was capped by dispatch (semi-dispatch cap) are left out,
so curtailment is not counted as a weather miss: {sc["uncurtailed_half_hours"]:,} of {sc["half_hours"]:,} half-hours remain.
Turbine outages are still in the measured data. Checking the timing, the correlation peaks at zero lag.</p>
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
(2024 traces via the Open-ISP mirror). Turbine positions © OpenStreetMap contributors (ODbL).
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
