---
name: hspice-ngspice
description: Simulate HSPICE netlists with open-source ngspice and get HSPICE-style results (.mt0/.ma0/.ms0 measure files, .lis listing, waveform CSV) that existing HSPICE post-processing scripts can read. Handles .meas, .alter, .temp lists, parameter sweeps, AC phase/magnitude conventions and the TNOM/TEMP=25 default. Also correlates ngspice results with real HSPICE .mt0 files. Use this whenever the user wants to run a .sp/.cir/.spi SPICE deck, mentions HSPICE, ngspice, .meas, .mt0, .lis, corner/temperature/parameter sweeps, analog circuit simulation, or wants to simulate without an HSPICE license, migrate from HSPICE, or check that ngspice matches HSPICE, even if they don't name ngspice.
---

# HSPICE-compatible simulation with ngspice

The pipeline: an HSPICE deck goes into `scripts/hspice_run.py`, which writes one ngspice deck per run point (HSPICE mode, `ngbehavior=hsa`). The results come out as HSPICE-format files. Use the script rather than calling ngspice directly, because a plain `ngspice -b` run silently differs from HSPICE in several places:
- With `-b -r`, ngspice skips `.meas`.
- `.temp` lists are ignored, and the default temperature is 27 °C instead of 25 °C.
- In AC analysis, `v(x)` is the real part rather than the magnitude, and `vp()` is in radians.
- `.alter` and `sweep` are not supported.

The script fixes all of these. Full list: `references/compat.md`.

All paths below are relative to this skill's directory. Call the scripts by their absolute path.

## 1. Make sure ngspice is installed

```bash
command -v ngspice || bash scripts/install_ngspice.sh
```
Version 36 or newer is needed (the script checks). numpy is the only Python dependency.

## 2. Run the deck

```bash
python3 scripts/hspice_run.py path/to/deck.sp            # outputs in ./deck_sim/deck.*
python3 scripts/hspice_run.py deck.sp -o results/deck -j 8   # HSPICE-like -o prefix, 8 parallel runs
```
Options: `--ac-format db|ri|all` (AC CSV columns), `--no-csv` (skip waveforms for big transients), `--digits N` (measure precision), `--timeout S`.

Run point = alter × temperature × sweep value. Each one is a separate ngspice process, run in parallel. Exit code 0 means OK, 1 means at least one run had a simulator error, 2 means bad input.

## 3. Read the results

| File | Content |
|---|---|
| `<prefix>.mt<k>` / `.ma<k>` / `.ms<k>` | tran / ac / dc measures in HSPICE measure-file format. `k` = alter# − 1. Columns: [sweep param] measures… `temper` `alter#`. Failed measures are written `failed`, as in HSPICE. |
| `<prefix>.lis` | HSPICE-style listing: one block per run with `name= value targ= trig=` lines, errors and warnings |
| `<prefix>.tr<k>.csv`, `.ac<k>.csv`, `.sw<k>.csv`, `.op<k>.csv`, `.noise<k>.csv`, `.noisetot<k>.csv` | waveforms with HSPICE names (`v(out)`, `i(v1)`; AC as `vdb(x)`/`vp(x)` in degrees). The leading `temper`/sweep columns appear when there are several run points. |
| `<prefix>.summary.json` | all measures per run, errors, warnings and file list. Read this first when you need the numbers. |
| `<prefix>.runs/a<k>_p<i>/` | generated `deck.sp`, `run.log`, `run.raw`, for debugging |

To read the files in Python, import `scripts/spicepost.py`:
- `read_mt(path)` returns `(names, rows)`. It reads both real HSPICE files and these.
- `read_raw(path)` returns a list of plots, each with `names` and a numpy `data` array.
- `hspice_columns(plot)` converts a plot to HSPICE signal names.

CLI equivalents: `spicepost.py show deck.mt0`, `spicepost.py info run.raw`, `spicepost.py raw2csv run.raw`.

## 4. Correlate with real HSPICE (when the user has HSPICE results)

```bash
python3 scripts/spicepost.py compare hspice_out/deck.mt0 deck_sim/deck.mt0 --rtol 0.02
```
Rows are matched by order. Exit code 1 means a mismatch. Before reporting a mismatch as a simulator difference, rule out the grid: refine the `.ac` points per decade or the `.tran` step, because `.meas` interpolation error is the usual cause (see compat.md, "Numerical differences").

## How to report back

Report:
- status (OK or ERROR)
- the key measures as a short table, with units (s, Hz, dB, degrees, A)
- every `failed` measure, with a likely reason. For example: "trig/targ level never crossed within tstop. Extend `.tran` or check the levels."
- the warnings that matter (the runner's own warnings and ngspice "Error" lines)
- the output file paths

When a run fails:
1. Open `<prefix>.runs/.../run.log`.
2. Look at the first `Error` line. ngspice prints the offending card under it.
3. Fix the deck if the cause is a netlist error (duplicate element names, a missing model, an unencrypted include that cannot be found).
4. Fix the runner if the cause is a translation gap, and mention it to the user.

## Limits to tell the user up front when they apply

- Encrypted HSPICE models cannot be simulated.
- `.data` sweeps, `monte=`, `optimize=` and `.ac poi` are not supported. Suggest `sweep p poi n v1 v2…` or `.alter`.
- No binary `.tr0` output: CSV and SPICE3 `.raw` instead.
- Element currents inside subcircuits need a 0 V sense source.

## Example

`assets/examples/rc_hspice.sp` covers a bare-parameter value, `sweep rval poi`, `.temp 25 85`, `.alter`, tran measures (`trig/targ`, `max i(r1)`, `param=`) and AC measures (`when vdb`, `vp`, AC `v()`). It produces 8 runs, `.mt0/.mt1/.ma0/.ma1` and CSVs. Use it as a smoke test after changing the scripts:
```bash
python3 scripts/hspice_run.py assets/examples/rc_hspice.sp -o /tmp/rc/rc && python3 scripts/spicepost.py show /tmp/rc/rc.mt0
```
