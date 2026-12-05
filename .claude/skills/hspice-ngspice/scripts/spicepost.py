#!/usr/bin/env python3
"""HSPICE-compatible post-processing helpers for ngspice results.

Library use:
    import spicepost as sp
    plots = sp.read_raw("run.raw")          # ngspice/SPICE3 raw (binary or ascii)
    names, rows = sp.read_mt("deck.mt0")    # HSPICE or ngspice-generated .mt0/.ma0/.ms0
    sp.write_mt("deck.mt0", "* title", names, rows)

CLI:
    spicepost.py info    file.raw                  list plots and vectors
    spicepost.py raw2csv file.raw [-o out.csv]     dump every plot to CSV
    spicepost.py show    deck.mt0                  print a measure file as a table
    spicepost.py compare ref.mt0 test.mt0 [--rtol 0.01] [--atol 1e-15]
                                                   correlate two measure files
                                                   (e.g. real HSPICE vs ngspice);
                                                   exit code 1 if any value is off
"""
import argparse
import csv
import math
import re
import sys

import numpy as np

FAILED = None  # a failed measurement is stored as None and written as "failed"

# ---------------------------------------------------------------------------
# raw files
# ---------------------------------------------------------------------------


def read_raw(path):
    """Read a SPICE3/ngspice raw file holding one or more plots.

    Returns a list of dicts: title, plotname, flags, names, types, data
    (numpy array, shape (points, variables), complex for complex plots).
    """
    with open(path, "rb") as f:
        buf = f.read()
    plots = []
    pos = 0
    while pos < len(buf):
        # skip blank bytes between plots
        while pos < len(buf) and buf[pos:pos + 1] in (b"\n", b"\r", b" "):
            pos += 1
        if pos >= len(buf):
            break
        hdr = {}
        names, types = [], []
        nvars = npts = None
        while True:
            end = buf.index(b"\n", pos)
            line = buf[pos:end].decode("latin-1").rstrip("\r")
            pos = end + 1
            low = line.lower()
            if low.startswith("variables:"):
                for _ in range(nvars):
                    end = buf.index(b"\n", pos)
                    parts = buf[pos:end].decode("latin-1").split()
                    pos = end + 1
                    names.append(parts[1])
                    types.append(parts[2] if len(parts) > 2 else "")
                continue
            if low.startswith("binary:") or low.startswith("values:"):
                mode = "binary" if low.startswith("binary:") else "ascii"
                break
            if ":" in line:
                k, v = line.split(":", 1)
                hdr[k.strip().lower()] = v.strip()
                if k.strip().lower() == "no. variables":
                    nvars = int(v)
                elif k.strip().lower() == "no. points":
                    npts = int(v)
        is_complex = "complex" in hdr.get("flags", "").lower()
        if mode == "binary":
            n = npts * nvars * (2 if is_complex else 1)
            arr = np.frombuffer(buf, dtype="<f8", count=n, offset=pos)
            pos += n * 8
            if is_complex:
                arr = arr.reshape(npts, nvars, 2)
                data = arr[..., 0] + 1j * arr[..., 1]
            else:
                data = arr.reshape(npts, nvars).copy()
        else:
            data = np.zeros((npts, nvars), dtype=complex if is_complex else float)
            text = buf[pos:].decode("latin-1").split("\n")
            li = 0
            for p in range(npts):
                for v in range(nvars):
                    while not text[li].strip():
                        li += 1
                    tok = text[li].split()
                    tok = tok[1] if v == 0 and len(tok) > 1 else tok[0]
                    li += 1
                    if is_complex:
                        re_, im_ = tok.split(",")
                        data[p, v] = complex(float(re_), float(im_))
                    else:
                        data[p, v] = float(tok)
            pos += len("\n".join(text[:li]).encode("latin-1")) + 1
        plots.append(dict(title=hdr.get("title", ""), plotname=hdr.get("plotname", ""),
                          flags=hdr.get("flags", ""), names=names, types=types, data=data))
    return plots


def plot_kind(plotname):
    p = plotname.lower()
    for key, kind in (("transient", "tran"), ("ac ", "ac"), ("dc ", "dc"),
                      ("operating", "op"), ("noise", "noise")):
        if p.startswith(key.strip()) or key in p:
            return kind
    return p.split()[0] if p else "plot"


def hspice_columns(plot, ac_format="db"):
    """Turn a plot into (headers, 2-D float array) using HSPICE signal names.

    AC plots: for each complex vector v(x) produce vdb(x) and vp(x) in degrees
    (ac_format='db'), vr/vi ('ri'), or all four plus vm ('all').
    """
    names, data = plot["names"], plot["data"]
    if not np.iscomplexobj(data):
        return list(names), np.asarray(data, dtype=float)
    heads, cols = [names[0]], [data[:, 0].real]
    for i, n in enumerate(names[1:], start=1):
        z = data[:, i]
        m = re.match(r"^([vi])\((.*)\)$", n)
        pre, arg = (m.group(1), m.group(2)) if m else ("v", n)
        mag = np.abs(z)
        with np.errstate(divide="ignore"):
            db = 20 * np.log10(np.where(mag > 0, mag, np.nan))
        ph = np.degrees(np.angle(z))
        want = {"db": ["db", "p"], "ri": ["r", "i"], "all": ["m", "db", "p", "r", "i"]}[ac_format]
        for w in want:
            heads.append(f"{pre}{w}({arg})")
            cols.append({"m": mag, "db": db, "p": ph, "r": z.real, "i": z.imag}[w])
    return heads, np.column_stack(cols)


def write_csv(path, headers, data, lead=None):
    """lead: optional list of (name, value) columns prepended to every row."""
    lead = lead or []
    with open(path, "a", newline="") as f:
        w = csv.writer(f)
        if f.tell() == 0:
            w.writerow([n for n, _ in lead] + list(headers))
        for row in data:
            w.writerow([v for _, v in lead] + [f"{x:.9e}" for x in row])


# ---------------------------------------------------------------------------
# HSPICE measure files (.mt#, .ma#, .ms#)
# ---------------------------------------------------------------------------


def fmt_num(v, digits=4):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "failed"
    return f"{v: .{digits}e}"


def write_mt(path, title, names, rows, digits=4, version="ngspice hspice-compat"):
    """Write an HSPICE-style measure file. names must end with temper, alter#."""
    width = max(16, digits + 10)
    with open(path, "w") as f:
        f.write(f"$DATA1 SOURCE='HSPICE' VERSION='{version}' PARAM_COUNT=0\n")
        f.write(f".TITLE '{title.lstrip('*').strip()}'\n")
        f.write("".join(f"{n:<{width}}" for n in names).rstrip() + "\n")
        for r in rows:
            cells = []
            for n, v in zip(names, r):
                if n == "alter#":
                    cells.append(f"{int(v):>{width - 4}d}")
                else:
                    cells.append(f"{fmt_num(v, digits):<{width}}")
            f.write("".join(cells).rstrip() + "\n")


def _num(tok):
    if tok.lower() == "failed":
        return None
    return float(tok)


def read_mt(path):
    """Read an HSPICE (or this tool's) .mt#/.ma#/.ms# file -> (names, rows)."""
    toks = []
    with open(path) as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("$") or s.upper().startswith(".TITLE"):
                continue
            toks.extend(s.split())
    try:
        k = [t.lower() for t in toks].index("alter#")
    except ValueError:
        raise ValueError(f"{path}: no 'alter#' column; not an HSPICE measure file")
    names = toks[:k + 1]
    vals = toks[k + 1:]
    rows = [[_num(t) for t in vals[i:i + len(names)]]
            for i in range(0, len(vals) - len(names) + 1, len(names))]
    return names, rows


def compare_mt(ref, test, rtol=0.01, atol=1e-15):
    """Compare two measure files column by column (rows matched by order)."""
    n1, r1 = read_mt(ref)
    n2, r2 = read_mt(test)
    skip = {"temper", "alter#", "index"}
    common = [n for n in n1 if n in n2 and n.lower() not in skip]
    results = []
    for i, (a, b) in enumerate(zip(r1, r2)):
        for n in common:
            va, vb = a[n1.index(n)], b[n2.index(n)]
            if va is None or vb is None:
                ok = va is None and vb is None
                rel = None
            else:
                rel = abs(va - vb) / max(abs(va), 1e-300)
                ok = abs(va - vb) <= atol + rtol * abs(va)
            results.append(dict(row=i, name=n, ref=va, test=vb, rel=rel, ok=ok))
    missing = [n for n in n1 if n not in n2 and n.lower() not in skip]
    return results, missing, (len(r1), len(r2))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _cli():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("info"); s.add_argument("raw")
    s = sub.add_parser("raw2csv"); s.add_argument("raw"); s.add_argument("-o", "--out")
    s.add_argument("--ac-format", choices=["db", "ri", "all"], default="db")
    s = sub.add_parser("show"); s.add_argument("mt")
    s = sub.add_parser("compare"); s.add_argument("ref"); s.add_argument("test")
    s.add_argument("--rtol", type=float, default=0.01); s.add_argument("--atol", type=float, default=1e-15)
    a = ap.parse_args()

    if a.cmd == "info":
        for i, p in enumerate(read_raw(a.raw)):
            print(f"[{i}] {p['plotname']}  ({p['flags']}, {p['data'].shape[0]} points)")
            print("    " + ", ".join(p["names"]))
    elif a.cmd == "raw2csv":
        base = a.out[:-4] if a.out and a.out.endswith(".csv") else (a.out or a.raw.rsplit(".", 1)[0])
        for i, p in enumerate(read_raw(a.raw)):
            out = f"{base}.{plot_kind(p['plotname'])}{i}.csv"
            open(out, "w").close()
            h, d = hspice_columns(p, a.ac_format)
            write_csv(out, h, d)
            print(out)
    elif a.cmd == "show":
        names, rows = read_mt(a.mt)
        w = max(12, *(len(n) + 2 for n in names))
        print("".join(f"{n:>{w}}" for n in names))
        for r in rows:
            print("".join(f"{fmt_num(v, 4) if n != 'alter#' else int(v):>{w}}" for n, v in zip(names, r)))
    elif a.cmd == "compare":
        res, missing, (nr1, nr2) = compare_mt(a.ref, a.test, a.rtol, a.atol)
        bad = 0
        print(f"{'row':>3} {'measure':<20} {'ref':>13} {'test':>13} {'rel.err':>10}  status")
        for r in res:
            bad += not r["ok"]
            rel = "-" if r["rel"] is None else f"{r['rel']:.2%}"
            print(f"{r['row']:>3} {r['name']:<20} {fmt_num(r['ref']):>13} {fmt_num(r['test']):>13} {rel:>10}  "
                  f"{'ok' if r['ok'] else 'MISMATCH'}")
        if missing:
            print("missing in test:", ", ".join(missing))
        if nr1 != nr2:
            print(f"row count differs: ref {nr1}, test {nr2}")
        print(f"\n{len(res) - bad}/{len(res)} values within rtol={a.rtol}")
        sys.exit(1 if bad or missing or nr1 != nr2 else 0)


if __name__ == "__main__":
    _cli()
