"""Inputs shared by the figure scripts. Run directly to refresh the six fee replays."""
import hashlib
import json
import os
from functools import cache
from pathlib import Path
import re
import subprocess
import tempfile

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent
CPP = PROJECT / "Detector" / "CSV"
SHARED = CPP.parent / "Shared"
BINARY_DETECTOR = CPP.parent / "Binary"
RECORDINGS = {"A": "kraken_20261203T121614Z_f6253a8d", "B": "kraken_20261116T200138Z_fb0f15f2"}
selection = os.environ.get("KRAKEN_SESSION", "A")
SESSION = RECORDINGS.get(selection, selection)
if Path(SESSION).name != SESSION or not SESSION.startswith("kraken_"):
    raise ValueError("KRAKEN_SESSION must be a recording folder name")
CAPTURE = PROJECT / "Collector" / "88-byte" / "Data" / SESSION
BINARY = CAPTURE / "quotes.bin"
SCHEMA = CAPTURE / "binary_schema.json"
DATA = ROOT / "data" / SESSION
FIGURES = ROOT / "figures" / SESSION
FEES = ("0", "0.005", "0.01", "0.1", "0.26", "0.8")
ROUTES = ("USD-BTC-ETH-USD", "USD-ETH-BTC-USD")
PAIRS = ("BTC/USD", "ETH/BTC", "ETH/USD")
DTYPE = np.dtype([(name, "<u8") for name in ("seq", "msg", "utc", "ns", "exchange")] +
                 [(name, "<u4") for name in ("connection", "pair", "flags", "reserved")] +
                 [(name, "<u8") for name in ("bid", "ask", "bid_qty", "ask_qty")])


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def build_cpp(target: str, executable: Path):
    """Use the project's C++17 build, keeping the executable in a private directory."""
    subprocess.run(["make", "-s", "--no-print-directory", "compile-" + target,
                    f"OUTPUT={executable.resolve()}"], cwd=PROJECT, check=True)


@cache
def quotes():
    schema = json.loads(SCHEMA.read_text())
    q = np.fromfile(BINARY, dtype=DTYPE)
    if (schema["struct_format"] != "<QQQQQIIIIQQQQ" or schema["record_bytes"] != DTYPE.itemsize
            or schema["pair_ids"] != {str(i): p for i, p in enumerate(PAIRS)}
            or schema["price_scale"] != 10**8 or schema["quantity_scale"] != 10**8
            or schema["binary_sha256"] != digest(BINARY) or schema["records"] != len(q)):
        raise ValueError("Expected a validated, 88-byte, eight-decimal Kraken replay")
    if (len(q) < 4 or not np.array_equal(q["seq"], np.arange(1, len(q)+1))
            or np.any(q["ns"][1:] < q["ns"][:-1]) or np.any(q["pair"] > 2)
            or np.any(q["connection"] != q["connection"][0])
            or set(q["pair"][:3]) != {0, 1, 2} or not np.all(q["flags"][:3] & 1)):
        raise ValueError("Expected one ordered connection with three initial snapshots")
    return q


@cache
def seconds():
    t = quotes()["ns"].astype(np.int64)
    return (t - t[0]) / 1e9


def fingerprint():
    sources = [BINARY, SCHEMA, PROJECT / "Makefile", CPP / "detector_csv.cpp",
               CPP / "csv_route.hpp", CPP / "csv_route.cpp",
               SHARED / "detector.hpp", SHARED / "detector.cpp",
               SHARED / "replay_schema.hpp", SHARED / "replay_schema.cpp",
               *sorted((SHARED / "third_party").glob("*.h")), Path(__file__)]
    return {p.relative_to(PROJECT).as_posix(): digest(p) for p in sources}


def extract(path, fee, log):
    """Keep exactly one row per fill. Pair detail rows with their route decisions."""
    raw = pd.read_csv(path, keep_default_na=False, low_memory=False)
    decisions = raw.loc[raw["detail"].eq("")]
    hits = decisions.loc[decisions["signal"].astype(int).eq(1)]
    trades = raw.loc[raw["detail"].eq("gross_profit_usd")]
    limits = raw.loc[raw["detail"].eq("limiting_order")]
    keys = ["sequence", "direction"]
    key = hits.loc[:, keys].reset_index(drop=True)
    if (len(decisions) != 2 * (len(quotes()) - 2) or hits.sequence.duplicated().any()
            or any(not np.array_equal(decisions.sequence.iloc[i::2].to_numpy(), quotes()["seq"][2:])
                   or not decisions.direction.iloc[i::2].eq(route).all()
                   for i, route in enumerate(ROUTES))
            or any(not key.equals(df.loc[:, keys].reset_index(drop=True)) for df in (trades, limits))):
        raise ValueError("Incomplete or misaligned detector output")
    result = trades.loc[:, keys + ["btc_to_trade", "eth_to_trade", "usd_cost", "usd_proceeds",
                            "fees_usd", "net_profit_usd"]].copy()
    result["gross_edge_bps"] = hits.gross_edge_bps.to_numpy()
    result["limiting_order"] = limits.value.to_numpy()
    result["fee_pct"] = fee
    result["seconds"] = seconds()[result.sequence.to_numpy(dtype=int) - 1]
    net_match = re.search(r"Total net profit after fees: \$([\d.]+)", log)
    count_match = re.search(r"Total profitable fills after fees: (\d+)", log)
    if net_match is None or count_match is None:
        raise ValueError("The C++ summary is missing the net profit or fill count")
    net = float(net_match[1])
    count = int(count_match[1])
    if count != len(result) or abs(result.net_profit_usd.astype(float).sum()-net) > (count+1)*5.1e-11:
        raise ValueError("Per-fill details disagree with C++ totals")
    return result, dict(fee_pct=fee, fills=count, net_usd=net, signals_sha256=digest(path),
                        signals_bytes=path.stat().st_size)


@cache
def prepare(force=False):
    """Replay outside the source tree. Store small reusable tables, never full signal dumps."""
    quotes()
    meta = DATA / "inputs.json"
    inputs = fingerprint()
    if not force and meta.exists():
        saved = json.loads(meta.read_text())
        if inputs == saved["inputs"] and all((DATA / name).exists() and digest(DATA / name) == sha
                                              for name, sha in saved["tables"].items()):
            return
    print(f"Preparing {SESSION} from the C++ detector ...", flush=True)
    DATA.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        exe = work / "detector"
        build_cpp("csv", exe)
        frames, totals = [], []
        for fee in FEES:
            path = work / "signals.csv"
            with path.open("wb") as output:
                run = subprocess.run([exe, BINARY, fee], cwd=work, stdout=output,
                                     stderr=subprocess.PIPE, text=True, check=True)
            frame, stats = extract(path, fee, run.stderr)
            if not frame.empty:
                frames.append(frame)
            totals.append(stats)
        if not frames:
            raise ValueError("No fills for any fee. Choose a capture with positive signals.")
        fills = pd.concat(frames, ignore_index=True)
        windows = pd.read_csv(work / "edge_windows.csv")
        # Associate each trade with a single positive window in its direction.
        for route, group in fills.groupby("direction"):
            w = windows[windows.direction == route]
            i = np.searchsorted(w.start_sequence, group.sequence, side="right") - 1
            if (i < 0).any() or np.any(group.sequence.to_numpy() >=
                                      (w.start_sequence + w.quotes).to_numpy()[i]):
                raise ValueError("Fill outside its gross window")
            fills.loc[group.index, "window_start"] = w.start_sequence.to_numpy()[i]
        fills["window_start"] = fills.window_start.astype(int)
        fills["repeat"] = fills.duplicated(["fee_pct", "direction", "window_start"])
        filled = fills[fills.fee_pct == "0"].window_start.unique()
        if set(filled) != set(windows.loc[windows.met_min_sizes == 1, "start_sequence"]):
            raise ValueError("Window and fill records disagree")
        fills.to_csv(DATA / "fills.csv", index=False)
        pd.DataFrame(totals).to_csv(DATA / "fees.csv", index=False)
        windows.to_csv(DATA / "windows.csv", index=False)
        tables = {f: digest(DATA / f) for f in ("fills.csv", "fees.csv", "windows.csv")}
        meta.write_text(json.dumps(dict(session=SESSION, inputs=inputs, tables=tables), indent=2)+"\n")


@cache
def fills(fee="0") -> pd.DataFrame:
    prepare()
    df = pd.read_csv(DATA / "fills.csv", dtype={"fee_pct":str})
    return df.loc[df["fee_pct"].eq(str(fee))].reset_index(drop=True)


@cache
def fees():
    prepare()
    return pd.read_csv(DATA / "fees.csv", dtype={"fee_pct":str})


@cache
def windows():
    prepare()
    return pd.read_csv(DATA / "windows.csv")


if __name__ == "__main__":
    prepare(force=True)
    print(fees().drop(columns="signals_sha256").to_string(index=False))
