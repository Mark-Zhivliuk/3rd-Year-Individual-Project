# Kraken data collector: technical guide

The collector records **BTC/USD, ETH/BTC and ETH/USD** for triangular-arbitrage detector research. All Python source is in `Code`; each recording has its own uniquely named directory under `Data`. No API key is needed and no orders are submitted.

## Environment

The project uses a conda environment named `elec0036`, defined in [`environment.yml`](environment.yml):

| Package | Purpose |
| --- | --- |
| Python 3.12 | Runtime (the collector needs Python 3.10+). |
| `websockets==15.0.1` | The only collector dependency, pinned in [`requirements.txt`](requirements.txt). |
| `numpy`, `pandas`, `matplotlib` | Analysis of recordings and detector output; not needed by the collector. |
| `ipykernel` | Lets Jupyter notebooks in VS Code use this environment. |

`environment.yml` installs the collector dependency from `requirements.txt`, so `requirements.txt` stays the single source for the pinned version. VS Code is configured to use this environment for the `ELEC0036-PROJECT` workspace.

Create it once (skip if `conda env list` already shows `elec0036`):

```sh
cd Collector/88-byte/Code  # From the repository root
conda env create -f environment.yml
```

After changing `environment.yml` or `requirements.txt`, apply the changes with:

```sh
conda env update -f environment.yml --prune
```

Without conda, the collector alone can be installed with `pip install -r requirements.txt` in any Python 3.10+ environment.

## Run commands

Open Terminal and run:

```sh
conda activate elec0036
cd Collector/88-byte/Code  # From the repository root

# Record 10 minutes; change 600 to 3600 for an hour.
python collect_kraken.py --duration 600

# Use the session directory printed by the collector (replace SESSION_NAME).
python prepare_replay.py '../Data/SESSION_NAME' --export

# Run offline tests; these do not contact Kraken.
python -m unittest -v test_collector.py
```

`--output PATH` changes the data root. Ctrl+C or SIGTERM closes and finalises a partial session; validate it before use. A terminal must remain running and the computer awake throughout a recording. No background task has been installed.

## What is collected and why

The collector opens one TLS WebSocket to `wss://ws.kraken.com/v2`. It first requests Kraken's `instrument` snapshot, verifies that all three symbols exist and are online, and saves their precision and trading metadata. It then subscribes to `ticker` with `event_trigger: "bbo"` and initial snapshots enabled. One connection preserves observed arrival order across the three pairs; it does **not** make their quotes simultaneous.

Each quote stores best bid/ask prices, their quantities in base-asset units, pair, snapshot/update type, exchange timestamp when provided, local UTC receipt time, local monotonic receipt time, connection ID, and local message/quote sequence numbers. Decimal parsing avoids binary floating-point rounding. Original received JSON text is retained in a raw envelope before quote validation. Receipt times are taken immediately after the WebSocket library returns a complete message, before parsing and disk writes.

Bid/ask quotes are the appropriate input for the report's USD → BTC → ETH → USD route: its gross return factor is `ETH/USD bid / (BTC/USD ask × ETH/BTC ask)`. The reverse route uses `BTC/USD bid × ETH/BTC bid / ETH/USD ask`. Last-trade prices and OHLC candles cannot substitute for those buy/sell prices. Fees, available size, quote age, slippage and execution risk must be considered by a later detector; a gross factor above one alone is not evidence of executable profit. No detector or trading strategy is implemented here.

The BBO trigger follows best-price changes. It is **not a complete quantity-only update stream or full order book**; quantities are those accompanying each delivered quote. Use a separately implemented and checksum-validated L2 book collector if research later needs complete depth or size evolution. Historical quotes before recording began are not reconstructed.

## Files in each session

| File | Purpose |
| --- | --- |
| `raw.jsonl` | Every received application message, including heartbeats and acknowledgements; original JSON is in `payload`. This is not a packet capture. |
| `quotes.csv` | Accepted quotes in arrival order, using exact decimal strings. |
| `events.jsonl` | Subscription requests, acknowledgements, status, invalid quotes and connection interruptions. |
| `instruments_NNNN.json` | Selected pair metadata checked for that connection; decimal metadata is stored as strings. |
| `manifest.json` | Settings, UTC start/end, runtime versions, source hashes, counts and completion status. |
| `validation.json` | Raw/CSV consistency checks, quality warnings and SHA-256 file hashes. |
| `quotes.bin` | Optional fixed-size integer records for a future CPU/FPGA replay harness. |
| `binary_schema.json` | Binary field offsets, scaling, pair IDs, flags, record count and hashes. |

The capture appends to buffered files and flushes roughly every second, then syncs them on orderly shutdown. The WebSocket queue is bounded and uses backpressure; the collector never deliberately samples or discards accepted updates. Storage and network stalls can still delay receipt or cause disconnects. A crash or power failure can leave an incomplete session, which validation rejects. Sessions are separate and existing recordings are not overwritten. Memory use stays bounded with recording length; disk usage grows with event volume.

## Integrity and interruptions

The collector checks successful subscriptions, initial snapshots, required quote fields, positive finite values and `bid < ask`. Missing exchange timestamps remain missing, rather than being invented. Heartbeats monitor connection health; a 20-second silence, connection error or invalid quote triggers a logged interruption and reconnection with exponential backoff and jitter. There are at most eight retries by default. Each reconnect rechecks instruments and requests fresh snapshots. A rejected subscription fails explicitly.

Validation independently rebuilds each expected CSV row from the raw messages, checks local sequences and monotonic receipt order, compares counts, checks subscription acknowledgements and snapshot-before-update ordering, and reports missing timestamps, clock regressions and observed per-pair quote intervals. It runs in bounded memory. Invalid captures do not proceed to binary export. The validator writes at most 25 example errors plus the total error count.

**Kraken's ticker has no exchange sequence number.** Local sequence numbers detect inconsistencies in saved files; they cannot prove that every exchange event was received. A long per-pair interval may simply mean no BBO change. Logged disconnects are known recording gaps, and their exact exchange-side start is unknown. Do not interpolate quotes across gaps or reorder by exchange timestamps. On each new connection, clear all three cached quotes and wait for fresh snapshots before evaluating the triangle. Apply and report a quote-age policy in the later detector.

## Fixed-point replay format

The proposed portable format is **88 bytes per quote**, little-endian, with no file header. `binary_schema.json` specifies every field and offset. Pair IDs are 0 = BTC/USD, 1 = ETH/BTC, 2 = ETH/USD. Snapshot flag bit 0 is set for snapshots. A missing exchange timestamp is represented as zero. Connection IDs preserve reset boundaries.

Prices and quantities default to unsigned 64-bit integers scaled by `10^8`. Export rejects rounding and overflow; `--price-decimals` and `--quantity-decimals` can change the scale. This is an explicit initial interface, not an assumption about the eventual FPGA board. Multiplying multiple fixed-point rates needs sufficiently wide intermediates in the later detector. The exporter refuses to overwrite an existing binary/schema. An interrupted or failed export can leave `quotes.bin.partial` for inspection; remove that partial file before retrying. Keep the schema with the binary.

The C++ detector reads the adjacent `binary_schema.json` and checks the record layout, pair IDs, record count and binary SHA-256 before replay. It converts prices and quantities to eight decimal places using exact integer arithmetic and stops at the first value that would lose precision or overflow. From `Detector/CSV` with elec0036 active, run `python -B test_detector.py -v` to run the independent decision tests, November scale regression and all six archived December fee comparisons. The decision tests use hand-sized books for both routes and a Python Decimal cash-flow reference. They cover per-leg fee rounding, strict break-even, lot and USD cost minimums, displayed liquidity, and fresh snapshots after a reconnect. For these instruments, meeting the BTC/USD lot minimum of 0.00006000 BTC also meets the ETH/BTC cost minimum of 0.00002 BTC, even allowing one BTC lot of rounding. The fee-boundary fixtures use synthetic eight-decimal prices to distinguish a one-unit profit at the detector’s internal USD precision.

Replay identical binary records into both implementations in local sequence order. Use monotonic receive-time differences if preserving observed pacing; use accelerated replay for throughput tests. UTC-minus-exchange timestamps include clock offset, network, buffering and software delays and are **not** a calibrated one-way latency measurement. The report's receiver-to-result and detector-only latency measurements must be made separately using the board's hardware clock. UDP transmission is left to the later board interface design.

The included three-minute live recording is a pipeline verification sample, not a representative research dataset. Collect multiple longer sessions under different conditions before drawing performance or market conclusions; record any selection/exclusion criteria and retain validation reports.

## Official references

- [Kraken WebSocket v2 ticker](https://docs.kraken.com/exchange/api-reference/spot-websocket-v2/ticker): BBO subscription and quote fields.
- [Kraken instruments](https://docs.kraken.com/exchange/api-reference/spot-websocket-v2/instrument): live symbol availability and trading metadata.
- [Kraken WebSocket introduction](https://docs.kraken.com/exchange/guides/websockets/introduction): public endpoint and connection details.
- [websockets 15.0.1 client](https://websockets.readthedocs.io/en/15.0.1/reference/sync/client.html): bounded receive queue, TLS connection and timeouts.

References checked on 16 November 2026. The local weekly report is the authority for the selected pairs and collection scope.
