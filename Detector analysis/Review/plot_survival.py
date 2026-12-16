"""Create the December zero-fee figure from the current refill-aware detector."""
import tempfile
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import NullLocator
from refill_audit import CAPTURES, DATA, RECORD, analyse, build, gross_windows, run


def plot():
    capture = DATA / CAPTURES[1]
    with tempfile.TemporaryDirectory() as folder:
        fills, _ = run(build(Path(folder), repeat=True), capture, "0")
    records = list(RECORD.iter_unpack((capture / "quotes.bin").read_bytes()))
    end = gross_windows(records)
    gross = [end[s] - records[s - 1][3] for s in fills]
    _, held = analyse(records, fills, delay=True)
    n = len(fills)
    if not n or len(held) != n:
        raise ValueError("Review the figure against this new capture or policy.")
    ink, muted, blue, orange = "#182f44", "#465f73", "#00699c", "#b44212"
    fig = plt.figure(figsize=(10, 5.75), facecolor="white")
    ax = fig.add_axes((.094, .215, .854, .52))
    fig.text(.046, .918, "How long does a quoted triangle remain available?",
             fontsize=19, weight="bold", color=ink)
    fig.text(.046, .856, f"Kraken  ·  3 December 2026  ·  {n} simulated fills at zero fees  ·  Replenishment enabled",
             fontsize=11.6, color=muted)
    ax.set_xscale("log")
    ax.set_xlim(1, 100000)
    ax.set_ylim(0, 104)
    ax.axvline(1000, color="#748895", linewidth=1, linestyle=":")
    for values, label, color, offset, symbol in [
            (gross, "Positive gross edge", blue, 11, "o"),
            (held, "Original prices and sufficient size", orange, -22, "s")]:
        x = [1] + [v / 1000 for v in sorted(values)] + [max(1e5, max(values) / 1000)]
        y = [100 * i / n for i in range(n, -1, -1)] + [0]
        ax.step(x, y, where="post", lw=2.5, color=color, label=label)
        count = sum(v > 1_000_000 for v in values)
        pct = count * 100 / n
        ax.plot(1000, pct, marker=symbol, ms=7, mec="white", mfc=color, zorder=5)
        ax.annotate(f"{count} of {n}  ({pct:.1f}%)", (1000, pct), xytext=(6, offset),
                    textcoords="offset points", fontsize=11, color=color, weight="bold")
    ax.legend(loc="lower left", bbox_to_anchor=(-.02, 1.00), ncol=2, frameon=False,
              handlelength=2.4, labelcolor=ink, fontsize=11.5)
    ax.set_xticks([1, 10, 100, 1000, 10000, 100000],
                  ["1 µs", "10 µs", "100 µs", "1 ms", "10 ms", "100 ms"])
    ax.set_yticks(range(0, 101, 20), [f"{v}%" for v in range(0, 101, 20)])
    ax.xaxis.set_minor_locator(NullLocator())
    ax.tick_params(length=0, labelsize=11, colors=muted, pad=8)
    ax.set_xlabel("Hypothetical decision delay  (log scale)", fontsize=11.5, labelpad=9, color=ink)
    ax.set_axisbelow(True)
    ax.grid(axis="y", color="#dce4ea", lw=.85)
    for spine in ax.spines.values():
        spine.set_visible(False)
    fig.text(.046, .052, "Each line shows the share still meeting its condition continuously since the signal.",
             fontsize=10.3, color=muted)
    fig.text(.046, .016, "Any change in a required price ends the stricter test. The replay cannot confirm exchange fills.",
             fontsize=10.3, color=muted)
    fig.savefig(str(Path(__file__).with_name("quote-survival.png")), dpi=240)
    plt.close(fig)


if __name__ == "__main__":
    plot()
