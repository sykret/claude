#!/bin/sh
# Fetch the MATRIX-A5 CFET BSIM-CMG cards (not vendored: academic / non-commercial licence)
# and build cfet.lib. Run from anywhere.
set -e
ROOT=$(cd "$(dirname "$0")/.." && pwd)
REV=56b467142c870284eb0cec1e89a680522e7a171d
TMP=$(mktemp -d)
git clone -q --filter=blob:none --sparse https://github.com/MATRIX-PDK/MATRIX-PDK-CFET-A5-V1 "$TMP/m"
cd "$TMP/m" && git checkout -q $REV && git sparse-checkout set MATRIX_A5_CFET_base/models
mkdir -p "$ROOT/models/matrix_a5"
cp MATRIX_A5_CFET_base/models/GT_A5_TT.inc LICENSE "$ROOT/models/matrix_a5/"
rm -rf "$TMP"
echo "Fetched MATRIX-A5 TT cards. Licence: academic and non-commercial use only (models/matrix_a5/LICENSE)."
python3 "$ROOT/tools/convert_gaa.py"
