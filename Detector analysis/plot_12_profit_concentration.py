"""Cumulative contribution of the largest profits, ranking each scenario separately."""
# Select "A" for 3 December, "B" for 16 November, or paste a new kraken_... folder name.
RECORDING = "A"
CSV_NAME = "12_profit_concentration.csv"
# Optional override. Set this to the path of your own matching CSV.
DATA_FILE = None

from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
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
FEE_COLORS = (BLUE, TEAL, PURPLE, MUTED, MUTED, MUTED)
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


def plot(recording: str = RECORDING, data_file: str | Path | None = DATA_FILE):
    data, output = read_data(recording, data_file)
    profits = data.loc[data.fee_pct == "0", "net_profit_usd"]
    n = int(np.ceil(len(profits)/10))
    share = profits.nlargest(n).sum()/profits.sum()
    fig = frame(data, "Profit", "How concentrated is simulated profit?",
                f"With zero fees, the {n:,} most profitable fills contributed {share:.1%} of the total across {len(profits):,} fills.",
                "Fills are ranked independently within each fee scenario. The diagonal shows equal profit per fill.")
    ax = panel(fig)
    for i, (fee, group) in enumerate(data.groupby("fee_pct", sort=False)):
        y = np.sort(group.net_profit_usd)[::-1].cumsum()
        x = np.arange(1,len(y)+1)/len(y)
        ax.plot(np.r_[0,x],np.r_[0,y/y[-1]],color=FEE_COLORS[i],lw=2.2,
                label=f"{fee}% per leg",ls=["-","--","-."][i%3])
    ax.plot([0,1],[0,1],lw=1.2,ls=":",color=MUTED)
    top = n/len(profits)
    ax.plot([top,top],[0,share],color=MUTED,ls=":",lw=1)
    ax.plot(top,share,"o",color=FEE_COLORS[0],ms=8,mec="white")
    ax.annotate(f"{share:.1%}",(top,share),xytext=(14,-9),textcoords="offset points",
                color=FEE_COLORS[0],weight="bold",va="top")
    ax.set_xlim(0,1)
    ax.xaxis.set_major_formatter(PercentFormatter(1,decimals=0))
    proportion(ax)
    ax.set_xlabel("Share of fills, ranked from highest profit to lowest")
    ax.set_ylabel("Share of total profit")
    key(fig,ax)
    return save(fig, output)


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


def panel(fig, rect=(.102, .19, .85, .51), grid="y"):
    ax = fig.add_axes(rect)
    if grid:
        ax.grid(axis=grid, color=GRID, lw=.8)
    return ax


def key(fig, ax, ncol=3, left=.075, y=.747):
    handles, labels = ax.get_legend_handles_labels()
    fig.legend(handles, labels, loc="center left", bbox_to_anchor=(left,y),
               borderaxespad=0, ncol=ncol)


def proportion(ax):
    ax.set_ylim(0, 1.03)
    ax.set_yticks(np.linspace(0,1,6))
    ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))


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


if __name__ == "__main__":
    plot(sys.argv[1] if len(sys.argv) > 1 else RECORDING)
