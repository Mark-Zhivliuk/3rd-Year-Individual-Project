"""Prepare chart-ready CSVs from an exported Kraken recording. Existing CSVs stay
untouched unless --refresh is specified. A single chart can request just its input.
"""
import argparse
from decimal import Decimal
from io import StringIO
import os
from pathlib import Path
import subprocess
import tempfile
from datetime import datetime, timezone

import numpy as np
import pandas as pd

RECORDINGS = {"A": "kraken_20261203T121614Z_f6253a8d", "B": "kraken_20261116T200138Z_fb0f15f2"}
# One part per million is 0.0001% per leg, the smallest detector increment.
MAX_FEE_PPM = 1_000  # 0.1%. Include the six original scenarios as well.


def fee_curve() -> pd.DataFrame:
    """Recompute fills under each fee before aggregating the accepted trades."""
    from replay import BINARY, FEES, build_cpp, fees

    if not 1 <= MAX_FEE_PPM < 1_000_000:
        raise ValueError("MAX_FEE_PPM must be between 1 and 999999.")
    anchors = {int(Decimal(fee) * 10_000) for fee in FEES}
    grid = sorted(set(range(MAX_FEE_PPM + 1)) | anchors)
    percentages = [f"{value / 10_000:.4f}" for value in grid]
    print(f"Replaying {len(grid):,} fee rates using {BINARY.parent.name} ...", flush=True)
    with tempfile.TemporaryDirectory() as directory:
        executable = Path(directory) / "fee_sweep"
        build_cpp("fees", executable)
        run = subprocess.run([executable, BINARY], input="\n".join(percentages), text=True,
                             cwd=directory, stdout=subprocess.PIPE, check=True)
    frame = pd.read_csv(StringIO(run.stdout))
    if (frame.fee_ppm.tolist() != grid or frame.isna().any().any()
            or not frame.fills.eq(frame.forward_fills + frame.reverse_fills).all()
            or not frame.fills.gt(0).equals(frame.net_usd.gt(0))
            or not np.allclose(frame.net_usd, frame.forward_net_usd + frame.reverse_net_usd,
                               rtol=1e-12, atol=1e-13)
            or not np.allclose(frame.gross_usd, frame.net_usd + frame.fees_usd,
                               rtol=1e-12, atol=1e-13)):
        raise ValueError("Fee replay returned inconsistent rates, fills or cash flows.")
    frame.insert(0, "fee_pct", percentages)
    baseline = float(frame.net_usd.iloc[0])
    frame["change_usd"] = frame.net_usd - baseline
    frame["profit_retained_pct"] = 100 * frame.net_usd / baseline if baseline else np.nan
    # The detailed CSV replay requires at least one fill. The curve can also
    # represent a new recording with no profitable trades at any fee.
    if baseline:
        summary = frame.set_index("fee_ppm")
        for _, ref in fees().iterrows():
            ppm = int(Decimal(str(ref["fee_pct"])) * 10_000)
            if (summary.at[ppm, "fills"] != ref["fills"]
                    or abs(summary.at[ppm, "net_usd"] - ref["net_usd"]) > 5.1e-11):
                raise ValueError(f"Fee sweep disagrees with CSV at {ref['fee_pct']}% per leg.")
    return frame


def make_inputs(recording: str, only: int | None = None, refresh: bool = False):
    session = RECORDINGS.get(recording, recording)
    os.environ["KRAKEN_SESSION"] = session
    # The existing replay module reads the recording setting at import time.
    from replay import ROOT, SESSION, ROUTES, PAIRS, quotes, seconds, fills, fees, windows
    if SESSION != session:
        raise RuntimeError("Start a new process for a different recording.")
    from liquidity import lifetimes
    from measure_cpu import timings

    folder = ROOT / "inputs" / session
    folder.mkdir(parents=True, exist_ok=True)
    for script in sorted(ROOT.glob("plot_[0-9][0-9]_*.py")):
        name = script.stem.removeprefix("plot_")
        number = int(name[:2])
        path = folder / (name + ".csv")
        if (only and number != only) or (path.exists() and not refresh):
            continue
        q, t = quotes(), seconds()
        if number == 1:
            bins = np.arange(0, np.ceil(t[-1]/10)*10+1, 10)
            frame = pd.DataFrame({"start_s":bins[:-1]})
            for i, pair in enumerate(PAIRS):
                frame[pair] = np.histogram(t[q["pair"] == i], bins)[0]
            for route in ROUTES:
                frame[route] = np.histogram(fills().loc[fills().direction == route, "seconds"], bins)[0]
        elif number == 2:
            w, f = windows(), fills()
            rows = []
            for route in ROUTES:
                g = w.loc[w["direction"].eq(route)]
                rows.append([route, g.quotes.sum(), len(g), g.met_min_sizes.sum(), (f.direction==route).sum()])
            frame = pd.DataFrame(rows, columns=["direction","positive_quotes","windows","with_fills","fills"])
        elif number == 3:
            frame = windows().query("closed_by == 'edge_closed'").copy()
        elif number == 4:
            frame = lifetimes().loc[:, ["sequence","direction","repeat","trigger","net_profit_usd"]].copy()
        elif number == 5:
            ns = q["ns"].astype(np.int64)
            gaps = [np.diff(ns[q["pair"]==i])/1000 for i in range(3)]
            lo = int(np.floor(np.log10(min(x.min() for x in gaps))))
            hi = int(np.ceil(np.log10(max(x.max() for x in gaps))))
            bins = np.logspace(lo, hi, (hi-lo)*12+1)
            frame = pd.DataFrame({"lower_us":bins[:-1],"upper_us":bins[1:]})
            for pair, values in zip(PAIRS, gaps):
                frame[pair] = np.histogram(values, bins)[0]
            frame["feed_min_us"] = np.diff(ns).min()/1000
            frame["feed_median_us"] = np.median(np.diff(ns))/1000
        elif number == 6:
            frame = lifetimes().loc[:, ["sequence","direction","edge_us","support_us"]].copy()
        elif number == 7:
            meta, samples = timings(refresh_if_changed=refresh)
            size = meta["block"]
            count = len(t[2:])//size
            if count == 0:
                raise ValueError(f"Core timing needs at least {size+2} quotes.")
            frame = pd.DataFrame({"center_s":t[2:2+count*size].reshape(count,size).mean(axis=1),
                                  "block_size":size, "system":meta["system"]})
            for run, values in enumerate(samples["core"],1):
                frame[f"pass_{run}_ns"] = values[:count]
        elif number == 8:
            meta, samples = timings(refresh_if_changed=refresh)
            hit = np.isin(q["seq"][2:], fills().sequence)
            rows = []
            for mode in ("buffer","flush"):
                for label, mask in [("all",np.ones(len(hit),dtype=bool)), ("fills",hit)]:
                    for run, times in enumerate(samples[mode], 1):
                        pct = np.percentile(times[mask], [50,95,99], method="inverted_cdf")
                        rows.append([mode,label,run,mask.sum(),*pct])
            frame = pd.DataFrame(rows, columns=["output","group","run","quotes","p50_ns","p95_ns","p99_ns"])
        elif number in (9,12):
            cols = ["sequence","fee_pct","seconds","net_profit_usd"]
            frame = pd.concat([fills(fee).loc[:, cols] for fee in fees().query("fills>0").fee_pct],ignore_index=True)
        elif number == 10:
            frame = fees().loc[:, ["fee_pct","fills","net_usd"]].copy()
        elif number == 11:
            frame = fills().loc[:, ["sequence","direction","usd_cost","net_profit_usd"]].copy()
        elif number == 13:
            from binary_comparison import REPORT
            from measure_cpu import BLOCK_MODES
            meta, samples = timings(refresh_if_changed=refresh)
            size = meta["block"]
            count = (len(q)-2)//size
            if not count:
                raise ValueError(f"Binary comparison needs at least {size+2} quotes.")
            reference = pd.read_csv(REPORT, dtype={"fee_pct": str})
            zero = reference.loc[reference.fee_pct.eq("0")].iloc[0]
            rows = []
            for mode in BLOCK_MODES:
                for run, times in enumerate(samples[mode], 1):
                    values = times[:count] / size
                    pct = np.percentile(values, [50,95,99], method="inverted_cdf")
                    rows.append([mode, run, count, size, values.mean(), *pct])
            frame = pd.DataFrame(rows, columns=["mode","run","blocks","block_size",
                                                "mean_ns","p50_ns","p95_ns","p99_ns"])
            for field in ("records", "fills", "mismatches", "binary_bytes", "csv_bytes"):
                frame[field] = int(zero[field])
            frame["system"] = meta["system"]
        elif number == 14:
            frame = fee_curve()
        else:
            raise ValueError(f"Unknown figure number {number}")
        frame["recording"] = SESSION
        frame["date_utc"] = datetime.fromtimestamp(int(q["utc"][0])/1e9,tz=timezone.utc).date().isoformat()
        frame["quote_count"] = len(q)
        frame["elapsed_s"] = t[-1]
        frame.to_csv(path, index=False)
        print(f"Prepared {path.relative_to(ROOT)}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", nargs="?", default=os.getenv("KRAKEN_SESSION","A"))
    parser.add_argument("--only", type=int, choices=range(1,15))
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    make_inputs(args.recording, args.only, args.refresh)
