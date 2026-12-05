#!/usr/bin/env python3
"""Simulation speed: BSIM4 (built-in C) vs BSIM4 (OSDI) vs BSIM-CMG (OSDI, FinFET and GAA).

Two questions:
  1. Does loading a model through OSDI cost speed?  -> same BSIM4 4.8 card, built-in vs OSDI
  2. How much slower is BSIM-CMG than BSIM4?         -> PTM-MG 7nm FinFET / GT3 3nm GAA vs PTM 45nm

Benchmarks (each repeated, median reported, single thread: OMP_NUM_THREADS=1):
  ro21, ro101 : inverter ring oscillator transient, 20 periods after a 5-period start-up
  dc          : 50 parallel NMOS, Vg sweep 0..VDD with 2001 points (pure model evaluation)

Main metric: matrix load time / (Newton iterations x devices) = time per device evaluation.
It is what the model costs. Time per simulated period is what the user waits.

    python3 bench.py [--ngspice /opt/ngspice47/bin/ngspice] [--repeats 3] [--quick]
Needs ngspice >= 39 built with --enable-osdi and openvaf-r on PATH (or --openvaf).
"""
import argparse
import csv
import os
import re
import shutil
import statistics
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
BUILD = os.path.join(HERE, "build")
RESULTS = os.path.join(HERE, "results")
VA_MODELS = "https://github.com/dwarning/VA-Models"
VA_MODELS_REV = "bae7b09f6c423cad8564a220151d894619e30d1b"  # pinned; holds bsim4.va (BSIM4.8.3)


# ---------------------------------------------------------------------------
# models
# ---------------------------------------------------------------------------

def ptm45_cards():
    """PTM 45nm HP cards from pdk/ptm45 as (builtin, osdi) .model text, both version 4.8."""
    src = open(os.path.join(ROOT, "pdk", "ptm45", "ptm45.lib")).read()
    hp = src.split(".lib hp")[1].split(".endl")[0]
    builtin, osdi = [], []
    for name, typ, body in re.findall(r"\.model\s+(\w+)\s+(\w+)\s+level\s*=\s*\d+(.*?)(?=\.model|\Z)", hp, re.S):
        body = re.sub(r"^\s*\*.*$", "", body, flags=re.M)
        body = re.sub(r"^\s*\+", "", body, flags=re.M)  # continuation marks only, keep e+018
        p = dict((k.lower(), v) for k, v in re.findall(r"(\w+)\s*=\s*([-+0-9.eE]+)", body))
        p.pop("version", None)
        ps = " ".join(f"{k}={v}" for k, v in p.items())
        builtin.append(f".model {name} {typ} level=54 version=4.8 {ps}")
        osdi.append(f".model {name} bsim4va type={1 if typ == 'nmos' else -1} version=4.8 {ps}")
    return "\n".join(builtin), "\n".join(osdi)


def cases(osdi_dir):
    b4, b4va = ptm45_cards()
    return [
        dict(key="bsim4_builtin", label="BSIM4 4.8 built-in (C)", tech="PTM 45nm HP", vdd=1.0,
             models=b4, osdi=None,
             dev=lambda n, d, g, s, b, t: f"M{n} {d} {g} {s} {b} {t} W={'180n' if t == 'pch' else '90n'} L=45n"),
        dict(key="bsim4_osdi", label="BSIM4 4.8 OSDI", tech="PTM 45nm HP", vdd=1.0,
             models=b4va, osdi=os.path.join(osdi_dir, "bsim4.osdi"),
             dev=lambda n, d, g, s, b, t: f"N{n} {d} {g} {s} {b} {t} W={'180n' if t == 'pch' else '90n'} L=45n"),
        dict(key="bsimcmg_finfet", label="BSIM-CMG 111.0 OSDI", tech="PTM-MG 7nm FinFET HP", vdd=0.7,
             models=f'.lib "{os.path.join(ROOT, "pdk", "ptm", "ptmmg.lib")}" f7hp',
             osdi=os.path.join(osdi_dir, "bsimcmg111.osdi"),
             dev=lambda n, d, g, s, b, t: f"N{n} {d} {g} {s} {b} {t} L=11n NFIN=1"),
        dict(key="bsimcmg_gaa", label="BSIM-CMG 111.2.1 OSDI", tech="GT3 3nm GAA LVT", vdd=0.7,
             models=f'.lib "{os.path.join(ROOT, "pdk", "gaa", "gaa.lib")}" g3lvt',
             osdi=os.path.join(osdi_dir, "bsimcmg112.osdi"),
             dev=lambda n, d, g, s, b, t: f"N{n} {d} {g} {s} {b} {t} L=15n WGAA=21n"),
    ]


def build_osdi(openvaf):
    """Compile the three Verilog-A models (cached in build/)."""
    os.makedirs(BUILD, exist_ok=True)
    vam = os.path.join(BUILD, "VA-Models")
    if not os.path.isdir(vam):
        subprocess.run(["git", "clone", "-q", VA_MODELS, vam], check=True)
        subprocess.run(["git", "-C", vam, "checkout", "-q", VA_MODELS_REV], check=True)
    srcs = {"bsim4": os.path.join(vam, "code", "bsim4", "vacode", "bsim4.va"),
            "bsimcmg111": os.path.join(ROOT, "pdk", "ptm", "osdi", "bsimcmg", "bsimcmg.va"),
            "bsimcmg112": os.path.join(ROOT, "pdk", "gaa", "osdi", "bsimcmg-111.2.1", "bsimcmg.va")}
    for name, va in srcs.items():
        out = os.path.join(BUILD, f"{name}.osdi")
        if not os.path.exists(out):
            print(f"compiling {name} ...", flush=True)
            subprocess.run([openvaf, va, "-o", out], check=True, capture_output=True)
    return BUILD


# ---------------------------------------------------------------------------
# netlists
# ---------------------------------------------------------------------------

def control(c, analysis, meas=()):
    pre = [f"pre_osdi {c['osdi']}"] if c["osdi"] else []
    return [".control", *pre, analysis, *meas, "rusage all", ".endc", ".end"]


def ro_netlist(c, n, tstep, tstop):
    v = c["vdd"]
    lines = [f"* {c['key']} ring oscillator {n}", c["models"], f"vdd vdd 0 {v}"]
    ic = []
    for i in range(n):
        a, b = f"n{i}", f"n{(i + 1) % n}"
        lines.append(c["dev"](f"p{i}", b, a, "vdd", "vdd", "pch"))
        lines.append(c["dev"](f"n{i}", b, a, "0", "0", "nch"))
        ic.append(f"v({a})={0 if i % 2 else v}")
    lines.append(".ic " + " ".join(ic))
    meas = [f"meas tran per5 trig v(n0) val={v / 2} rise=3 targ v(n0) val={v / 2} rise=8"]
    return "\n".join(lines + control(c, f"tran {tstep:.4g} {tstop:.4g} uic", meas)) + "\n", 2 * n


def dc_netlist(c, ndev=50, points=2001):
    v = c["vdd"]
    lines = [f"* {c['key']} dc sweep", c["models"], f"vd d 0 {v}", "vg g 0 0"]
    lines += [c["dev"](f"x{i}", "d", "g", "0", "0", "nch") for i in range(ndev)]
    return "\n".join(lines + control(c, f"dc vg 0 {v} {v / (points - 1):.6g}")) + "\n", ndev


# ---------------------------------------------------------------------------
# running
# ---------------------------------------------------------------------------
KEYS = {"Total iterations": "iters", "Transient timepoints": "points",
        "Total analysis time (seconds)": "t_total", "Matrix load time": "t_load",
        "Matrix factor time": "t_factor", "Matrix solve time": "t_solve"}


def run(ngspice, text, tag):
    path = os.path.join(BUILD, f"{tag}.sp")
    with open(path, "w") as f:
        f.write(text)
    env = dict(os.environ, OMP_NUM_THREADS="1")
    p = subprocess.run([ngspice, "-b", path], cwd=BUILD, capture_output=True, text=True, env=env, timeout=3600)
    out = p.stdout + p.stderr
    r = {}
    for line in out.splitlines():
        k, _, v = line.partition("=")
        k = k.strip()
        if k in KEYS:
            try:
                r[KEYS[k]] = float(v.split()[0])
            except (ValueError, IndexError):
                pass
        m = re.match(r"^per5\s*=\s*([-+0-9.eE]+)", line.strip())
        if m:
            r["period"] = float(m.group(1)) / 5
    if "t_load" not in r:
        err = [l for l in out.splitlines() if re.search(r"error|fatal", l, re.I)][:5]
        raise RuntimeError(f"{tag}: ngspice failed: " + " | ".join(err))
    return r


def median_run(ngspice, text, tag, repeats):
    runs = [run(ngspice, text, tag) for _ in range(repeats)]
    out = {k: statistics.median(r[k] for r in runs if k in r) for k in runs[0]}
    out["t_total_spread"] = (max(r["t_total"] for r in runs) - min(r["t_total"] for r in runs)) / out["t_total"]
    return out


def scaling(ngspice, cs, repeats, sizes=(10, 50, 200, 800)):
    """Load time per Newton iteration vs device count -> per-device cost + fixed per-iteration cost.

    The ring-oscillator 'us / device eval' mixes both; for small circuits the fixed part dominates.
    """
    rows = []
    for c in cs:
        xs, ys = [], []
        for nd in sizes:
            text, _ = dc_netlist(c, ndev=nd, points=501)
            runs = [run(ngspice, text, f"{c['key']}_scal{nd}") for _ in range(repeats)]
            xs.append(nd)
            ys.append(min(r["t_load"] / r["iters"] for r in runs) * 1e6)  # best of n: least noise
        n = len(xs)
        mx, my = sum(xs) / n, sum(ys) / n
        b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
        rows.append(dict(case=c["key"], model=c["label"], tech=c["tech"], us_per_device=b,
                         us_fixed_per_iter=my - b * mx, **{f"us_per_iter_{x}": y for x, y in zip(xs, ys)}))
        print(f"{c['key']:<16} scaling  {b:.2f} us/device  fixed {my - b * mx:.1f} us/iter", flush=True)
    base = rows[0]["us_per_device"]
    md = ["# Per-device model cost (DC sweep, 10/50/200/800 parallel NMOS, linear fit)", "",
          "| model | technology | µs / device / iteration | × BSIM4 built-in | fixed µs / iteration | "
          + " | ".join(f"µs/iter @{x}" for x in sizes) + " |",
          "|---|---|---|---|---|" + "---|" * len(sizes)]
    for r in rows:
        md.append(f"| {r['model']} | {r['tech']} | {r['us_per_device']:.2f} | {r['us_per_device'] / base:.1f} | "
                  f"{r['us_fixed_per_iter']:.0f} | " + " | ".join(f"{r[f'us_per_iter_{x}']:.0f}" for x in sizes) + " |")
    with open(os.path.join(RESULTS, "scaling.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    open(os.path.join(RESULTS, "scaling.md"), "w").write("\n".join(md) + "\n")
    print("\n".join(md))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ngspice", default=os.environ.get("NGSPICE", "/opt/ngspice47/bin/ngspice"))
    ap.add_argument("--openvaf", default=shutil.which("openvaf-r") or "openvaf-r")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--quick", action="store_true", help="1 repeat, ro21 + dc only")
    ap.add_argument("--only", choices=["scaling", "circuits"], help="run one part only")
    a = ap.parse_args()
    if a.quick:
        a.repeats = 1
    osdi_dir = build_osdi(a.openvaf)
    os.makedirs(RESULTS, exist_ok=True)
    ver = subprocess.run([a.ngspice, "-v"], capture_output=True, text=True).stdout
    ver = re.search(r"ngspice-\S+", ver).group(0) if "ngspice-" in ver else "ngspice"
    if a.only != "circuits":
        scaling(a.ngspice, cases(osdi_dir), a.repeats)
        if a.only == "scaling":
            return 0
    rows = []
    for c in cases(osdi_dir):
        # dc: model cost without time-step control in the way
        r = median_run(a.ngspice, dc_netlist(c)[0], f"{c['key']}_dc", a.repeats)
        nd = dc_netlist(c)[1]
        rows.append(dict(case=c["key"], model=c["label"], tech=c["tech"], bench="dc", devices=nd,
                         us_per_eval=r["t_load"] / (r["iters"] * nd) * 1e6, **r))
        print(f"{c['key']:<16} dc     {rows[-1]['us_per_eval']:.2f} us/eval  total {r['t_total']:.2f}s", flush=True)
        # period from a short 21-stage run, then 20 periods per ring
        t21, tstop = None, 0.3e-9
        while t21 is None and tstop < 50e-9:  # grow the probe until 8 rising edges are seen
            probe = run(a.ngspice, ro_netlist(c, 21, tstop / 1500, tstop)[0], f"{c['key']}_probe")
            t21, tstop = probe.get("period"), tstop * 4
        if t21 is None:
            raise RuntimeError(f"{c['key']}: ring oscillator does not oscillate")
        for n in ([21] if a.quick else [21, 101]):
            tn = t21 * n / 21
            text, nd = ro_netlist(c, n, tn / 100, 25 * tn)
            r = median_run(a.ngspice, text, f"{c['key']}_ro{n}", a.repeats)
            sim_periods = 25 * tn / r.get("period", tn)
            rows.append(dict(case=c["key"], model=c["label"], tech=c["tech"], bench=f"ro{n}", devices=nd,
                             us_per_eval=r["t_load"] / (r["iters"] * nd) * 1e6,
                             ms_per_period=r["t_total"] / sim_periods * 1e3,
                             points_per_period=r["points"] / sim_periods,
                             iters_per_point=r["iters"] / r["points"], freq_ghz=1e-9 / r["period"], **r))
            print(f"{c['key']:<16} ro{n:<4} {rows[-1]['us_per_eval']:.2f} us/eval  "
                  f"{rows[-1]['ms_per_period']:.1f} ms/period  total {r['t_total']:.2f}s", flush=True)

    fields = ["case", "model", "tech", "bench", "devices", "us_per_eval", "ms_per_period", "points_per_period",
              "iters_per_point", "freq_ghz", "t_total", "t_load", "t_factor", "t_solve", "iters", "points",
              "period", "t_total_spread"]
    with open(os.path.join(RESULTS, "results.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    base = {r["bench"]: r for r in rows if r["case"] == "bsim4_builtin"}
    md = [f"# Model speed ({ver}, single thread, median of {a.repeats})", "",
          "| model | technology | bench | devices | µs / device eval | × BSIM4 built-in | load share | "
          "ms / period | points / period | iters / point | total [s] |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        x = r["us_per_eval"] / base[r["bench"]]["us_per_eval"]
        md.append(f"| {r['model']} | {r['tech']} | {r['bench']} | {r['devices']} | {r['us_per_eval']:.2f} | "
                  f"{x:.2f} | {r['t_load'] / r['t_total']:.0%} | "
                  f"{r.get('ms_per_period', float('nan')):.1f} | {r.get('points_per_period', float('nan')):.0f} | "
                  f"{r.get('iters_per_point', float('nan')):.2f} | {r['t_total']:.2f} |")
    md += ["", f"CPU: {cpu_name()}"]
    open(os.path.join(RESULTS, "results.md"), "w").write("\n".join(md) + "\n")
    print("\n".join(md))


def cpu_name():
    try:
        for line in open("/proc/cpuinfo"):
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip() + f" ({os.cpu_count()} threads)"
    except OSError:
        pass
    return "unknown"


if __name__ == "__main__":
    sys.exit(main())
