"""Run all figure scripts for a single recording, then build its local gallery."""
RECORDING = "A"  # A = 3 December, B = 16 November, or a new kraken_... folder name

import csv
from datetime import date
from html import escape
from importlib import import_module
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent


def gallery(session, charts):
    with (ROOT / "inputs" / session / "01_activity.csv").open(newline="") as source:
        first = next(csv.DictReader(source))
    recorded = date.fromisoformat(first["date_utc"])
    html = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Kraken replay · Detector analysis</title>
<style>
body{background:#f1f5f7;color:#112c43;font:16px/1.5 system-ui,sans-serif;margin:0 auto;max-width:1420px;padding:3vw}
h1{font-size:clamp(25px,4vw,42px);letter-spacing:-.04em;margin:.4em 0 .1em}
p{margin:.4em 0 1em}a{color:#1756a5;text-underline-offset:3px}
nav{display:flex;flex-wrap:wrap;gap:18px}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(530px,100%),1fr));gap:22px;margin:2em 0}
article{background:white;border:1px solid #dce5ec;overflow:hidden;border-radius:8px}
img{display:block;width:100%;height:auto;aspect-ratio:5/3}
footer{padding:12px 22px;display:flex;flex-wrap:wrap;gap:8px 18px;border-top:1px solid #dce5ec;font-size:14px}
b{margin-right:auto;color:#485f71;font-weight:600}small{color:#007969;letter-spacing:.08em;font-weight:bold}
@media print{main{display:block}article{break-inside:avoid;margin:1em 0}footer,nav{display:none}}
</style><body><small>ELEC0036 &nbsp; / &nbsp; TRIANGULAR ARBITRAGE</small>"""
    html += f"""<h1>Kraken replay · {recorded:%d %B %Y}</h1>
<p>{int(first['quote_count']):,} recorded quotes across BTC/USD, ETH/BTC and ETH/USD. Fills and profits are simulated.
CPU timings come from local C++ replays. Figure 13 compares binary decisions with detailed CSV reports.</p>
<p>Each figure has its own Python script and CSV input. Choose a recording at the top of the script.</p>"""
    if any(stem == "14_fee_curve" for stem, *_ in charts):
        html += '<nav><a href="14_fee_curve.html">Explore how trading fees affect profit →</a></nav>'
    html += "<main>"
    for stem, section, title, desc, note in charts:
        explore = f'<a href="{stem}.html">Explore fees</a>' if stem == "14_fee_curve" else ""
        html += f"""<article><a href="{stem}.svg"><img alt="{escape(title+' — '+desc)}" src="{stem}.svg"></a>
<footer><b>{stem[:2]} &nbsp; {escape(section.title().replace("Cpu", "CPU"))}</b>{explore}<a href="{stem}.png">PNG</a>
<a href="{stem}.svg">SVG</a><a href="../../plot_{stem}.py">Python</a>
<a href="../../inputs/{escape(session)}/{stem}.csv">CSV</a></footer></article>"""
    index = ROOT / "figures" / session / "index.html"
    index.write_text(html+"</main></body></html>", encoding="utf-8")
    print(index)


def main(recording):
    scripts = [import_module(p.stem) for p in sorted(ROOT.glob("plot_[0-9][0-9]_*.py"))]
    session = scripts[0].RECORDINGS.get(recording, recording)
    if Path(session).name != session or not session.startswith("kraken_"):
        raise ValueError("Use A, B or the recording folder name.")
    if (ROOT / "export_inputs.py").is_file():
        from export_inputs import make_inputs
        make_inputs(session)
    charts = [script.plot(session, data_file=None) for script in scripts]
    gallery(session, charts)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.getenv("KRAKEN_SESSION", RECORDING))
