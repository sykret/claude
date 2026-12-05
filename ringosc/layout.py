#!/usr/bin/env python3
"""Parametric ring-oscillator layout (lambda rules) + simple parasitic extraction.

Every node is drawn with the same simplified SCMOS-style lambda rules (lambda = L/2), so
the layouts are geometrically identical in lambda units and differ only in absolute scale.
Each drawn shape is tagged with its net; extraction turns the tagged M1/M2/poly shapes,
contacts and vias into an R and C per net using the node's interconnect technology
(interconnect.py formulas with node-specific aspect ratio, k and effective resistivity).

Main rules used (lambda):
  poly width 2, poly-poly space 3, poly extension past active 2
  active-active space 3 (4 between cells), contact 2x2, contact-gate 2, active/poly/M1 surround 1
  M1/M2 width 3, space 3, via1 2x2, n-well surround of p-active 6
Simplifications: NMOS W = 4 lambda (= 2L), PMOS W = 8 lambda; one contact on the NMOS and two
on the PMOS diffusion; contacts and vias may be stacked; the enable input is ideal (not extracted).

Usage: python3 layout.py   -> results_nodes/layout/*.gds, *.png, extraction table
"""
import math
import os
from dataclasses import dataclass, field

from interconnect import Layer

HERE = os.path.dirname(os.path.abspath(__file__))

# GDS layer numbers and drawing colours
LAYERS = {  # name: (gds layer, colour, alpha, z-order)
    "nwell":   (1, "#c9e7c3", 0.55, 0),
    "active":  (2, "#3c9a3c", 0.75, 1),
    "nplus":   (3, "#f2d7a6", 0.25, 2),
    "pplus":   (4, "#e8b9d3", 0.25, 2),
    "poly":    (5, "#d62728", 0.80, 3),
    "contact": (6, "#111111", 1.00, 6),
    "metal1":  (7, "#1f77b4", 0.55, 4),
    "via1":    (8, "#555555", 1.00, 7),
    "metal2":  (9, "#ff9f1c", 0.55, 5),
    "fin":     (10, "#6b4f1d", 0.85, 2),
    "sheet":   (11, "#8c564b", 0.60, 2),   # GAA nanosheet stack (top view)
    "bpr":     (12, "#9e9e9e", 0.45, 0),   # backside power rail (CFET, not extracted)
}


@dataclass
class Tech:
    """Process node: device section(s) and interconnect stack assumptions."""
    node: int                 # nm, drawn gate length
    corners: dict             # {"hp": (ngspice section, vdd), ...}
    ar: float                 # metal aspect ratio T/W
    k: float                  # effective dielectric constant
    rho: float                # effective Cu resistivity incl. size effect/barrier [ohm m]
    finfet: bool = False
    lg: float = 0.0           # FinFET gate length [nm] (card L)
    mpitch: float = 0.0       # FinFET M1 pitch [nm]; lambda = mpitch/6
    fpitch: float = 0.0       # fin pitch [nm] (card FPITCH)
    tfin: float = 0.0         # fin width [nm]
    nfin: tuple = (1, 1)      # fins per NMOS / PMOS (p-fin ~0.9x n-fin current -> balanced)
    kind: str = ""            # "" (bulk / FinFET from flags) | "gaa" | "cfet"
    lamxy: tuple = ()         # (lambda_x, lambda_y) [nm]: anisotropic scale fitted to real cells
    mgeo: tuple = ()          # real local-metal (W, S, T) [nm] from the PDK ITF
    wgaa: float = 0.0         # nanosheet width [nm] (instance WGAA)
    lib: str = ""             # model library file (pdk/gaa/*.lib) for GAA / CFET

    @property
    def family(self):
        return self.kind or ("finfet" if self.finfet else "bulk")

    @property
    def lam(self):            # lambda [m] (x scale)
        if self.lamxy:
            return self.lamxy[0] * 1e-9
        if self.finfet:
            return self.mpitch * 1e-9 / 6
        return self.node * 1e-9 / 2

    @property
    def lamy(self):           # lambda [m] (y scale)
        return self.lamxy[1] * 1e-9 if self.lamxy else self.lam

    @property
    def L(self):              # simulated gate length [m]
        return (self.lg if self.finfet else self.node) * 1e-9

    @property
    def label(self):
        return {"gaa": f"{self.node:g}nm GAA", "cfet": "A5 CFET"}.get(
            self.kind, f"{self.node}nm" + (" FinFET" if self.finfet else ""))

    @property
    def tag(self):            # file-name tag
        return {"gaa": "3nm_gaa", "cfet": "a5_cfet"}.get(
            self.kind, f"{self.node}nm" + ("_finfet" if self.finfet else ""))

    def metal(self, name="M1"):
        if self.mgeo:
            w, sp, t = (v * 1e-9 for v in self.mgeo)
            return Layer(name, w, sp, t, t, self.k, self.rho)
        w = 3 * self.lam
        return Layer(name, w, w, self.ar * w, self.ar * w, self.k, self.rho)

    def poly(self):
        # silicided poly over STI: 8 ohm/sq, thickness ~ 2 lambda, 6 lambda above substrate
        w, t = 2 * self.lam, 2 * self.lam
        return Layer("poly", w, 3 * self.lam, t, 6 * self.lam, 3.9, 8.0 * t)

    @property
    def r_contact(self):      # ohm per contact (grows as contacts shrink; held at the 7nm value below)
        return 10.0 * 180 / max(self.node, 7)

    @property
    def r_via(self):
        return 0.6 * self.r_contact


# ITRS-like interconnect assumptions per node (aspect ratio, k_eff, rho_eff)
TECHS = [
    Tech(180, {"bulk": ("n180", 1.8)},                     1.6, 3.6, 2.2e-8),
    Tech(130, {"bulk": ("n130", 1.3)},                     1.7, 3.3, 2.3e-8),
    Tech(90,  {"bulk": ("n90", 1.2)},                      1.7, 3.0, 2.5e-8),
    Tech(65,  {"bulk": ("n65", 1.1)},                      1.8, 2.9, 2.9e-8),
    Tech(45,  {"hp": ("n45hp", 1.0), "lp": ("n45lp", 1.1)}, 1.8, 2.9, 3.5e-8),
    Tech(32,  {"hp": ("n32hp", 0.9), "lp": ("n32lp", 1.0)}, 1.9, 2.7, 4.3e-8),
    Tech(22,  {"hp": ("n22hp", 0.8), "lp": ("n22lp", 0.95)}, 2.0, 2.55, 5.5e-8),
]
BULK = list(TECHS)

# PTM-MG FinFET nodes. lambda = M1 pitch / 6 (metal pitch 6 lambda in the cell rules), so the
# same cell topology lands near real FinFET cell sizes (7nm inverter ~ 0.11 x 0.25 um).
# M1 pitches are typical foundry values; L, fin pitch and fin width come from the PTM-MG cards.
FINS = [
    Tech(20, {"hp": ("f20hp", 0.9),  "lstp": ("f20lstp", 0.9)},  2.0, 2.55, 5.2e-8, True, 24, 64, 60, 15),
    Tech(16, {"hp": ("f16hp", 0.85), "lstp": ("f16lstp", 0.85)}, 2.0, 2.50, 5.8e-8, True, 20, 64, 42, 12),
    Tech(14, {"hp": ("f14hp", 0.8),  "lstp": ("f14lstp", 0.8)},  2.0, 2.45, 6.3e-8, True, 18, 52, 32, 10),
    Tech(10, {"hp": ("f10hp", 0.75), "lstp": ("f10lstp", 0.75)}, 2.0, 2.40, 7.2e-8, True, 14, 44, 28, 8),
    Tech(7,  {"hp": ("f7hp", 0.7),   "lstp": ("f7lstp", 0.7)},   2.0, 2.35, 8.0e-8, True, 11, 40, 22, 6.5),
]

# Nanosheet GAA and CFET (BSIM-CMG 111.2.1 GEOMOD=5 cards from open PDKs, pdk/gaa).
# lambda_x / lambda_y are fitted so the INV / NAND2 cells land on the real cell sizes
# (GT3 INV 84 x 144 nm, 6-track; MATRIX-A5 CFET INV 78 x 72 nm, 4-track with N stacked on P).
# Local metal (M0/M2 class) W/S/T, k and resistivity are taken from the PDK ITF files.
#   "hp" = performance Vt (GT3 LVT, A5 ULVT), "lstp" = low-leakage Vt (GT3 RVT, A5 SVT).
GAAS = [
    Tech(3, {"hp": ("g3lvt", 0.7), "lstp": ("g3rvt", 0.7)}, 2.0, 2.4, 1.79e-7, True, 15, 24,
         kind="gaa", lamxy=(5.25, 144 / 38), mgeo=(12, 12, 24), wgaa=21, lib="gaa.lib"),
    Tech(0.5, {"hp": ("a5ulvt", 0.7), "lstp": ("a5svt", 0.7)}, 2.67, 2.4, 1.25e-7, True, 12, 16,
         kind="cfet", lamxy=(78 / 16, 72 / 27), mgeo=(9, 7, 24), wgaa=11, lib="cfet.lib"),
]
TECHS = BULK + FINS + GAAS

WN, WP = 4, 8           # device widths [lambda]
INV_W, NAND_W, CELL_H = 16, 28, 38
CF_INV_W, CF_NAND_W, CF_H = 16, 24, 27      # CFET cells (N stacked on P, backside power)


@dataclass
class Shape:
    layer: str
    x0: float
    y0: float
    x1: float
    y1: float
    net: str = ""

    def moved(self, dx):
        return Shape(self.layer, self.x0 + dx, self.y0, self.x1 + dx, self.y1, self.net)


@dataclass
class Device:
    name: str
    typ: str              # nch / pch
    d: str
    g: str
    s: str
    w: float              # lambda
    ld: float             # drain diffusion length [lambda]
    ls: float             # source diffusion length [lambda]


@dataclass
class Cell:
    name: str
    width: float
    shapes: list = field(default_factory=list)
    devices: list = field(default_factory=list)

    def r(self, layer, x0, y0, x1, y1, net=""):
        self.shapes.append(Shape(layer, x0, y0, x1, y1, net))


def common(c):
    """Rails, wells and implants shared by all cells."""
    w = c.width
    c.r("metal1", 0, 0, w, 6, "gnd")
    c.r("metal1", 0, 32, w, 38, "vdd")
    c.r("nwell", -1, 15, w + 1, 41)
    c.r("nplus", 0, 3, w, 11)
    c.r("pplus", 0, 19, w, 31)


def inverter():
    """Input on the left poly pad (net 'in'), output M1 strap at x=10..14 (net 'out')."""
    c = Cell("INV", INV_W)
    common(c)
    c.r("active", 2, 5, 14, 9)               # NMOS W=4
    c.r("active", 2, 21, 14, 29)             # PMOS W=8
    c.r("poly", 7, 3, 9, 31, "in")           # gate
    c.r("poly", 2.5, 12, 7.5, 17, "in")      # input pad
    c.r("contact", 4, 13.5, 6, 15.5, "in")
    c.r("metal1", 3, 12.5, 7, 16.5, "in")
    # sources to rails
    c.r("contact", 3, 6, 5, 8, "gnd"); c.r("metal1", 2, 0, 6, 9, "gnd")
    for y in (22, 26):
        c.r("contact", 3, y, 5, y + 2, "vdd")
    c.r("metal1", 2, 21, 6, 38, "vdd")
    # drains -> output strap
    c.r("contact", 11, 6, 13, 8, "out")
    for y in (22, 26):
        c.r("contact", 11, y, 13, y + 2, "out")
    c.r("metal1", 10, 5, 14, 29, "out")
    c.devices = [Device("MN", "nch", "out", "in", "gnd", WN, 5, 5),
                 Device("MP", "pch", "out", "in", "vdd", WP, 5, 5)]
    return c


def nand2():
    """Stage 0: NAND2(fb, en). Left gate = feedback input 'in' (NMOS next to GND),
    right gate = enable. Output collected through M2 from the NMOS drain to the PMOS middle."""
    c = Cell("NAND2", NAND_W)
    common(c)
    c.r("active", 2, 5, 24, 9)
    c.r("active", 2, 21, 24, 29)
    c.r("poly", 7, 3, 9, 31, "in")             # gate A (feedback)
    c.r("poly", 16, 3, 18, 31, "en")           # gate B (enable)
    c.r("poly", 2.5, 12, 7.5, 17, "in")
    c.r("contact", 4, 13.5, 6, 15.5, "in"); c.r("metal1", 3, 12.5, 7, 16.5, "in")
    c.r("poly", 13, 12, 18, 17, "en")
    c.r("contact", 14, 13.5, 16, 15.5, "en"); c.r("metal1", 13, 12.5, 17, 16.5, "en")
    # NMOS: left source to GND, right drain = out (series stack, internal node x)
    c.r("contact", 3, 6, 5, 8, "gnd"); c.r("metal1", 2, 0, 6, 9, "gnd")
    c.r("contact", 21, 6, 23, 8, "out"); c.r("metal1", 20, 5, 24, 16, "out")
    # PMOS: left/right to VDD, middle = out
    for x in (3, 21):
        for y in (22, 26):
            c.r("contact", x, y, x + 2, y + 2, "vdd")
    c.r("metal1", 2, 21, 6, 38, "vdd"); c.r("metal1", 20, 21, 24, 38, "vdd")
    for y in (22, 26):
        c.r("contact", 11.5, y, 13.5, y + 2, "out")
    c.r("metal1", 10.5, 21, 14.5, 29, "out")
    # M2 jumper NMOS drain -> PMOS middle
    c.r("via1", 21, 13, 23, 15, "out")
    c.r("metal2", 20.5, 12.5, 23.5, 20.5, "out")
    c.r("metal2", 11, 17.5, 23.5, 20.5, "out")
    c.r("metal2", 11, 17.5, 14, 24.5, "out")
    c.r("via1", 11.5, 22, 13.5, 24, "out")
    c.devices = [Device("MNA", "nch", "x", "in", "gnd", WN, 7, 5),
                 Device("MNB", "nch", "out", "en", "x", WN, 6, 7),
                 Device("MPA", "pch", "out", "in", "vdd", WP, 7, 5),
                 Device("MPB", "pch", "out", "en", "vdd", WP, 7, 6)]
    return c


def cfet_inverter():
    """CFET inverter: one active footprint holding the nFET sheets above the pFET sheets.
    Sources go to backside power rails (not extracted); the shared drain column is contacted
    from the front (M1 strap 'out'); the input pad sits above the active."""
    c = Cell("CFET_INV", CF_INV_W)
    c.r("bpr", 0, 0, CF_INV_W, 3, "gnd"); c.r("bpr", 0, 24, CF_INV_W, 27, "vdd")
    c.r("active", 2, 6, 14, 18)
    c.r("poly", 7, 4, 9, 24, "in")
    c.r("poly", 2.5, 19, 7.5, 24, "in")
    c.r("contact", 4, 20.5, 6, 22.5, "in"); c.r("metal1", 3, 19.5, 7, 23.5, "in")
    c.r("contact", 3, 8, 5, 10, "gnd"); c.r("contact", 3, 14, 5, 16, "vdd")     # backside contacts
    c.r("contact", 11, 8, 13, 10, "out"); c.r("contact", 11, 14, 13, 16, "out")
    c.r("metal1", 10, 7, 14, 23.5, "out")
    c.devices = [Device("MN", "nch", "out", "in", "gnd", WN, 5, 5),
                 Device("MP", "pch", "out", "in", "vdd", WN, 5, 5)]
    return c


def cfet_nand2():
    """CFET NAND2: top-tier nFETs in series (GND left, out right), bottom-tier pFETs in
    parallel (VDD left/right, out middle); M1 joins the two output contacts."""
    c = Cell("CFET_NAND2", CF_NAND_W)
    c.r("bpr", 0, 0, CF_NAND_W, 3, "gnd"); c.r("bpr", 0, 24, CF_NAND_W, 27, "vdd")
    c.r("active", 2, 6, 22, 18)
    c.r("poly", 7, 4, 9, 24, "in"); c.r("poly", 15, 4, 17, 24, "en")
    c.r("poly", 2.5, 19, 7.5, 24, "in")
    c.r("contact", 4, 20.5, 6, 22.5, "in"); c.r("metal1", 3, 19.5, 7, 23.5, "in")
    c.r("poly", 12.5, 19, 17, 24, "en")
    c.r("contact", 13.5, 20.5, 15.5, 22.5, "en"); c.r("metal1", 12.5, 19.5, 16.5, 23.5, "en")
    c.r("contact", 3, 14, 5, 16, "gnd"); c.r("contact", 3, 8, 5, 10, "vdd"); c.r("contact", 19, 8, 21, 10, "vdd")
    c.r("contact", 19, 14, 21, 16, "out")           # top-tier nFET drain
    c.r("contact", 11, 8, 13, 10, "out")            # bottom-tier pFET drain (middle)
    c.r("metal1", 18, 11.5, 22, 23.5, "out")
    c.r("metal1", 10, 7, 14, 13.5, "out"); c.r("metal1", 10, 10.5, 22, 13.5, "out")
    c.devices = [Device("MNA", "nch", "x", "in", "gnd", WN, 7, 5),
                 Device("MNB", "nch", "out", "en", "x", WN, 6, 7),
                 Device("MPA", "pch", "out", "in", "vdd", WN, 7, 5),
                 Device("MPB", "pch", "out", "en", "vdd", WN, 7, 6)]
    return c


@dataclass
class RO:
    tech: Tech
    nstage: int
    shapes: list
    devices: list      # (stage, Device) with nets renamed to global nets
    width: float       # lambda
    height: float

    def area_um2(self):
        return self.width * self.height * self.tech.lam * self.tech.lamy * 1e12


def build_ro(tech, nstage=21):
    """Single-row ring: NAND2 + (nstage-1) inverters, local M1 links, M2 feedback over the row."""
    nets = lambda k: f"n{k % nstage}"       # net n{k} = output of stage k
    shapes, devices = [], []
    cf = tech.kind == "cfet"
    mk_nand, mk_inv = (cfet_nand2, cfet_inverter) if cf else (nand2, inverter)
    ly0, ly1 = (20, 23) if cf else (13, 16)               # local-link M1 track
    x = 0.0
    for k in range(nstage):
        cell = mk_nand() if k == 0 else mk_inv()
        ren = {"out": nets(k), "in": nets(k - 1), "en": "en", "gnd": "gnd", "vdd": "vdd",
               "x": f"x{k}", "": ""}
        for s in cell.shapes:
            t = s.moved(x)
            t.net = ren.get(s.net, s.net)
            shapes.append(t)
        for d in cell.devices:
            devices.append((k, Device(f"{d.name}{k}", d.typ, ren[d.d], ren[d.g], ren[d.s],
                                      d.w, d.ld, d.ls)))
        # local link: this output -> next cell's input pad (M1, y 13..16)
        if k < nstage - 1:
            xo = x + (cell.width - (2 if cf else 4) if k == 0 else 14)   # right edge of output strap
            xn = x + cell.width + 3                    # next input pad left edge
            shapes.append(Shape("metal1", xo, ly0, xn, ly1, nets(k)))
        x += cell.width
    if tech.kind in ("gaa", "cfet"):   # nanosheet stack (WGAA wide) along each active region
        tw = tech.wgaa * 1e-9 / tech.lamy
        for a in [q for q in shapes if q.layer == "active"]:
            yc = (a.y0 + a.y1) / 2
            shapes.append(Shape("sheet", a.x0 - 1, yc - tw / 2, a.x1 + 1, yc + tw / 2))
    elif tech.finfet:   # draw fins across each active region at the card fin pitch
        fp, tw = tech.fpitch * 1e-9 / tech.lam, tech.tfin * 1e-9 / tech.lam
        for a in [q for q in shapes if q.layer == "active"]:
            n = tech.nfin[0] if a.y0 < 15 else tech.nfin[1]
            yc = (a.y0 + a.y1) / 2
            for i in range(n):
                y = yc + (i - (n - 1) / 2) * fp
                shapes.append(Shape("fin", a.x0 - 1, y - tw / 2, a.x1 + 1, y + tw / 2))
    # feedback: last output (x_last+10..14) -> M2 track over the VDD rail -> NAND input pad
    xl = x - INV_W
    fb = nets(nstage - 1)
    if cf:   # under the row: last strap -> M2 track at the bottom -> NAND input pad
        shapes += [Shape("via1", xl + 11, 8, xl + 13, 10, fb),
                   Shape("metal2", xl + 10.5, 0.5, xl + 13.5, 10.5, fb),
                   Shape("metal2", 3.5, 0.5, xl + 13.5, 3.5, fb),
                   Shape("metal2", 3.5, 0.5, 6.5, 23, fb),
                   Shape("via1", 4, 20.5, 6, 22.5, fb)]
        return RO(tech, nstage, shapes, devices, x, CF_H)
    shapes += [Shape("via1", xl + 11, 26, xl + 13, 28, fb),
               Shape("metal2", xl + 10.5, 25.5, xl + 13.5, 36.5, fb),
               Shape("metal2", 3.5, 33.5, xl + 13.5, 36.5, fb),
               Shape("metal2", 3.5, 12.5, 6.5, 36.5, fb),
               Shape("via1", 4, 13.5, 6, 15.5, fb)]
    return RO(tech, nstage, shapes, devices, x, CELL_H)


# ----------------------------------------------------------------------------- extraction
def extract(ro):
    """Per signal net: list of series segments (R [ohm], C [F]) from driver to load.
    Wires: R = rho_eff*len/(W*T) (sheet resistance for poly), C = per-length model * len.
    Contacts/vias: R each; parallel contacts on the same diffusion are combined."""
    t = ro.tech
    lam, lamy = t.lam, t.lamy
    lay = {"metal1": t.metal("M1"), "metal2": t.metal("M2"), "poly": t.poly()}
    act = [q for q in ro.shapes if q.layer == "active"]
    nets = {}
    for s in ro.shapes:
        if not s.net.startswith("n"):
            continue
        n = nets.setdefault(s.net, {"wire": [], "nc": 0, "nv": 0, "len": {}})
        dx, dy = s.x1 - s.x0, s.y1 - s.y0
        w, h = dx * lam, dy * lamy
        if s.layer in lay:
            L = lay[s.layer]
            length, width = (w, h) if dx >= dy else (h, w)
            if s.layer == "poly" and dy > 3 * dx:      # gate finger: subtract the parts over active
                ov = sum(max(0, min(s.y1, a.y1) - max(s.y0, a.y0)) for a in act
                         if a.x0 < s.x1 and s.x0 < a.x1)
                length = (dy - ov) * lamy
            if t.mgeo and s.layer != "poly":
                width = L.w                            # real minimum width from the ITF
            geo = Layer(L.name, width, L.s, L.t, L.h, L.k, L.rho)
            n["wire"].append((s.layer, length, geo.r() * length, geo.c_total() * length))
            n["len"][s.layer] = n["len"].get(s.layer, 0) + length
        elif s.layer == "contact":
            n["nc"] += 1
        elif s.layer == "via1":
            n["nv"] += 1
    out = {}
    for name, n in nets.items():
        segs = []
        # driver side: drain contacts (N || P groups) ~ one contact R/2, poly contact at the load
        r_ct = t.r_contact * (0.5 + 1.0)
        r_v = t.r_via * n["nv"]
        segs.append(("contact/via", r_ct + r_v, 0.0))
        for layer, length, r, c in n["wire"]:
            segs.append((layer, r, c))
        out[name] = {"segments": segs,
                     "R": sum(s[1] for s in segs), "C": sum(s[2] for s in segs),
                     "len_um": {k: v * 1e6 for k, v in n["len"].items()}}
    return out


# ----------------------------------------------------------------------------- output
def write_gds(ro, path):
    import gdstk
    lib = gdstk.Library(unit=1e-6, precision=1e-9)
    top = lib.new_cell(f"RO{ro.nstage}_{ro.tech.tag.upper()}")
    s, sy = ro.tech.lam * 1e6, ro.tech.lamy * 1e6
    for sh in ro.shapes:
        top.add(gdstk.rectangle((sh.x0 * s, sh.y0 * sy), (sh.x1 * s, sh.y1 * sy),
                                layer=LAYERS[sh.layer][0]))
    ey = 21.5 if ro.tech.kind == "cfet" else 14.5
    top.add(gdstk.Label("EN", ((14.5 if ro.tech.kind == "cfet" else 22) * s, ey * sy), layer=7))
    lib.write_gds(path)


def draw(ax, shapes, scale=1.0, x0=0.0, labels=True, yscale=None):
    from matplotlib.patches import Rectangle
    sy = scale if yscale is None else yscale
    for sh in sorted(shapes, key=lambda q: LAYERS[q.layer][3]):
        _, col, a, z = LAYERS[sh.layer]
        ax.add_patch(Rectangle(((sh.x0 - x0) * scale, sh.y0 * sy), (sh.x1 - sh.x0) * scale,
                               (sh.y1 - sh.y0) * sy, facecolor=col, edgecolor=col if a < 1 else "none",
                               lw=0.3, alpha=a, zorder=z))


def figures(outdir):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch

    legend = [Patch(color=LAYERS[k][1], alpha=LAYERS[k][2], label=k) for k in LAYERS]
    # 1) cells in lambda units
    fig, ax = plt.subplots(1, 2, figsize=(10, 6.5), gridspec_kw={"width_ratios": [NAND_W, INV_W + 6]})
    for a, cell in zip(ax, (nand2(), inverter())):
        draw(a, cell.shapes)
        a.set_xlim(-2, cell.width + 2); a.set_ylim(-2, 42); a.set_aspect("equal")
        a.set_title(f"{cell.name}  ({cell.width} x {CELL_H} lambda)")
        a.set_xlabel("x [lambda]"); a.grid(alpha=.2)
    for txt, (xx, yy) in {"GND": (1, 2.2), "VDD": (1, 34.2)}.items():
        ax[1].text(xx, yy, txt, fontsize=8, color="white", weight="bold", zorder=10)
    ax[1].text(4.2, 17.4, "IN", fontsize=8, zorder=10); ax[1].text(10.4, 17.4, "OUT", fontsize=8, zorder=10)
    ax[0].text(3.6, 17.4, "FB", fontsize=8, zorder=10); ax[0].text(13.6, 17.4, "EN", fontsize=8, zorder=10)
    ax[0].set_ylabel("y [lambda]")
    fig.legend(handles=legend, loc="lower center", ncol=9, fontsize=8, frameon=False)
    fig.suptitle("Standard cells (lambda rules, lambda = L/2)")
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    fig.savefig(os.path.join(outdir, "cells_lambda.png"), dpi=150); plt.close(fig)

    # 2) full ring (45nm) with net highlight
    ro = build_ro([t for t in TECHS if t.node == 45][0])
    fig, ax = plt.subplots(figsize=(14, 2.6))
    draw(ax, ro.shapes, ro.tech.lam * 1e6)
    ax.set_xlim(-0.2, ro.width * ro.tech.lam * 1e6 + 0.2); ax.set_ylim(-0.2, 1.0)
    ax.set_aspect("equal"); ax.set_xlabel("x [um]"); ax.set_ylabel("y [um]")
    ax.set_title(f"21-stage ring oscillator, 45nm ({ro.width * ro.tech.lam * 1e6:.2f} x "
                 f"{ro.height * ro.tech.lam * 1e6:.2f} um): NAND2 enable + 20 INV, M2 feedback over the row")
    fig.tight_layout(); fig.savefig(os.path.join(outdir, "ro_45nm.png"), dpi=170); plt.close(fig)

    # 3) all nodes to the same absolute scale (first 5 stages), stacked in one frame
    from matplotlib.patches import Rectangle as _R
    cut = NAND_W + 4 * INV_W
    fig, ax = plt.subplots(figsize=(11, 6.2))
    y = 0.0
    for t in BULK:
        ro = build_ro(t)
        s = t.lam * 1e6
        sub = [Shape(q.layer, q.x0, q.y0 + y / s, min(q.x1, cut), q.y1 + y / s, q.net)
               for q in ro.shapes if q.x0 < cut and not (q.layer == "metal2" and q.x1 > cut)]
        draw(ax, sub, s)
        ax.text(-0.15, y + CELL_H * s / 2, f"{t.node} nm", ha="right", va="center", fontsize=10)
        ax.text(cut * s + 0.1, y + CELL_H * s / 2,
                f"cell {INV_W*s:.2f} x {CELL_H*s:.2f} um, RO {ro.area_um2():.1f} um2",
                ha="left", va="center", fontsize=8, color="#444")
        y += CELL_H * s + 0.35
    ax.set_xlim(-1.3, cut * TECHS[0].lam * 1e6 + 4.2); ax.set_ylim(-0.3, y)
    ax.set_aspect("equal"); ax.set_yticks([]); ax.set_xlabel("x [um]  (NAND2 + 4 INV of each ring, same scale)")
    ax.set_title("Ring-oscillator layout scaling, 180nm -> 22nm (identical lambda layout)")
    fig.tight_layout(); fig.savefig(os.path.join(outdir, "scaling_same_scale.png"), dpi=160); plt.close(fig)


def fin_figure(outdir):
    """FinFET nodes at one scale + a 7nm inverter close-up showing the fins."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    cut = NAND_W + 4 * INV_W
    fig, ax = plt.subplots(1, 2, figsize=(13, 5.2), gridspec_kw={"width_ratios": [2.2, 1]})
    y = 0.0
    for t in FINS:
        ro = build_ro(t)
        s = t.lam * 1e6
        sub = [Shape(q.layer, q.x0, q.y0 + y / s, min(q.x1, cut), q.y1 + y / s, q.net)
               for q in ro.shapes if q.x0 < cut and not (q.layer == "metal2" and q.x1 > cut)]
        draw(ax[0], sub, s)
        ax[0].text(-0.02, y + CELL_H * s / 2, f"{t.node} nm", ha="right", va="center")
        y += CELL_H * s + 0.06
    ax[0].set_xlim(-0.2, cut * FINS[0].lam * 1e6 + 0.05); ax[0].set_ylim(-0.03, y)
    ax[0].set_aspect("equal"); ax[0].set_yticks([]); ax[0].set_xlabel("x [um]")
    ax[0].set_title("FinFET nodes, same scale (NAND2 + 4 INV)")
    t = FINS[-1]
    ro = build_ro(t)
    s = t.lam * 1e9
    x0 = NAND_W
    draw(ax[1], [q for q in ro.shapes if x0 - 1 <= q.x0 < x0 + INV_W], s, x0=x0)
    ax[1].set_xlim(-10, INV_W * s + 10); ax[1].set_ylim(-10, 42 * s); ax[1].set_aspect("equal")
    ax[1].set_xlabel("x [nm]"); ax[1].set_ylabel("y [nm]")
    ax[1].set_title(f"7nm inverter: L={t.lg:g} nm, fin pitch {t.fpitch:g} nm, NFIN n/p = {t.nfin[0]}/{t.nfin[1]}")
    fig.tight_layout(); fig.savefig(os.path.join(outdir, "finfet_layout.png"), dpi=150); plt.close(fig)


def gaa_figure(outdir):
    """7nm FinFET vs 3nm GAA vs A5 CFET at one scale (NAND2 + 4 INV), plus inverter close-ups."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    techs = [FINS[-1]] + GAAS
    fig, ax = plt.subplots(1, 2, figsize=(13, 4.6), gridspec_kw={"width_ratios": [2.0, 1.25]})
    y = 0.0
    for t in techs:
        ro = build_ro(t)
        cf = t.kind == "cfet"
        cut = (CF_NAND_W + 4 * CF_INV_W) if cf else (NAND_W + 4 * INV_W)
        s, sy = t.lam * 1e6, t.lamy * 1e6
        sub = [Shape(q.layer, q.x0, q.y0 + y / sy, min(q.x1, cut), q.y1 + y / sy, q.net)
               for q in ro.shapes if q.x0 < cut and not (q.layer == "metal2" and q.x1 > cut)]
        draw(ax[0], sub, s, yscale=sy)
        ax[0].text(-0.01, y + ro.height * sy / 2, t.label, ha="right", va="center")
        ax[0].text(cut * s + 0.01, y + ro.height * sy / 2,
                   f"INV {(CF_INV_W if cf else INV_W) * s * 1e3:.0f} x {ro.height * sy * 1e3:.0f} nm\n"
                   f"RO {ro.area_um2():.3f} um2", ha="left", va="center", fontsize=8, color="#444")
        y += ro.height * sy + 0.04
    ax[0].set_xlim(-0.2, 0.72); ax[0].set_ylim(-0.02, y)
    ax[0].set_aspect("equal"); ax[0].set_yticks([]); ax[0].set_xlabel("x [um]")
    ax[0].set_title("Same scale: NAND2 + 4 INV")
    x0 = 0.0
    for t in GAAS:
        ro = build_ro(t)
        cf = t.kind == "cfet"
        a0 = CF_NAND_W if cf else NAND_W
        w = CF_INV_W if cf else INV_W
        s, sy = t.lam * 1e9, t.lamy * 1e9
        draw(ax[1], [q for q in ro.shapes if a0 - 1 <= q.x0 < a0 + w and q.layer != "metal2"],
             s, x0=a0 - x0 / s, yscale=sy)
        ax[1].text(x0 + w * s / 2, ro.height * sy + 6, t.label, ha="center", fontsize=9)
        x0 += w * s + 25
    ax[1].set_xlim(-8, x0 - 15); ax[1].set_ylim(-8, 165); ax[1].set_aspect("equal")
    ax[1].set_xlabel("x [nm]"); ax[1].set_ylabel("y [nm]")
    ax[1].set_title("Inverters: 6-track GAA vs 4-track CFET (N over P)")
    fig.tight_layout(); fig.savefig(os.path.join(outdir, "gaa_cfet_layout.png"), dpi=150); plt.close(fig)


def main():
    outdir = os.path.join(HERE, "results_nodes", "layout")
    os.makedirs(outdir, exist_ok=True)
    print(f"{'node':>5} {'area[um2]':>10} {'W x H [um]':>14} {'M1 r[ohm/um]':>12} {'M1 c[fF/um]':>11}"
          f" {'n5 R[ohm]':>9} {'n5 C[fF]':>8} {'fb R[ohm]':>9} {'fb C[fF]':>8} {'fb M2[um]':>9}")
    for t in TECHS:
        ro = build_ro(t)
        write_gds(ro, os.path.join(outdir, f"ro21_{t.tag}.gds"))
        ex = extract(ro)
        m1 = t.metal()
        a, b = ex["n5"], ex[f"n{ro.nstage - 1}"]
        s, sy = t.lam * 1e6, t.lamy * 1e6
        print(f"{t.label:>9} {ro.area_um2():10.3f} {ro.width*s:6.2f} x {ro.height*sy:5.3f} "
              f"{m1.r()*1e-6:12.2f} {m1.c_total()*1e9:11.4f} {a['R']:9.1f} {a['C']*1e15:8.3f} "
              f"{b['R']:9.1f} {b['C']*1e15:8.3f} {b['len_um'].get('metal2', 0):9.2f}")
    figures(outdir)
    fin_figure(outdir)
    gaa_figure(outdir)


if __name__ == "__main__":
    main()
