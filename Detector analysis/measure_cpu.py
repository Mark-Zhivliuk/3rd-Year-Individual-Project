"""Optional remeasurement. Plotting reuses the recorded samples until explicitly refreshed."""
from datetime import datetime, timezone
import json
import os
import platform
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
if __name__ == "__main__" and len(sys.argv) > 1:
    os.environ["KRAKEN_SESSION"] = sys.argv[1]

from binary_comparison import REPORT, SAMPLE, compare
from replay import (BINARY, BINARY_DETECTOR, DATA, PROJECT, ROOT, ROUTES, build_cpp,
                    digest, fees, fills, prepare, quotes)

HARNESS = ROOT / "benchmark.cpp"
SAMPLES = DATA / "cpu_times.npz"
METADATA = DATA / "cpu_run.json"
BLOCK_MODES = ("core", "packed", "binary_block", "csv_block")
MODES = (*BLOCK_MODES, "memory", "binary", "buffer", "flush")
BINARY_MODES = ("packed", "memory", "binary", "binary_block")
RUNS = 5
BLOCK = 256


def sources():
    files = (DATA/"inputs.json", HARNESS, Path(__file__), ROOT/"binary_comparison.py",
             BINARY_DETECTOR/"decision.hpp", BINARY_DETECTOR/"decision.cpp",
             BINARY_DETECTOR/"detector_binary.cpp")
    return {p.name:digest(p) for p in files}


def measure():
    prepare()
    n = len(quotes())
    reference = compare()
    expected_csv = fees().iloc[0].signals_sha256
    expected_bin = reference.iloc[0].binary_sha256
    f = fills()
    samples = {m:[] for m in (*MODES, "clock")}
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        exe = work / "bench"
        build_cpp("benchmark", exe)
        output = work / "output"
        for run in range(RUNS+1):
            print("Warming up" if run == 0 else f"Measuring pass {run}/{RUNS}", flush=True)
            rotation = run % len(MODES)
            for mode in MODES[rotation:] + MODES[:rotation]:
                with output.open("wb") as out:
                    process = subprocess.run([exe, BINARY, mode, str(n)], stdout=out, cwd=work,
                                             text=True, stderr=subprocess.PIPE, check=True)
                for route, line in zip(ROUTES, process.stderr.splitlines(), strict=True):
                    count, profit = line.split()
                    group = f.loc[f["direction"].eq(route)]
                    if int(count) != len(group) or abs(float(profit)-group.net_profit_usd.sum()) > 5.1e-11*(1+len(group)):
                        raise ValueError(f"Benchmark results differ on {route}")
                if mode == "core" and output.stat().st_size:
                    raise ValueError("Core timing unexpectedly produced output")
                expected = expected_bin if mode in BINARY_MODES else expected_csv
                if mode != "core" and digest(output) != expected:
                    raise ValueError(f"{mode} did not reproduce the corresponding detector output")
                times = np.fromfile(work / "times.bin", dtype="<i8")
                if len(times) != ((n-3)//BLOCK+1 if mode in BLOCK_MODES else n-2) or (times < 0).any():
                    raise ValueError("Invalid timer samples")
                if run:
                    samples[mode].append(times)
                    if mode == "memory":
                        control = np.fromfile(work / "clock.bin", dtype="<i8")
                        if len(control) != n-2 or (control < 0).any():
                            raise ValueError("Invalid clock control samples")
                        samples["clock"].append(control)
    np.savez_compressed(SAMPLES, allow_pickle=False,
                        **{key:np.stack(rows) for key, rows in samples.items()})
    compiler, flags = subprocess.check_output(
        ["make", "-s", "--no-print-directory", "compiler-config"], cwd=PROJECT, text=True
    ).splitlines()
    version = subprocess.check_output([*shlex.split(compiler), "--version"], text=True).splitlines()[0]
    meta = dict(utc=datetime.now(timezone.utc).isoformat(), system=platform.system(),
                machine=platform.machine(), compiler=version, flags=shlex.split(flags), runs=RUNS, block=BLOCK,
                sources=sources(), samples=digest(SAMPLES), comparison=digest(REPORT),
                decisions=digest(SAMPLE), modes=MODES, fee_pct="0", decision_bytes=16)
    METADATA.write_text(json.dumps(meta, indent=2)+"\n")
    metrics = []
    hit = np.isin(quotes()["seq"][2:], f.sequence)
    for mode, rows in samples.items():
        for r, raw in enumerate(rows, start=1):
            if mode in BLOCK_MODES:
                groups = {"full blocks": raw[:(n-2)//BLOCK]/BLOCK}
            elif mode == "clock":
                groups = {"empty interval": raw}
            else:
                groups = {"all quotes":raw, "with fill":raw[hit], "without fill":raw[~hit]}
            for group, values in groups.items():
                if len(values):
                    pct = np.percentile(values,[50,95,99], method="inverted_cdf")
                    metrics.append([mode, group, r, len(values), values.mean(), *pct, values.max()])
    results = pd.DataFrame(metrics, columns=["mode","group","run","samples","mean_ns","p50_ns","p95_ns","p99_ns","max_ns"])
    results.to_csv(DATA/"cpu_summary.csv", index=False)
    print(results.groupby(["mode","group"])[["mean_ns","p50_ns","p95_ns","p99_ns"]].median())
    print("Full blocks are elapsed ns divided by 256. A zero single-quote time means both reads"
          " fell on one clock tick. Use the block measurements for short intervals.")


def timings(*, refresh_if_changed: bool = False):
    prepare()
    meta = json.loads(METADATA.read_text()) if METADATA.is_file() else None
    if (meta is None or not SAMPLES.is_file() or not REPORT.is_file() or not SAMPLE.is_file()
            or (refresh_if_changed and (meta["sources"] != sources()
                or meta.get("comparison") != digest(REPORT) or meta.get("decisions") != digest(SAMPLE)))):
        measure()
        meta = json.loads(METADATA.read_text())
    if (meta["sources"] != sources() or digest(SAMPLES) != meta["samples"]
            or meta.get("comparison") != digest(REPORT) or meta.get("decisions") != digest(SAMPLE)):
        raise ValueError("CPU timings are stale. Run python measure_cpu.py, then regenerate the figures.")
    with np.load(SAMPLES) as arr:
        return meta, {k:arr[k] for k in (*MODES, "clock")}


if __name__ == "__main__":
    measure()
