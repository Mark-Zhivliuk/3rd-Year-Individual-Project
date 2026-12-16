# Detector analysis

Each numbered Python script makes **one figure**. The two galleries link each figure to its Python script, matching input CSV, 3300 × 1980 pixel PNG and vector SVG.

Run `make figures RECORDING=A` for December or `make figures RECORDING=B` for November from the project root. The first run generates the missing inputs, including local CPU measurements. Open `Detector analysis/figures/<recording>/index.html` locally.

## Run from VS Code on this Mac

In the [full VS Code workspace](../ELEC0036.code-workspace), use **Terminal → Run Task** and choose a Python or analysis task. **⌘⇧B** runs the binary detector there.

To use the original plotting shortcuts, open **Detector analysis** itself with **File → Open Folder**. Open a numbered Python script and press **⌘⇧B** to run the current file. Both this task and Code Runner’s **Run Code** command use `~/miniconda3/envs/elec0036`.

The script saves a PNG and SVG under `figures/<recording>/`. It runs without a pop-up. Hold **⌘** and click the PNG path printed after `Saved` in the terminal, or open the image in Explorer. To build every chart, open `plot_all.py` and press **⌘⇧B**.

If you open a standalone script outside this folder, use **Python: Select Interpreter** in the command palette and choose **elec0036**, then **Python: Run Python File in Terminal**. The workspace tasks only apply inside this folder.

## Switch the recording

Open any numbered script, for example [09 Cumulative profit](plot_09_cumulative_profit.py). Edit the settings at the top and run that file.

```python
RECORDING = "A"
CSV_NAME = "09_cumulative_profit.csv"
DATA_FILE = None
```

| Setting | Data selected |
|---|---|
| `RECORDING = "A"` | [3 December inputs](inputs/kraken_20261203T121614Z_f6253a8d) |
| `RECORDING = "B"` | [16 November inputs](inputs/kraken_20261116T200138Z_fb0f15f2) |
| `RECORDING = "kraken_..."` | In the project, replace the value with the full folder name of another exported recording |
| `DATA_FILE = "my_profit.csv"` | Read an edited copy of the corresponding chart CSV. This overrides the recording setting. Relative paths start beside the script. |

**Project version.** The scripts in this folder use `inputs/<recording>/<figure>.csv`. Select the matching **CSV** link in a gallery to inspect the table. For example, `09_cumulative_profit.csv` contains individual simulated fills and fee settings. Preserve the column names when editing. Set `recording`, `date_utc`, `quote_count` and `elapsed_s` consistently for a new dataset. The script keeps custom results in `custom_figures/<recording>/`. Using `DATA_FILE` requires the chart CSV format, which differs from the raw collector quotes.

## Run one figure or the gallery

From the project root, the following commands generate a single profit timeline with the saved selection, the same timeline for November, or the whole December gallery.

```sh
conda activate elec0036
cd "Detector analysis"
python plot_09_cumulative_profit.py
python plot_09_cumulative_profit.py B
python plot_all.py A
```

The all-figures runner uses one selection for the entire gallery, independent of edits to individual files. It also accepts `KRAKEN_SESSION`. Open `figures/<session>/index.html` locally or use the exported images directly.

## Add a new recording in this project

1. Save and export the recording as usual under [Collector/88-byte/Data](../Collector/88-byte/Data). Its directory should begin with `kraken_` and contain `quotes.bin` and `binary_schema.json`.
2. In a numbered project script, set `RECORDING` to its folder name, leave `DATA_FILE = None` and run the script. On the first run, [export_inputs.py](export_inputs.py) prepares the missing chart CSV automatically. For the full set, run `python plot_all.py kraken_...` with the actual folder name.
3. For a shortcut, add a line such as `RECORDINGS["C"] = "kraken_..."` immediately after the `RECORDINGS` dictionary in the chosen file and set `RECORDING = "C"`. Use the actual folder name for the whole gallery.

Existing inputs are preserved. After changing the detector or remeasuring the CPU, rebuild the relevant chart CSVs with `python export_inputs.py A --refresh`, replacing A with your recording. Add `--only 9` for just figure 09. A refresh replaces the selected generated CSVs, so save personal edits under separate filenames. If you refresh CPU plots after their input or benchmark code changes, the exporter also measures fresh timings. Ordinary plot runs reuse the saved tables.

On this Mac an installed Conda plugin caused a `CondaPreCommand` error with plain `conda run`. Activation works. For a single command from the project root you can also use `conda --no-plugins run -n elec0036 python "Detector analysis/plot_all.py"`.

The existing `elec0036` environment contains Python 3.12, NumPy, pandas and Matplotlib. Generating fresh replays or CPU samples also uses the Mac’s C++17 compiler and the detector source in this project. No external data service is needed.

## Choose a figure

| Script | Comparison |
|---|---|
| [01 Activity](plot_01_activity.py) | Market updates and simulated fills in the same ten-second intervals |
| [02 Detection](plot_02_detection.py) | Directional split of positive quotes, windows and fills |
| [03 Edge windows](plot_03_edge_windows.py) | Peak price advantage versus duration, separated by whether a fill occurred |
| [04 Replenishment](plot_04_replenishment.py) | First fills and repeats after a price change or an increase in displayed size |
| [05 Quote gaps](plot_05_quote_gaps.py) | Time between successive quotes for each market |
| [06 Survival](plot_06_survival.py) | Continuous gross edge and support for unchanged prices and sufficient size under a hypothetical delay |
| [07 CPU core](plot_07_cpu_core.py) | Per-quote processing cost averaged over blocks of 256 updates |
| [08 CSV output](plot_08_cpu_output.py) | Single-quote elapsed times including CSV output, with buffering or a flush after each quote |
| [09 Cumulative profit](plot_09_cumulative_profit.py) | Modelled net profit over time in scenarios with fills |
| [10 Fee sensitivity](plot_10_fee_sensitivity.py) | Fill counts and net profit across all six fees, including zero results |
| [11 Trade size](plot_11_trade_size.py) | Starting USD amount versus profit per fill |
| [12 Profit concentration](plot_12_profit_concentration.py) | Share of profit from the highest-earning fills in each scenario |
| [13 Binary comparison](plot_13_binary_comparison.py) | Matched block averages for detection, binary in RAM, binary streaming and detailed CSV streaming |
| [14 Fee curve](plot_14_fee_curve.py) | Simulated net profit as the fee on each leg changes, with fill counts and an offline interactive chart |

Each numbered script includes its own colours, figure dimensions and resolution. Re-run `python plot_all.py` to refresh the gallery after customising plots.

## Explore trading fees

Run `make fees RECORDING=A` or `make fees RECORDING=B` from the project root, then open `figures/<recording>/14_fee_curve.html` under this folder. Click the curve or drag the slider, then use the arrow keys to move one tested rate at a time. The curve zooms in on the low fees. The slider and preset buttons include the higher rates.

- **Redraw** by running [plot_14_fee_curve.py](plot_14_fee_curve.py). Set `RECORDING` to `"A"`, `"B"` or a full recording name. Set `FOCUS_FEE_PCT` to a value in the CSV's `fee_pct` column to change the highlighted point and initial slider position. The default `0.005` means 0.005% on each leg, or half a basis point.
- **Recalculate** with **Terminal → Run Task → Analysis · replay fees and plot profit** or run `make fees RECORDING=A` from the project root. Substitute B or a full recording name as needed. This rebuilds the Figure 14 CSV, PNG, SVG and offline HTML. The CPU timings stay unchanged.
- **Change the range** with `MAX_FEE_PPM` in [export_inputs.py](export_inputs.py) and recalculate. The default covers 0% to 0.1% in increments of 0.0001% (one part per million), plus 0.26% and 0.8%. These 1,003 rates include the six reference scenarios in Figure 10.

[fee_sweep.cpp](fee_sweep.cpp) loads the recorded 88-byte quotes once. For each rate it starts both directions with fresh liquidity and calls the [shared detector](../Detector/Shared/detector.cpp) on the same quote sequence. A fee can make an early fill unprofitable, leaving more size for a later opportunity. This can cause small upward steps in the profit curve.

Each CSV row describes the fills accepted at that rate. `net_usd` equals their gross profit (`gross_usd`) less the three legs' combined fees (`fees_usd`). `change_usd` compares net profit with the zero-fee replay. `profit_retained_pct` expresses net profit as a percentage of that baseline and is blank if the baseline is zero. Forward and reverse columns separate the two routes. The first tested fee with zero fills means no trade passed the detector's positive-net-profit rule in that recording. All results assume immediate, pre-funded execution at displayed prices.

## Reading the data

- [replay.py](replay.py) compiles the existing detector in a temporary directory. It checks the binary and aligns the signal, cash-flow and limiting-order rows by sequence and route. It verifies each fee scenario against the C++ totals. Prior project outputs remain untouched. `data/<session>/inputs.json` identifies the source and derived tables by hash.
- A **positive window** is an uninterrupted gross price advantage in one direction. It may contain zero, one or multiple simulated fills. A **repeat** is another fill during the same window. A price change can also trigger a repeat. Each fee scenario has independent liquidity accounting. Profit assumes immediate, pre-funded execution at the recorded top of book. These observations cannot establish actual execution or realised returns.
- [liquidity.py](liquidity.py) tests each zero-fee decision separately, holding earlier simulated consumption fixed. The stricter survival curve ends on the first change in any required price, even a favourable one, or when displayed size after previous debits becomes insufficient. Dates are UTC. Elapsed times come from the collector’s local monotonic clock. The capture cannot resolve market changes between successive receipts.
- The supplied recordings have one connection, three initial pair snapshots, positive receipt intervals, eight-decimal fixed-point fields and complete gross windows. These scripts target that layout. Reconnected sessions or unfinished windows need separate handling before drawing survival curves.

## Verify CSV and binary decisions

Use `make compare RECORDING=A` or `make compare RECORDING=B` from the project root. The report contains one row per fee scenario. December and November each cover six per-leg fees. These measurements describe the saved recordings.

[binary_comparison.py](binary_comparison.py) builds the [binary detector](../Detector/Binary/README.md) and compares both route codes for every eligible sequence and connection. It reconstructs the gross signs with Python integers, checks them against the exact CSV window intervals, and uses the fee-specific CSV signals to identify simulated fills. It also checks profit summaries. The code stops at any disagreement. The saved `decisions_0.bin` sample is the zero-fee stream, separate from the executable’s latest run.

The reports cover only the two current output formats of the replenishment-aware detector. For the older one-fill model, see the [audit](Review/refill_audit.py) and [original archive](../Detector/Original/one-fill-baseline.zip).

## Repeat the CPU measurements

The [Makefile](../Makefile) now links the benchmark with the shared detector, binary writer and CSV reporter. Compiling these files separately can change optimisation and timing even when the output bytes match. For a comparison of the new build, measure all modes together. Save a copy of any prior timings you want to retain before running the refresh command.

From the root, `make timings RECORDING=A` reruns the comparison, remeasures all timing modes, updates the three timing tables and redraws the gallery. Use B for November. Ordinary plotting reuses inputs. To run only the measurement from this folder, use `python measure_cpu.py A`. The script accepts a full recording name as well.

[measure_cpu.py](measure_cpu.py) compiles [benchmark.cpp](benchmark.cpp). It runs an untimed warm-up pass followed by five recorded passes, rotating the mode order. Each pass checks both routes, fill counts and net amounts. Binary and CSV output bytes must match their respective standalone reference runs. Input validation, decoding, input file access and the final stream flush happen outside the timed interval. Both routes run once per eligible quote at zero fees. Network and FPGA transfers are excluded.

| Figure | Measurement |
|---|---|
| [07 CPU core](plot_07_cpu_core.py) | Detector cost across the recording. Each sample is elapsed time for 256 quotes divided by 256. The line and band show the median and middle 50% of passes at each block. |
| [08 CSV output](plot_08_cpu_output.py) | Times each update through writing the two decision rows and any fill details. Compares buffering with flushing after every quote. The operating system may still buffer writes. |
| [13 Binary comparison](plot_13_binary_comparison.py) | Uses matched 256-quote blocks for the detector alone, the detector writing 16-byte decisions into preallocated RAM, buffered binary output and buffered CSV output. The panels have different scales. |

Figures 07 and 13 measure processing cost per quote in a sustained replay. The median, 95th and 99th percentiles in Figure 13 are calculated **over complete block averages** using nearest ranks, then summarised by the median across passes. The partial last block is omitted from the percentiles. File sizes and decision checks cover every eligible quote. The detailed CSV includes additional cash flows, edge values and limiting orders. Its size and timing reflect that extra work. The 16-byte record carries only the identifiers and two decision codes.

In `data/<recording>/cpu_summary.csv`, the block modes are `core`, `packed`, `binary_block` and `csv_block`. The remaining per-quote modes are `memory`, `binary`, `buffer` and `flush`. The `clock` control times back-to-back clock reads. A reported 0 ns means both reads fell on the same clock tick. Short events on this Mac often fall within a roughly 42 ns tick. Use block averages for throughput comparisons and report the timer limitation for single-quote results. Tiny differences between in-memory modes are sensitive to compiler optimisation, scheduling and clock noise.

`cpu_times.npz` contains the raw samples and `cpu_run.json` records the machine architecture, compiler, flags, run time and input hashes.
