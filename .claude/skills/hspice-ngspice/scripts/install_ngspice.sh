#!/usr/bin/env bash
# Install ngspice (>= 36 needed for 'set ngbehavior=hsa') and check numpy.
# Safe to re-run: does nothing if a recent ngspice is already on PATH.
set -euo pipefail

need=36
have_ver() { ngspice -v 2>/dev/null | sed -n 's/.*ngspice-\([0-9]\+\).*/\1/p' | head -1; }

if command -v ngspice >/dev/null 2>&1 && [ "$(have_ver)" -ge "$need" ] 2>/dev/null; then
  echo "ngspice-$(have_ver) already installed: $(command -v ngspice)"
else
  SUDO=""; [ "$(id -u)" -ne 0 ] && command -v sudo >/dev/null && SUDO="sudo"
  if command -v apt-get >/dev/null; then
    $SUDO apt-get install -y ngspice || { $SUDO apt-get update && $SUDO apt-get install -y ngspice; }
  elif command -v dnf >/dev/null; then
    $SUDO dnf install -y ngspice
  elif command -v brew >/dev/null; then
    brew install ngspice
  elif command -v conda >/dev/null; then
    conda install -y -c conda-forge ngspice
  else
    echo "No package manager found. Build from source: https://ngspice.sourceforge.io/download.html" >&2
    exit 1
  fi
  v="$(have_ver)"
  echo "installed ngspice-$v"
  if [ "${v:-0}" -lt "$need" ]; then
    echo "warning: ngspice-$v is older than $need; HSPICE mode (ngbehavior=hsa) may be incomplete." >&2
    echo "         Try conda-forge (conda install -c conda-forge ngspice) for a newer build." >&2
  fi
fi

python3 -c "import numpy" 2>/dev/null || python3 -m pip install --quiet numpy
echo "numpy OK"
