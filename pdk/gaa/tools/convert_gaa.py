#!/usr/bin/env python3
"""Convert open GAA nanosheet / CFET BSIM-CMG cards (HSPICE level=72, version 111.2.1, GEOMOD=5)
to ngspice OSDI libraries (model type bsimcmg_va, the Verilog-A module name).

Sources
  GT3 3nm GAAFET PDK (BSD-3, vendored in models/gt3)        -> gaa.lib   sections g3rvt, g3lvt
  MATRIX-A5 CFET PDK (academic/non-commercial licence, not  -> cfet.lib  sections a5svt, a5lvt, a5ulvt
  vendored; fetched by tools/fetch_matrix.sh into models/matrix_a5)

Models are renamed to nch / pch. Parameters that BSIM-CMG 111.2.1 does not define (e.g. HSPICE
binning limits lmin/lmax, level, version) are dropped and listed in each library header.

Usage (from pdk/gaa):  python3 tools/convert_gaa.py
"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
VA_PARAMS = os.path.join(ROOT, "osdi", "bsimcmg-111.2.1", "bsimcmg_parameters.include")

# library -> (header, [(section, file, nmos model name, pmos model name, vdd, L, WGAA)])
LIBS = {
    "gaa.lib": ("GT3 3nm GAA nanosheet FET (Georgia Tech, BSD-3; models/gt3/LICENSE)", [
        ("g3rvt", "gt3/gt3_rvt.mod", "nmos_rvt", "pmos_rvt", 0.7, 15, 21),
        ("g3lvt", "gt3/gt3_lvt.mod", "nmos_lvt", "pmos_lvt", 0.7, 15, 21)]),
    "cfet.lib": ("MATRIX-A5 2-tier CFET (Georgia Tech, academic/non-commercial licence; "
                 "models/matrix_a5/LICENSE)", [
        ("a5svt", "matrix_a5/GT_A5_TT.inc", "nmos_svt", "pmos_svt", 0.7, 12, 11),
        ("a5lvt", "matrix_a5/GT_A5_TT.inc", "nmos_lvt", "pmos_lvt", 0.7, 12, 11),
        ("a5ulvt", "matrix_a5/GT_A5_TT.inc", "nmos_ulvt", "pmos_ulvt", 0.7, 12, 11)]),
}


def va_params():
    txt = open(VA_PARAMS).read()
    return {m.upper() for m in re.findall(r"`[MBI]P[RI][a-z]{2}\((\w+),", txt)}


def read_models(path):
    """{model name: [(PARAM, value), ...]} from an HSPICE file with one or more .model cards."""
    models, cur = {}, None
    for line in open(path):
        s = line.strip()
        if not s or s.startswith("*") or s.startswith("$"):
            continue
        s = s.split("$")[0]
        low = s.lower()
        if low.startswith(".model"):
            parts = s.split()
            cur = models.setdefault(parts[1], [])
            s = " ".join(parts[3:])
        elif low.startswith("."):
            cur = None if not low.startswith(".param") else cur
            continue
        elif not s.startswith("+") or cur is None:
            continue
        for name, val in re.findall(r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([-+0-9.eE]+)", s.lstrip("+")):
            cur.append((name.upper(), val))
    return models


def main():
    allowed = va_params()
    for lib, (title, secs) in LIBS.items():
        out, dropped, missing = [], {}, []
        for sec, f, nm, pm, vdd, l, w in secs:
            path = os.path.join(ROOT, "models", f)
            if not os.path.exists(path):
                missing.append(path)
                continue
            models = read_models(path)
            out += ["", f".lib {sec}", f"* {os.path.basename(f)}: {nm}/{pm}; nominal VDD = {vdd} V; "
                    f"standard-cell devices: L={l}n WGAA={w}n"]
            for src, name, typ in ((nm, "nch", 1), (pm, "pch", -1)):
                keep, seen = [], set()
                for k, v in models[src]:
                    if k in ("TYPE", "LEVEL", "DEVTYPE") or k in seen:
                        continue
                    if k not in allowed:
                        dropped.setdefault(k, set()).add(src)
                        continue
                    seen.add(k)
                    keep.append(f"{k.lower()}={v}")
                out.append(f".model {name} bsimcmg_va type={typ}")
                for i in range(0, len(keep), 6):
                    out.append("+ " + " ".join(keep[i:i + 6]))
            out.append(f".endl {sec}")
        if missing:
            print(f"skip {lib}: missing {', '.join(missing)}")
            continue
        head = [f"* {title}",
                "* Converted by tools/convert_gaa.py for ngspice + OSDI (BSIM-CMG 111.2.1, osdi/bsimcmg-111.2.1)",
                "* Load the model first:   .control / pre_osdi <path>/osdi/bsimcmg112.osdi / .endc",
                f"* Sections: {' '.join(s[0] for s in secs)}   devices: N1 d g s b nch L=.. WGAA=..",
                "* Parameters dropped (not in BSIM-CMG 111.2.1):"]
        head += [f"*   {k.lower()}" for k in sorted(dropped)] or ["*   (none)"]
        open(os.path.join(ROOT, lib), "w").write("\n".join(head + out) + "\n")
        print(f"wrote {lib}; dropped: {', '.join(sorted(k.lower() for k in dropped)) or 'none'}")


if __name__ == "__main__":
    main()
