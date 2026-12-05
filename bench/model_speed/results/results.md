# Model speed (ngspice-47, single thread, median of 3)

| model | technology | bench | devices | µs / device eval | × BSIM4 built-in | load share | ms / period | points / period | iters / point | total [s] |
|---|---|---|---|---|---|---|---|---|---|---|
| BSIM4 4.8 built-in (C) | PTM 45nm HP | dc | 50 | 2.40 | 1.00 | 89% | nan | nan | nan | 0.54 |
| BSIM4 4.8 built-in (C) | PTM 45nm HP | ro21 | 42 | 2.92 | 1.00 | 88% | 44.9 | 98 | 3.28 | 1.15 |
| BSIM4 4.8 built-in (C) | PTM 45nm HP | ro101 | 202 | 1.22 | 1.00 | 81% | 184.2 | 116 | 5.18 | 3.97 |
| BSIM4 4.8 OSDI | PTM 45nm HP | dc | 50 | 4.31 | 1.80 | 95% | nan | nan | nan | 0.91 |
| BSIM4 4.8 OSDI | PTM 45nm HP | ro21 | 42 | 4.70 | 1.61 | 94% | 80.3 | 98 | 3.90 | 2.06 |
| BSIM4 4.8 OSDI | PTM 45nm HP | ro101 | 202 | 5.81 | 4.77 | 95% | 887.5 | 116 | 6.21 | 19.20 |
| BSIM-CMG 111.0 OSDI | PTM-MG 7nm FinFET HP | dc | 50 | 3.94 | 1.64 | 96% | nan | nan | nan | 0.82 |
| BSIM-CMG 111.0 OSDI | PTM-MG 7nm FinFET HP | ro21 | 42 | 4.57 | 1.57 | 97% | 2185.8 | 423 | 26.15 | 54.58 |
| BSIM-CMG 111.0 OSDI | PTM-MG 7nm FinFET HP | ro101 | 202 | 3.78 | 3.10 | 97% | 41432.0 | 1829 | 28.65 | 1036.56 |
| BSIM-CMG 111.2.1 OSDI | GT3 3nm GAA LVT | dc | 50 | 4.13 | 1.72 | 99% | nan | nan | nan | 0.84 |
| BSIM-CMG 111.2.1 OSDI | GT3 3nm GAA LVT | ro21 | 42 | 4.67 | 1.60 | 97% | 77.8 | 101 | 3.80 | 1.93 |
| BSIM-CMG 111.2.1 OSDI | GT3 3nm GAA LVT | ro101 | 202 | 3.77 | 3.09 | 98% | 598.3 | 121 | 6.34 | 12.38 |

CPU: Intel(R) Xeon(R) Processor @ 2.10GHz (4 threads)
