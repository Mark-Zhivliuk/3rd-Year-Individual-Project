"""Check both outputs on one 88-byte recording. Run with A, B, or a recording folder name."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import numpy as np
import pandas as pd

if __name__ == "__main__" and len(sys.argv) > 1:
    os.environ["KRAKEN_SESSION"] = sys.argv[1]

from replay import (BINARY, DATA, ROUTES, SESSION, build_cpp, digest, fees, fills,
                    quotes, windows)

RECORD = np.dtype([("sequence", "<u8"), ("connection", "<u4"),
                   ("forward", "<u2"), ("reverse", "<u2")])
FIELDS = ("forward", "reverse")
REPORT = DATA / "binary_comparison.csv"
SAMPLE = DATA / "decisions_0.bin"


def gross_edges():
    """Use exact integer prices since gross_edge_bps in the CSV is rounded."""
    q = quotes()
    bid, ask = [0] * 3, [0] * 3
    result = np.zeros((len(q) - 2, 2), dtype=np.uint16)
    # Python integers keep the product exact even above the uint64 limit.
    for i, (pair, b, a) in enumerate(q[["pair", "bid", "ask"]].tolist()):
        bid[pair], ask[pair] = b, a
        if i >= 2:
            result[i-2, 0] = bid[2] * 100_000_000 > ask[0] * ask[1]
            result[i-2, 1] = bid[0] * bid[1] > ask[2] * 100_000_000
    # The CSV detector records an exact interval for each positive gross edge.
    intervals = np.zeros_like(result)
    for direction, seq, length in windows()[["direction", "start_sequence", "quotes"]].to_numpy():
        first = int(seq) - 3
        intervals[first:first + int(length), ROUTES.index(direction)] = 1
    if not np.array_equal(intervals, result):
        raise ValueError("The recorded edge windows disagree with the input prices")
    return result


def check_stream(path: Path, edges: np.ndarray, fee: str):
    """Check sequence, connection and both codes, including every no-fill decision."""
    q = quotes()[2:]  # replay.quotes checks one connection and three initial snapshots.
    if path.stat().st_size != RECORD.itemsize * len(q):
        raise ValueError("Expected one 16-byte decision per eligible quote")
    rows = np.fromfile(path, dtype=RECORD)
    mismatch = (rows["sequence"] != q["seq"]) | (rows["connection"] != q["connection"])
    trades = fills(fee)
    counts = {}
    for i, field in enumerate(FIELDS):
        seq = trades.loc[trades["direction"].eq(ROUTES[i]), "sequence"].to_numpy(dtype=np.int64)
        expected = edges[:, i].copy()
        if not np.all(expected[seq - 3] == 1):
            raise ValueError("A CSV fill has no positive gross edge")
        expected[seq - 3] = 2
        mismatch |= rows[field] != expected
        for value, label in enumerate(("no_edge", "rejected", "fills")):
            counts[f"{field}_{label}"] = int(np.count_nonzero(rows[field] == value))
    if mismatch.any():
        first = int(np.flatnonzero(mismatch)[0])
        raise ValueError(f"{mismatch.sum()} mismatches at {fee}% starting at quote {first+3}")
    return counts


def compare():
    """Compile the real binary executable, check all fees, retain the zero-fee sample."""
    reference = fees()
    edges = gross_edges()
    stats = []
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        exe = work / "detector_binary"
        build_cpp("binary", exe)
        for _, baseline in reference.iterrows():
            fee = str(baseline["fee_pct"])
            out = work / f"decisions_{fee}.bin"
            run = subprocess.run([exe, "-o", out, BINARY, fee], cwd=work,
                                 text=True, capture_output=True, check=True)
            if run.stdout or (work / "edge_windows.csv").exists():
                raise ValueError("The binary detector unexpectedly emitted a CSV report")
            counts = check_stream(out, edges, fee)
            profit = re.search(r"Total net profit after fees: \$([\d.]+)", run.stderr)
            total = counts["forward_fills"] + counts["reverse_fills"]
            if not profit or abs(float(profit[1])-float(baseline["net_usd"])) > 5e-11 or total != int(baseline["fills"]):
                raise ValueError(f"Profit or fill count mismatch at {fee}%")
            csv_bytes, binary_bytes = int(baseline["signals_bytes"]), out.stat().st_size
            stats.append(dict(fee_pct=fee, records=len(edges), **counts, fills=total,
                              net_usd=profit[1], mismatches=0, csv_bytes=csv_bytes,
                              binary_bytes=binary_bytes, savings_pct=100*(1-binary_bytes/csv_bytes),
                              binary_sha256=digest(out)))
        SAMPLE.write_bytes((work / SAMPLE.name).read_bytes())
    results = pd.DataFrame(stats)
    results.to_csv(REPORT, index=False)
    return results


if __name__ == "__main__":
    print(SESSION)
    print(compare()[["fee_pct", "records", "fills", "net_usd", "mismatches",
                     "csv_bytes", "binary_bytes"]].to_string(index=False))
    print("Saved", REPORT, "and", SAMPLE)
