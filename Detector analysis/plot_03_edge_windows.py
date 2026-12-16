"""Relate peak gross price discrepancies to the lifetime of each completed window."""
# Select "A" for 3 December, "B" for 16 November, or paste a new kraken_... folder name.
RECORDING = "A"
CSV_NAME = "03_edge_windows.csv"
# Optional override. Set this to the path of your own matching CSV.
DATA_FILE = None

from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.markers import MarkerStyle
from matplotlib.ticker import NullLocator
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
TEAL = "#007969"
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
    w = data
    valid = w.met_min_sizes.eq(1)
    fig = frame(data, "Detection", "Size and duration of positive price gaps",
                f"Each point represents one completed window. {valid.mean():.1%} of the {len(w):,} windows contained a simulated fill.",
                "The peak can occur before or after the fill. One basis point equals 0.01%. The simulation assumes zero fees.")
    ax = panel(fig)
    for mask, color, name, size, marker in [
            (~valid, "#8C9EAD", "No fill", 17, "o"), (valid, TEAL, "At least one fill", 28, "D")]:
        g = w[mask]
        ax.scatter(1e3*g.duration_ms, g.peak_edge_bps, color=color, s=size, marker=MarkerStyle(marker),
                   alpha=.72, edgecolors="white", linewidths=.35, label=f"{name}   ({len(g):,})")
    log_time(ax, int(np.floor(np.log10(w.duration_ms.min()*1000))),
             int(np.ceil(np.log10(w.duration_ms.max()*1000))))
    ax.set_ylim(0, w.peak_edge_bps.max()*1.08)
    ax.set_ylabel("Peak gross edge (basis points)")
    ax.set_xlabel("Time until the gross edge closed (log scale)")
    key(fig, ax)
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


def log_time(ax, lo, hi):
    # x data in microseconds. Label every decade directly in familiar units.
    ax.set_xscale("log")
    ticks = np.power(10., np.arange(lo, hi+1))
    def label(t):
        if t < 1000:
            return f"{t:g} µs"
        return f"{t/1000:g} ms" if t < 1e6 else f"{t/1e6:g} s"
    ax.set_xticks(ticks, [label(t) for t in ticks])
    ax.set_xlim(ticks[0], ticks[-1])
    ax.xaxis.set_minor_locator(NullLocator())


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
