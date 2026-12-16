"""Plot the fee curve and generate an offline, interactive rate selector."""
# Select "A" for 3 December, "B" for 16 November, or paste a new kraken_... folder name.
RECORDING = "A"
# Percent on EACH of the three legs. Example: 0.005 means 0.005%, or half a basis point.
FOCUS_FEE_PCT = 0.005
CSV_NAME = "14_fee_curve.csv"
# Optional override. Set this to the path of your own matching CSV.
DATA_FILE = None

from decimal import Decimal
from html import escape
from io import BytesIO
import json
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
RECORDINGS = {"A": "kraken_20261203T121614Z_f6253a8d", "B": "kraken_20261116T200138Z_fb0f15f2"}


def read_data(recording: str, data_file: str | Path | None):
    session: str = RECORDINGS.get(recording, recording)
    if not data_file and (Path(session).name != session or not session.startswith("kraken_")):
        raise ValueError("Choose A, B, a kraken_... recording folder, or set DATA_FILE.")
    path = Path(data_file).expanduser() if data_file else ROOT / "inputs" / session / CSV_NAME
    if not path.is_absolute():
        path = ROOT / path
    if not path.exists() and not data_file and (ROOT / "export_inputs.py").exists():
        # A new session in the project needs a one-time export. Supplied CSVs work independently.
        import subprocess
        subprocess.run([sys.executable, ROOT / "export_inputs.py", session,
                        "--only", CSV_NAME[:2]], check=True)
    print("Reading", path)
    data = pd.read_csv(path, dtype={"fee_pct": str})
    if data.empty or data.recording.nunique() != 1:
        raise ValueError("Use one non-empty recording per CSV.")
    name = str(data.recording.iloc[0])
    if not name or Path(name).name != name or name in {".", ".."}:
        raise ValueError("Invalid recording name in the CSV.")
    if not data_file and name != session:
        raise ValueError("The CSV recording does not match the selected session.")
    output = ROOT / ("custom_figures" if data_file else "figures") / name
    return data, output


INK = "#112C43"
MUTED = "#485F71"
GRID = "#DCE5EC"
BLUE = "#1756A5"
TEAL = "#007969"
PURPLE = "#7545A3"
PALE = "#E6F5F0"
plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 11, "text.color": INK,
    "axes.labelcolor": INK, "axes.labelsize": 11, "axes.labelpad": 9,
    "axes.titlecolor": INK, "axes.titleweight": "bold",
    "axes.spines.top": False, "axes.spines.right": False, "axes.spines.left": False,
    "axes.edgecolor": GRID, "axes.axisbelow": True,
    "xtick.color": MUTED, "ytick.color": MUTED, "xtick.major.size": 0,
    "ytick.major.size": 0, "xtick.major.pad": 7, "ytick.major.pad": 7,
    "xtick.labelsize": 10.5, "ytick.labelsize": 10.5,
    "legend.frameon": False, "legend.fontsize": 10.5, "legend.handletextpad": .6,
    "legend.columnspacing": 1.7, "lines.linewidth": 2.1,
    "figure.facecolor": "white", "savefig.facecolor": "white",
    "svg.fonttype": "path", "svg.hashsalt": "elec0036", "text.parse_math": False,
})


def percentage(ppm):
    return f"{ppm / 10000:.4f}".rstrip("0").rstrip(".") + "%"


def money(usd):
    if 0 < usd < .005:
        return "<$0.01"
    return f"${usd:,.2f}"


def analyse(data, focus):
    df = data.sort_values("fee_ppm").reset_index(drop=True)
    rates = df.fee_ppm.to_numpy(dtype=float)
    if (not np.isfinite(rates).all() or np.any(rates != np.floor(rates)) or
            rates[0] != 0 or rates[-1] >= 1_000_000 or np.any(np.diff(rates) <= 0)
            or not np.allclose(rates, df.fee_pct.astype(float) * 10_000, rtol=0, atol=1e-8)):
        raise ValueError("Expected distinct per-leg rates in integer ppm, starting at 0%.")
    totals = df[["gross_usd", "fees_usd", "net_usd", "fills"]].to_numpy(dtype=float)
    if (not np.isfinite(totals).all() or (totals < 0).any() or (df.fills % 1 != 0).any()
            or not np.array_equal(df.net_usd > 0, df.fills > 0)
            or not np.allclose(df.gross_usd, df.net_usd + df.fees_usd, rtol=1e-10, atol=1e-10)):
        raise ValueError("Check gross profit, fees, net profit and fill counts in the CSV.")
    selected = Decimal(str(focus)) * 10000
    if not selected.is_finite() or selected != int(selected) or int(selected) not in rates:
        raise ValueError("FOCUS_FEE_PCT must be a percentage present in the fee_pct column.")
    zeros = df.loc[df.fills.eq(0), "fee_ppm"]
    cutoff = int(zeros.iloc[0]) if len(zeros) else None
    if cutoff is not None and df.loc[df.fee_ppm > cutoff, "fills"].gt(0).any():
        raise ValueError("A higher equal fee cannot create a first fill after a no-fill replay.")
    return df, int(selected), cutoff


def curve(ax, df, cutoff):
    # Keep the tail of zero-profit rows in the input, but zoom to where profits change.
    target = cutoff or min(int(df.fee_ppm.max()), 1000) or 1
    step = next(v for v in (m * 10**k for k in range(7) for m in (1, 2, 5))
                if 5 * v >= target)
    xmax = max(step, int(np.ceil(target * 1.035 / step)) * step)
    ymax = max(1e-6, float(df.net_usd.max()) * 1.08) if df.fills.any() else 1
    x, y = df.fee_ppm.to_numpy(), df.net_usd.to_numpy()
    ax.set(xlim=(0, xmax), ylim=(0, ymax), xlabel="Fee on each of the three legs",
           ylabel="Simulated net profit (USD)")
    ticks = np.arange(0, xmax + 1, step)
    ax.set_xticks(ticks, [percentage(x) for x in ticks])
    ax.grid(axis="y", color=GRID, lw=.85)
    ax.fill_between(x, y, color="#E8F1FA", zorder=1)
    ax.plot(x, y, color=BLUE, lw=2.25, zorder=3)
    if cutoff is not None and cutoff > 0:
        ax.axvspan(cutoff, xmax, color="#F1F4F7", zorder=0)
        ax.axvline(cutoff, color=MUTED, ls=(0, (3, 4)), lw=1.15)
        ax.annotate("First tested fee with no fills\n" + percentage(cutoff), xy=(cutoff, ymax * .84),
                    xytext=(-9, 0), textcoords="offset points", color=MUTED, size=10,
                    ha="right", va="center", linespacing=1.45,
                    bbox=dict(facecolor="white", edgecolor="none", alpha=.9, pad=2))
    return xmax, ymax


def rate_table(fig, df, focus, cutoff):
    ax = fig.add_axes((.662, .164, .298, .541))
    ax.set_axis_off()
    ax.set(xlim=(0, 1), ylim=(0, 1))
    for x, heading, ha in ((.03, "Per leg", "left"), (.55, "Fills", "right"), (.966, "Net USD", "right")):
        ax.text(x, .965, heading, ha=ha, va="center", weight="bold", color=MUTED, size=10)
    targets = ([0, 10, 20, 30, 40, 50, 60] if cutoff and cutoff <= 100
               else [0, 10, 25, 50, 100, 200, 300])
    wanted = {0, focus, *targets}
    if cutoff is not None:
        wanted = {v for v in wanted if v <= cutoff or v == focus} | {cutoff}
    rows = df.loc[df.fee_ppm.isin(wanted)]
    if len(rows) < 5:
        extra = df.fee_ppm.iloc[np.linspace(0, len(df)-1, 5, dtype=int)]
        rows = df.loc[df.fee_ppm.isin(wanted.union(extra))]
    h = .887 / len(rows)
    for i, row in enumerate(rows.itertuples(index=False)):
        y = .903 - i*h
        active = row.fee_ppm == focus
        if active:
            ax.axhspan(y-h, y, color=PALE)
        ax.axhline(y, color=GRID, lw=.8)
        for x, value, ha in ((.03, percentage(row.fee_ppm), "left"),
                             (.55, f"{row.fills:,}", "right"), (.966, money(row.net_usd), "right")):
            ax.text(x, y-h/2, value, ha=ha, va="center", size=10.5, color=TEAL if active else INK,
                    weight="bold" if active else "normal")
    ax.axhline(.016, color=GRID, lw=.8)


def plot(recording: str = RECORDING, data_file: str | Path | None = DATA_FILE,
         focus_pct: float = FOCUS_FEE_PCT):
    data, output = read_data(recording, data_file)
    df, focus, cutoff = analyse(data, focus_pct)
    selected = df.loc[df.fee_ppm.eq(focus)].iloc[0]
    net, start = float(selected.net_usd), float(df.net_usd.iloc[0])
    if start:
        message = (f"At {percentage(focus)} per leg, {int(selected.fills):,} fills yield {money(net)} "
                   f"after fees, retaining {net/start:.1%} of the {money(start)} zero-fee profit.")
    else:
        message = "This recording produced no profitable fills, even with zero fees."
    fig = frame(df, "Fee analysis", "How much profit remains after trading fees?", message,
                "Each fee gets a fresh replay. Skipping an early fill can leave more liquidity for a later trade.")
    ax = fig.add_axes((.095, .185, .506, .514))
    xmax, _ = curve(ax, df, cutoff)
    if focus <= xmax:
        ax.vlines(focus, 0, net, color=TEAL, ls=(0, (2, 3)), lw=1.3, zorder=4)
        ax.scatter([focus], [net], s=78, c=TEAL, edgecolors="white", linewidths=1.6,
                   clip_on=False, zorder=5)
    rate_table(fig, df, focus, cutoff)
    result = save(fig, output)
    write_explorer(df, output, focus, cutoff)
    return result


def frame(data, section, title, description, note):
    date = pd.Timestamp(data.date_utc.iloc[0])
    fig = plt.figure(figsize=(11, 6.6), dpi=100)
    fig.text(.047, .945, section.upper(), color=TEAL, weight="bold", size=10)
    fig.text(.956, .945, f"Kraken   /   {date:%d %b %Y}   /   {int(data.quote_count.iloc[0]):,} quotes",
             ha="right", size=10, color=MUTED)
    fig.text(.045, .868, title, weight="bold", size=19.5)
    fig.text(.047, .811, description, size=11.5, color=MUTED)
    fig.text(.047, .036, note, size=10, color=MUTED)
    return fig


def save(fig, output):
    output.mkdir(parents=True, exist_ok=True)
    stem = Path(CSV_NAME).stem
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    for artist in [*fig.texts, *fig.legends, *fig.axes]:
        box = artist.get_tightbbox(renderer)
        if box is not None and (box.x0 < -1 or box.y0 < -1 or
                                box.x1 > fig.bbox.x1+1 or box.y1 > fig.bbox.y1+1):
            raise ValueError(f"Figure element extends past canvas in {stem}: {box}")
    for ext in ("png", "svg"):
        fig.savefig(output / f"{stem}.{ext}", dpi=300, metadata={"Date": None} if ext=="svg" else None)
    section, _, title, description, note = [x.get_text() for x in fig.texts[:5]]
    plt.close(fig)
    print("Saved", output / (stem + ".png"))
    return stem, section, title, description, note


def write_explorer(df, output, focus, cutoff):
    """Embed the Matplotlib curve and replay results in a single offline HTML file."""
    fig = plt.figure(figsize=(10, 3.8))
    ax = fig.add_axes((.093, .195, .871, .76))
    xmax, ymax = curve(ax, df, cutoff)
    rect = ax.get_position().bounds
    chart = BytesIO()
    fig.savefig(chart, format="svg", metadata={"Date": None})
    plt.close(fig)
    svg = chart.getvalue().decode()
    # Keep the numeric data and plot coordinates together. No network calls.
    rows = df[["fee_ppm", "fills", "gross_usd", "fees_usd", "net_usd"]].to_numpy().tolist()
    payload = dict(points=rows, start=df.fee_ppm.tolist().index(focus),
                   rect=rect, xmax=xmax, ymax=ymax, cutoff=cutoff)
    date = pd.Timestamp(df.date_utc.iloc[0])
    title = f"Kraken   /   {date:%d %b %Y}   /   {int(df.quote_count.iloc[0]):,} quotes"
    page = EXPLORER.replace("@@DATA@@", json.dumps(payload, allow_nan=False, separators=(",", ":")))
    page = page.replace("@@CHART@@", svg[svg.index("<svg"):]).replace("@@TITLE@@", escape(title))
    target = output / "14_fee_curve.html"
    target.write_text(page, encoding="utf-8")
    print("Explore", target)


EXPLORER = """<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Trading fees and simulated profit · Kraken replay</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#eef3f6;color:#112c43;font:16px/1.45 system-ui,sans-serif}
main{max-width:1060px;margin:2.4vw auto;background:white;padding:clamp(16px,3vw,38px);
border:1px solid #dce5ec;border-radius:12px;font-variant-numeric:tabular-nums}
header,.controls,.rates{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px}
header{font-size:.87rem;color:#485f71}header strong{letter-spacing:.09em;color:#007969}
h1{font-size:clamp(1.45rem,3.1vw,2.05rem);letter-spacing:-.025em;line-height:1.15;margin:.55em 0}
.controls{gap:14px;margin:.8em 0 .5em}
label{font-weight:600}output{font-size:1.18em;font-weight:700;color:#007969;display:inline-block;min-width:5em}
input{flex:1;min-width:100px;accent-color:#007969;cursor:pointer}
button{border-radius:5px;background:white;color:#1756a5;border:1px solid #cad7e2;padding:6px 11px;
font:inherit;font-size:.85rem;font-weight:550;cursor:pointer}
button:hover,button[aria-pressed=true]{color:white;background:#1756a5;border-color:#1756a5}
button:focus-visible,input:focus-visible{outline:3px solid #2f86d5;outline-offset:3px}
.rates{justify-content:flex-start;margin-bottom:1rem}
#numbers{display:grid;grid-template-columns:repeat(5,1fr);background:#f3f7fa;border-radius:8px;overflow:hidden}
#numbers div{display:grid;gap:3px;padding:12px 14px}
#numbers div:first-child{background:#e6f5f0;color:#00685b}
small{font-size:.82rem;color:#485f71}b{font-size:clamp(1.05rem,2vw,1.42rem)}
#plot{position:relative;cursor:crosshair}svg{width:100%;height:auto;display:block}
#marker{position:absolute;border-left:1.8px dashed #007969;pointer-events:none}
#marker:before{content:"";position:absolute;top:-7px;left:-8px;border-radius:50%;background:#007969;
width:11px;height:11px;border:2px solid white;box-shadow:0 0 0 1px #007969}
p{font-size:.91rem;color:#485f71;margin:.55em 0 0}
#insight{margin:.6em 0 .25em;color:#112c43}
footer{border-top:1px solid #dce5ec;padding-top:.4em}
@media(max-width:700px){main{margin:0;border:0}#numbers{grid-template-columns:repeat(2,1fr)}
#numbers div:first-child{grid-column:1/-1}#numbers div{padding:8px 12px}
.controls{gap:6px}label{font-size:.9rem}button{padding:5px 8px}#plot{margin:4px -8px}}
</style></head>
<body><main>
<header><strong>FEE ANALYSIS</strong><span>@@TITLE@@</span></header>
<h1>How much profit remains after trading fees?</h1>
<div class="controls"><label for="fee">Fee per leg</label><output id="rate" for="fee"></output>
<input type="range" id="fee" min="0" step="1" aria-describedby="help"></div>
<div class="rates" id="rates" aria-label="Selected fee scenarios"></div>
<section id="numbers" aria-live="polite">
<div><small>Simulated net</small><b id="net"></b></div>
<div><small>Change vs 0%</small><b id="change"></b></div>
<div><small>Profitable fills</small><b id="count"></b></div>
<div><small>Gross on these fills</small><b id="gross"></b></div>
<div><small>Fees paid</small><b id="paid"></b></div>
</section>
<p id="insight"></p>
<div id="plot" role="img" aria-label="Simulated net profit by fee per leg. Select a point or use the fee slider.">
@@CHART@@<div id="marker"></div></div>
<footer><p id="help"></p>
<p>Each rate applies to all three legs. Every replay starts with a fresh book. Skipping an earlier trade can leave more liquidity for a later one. Results assume immediate fills at displayed prices.</p></footer>
<noscript>Enable JavaScript to change the selected rate. The chart is available without JavaScript.</noscript>
</main>
<script>
const {points,start,rect,xmax,ymax,cutoff}=@@DATA@@;
const byId=id=>document.getElementById(id), slider=byId('fee'), marker=byId('marker');
const percent=x=>Number((x/10000).toFixed(4))+'%';
const usd=x=>x>0 && x<0.00000001?'<$0.00000001':'$'+x.toFixed(x>0 && x<0.005?8:2);
slider.max=points.length-1;
const [left,bottom,width,height]=rect, base=points[0][4];
const presets=new Set([0,10,25,50,100,cutoff,1000,2600,8000,points[start][0]]);
points.forEach(([fee],i)=>{
    if(!presets.has(fee))return;
    const b=document.createElement('button');
    b.textContent=percent(fee)+(fee===cutoff?' · first zero':'');
    b.dataset.index=i;
    b.onclick=()=>render(i);
    byId('rates').append(b);
});
function render(i){
    const [rate,count,gross,paid,net]=points[i], diff=base?(net/base-1)*100:null;
    slider.value=i;
    slider.setAttribute('aria-valuetext',percent(rate)+' per leg');
    byId('rate').textContent=percent(rate);
    byId('net').textContent=usd(net);
    byId('gross').textContent=usd(gross);
    byId('paid').textContent=usd(paid);
    byId('change').textContent=diff===null?'n/a':net>0 && diff<=-99.95?'Down >99.9%':
        (diff>0?'+':'')+diff.toFixed(1)+'%';
    byId('count').textContent=count.toLocaleString('en-GB');
    byId('rates').querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',+b.dataset.index===i));
    marker.hidden=rate>xmax;
    marker.style.left=(left+rate/xmax*width)*100+'%';
    marker.style.bottom=bottom*100+'%';
    marker.style.height=net/ymax*height*100+'%';
    byId('insight').textContent='Zero-fee profit was '+usd(base)+'. '+
        (cutoff===null?'Every tested fee had a profitable fill.':'The first tested rate with no fills was '+percent(cutoff)+'.')+
        (rate>xmax?' Selected fee is beyond the zoomed range.':'');
}
slider.oninput=()=>render(Number(slider.value));
byId('plot').onclick=e=>{
    const box=byId('plot').getBoundingClientRect();
    const rate=((e.clientX-box.left)/box.width-left)*xmax/width;
    if(rate>=0 && rate<=xmax) render(points.reduce((best,p,i)=>
        Math.abs(p[0]-rate)<Math.abs(points[best][0]-rate)?i:best,0));
};
byId('help').textContent='Click the curve, drag the slider or use its arrow keys to explore '+
    points.length.toLocaleString('en-GB')+' independently tested rates. The curve zooms in on the low fees.';
render(start);
</script></body></html>"""


if __name__ == "__main__":
    plot(sys.argv[1] if len(sys.argv) > 1 else RECORDING)
