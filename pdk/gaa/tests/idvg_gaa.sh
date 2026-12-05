#!/bin/sh
# Ion / Ioff per device (standard-cell geometry) for every GAA / CFET section.
# |Vgs| = |Vds| = VDD. Needs ngspice with OSDI ($NGSPICE) and osdi/bsimcmg112.osdi.
ROOT=$(cd "$(dirname "$0")/.." && pwd)
NGSPICE=${NGSPICE:-/opt/ngspice-osdi/bin/ngspice}
T=$(mktemp -d)
printf "%-7s %5s %4s %6s %10s %10s %10s %10s\n" sec L WGAA VDD "Ion_n[uA]" "Ioff_n[nA]" "Ion_p[uA]" "Ioff_p[nA]"
for spec in gaa:g3rvt:15:21 gaa:g3lvt:15:21 cfet:a5svt:12:11 cfet:a5lvt:12:11 cfet:a5ulvt:12:11; do
  IFS=: read lib sec l w <<E
$spec
E
  [ -f "$ROOT/$lib.lib" ] || { echo "$sec: $lib.lib missing (run tools/fetch_matrix.sh)"; continue; }
  v=0.7
  cat > "$T/t.sp" <<S
.lib "$ROOT/$lib.lib" $sec
VD d 0 $v
VG g 0 $v
N1 d g 0 0 nch L=${l}n WGAA=${w}n
VDP dp 0 -$v
VGP gp 0 -$v
N2 dp gp 0 0 pch L=${l}n WGAA=${w}n
.control
pre_osdi $ROOT/osdi/bsimcmg112.osdi
op
echo R1 \$&i(VD) \$&i(VDP)
alter VG 0
alter VGP 0
op
echo R2 \$&i(VD) \$&i(VDP)
.endc
.end
S
  (cd "$T" && "$NGSPICE" -b t.sp 2>/dev/null) | awk -v s=$sec -v l=$l -v w=$w -v v=$v '
    /^R1/{a=-$2*1e6; b=$3*1e6} /^R2/{c=-$2*1e9; d=$3*1e9}
    END{printf "%-7s %5s %4s %6s %10.1f %10.3f %10.1f %10.3f\n", s, l, w, v, a, c, b, d}'
done
rm -rf "$T"
