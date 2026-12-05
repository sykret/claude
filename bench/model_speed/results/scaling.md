# Per-device model cost (DC sweep, 10/50/200/800 parallel NMOS, linear fit)

| model | technology | µs / device / iteration | × BSIM4 built-in | fixed µs / iteration | µs/iter @10 | µs/iter @50 | µs/iter @200 | µs/iter @800 |
|---|---|---|---|---|---|---|---|---|
| BSIM4 4.8 built-in (C) | PTM 45nm HP | 0.67 | 1.0 | 85 | 100 | 112 | 216 | 624 |
| BSIM4 4.8 OSDI | PTM 45nm HP | 5.09 | 7.6 | 33 | 130 | 203 | 1095 | 4098 |
| BSIM-CMG 111.0 OSDI | PTM-MG 7nm FinFET HP | 3.24 | 4.8 | 60 | 136 | 188 | 692 | 2656 |
| BSIM-CMG 111.2.1 OSDI | GT3 3nm GAA LVT | 3.45 | 5.1 | 56 | 136 | 196 | 729 | 2824 |
