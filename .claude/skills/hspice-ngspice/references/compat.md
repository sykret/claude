# HSPICE → ngspice compatibility notes

Read this when a run fails, a measurement says `failed`, results differ from a
real HSPICE run, or the deck uses an HSPICE feature not listed in SKILL.md.

## Handled automatically by `hspice_run.py`

| HSPICE behaviour | What ngspice does by itself | What the runner does |
|---|---|---|
| Default TEMP / TNOM = 25 °C | 27 °C | adds `.options tnom=25` and `.temp 25` (unless the deck sets them) |
| `.temp 0 25 85` (list) | uses 27 °C, ignores the list | one run per temperature; `temper` column in .mt# |
| `.tran ... sweep p ...`, `.ac ... sweep`, `.dc ... sweep` (lin/dec/oct/poi/start-stop-incr) | not supported | one run per value, swept parameter is the first .mt# column |
| `.alter` blocks (cumulative) | not supported | one deck per alter; files `.mt0`, `.mt1`, ... ; `alter#` column |
| `r1 a b rval` (bare param as value) | "can't find model rval" | rewritten to `'rval'` |
| `.meas` with `-b -r` batch run | measurements skipped | measures replayed as `meas` commands in a `.control` block |
| AC `v(x)` in `.meas` = magnitude | real part | rewritten to `mag(v(x))` |
| `vp()` / `ip()` in degrees | `ph()` in radians | `180/pi*ph(...)` |
| `im() idb() ir() ii()` of currents | no such vectors | built from `i(vsrc)` with mag/db/real/imag |
| `i(r1)`, `i(m1)`, `i(q1)` element currents | not saved | mapped to `@r1[i]`, `@m1[id]`, `@q1[ic]` and `.save`d (tran/dc only; ngspice has no AC element currents for R/C) |
| `val='vdd/2'`, `at=tdel` (param expressions inside .meas) | control-mode `meas` cannot see `.param` | evaluated to numbers per run (after sweep/alter overrides) |
| `.meas ... param='a/b'` | partial | evaluated in Python from earlier measures + params |
| `par('expr')` in .meas | not supported | becomes `let hsxN = expr` vector |
| `integral`, `derivative` keywords | `integ`, `deriv` | renamed |
| `goal= minval= weight=` (optimizer) | error | removed |
| `.noise out src inter` uses the `.ac` sweep | needs the sweep inline | `.ac` sweep copied into `.noise` |
| `.include` / `.lib` relative paths | relative to cwd | made absolute (decks run in `<prefix>.runs/`) |
| `.probe .print .plot .graph .protect .unprotect` | warnings / different meaning | dropped |
| level=49 / level=54 MOS models | mapped to BSIM3 (8) / BSIM4 (14) in hs mode | nothing needed |

## Not supported (the runner warns or ngspice errors)

- **Encrypted models / `.prot` encrypted blocks** — impossible without HSPICE. Ask for an unencrypted model card.
- `.data` blocks, `sweep data=`, `monte=`, `optimize=` — use `sweep p poi n ...` or `.alter`, or loop in Python over `hspice_run.py` runs.
- `.ac poi` — convert to `lin`/`dec`.
- Currents through subcircuit-internal elements (`i(x1.mn)`) — add a 0 V source in series and measure `i(vsense)`.
- BSIM-CMG (level=72), HSPICE-only models (level=1 "HSPICE MOS9" etc.) — ngspice needs OSDI/OpenVAF-compiled Verilog-A for CMG.
- `.option` values ngspice does not know produce warnings only; check `ngspice_warnings` in `summary.json` if accuracy matters (e.g. `runlvl`, `accurate` have no direct equivalent; use `.options reltol=1e-4` etc. instead).
- Output `.tr0/.ac0/.sw0` binary waveform files are **not** written; CSV + the ngspice `.raw` are provided instead. Tools that need `.tr0` (Custom WaveView) can open SPICE3 raw in most versions, or use the CSV.

## Numerical differences to expect

- `.meas when/trig/targ` interpolate linearly between saved points, as in HSPICE. Coarse `.ac` (≤ 10 pts/dec) or a large `.tran` step gives errors of a few %. Before blaming the simulator, make the grid finer.
- Timestep control differs: give `.tran` a small enough tstep, or add `.options reltol=1e-4`, when you correlate with HSPICE.
- Correlate with `spicepost.py compare ref.mt0 test.mt0 --rtol 0.02`. Rows are matched by order, so both runs need the same sweep, temperature and alter order. The runner varies temperature in the outer loop and the sweep in the inner loop.

## ngspice run artefacts (debugging)

`<prefix>.runs/a<alter>_p<point>/` holds `deck.sp` (the generated ngspice deck), `.spiceinit`, `run.log` and `run.raw`. Open `run.log` first. A measure line that follows an `@@M name` marker without a number means that measure failed, and the reason is the `Error:` line just above.
