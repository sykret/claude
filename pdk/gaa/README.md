# GAA nanosheet (3nm) and CFET (A5) BSIM-CMG models for ngspice

Open BSIM-CMG nanosheet cards (HSPICE level 72, version 111.2.1, `GEOMOD=5`) converted for ngspice with OSDI.
The device names are always `nch` / `pch`. The ring-oscillator study in `ringosc/` uses these libraries for its 3nm GAA and A5 CFET nodes.

| Library | Sections | Source | Licence |
|---|---|---|---|
| `gaa.lib`  | `g3rvt`, `g3lvt` | [GT3](https://github.com/azadnaeemi/GT3) 3nm GAAFET PDK, Georgia Tech | BSD-3 (cards vendored in `models/gt3/`, with `LICENSE`) |
| `cfet.lib` | `a5svt`, `a5lvt`, `a5ulvt` | [MATRIX-A5](https://github.com/MATRIX-PDK/MATRIX-PDK-CFET-A5-V1) 2-tier CFET PDK, Georgia Tech | academic / non-commercial only, **not vendored**: run `tools/fetch_matrix.sh` |

Both libraries model 3 stacked sheets per device, with nominal VDD = 0.7 V. The standard-cell device sizes are:

- GT3: L = 15 nm, WGAA = 21 nm (6-track cell, 144 nm high)
- A5 CFET: L = 12 nm, WGAA = 11 nm (4-track cell, 72 nm high, nFET stacked on pFET, backside power)

MATRIX-A5 targets an A5 (5 Å) class CFET. I did not find a public 2nm CFET model.

## Setup

1. **Model.** These cards need BSIM-CMG 111.2.1, which adds the nanosheet geometry `GEOMOD=5`. The 111.0.0 model used for PTM-MG in `pdk/ptm` does not have it.
   - The source is the ngspice-maintained Verilog-A in `osdi/bsimcmg-111.2.1/`, taken from [dwarning/VA-Models](https://github.com/dwarning/VA-Models) (ECL-2.0).
   - Compile it with OpenVAF-Reloaded:
     ```sh
     openvaf-r osdi/bsimcmg-111.2.1/bsimcmg.va -o osdi/bsimcmg112.osdi
     ```
2. **CFET cards.** Run `sh tools/fetch_matrix.sh`. It fetches the MATRIX-A5 TT cards at a pinned commit into `models/matrix_a5/` (ignored by git), then runs `tools/convert_gaa.py`.
3. **Conversion.** `python3 tools/convert_gaa.py` regenerates `gaa.lib` and `cfet.lib`.
   - It drops parameters that BSIM-CMG 111.2.1 does not define, such as HSPICE binning limits `lmin`/`lmax`, `version`, and the legacy `capmod`/`coremod`/`fech`.
   - The dropped list is in each library header.

## Usage

```spice
.lib "/path/to/pdk/gaa/gaa.lib" g3lvt
N1 out in 0   0   nch L=15n WGAA=21n        $ OSDI devices use the N prefix
N2 out in vdd vdd pch L=15n WGAA=21n
.control
pre_osdi /path/to/pdk/gaa/osdi/bsimcmg112.osdi
.endc
```

## Check: Ion / Ioff per device (`tests/idvg_gaa.sh`, ngspice-45.2 + OSDI, |Vgs| = |Vds| = 0.7 V)

| Section | L [nm] | WGAA [nm] | Ion_n [uA] | Ioff_n [nA] | Ion_p [uA] | Ioff_p [nA] |
|---|---|---|---|---|---|---|
| g3rvt  | 15 | 21 | 100.7 | 0.304 | 63.9  | 0.332 |
| g3lvt  | 15 | 21 | 121.7 | 3.133 | 79.4  | 4.936 |
| a5svt  | 12 | 11 | 88.3  | 0.005 | 79.4  | 0.007 |
| a5lvt  | 12 | 11 | 109.0 | 0.051 | 101.6 | 0.107 |
| a5ulvt | 12 | 11 | 126.9 | 0.401 | 112.8 | 0.439 |

## Notes

- **Gate capacitance.** GT3 devices drive about the same current as a PTM-MG 7nm fin, but have about 5× its gate capacitance (Cgg 0.150 vs 0.029 fF).
  - So circuits built with them are slower than PTM-MG FinFET circuits.
  - PTM-MG is the optimistic one: it carries almost no parasitic capacitance.
- **MATRIX-A5 card origin.** The card header calls it a "PTM-MG 7nm HP -> GAA base card", so some of its device characteristics may come from PTM-MG.
- **FreePDK3 (NCSU) not used.** Its 3nm cards also exist, but its release notes describe them as a preliminary single-sheet model with no source or drain regions, whose performance looks better than expected.
