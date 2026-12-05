#!/usr/bin/env python3
"""Run an HSPICE-style netlist on ngspice and write HSPICE-style outputs.

    hspice_run.py deck.sp [-o out/deck] [-j 4] [--ac-format db|ri|all] [--no-csv]

What it does
  1. Reads the HSPICE deck (title line, '+' continuations, '$' comments,
     .alter blocks, .temp lists, analysis 'sweep' clauses, .meas).
  2. Writes one ngspice deck per run point (alter x temperature x sweep value)
     with HSPICE defaults (TNOM/TEMP 25 C) and ngspice's HSPICE mode
     (set ngbehavior=hsa).
  3. Replays every .meas as an ngspice 'meas' command, after rewriting the
     parts whose meaning differs (AC v()/vp()/i(), element currents,
     quoted parameter expressions, integral/derivative, param= measures).
  4. Writes HSPICE-style results:
       <prefix>.mt<k> / .ma<k> / .ms<k>   measure files (tran / ac / dc), k = alter#-1
       <prefix>.tr<k>.csv / .ac<k>.csv / .sw<k>.csv / .op<k>.csv   waveforms
       <prefix>.lis                       HSPICE-like listing with measure lines
       <prefix>.summary.json              everything above, for scripts/agents
     plus the raw ngspice decks, logs and .raw files in <prefix>.runs/

Exit code: 0 ok, 1 simulation error in at least one run, 2 bad input.
"""
import argparse
import itertools
import json
import math
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import spicepost as sp  # noqa: E402

ANALYSIS_TYPES = ("tran", "ac", "dc", "op", "noise")
MEAS_EXT = {"tran": "mt", "ac": "ma", "dc": "ms"}
WAVE_EXT = {"tran": "tr", "ac": "ac", "dc": "sw", "op": "op", "noise": "noise"}
PLOTS = {"tran": ["tran1"], "ac": ["ac1"], "dc": ["dc1"], "op": ["op1"], "noise": ["noise1", "noise2"]}
DROP_CARDS = (".probe", ".print", ".plot", ".graph", ".protect", ".prot", ".unprotect", ".unprot",
              ".option probe")

# ---------------------------------------------------------------------------
# numbers and expressions (HSPICE scale factors)
# ---------------------------------------------------------------------------
SCALE = {"t": 1e12, "g": 1e9, "meg": 1e6, "x": 1e6, "k": 1e3, "mil": 25.4e-6, "m": 1e-3,
         "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15, "a": 1e-18}
NUM_RE = re.compile(r"(?<![\w.])((?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?)(meg|mil|[tgxkmunpfa])?[a-z]*(?![\w(])", re.I)
FUNCS = {"sqrt": math.sqrt, "log": math.log, "ln": math.log, "log10": math.log10, "exp": math.exp,
         "abs": abs, "pow": pow, "pwr": lambda a, b: math.copysign(abs(a) ** b, a), "min": min, "max": max,
         "sin": math.sin, "cos": math.cos, "tan": math.tan, "atan": math.atan, "asin": math.asin,
         "acos": math.acos, "sinh": math.sinh, "cosh": math.cosh, "tanh": math.tanh,
         "int": int, "sgn": lambda x: (x > 0) - (x < 0), "db": lambda x: 20 * math.log10(abs(x)),
         "pi": math.pi}


def spice_eval(expr, env):
    """Evaluate an HSPICE number or expression ('2*rval', '1.5n', 'vdd/2')."""
    e = expr.strip().strip("'\"{}").lower().replace("^", "**")
    e = NUM_RE.sub(lambda m: repr(float(m.group(1)) * SCALE.get((m.group(2) or "").lower(), 1.0)), e)
    return float(eval(e, {"__builtins__": {}}, {**FUNCS, **env}))  # noqa: S307 (local, user's own deck)


def try_eval(expr, env):
    try:
        return spice_eval(expr, env)
    except Exception:
        return None


def fnum(v):
    return f"{v:.12g}"


# ---------------------------------------------------------------------------
# reading the deck
# ---------------------------------------------------------------------------
PARAM_RE = re.compile(r"([A-Za-z_][\w]*)\s*=\s*('[^']*'|\"[^\"]*\"|\{[^}]*\}|[^\s=]+)")


def logical_lines(path):
    """Return (title, [lines]) with '+' continuations joined and comments removed."""
    with open(path, errors="replace") as f:
        raw = f.read().splitlines()
    if not raw:
        raise SystemExit("empty netlist")
    title, out = raw[0], []
    for line in raw[1:]:
        s = line.rstrip()
        if not s.strip() or s.lstrip().startswith(("*", "$")):
            continue
        s = re.sub(r"\s\$.*$", "", s)  # HSPICE inline comment
        if s.lstrip().startswith("+"):
            if out:
                out[-1] += " " + s.lstrip()[1:].strip()
            continue
        out.append(s.strip())
    return title, out


def card(line):
    return line.split()[0].lower() if line.startswith(".") else ""


def absolutize(line, base_dir):
    """Make .include/.inc/.lib file paths absolute (we run ngspice elsewhere)."""
    toks = line.split()
    c = toks[0].lower()
    if c in (".include", ".inc", ".lib") and len(toks) >= 2:
        if c == ".lib" and len(toks) == 2 and not re.search(r"['\"/.]", toks[1]):
            return line  # '.lib section' header inside a library file
        p = toks[1].strip("'\"")
        if not os.path.isabs(p):
            p = os.path.normpath(os.path.join(base_dir, os.path.expanduser(p)))
        toks[1] = f'"{p}"' if " " in p else p
        return " ".join(toks)
    return line


class Deck:
    """Cumulative HSPICE state: body lines, analyses, sweep, measures, temps."""

    def __init__(self):
        self.body = []          # element/model/option/... lines in order
        self.analyses = {}      # type -> ngspice analysis line
        self.sweep = None       # (var, [values as strings])
        self.meas = []          # (type, name, text)
        self.temps = None       # list of strings
        self.has_control = False

    def copy(self):
        d = Deck()
        d.body, d.analyses, d.sweep = list(self.body), dict(self.analyses), self.sweep
        d.meas, d.temps, d.has_control = list(self.meas), self.temps, self.has_control
        return d


def parse_sweep(toks, warn):
    """HSPICE sweep clause tokens (after 'sweep') -> (var, [value strings])."""
    if not toks:
        return None
    if any(t.lower().startswith(("data=", "monte=", "optimize=")) for t in toks):
        warn(f"sweep '{' '.join(toks)}' (DATA/MONTE/OPTIMIZE) is not supported; ignored")
        return None
    var, rest = toks[0], toks[1:]
    kind = rest[0].lower() if rest else ""
    try:
        if kind in ("lin", "dec", "oct", "poi"):
            n = int(float(rest[1]))
            if kind == "poi":
                return var, rest[2:2 + n]
            a, b = spice_eval(rest[2], {}), spice_eval(rest[3], {})
            if kind == "lin":
                vals = [a + (b - a) * i / (n - 1) for i in range(n)] if n > 1 else [a]
            else:
                per = n * (math.log10(b / a) if kind == "dec" else math.log2(b / a))
                k = int(round(per))
                vals = [a * (b / a) ** (i / k) for i in range(k + 1)] if k else [a]
            return var, [fnum(v) for v in vals]
        a, b, inc = (spice_eval(x, {}) for x in rest[:3])
        n = int(math.floor((b - a) / inc + 1e-9)) + 1
        return var, [fnum(a + i * inc) for i in range(n)]
    except Exception as ex:  # noqa: BLE001
        warn(f"cannot parse sweep '{' '.join(toks)}': {ex}; ignored")
        return None


def apply_lines(deck, lines, base_dir, warn, is_alter=False):
    """Apply logical lines to the deck (base deck or an .alter block)."""
    subckt_depth = 0
    in_data = False
    for line in lines:
        c = card(line)
        low = line.lower()
        if in_data:
            in_data = c != ".enddata"
            continue
        if c == ".data":
            warn(".data blocks are not supported (use a sweep clause or .alter); block ignored")
            in_data = True
            continue
        if c in (".control",):
            deck.has_control = True
        if any(low.startswith(d) for d in DROP_CARDS):
            continue
        if c.startswith(".meas"):
            toks = line.split(None, 3)
            if len(toks) >= 3 and toks[1].lower() in ("tran", "ac", "dc"):
                deck.meas.append((toks[1].lower(), toks[2], toks[3] if len(toks) > 3 else ""))
            else:
                t = "tran" if "tran" in deck.analyses or not deck.analyses else next(iter(deck.analyses))
                warn(f"'{line}': no analysis type, assuming {t}")
                rest = line.split(None, 2)
                deck.meas.append((t, rest[1], rest[2] if len(rest) > 2 else ""))
            continue
        if c == ".temp":
            deck.temps = line.split()[1:]
            continue
        if c.startswith(".option"):
            m = re.search(r"(?<![\w])temp\s*=\s*(\S+)", low)
            if m:
                deck.temps = [m.group(1)]
        if c in ("." + a for a in ANALYSIS_TYPES):
            a = c[1:]
            toks = line.split()
            if "sweep" in [t.lower() for t in toks]:
                i = [t.lower() for t in toks].index("sweep")
                sw = parse_sweep(toks[i + 1:], warn)
                toks = toks[:i]
                if sw:
                    if deck.sweep and deck.sweep != sw:
                        warn("several different sweep clauses; only the first is used")
                    else:
                        deck.sweep = sw
            if a == "ac" and len(toks) > 1 and toks[1].lower() == "poi":
                warn(".ac POI is not supported by ngspice; convert it to LIN/DEC")
            deck.analyses[a] = " ".join(toks)
            continue
        if c == ".end":
            break
        if c == ".alter":
            continue
        line = absolutize(line, base_dir)
        if not is_alter:
            if c == ".subckt":
                subckt_depth += 1
            elif c == ".ends":
                subckt_depth -= 1
            deck.body.append(line)
            continue
        # ---- .alter semantics: replace what exists, otherwise append ----
        if c == ".param":
            for name, val in PARAM_RE.findall(line):
                if not set_param(deck.body, name, val):
                    deck.body.append(f".param {name}={val}")
        elif c == ".lib" and len(line.split()) >= 3:
            f = line.split()[1]
            idx = [i for i, b in enumerate(deck.body) if card(b) == ".lib" and b.split()[1:2] == [f]]
            if idx:
                deck.body[idx[0]] = line
            else:
                deck.body.append(line)
        elif c == ".del":
            f = absolutize(".lib " + " ".join(line.split()[2:3]), base_dir).split()[1:2]
            deck.body = [b for b in deck.body if not (card(b) == ".lib" and b.split()[1:2] == f)]
        elif not c:
            name = line.split()[0].lower()
            idx = top_level_index(deck.body, name)
            if idx is None:
                deck.body.append(line)
            else:
                deck.body[idx] = line
        else:
            deck.body.append(line)


def top_level_index(body, name):
    depth = 0
    for i, b in enumerate(body):
        c = card(b)
        if c == ".subckt":
            depth += 1
        elif c == ".ends":
            depth -= 1
        elif depth == 0 and not c and b.split()[0].lower() == name:
            return i
    return None


def set_param(body, name, value):
    """Replace 'name=...' inside existing .param lines. True if found."""
    pat = re.compile(r"(?<![\w])(" + re.escape(name) + r"\s*=\s*)('[^']*'|\"[^\"]*\"|\{[^}]*\}|[^\s=]+)", re.I)
    for i, b in enumerate(body):
        if card(b) == ".param" and pat.search(b):
            body[i] = pat.sub(lambda m: m.group(1) + value, b, count=1)
            return True
    return False


def quote_bare_value(line, env):
    """HSPICE 'r1 a b rval' -> 'r1 a b 'rval'' (ngspice would look for a model)."""
    toks = line.split()
    if card(line) or len(toks) < 4 or toks[0][0].lower() not in "rcl":
        return line
    if re.fullmatch(r"[A-Za-z_]\w*", toks[3]) and toks[3].lower() in env:
        toks[3] = f"'{toks[3]}'"
        return " ".join(toks)
    return line


def param_env(body):
    env = {}
    for b in body:
        if card(b) == ".param":
            for name, val in PARAM_RE.findall(b):
                v = try_eval(val, env)
                if v is not None:
                    env[name.lower()] = v
    return env


def read_deck(path, warn):
    title, lines = logical_lines(path)
    base_dir = os.path.dirname(os.path.abspath(path))
    blocks = [[]]
    for line in lines:
        if card(line) == ".end":
            break
        if card(line) == ".alter":
            blocks.append([])
            continue
        blocks[-1].append(line)
    decks = []
    d = Deck()
    apply_lines(d, blocks[0], base_dir, warn)
    decks.append(d)
    for blk in blocks[1:]:
        d = d.copy()
        apply_lines(d, blk, base_dir, warn, is_alter=True)
        decks.append(d)
    return title, decks


# ---------------------------------------------------------------------------
# measure translation
# ---------------------------------------------------------------------------
SIG_RE = re.compile(r"(?<![\w@])(vdb|vm|vp|vr|vi|v|idb|im|ip|ir|ii|i)\(([^()]*)\)", re.I)
ELEM_CUR = {"r": "i", "c": "i", "l": "i", "m": "id", "d": "id", "j": "id", "q": "ic", "e": "i",
            "f": "i", "g": "i", "h": "i", "b": "i"}


def signal_expr(kind, arg, warn, needs):
    """kind 'v' or 'i' + arg -> ngspice vector expression for the raw signal."""
    arg = arg.strip()
    if kind == "v":
        return f"v({arg})"
    if arg[:1].lower() == "v" and "." not in arg:
        return f"i({arg})"
    pfx = arg[:1].lower()
    if pfx in ELEM_CUR and "." not in arg:
        vec = f"@{arg}[{ELEM_CUR[pfx]}]"
        needs.add(vec)  # saved explicitly; savecurrents breaks 'write' in AC plots
        return vec
    warn(f"current i({arg}) cannot be mapped (subcircuit or unknown element); left as is")
    return f"i({arg})"


def translate_meas(atype, name, text, env, counter, warn, needs):
    """Return (let_lines, meas_line) or ('param', expr) for param= measures."""
    t = text.strip()
    m = re.match(r"param\s*=\s*(.+)$", t, re.I)
    if m:
        return "param", m.group(1).strip()
    t = re.sub(r"\b(goal|minval|weight)\s*=\s*\S+", "", t, flags=re.I)
    t = re.sub(r"\bintegral\b", "integ", t, flags=re.I)
    t = re.sub(r"\bderivative\b", "deriv", t, flags=re.I)
    lets = []

    def sig(m):
        fn, arg = m.group(1).lower(), m.group(2)
        kind, mod = fn[0], fn[1:]
        base = signal_expr(kind, arg, warn, needs)
        if atype == "ac":
            mod = mod or "m"  # HSPICE: v(x) in AC means magnitude
            expr = {"m": f"mag({base})", "db": f"db({base})", "p": f"180/pi*ph({base})",
                    "r": f"real({base})", "i": f"imag({base})"}[mod]
        else:
            if not mod and not base.startswith("@"):
                return base
            expr = {"": base, "m": f"abs({base})", "db": f"db({base})", "p": "0*" + base,
                    "r": base, "i": "0*" + base}[mod]
        counter[0] += 1
        vec = f"hsx{counter[0]}"
        lets.append(f"let {vec} = {expr}")
        return vec

    def par(m):  # HSPICE par('expr') -> ngspice vector expression in a let
        inner = SIG_RE.sub(sig, m.group(1))
        inner = re.sub(r"(?<![\w@.])([A-Za-z_]\w*)(?![\w(\[])",
                       lambda k: fnum(env[k.group(1).lower()]) if k.group(1).lower() in env else k.group(0),
                       inner)
        counter[0] += 1
        vec = f"hsx{counter[0]}"
        lets.append(f"let {vec} = {inner}")
        return vec

    t = re.sub(r"\bpar\(\s*'([^']*)'\s*\)", par, t, flags=re.I)
    t = SIG_RE.sub(sig, t)

    def kv(m):  # key='expr' or key=param  -> number (control-mode meas has no .param)
        key, val = m.group(1), m.group(2)
        if val.lower() in ("last",) or re.fullmatch(r"hsx\d+", val):
            return m.group(0)
        if val.startswith(("'", '"', "{")) or val.lower() in env:
            v = try_eval(val, env)
            if v is None:
                warn(f".meas {name}: cannot evaluate {key}={val}")
                return m.group(0)
            return f"{key}={fnum(v)}"
        return m.group(0)

    t = re.sub(r"(\w+)\s*=\s*('[^']*'|\"[^\"]*\"|\{[^}]*\}|[A-Za-z_]\w*)", kv, t)
    return lets, f"meas {atype} {name} {t}"


# ---------------------------------------------------------------------------
# building and running one ngspice deck
# ---------------------------------------------------------------------------

def build_deck(title, deck, point, warn):
    """point: dict(temp=str, sweep=(var,val) or None). Returns (text, meas_plan)."""
    body = list(deck.body)
    if point.get("sweep"):
        var, val = point["sweep"]
        if var.lower() not in ("temp", "temper") and not set_param(body, var, val):
            body.insert(0, f".param {var}={val}")
    env = param_env(body)
    needs = set()
    counter = [0]
    plan = {a: [] for a in ("tran", "ac", "dc")}
    for atype, name, text in deck.meas:
        if atype not in deck.analyses:
            warn(f".meas {atype} {name}: no .{atype} analysis in deck; skipped")
            continue
        r = translate_meas(atype, name, text, env, counter, warn, needs)
        plan[atype].append((name, r))
    out = [title]
    if not any(card(b).startswith(".option") and "tnom" in b.lower() for b in body):
        out.append(".options tnom=25")
    out += [quote_bare_value(b, env) for b in body]
    if needs:
        out.append(".save all " + " ".join(sorted(needs)))
    out.append(f".temp {point['temp']}")
    for a, line in deck.analyses.items():
        if a == "noise" and len(line.split()) <= 4 and "ac" in deck.analyses:
            # HSPICE: .noise out src [inter] uses the .ac sweep; ngspice wants it inline
            t = line.split()
            inter = t[3] if len(t) > 3 else "0"
            line = " ".join(t[:3] + deck.analyses["ac"].split()[1:] + [inter])
        out.append(line)
    out += [".control", "set filetype=binary", "set appendwrite", "run"]
    for a in ANALYSIS_TYPES:
        if a not in deck.analyses:
            continue
        for pl in PLOTS[a]:
            out += [f"setplot {pl}", "remzerovec", "write run.raw"]
        if a in plan:
            for name, r in plan[a]:
                if r[0] == "param":
                    continue
                lets, cmd = r
                out += lets + [f"echo @@M {name}", cmd]
    out += ["echo @@DONE", "quit", ".endc", ".end"]
    return "\n".join(out) + "\n", plan, env


MEAS_LINE = re.compile(r"^\s*(\S+)\s*=\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)(.*)$")


def parse_log(text):
    meas, cur = {}, None
    errors, warnings = [], []
    lines = text.splitlines()
    for li, line in enumerate(lines):
        s = line.strip()
        if s.startswith("@@M "):
            cur = s[4:].strip()
            meas[cur.lower()] = (None, "")
            continue
        if s == "@@DONE":
            cur = None
            continue
        if cur:
            m = MEAS_LINE.match(s)
            if m and m.group(1).lower() == cur.lower():
                meas[cur.lower()] = (float(m.group(2)), m.group(3).strip())
                cur = None
                continue
        low = s.lower()
        if cur:  # inside a measurement: errors here only mean that measure failed
            continue
        if low.startswith("error") or "analysis not run" in low or "aborted" in low \
                or "timestep too small" in low or "singular matrix" in low:
            if "measure" not in low and not low.startswith("meas "):
                if s.endswith(":"):  # ngspice puts the offending line and reason below
                    s += " " + " | ".join(x.strip() for x in lines[li + 1:li + 3] if x.strip())
                errors.append(s)
        elif low.startswith("warning"):
            warnings.append(s)
    return meas, errors, warnings


def run_point(ngspice, run_dir, deck_text, timeout):
    os.makedirs(run_dir, exist_ok=True)
    with open(os.path.join(run_dir, ".spiceinit"), "w") as f:
        f.write("set ngbehavior=hsa\n")
    with open(os.path.join(run_dir, "deck.sp"), "w") as f:
        f.write(deck_text)
    raw = os.path.join(run_dir, "run.raw")
    if os.path.exists(raw):
        os.remove(raw)
    try:
        p = subprocess.run([ngspice, "-b", "-o", "run.log", "deck.sp"], cwd=run_dir,
                           capture_output=True, text=True, timeout=timeout)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        rc = "timeout"
    log = open(os.path.join(run_dir, "run.log"), errors="replace").read() \
        if os.path.exists(os.path.join(run_dir, "run.log")) else ""
    return rc, log, raw if os.path.exists(raw) else None


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("netlist")
    ap.add_argument("-o", "--output", help="output prefix (default: <base>_sim/<base>)")
    ap.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 1, help="parallel ngspice runs")
    ap.add_argument("--ac-format", choices=["db", "ri", "all"], default="db",
                    help="AC CSV columns: vdb/vp (default), vr/vi, or all")
    ap.add_argument("--no-csv", action="store_true", help="skip waveform CSV export")
    ap.add_argument("--digits", type=int, default=4, help="digits in measure files (HSPICE MEASDGT)")
    ap.add_argument("--timeout", type=float, default=3600, help="seconds per ngspice run")
    ap.add_argument("--ngspice", default=shutil.which("ngspice") or "ngspice")
    a = ap.parse_args()

    if not os.path.isfile(a.netlist):
        print(f"no such netlist: {a.netlist}", file=sys.stderr)
        sys.exit(2)
    if not shutil.which(a.ngspice):
        print("ngspice not found: run scripts/install_ngspice.sh first", file=sys.stderr)
        sys.exit(2)
    base = os.path.splitext(os.path.basename(a.netlist))[0]
    prefix = a.output or os.path.join(f"{base}_sim", base)
    os.makedirs(os.path.dirname(os.path.abspath(prefix)), exist_ok=True)
    runs_dir = prefix + ".runs"
    shutil.rmtree(runs_dir, ignore_errors=True)

    pre_warn = []

    def warn(msg):
        if msg not in pre_warn:
            pre_warn.append(msg)

    title, decks = read_deck(a.netlist, warn)

    if decks[0].has_control:
        warn("deck has its own .control block: running it unchanged in HSPICE mode "
             "(no measure translation or HSPICE-style files)")
        rc, log, raw = run_point(a.ngspice, os.path.join(runs_dir, "passthrough"),
                                 open(a.netlist).read(), a.timeout)
        _, errors, warnings = parse_log(log)
        print(json.dumps(dict(warnings=pre_warn, errors=errors, log=os.path.join(runs_dir, "passthrough", "run.log")),
                         indent=2))
        sys.exit(1 if errors else 0)

    # ---- run matrix --------------------------------------------------------
    jobs = []
    for k, deck in enumerate(decks):
        if not deck.analyses:
            warn(f"alter {k}: no analysis statement")
        temps = deck.temps or ["25"]
        sweep = deck.sweep
        if sweep and sweep[0].lower() in ("temp", "temper"):
            temps, sweep_vals = sweep[1], [None]
        else:
            sweep_vals = [(sweep[0], v) for v in sweep[1]] if sweep else [None]
        for i, (t, s) in enumerate(itertools.product(temps, sweep_vals)):
            point = dict(temp=t, sweep=s)
            text, plan, env = build_deck(title, deck, point, warn)
            jobs.append(dict(alter=k, index=i, point=point, text=text, plan=plan, env=env,
                             dir=os.path.join(runs_dir, f"a{k}_p{i}")))

    def work(j):
        j["rc"], j["log"], j["raw"] = run_point(a.ngspice, j["dir"], j["text"], a.timeout)
        return j

    with ThreadPoolExecutor(max_workers=max(1, a.jobs)) as ex:
        jobs = list(ex.map(work, jobs))

    # ---- post-processing ---------------------------------------------------
    any_error = False
    lis = [f"****** ngspice (HSPICE compatibility mode) via hspice_run.py", f" {title}", ""]
    lis += [f" ** warning (hspice_run) ** {w}" for w in pre_warn]
    summary = dict(netlist=os.path.abspath(a.netlist), title=title, prefix=os.path.abspath(prefix),
                   warnings=pre_warn, runs=[], files=[])
    mt_rows = {}      # (alter, type) -> (names, rows)
    csv_started = set()

    for j in jobs:
        meas, errors, warnings = parse_log(j["log"])
        if j["rc"] not in (0,) or errors or (j["raw"] is None and decks[j["alter"]].analyses):
            any_error = True
            if j["rc"] == "timeout":
                errors.append(f"timeout after {a.timeout}s")
            if j["raw"] is None and not errors:
                errors.append("ngspice produced no data (see run.log)")
        pt = j["point"]
        temper = try_eval(pt["temp"], j["env"])
        hdr = f"alter# {j['alter'] + 1}  temper= {pt['temp']}"
        if pt["sweep"]:
            hdr += f"  {pt['sweep'][0]}= {pt['sweep'][1]}"
        lis += ["", f" ****** {hdr}"]
        lis += [f" **error** {e}" for e in errors]
        run_meas = {}
        for atype, items in j["plan"].items():
            if not items:
                continue
            lis.append(f"   ***** {atype} measurements")
            env = dict(j["env"])
            names, row = [], []
            for name, r in items:
                if r[0] == "param":
                    val = try_eval(r[1], env)
                    extra = ""
                else:
                    val, extra = meas.get(name.lower(), (None, ""))
                if val is not None:
                    env[name.lower()] = val
                run_meas[name.lower()] = val
                names.append(name.lower())
                row.append(val)
                shown = "failed" if val is None else f"{val: .4E}"
                lis.append(f"   {name.lower()}= {shown}  {extra}".rstrip())
            lead_n, lead_v = [], []
            if pt["sweep"]:
                lead_n, lead_v = [pt["sweep"][0].lower()], [try_eval(pt["sweep"][1], j["env"])]
            key = (j["alter"], atype)
            cols = lead_n + names + ["temper", "alter#"]
            mt_rows.setdefault(key, (cols, []))[1].append(lead_v + row + [temper, j["alter"] + 1])

        # waveforms
        if j["raw"] and not a.no_csv:
            try:
                plots = sp.read_raw(j["raw"])
            except Exception as ex:  # noqa: BLE001
                plots = []
                errors.append(f"cannot read raw file: {ex}")
            seen = {}
            for p in plots:
                kind = sp.plot_kind(p["plotname"])
                seen[kind] = seen.get(kind, 0) + 1
                ext = WAVE_EXT.get(kind, kind)
                if seen[kind] > 1:  # ngspice: noise1 = spectrum, noise2 = integrated noise
                    ext = "noisetot" if kind == "noise" else f"{ext}_{seen[kind]}_"
                out = f"{prefix}.{ext}{j['alter']}.csv"
                if out not in csv_started:
                    open(out, "w").close()
                    csv_started.add(out)
                    summary["files"].append(os.path.abspath(out))
                h, d = sp.hspice_columns(p, a.ac_format)
                lead = [("temper", temper)]
                if pt["sweep"]:
                    lead.insert(0, (pt["sweep"][0].lower(), try_eval(pt["sweep"][1], j["env"])))
                sp.write_csv(out, h, d, lead=lead if len(jobs) > len(decks) or pt["sweep"] else None)

        summary["runs"].append(dict(alter=j["alter"] + 1, temper=temper, sweep=pt["sweep"],
                                    measures=run_meas, errors=errors, ngspice_warnings=warnings[:20],
                                    run_dir=os.path.abspath(j["dir"])))

    for (k, atype), (names, rows) in sorted(mt_rows.items()):
        path = f"{prefix}.{MEAS_EXT[atype]}{k}"
        sp.write_mt(path, title, names, rows, digits=a.digits)
        summary["files"].append(os.path.abspath(path))

    lis_path = prefix + ".lis"
    with open(lis_path, "w") as f:
        f.write("\n".join(lis) + "\n\n" + ("***** job aborted (see errors)" if any_error
                                          else "***** job concluded") + "\n")
    summary["files"].insert(0, os.path.abspath(lis_path))
    summary["ok"] = not any_error
    with open(prefix + ".summary.json", "w") as f:
        json.dump(summary, f, indent=2)

    # console report (short; details live in the files)
    print(f"runs: {len(jobs)}  alters: {len(decks)}  status: {'OK' if not any_error else 'ERROR'}")
    for w in pre_warn:
        print("warning:", w)
    for r in summary["runs"]:
        if r["errors"]:
            print(f"error in alter {r['alter']} temper {r['temper']} {r['sweep'] or ''}: {r['errors'][0]}"
                  f"  (log: {r['run_dir']}/run.log)")
    if len(jobs) <= 8:
        for r in summary["runs"]:
            if r["measures"]:
                ms = "  ".join(f"{n}={sp.fmt_num(v)}" for n, v in r["measures"].items())
                sw = f" {r['sweep'][0]}={r['sweep'][1]}" if r["sweep"] else ""
                print(f"  alter {r['alter']} T={r['temper']:g}{sw}: {ms}")
    print("files:")
    for p in summary["files"] + [os.path.abspath(prefix + ".summary.json")]:
        print("  " + p)
    sys.exit(1 if any_error else 0)


if __name__ == "__main__":
    main()
