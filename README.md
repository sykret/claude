# 오픈소스 SPICE 회로 시뮬레이션 & 공정 노드 비교 (ngspice)

HSPICE 라이선스 없이 **ngspice**로 아날로그/디지털 회로를 시뮬레이션하기 위한 작업 저장소입니다.
180nm 벌크 CMOS부터 FinFET, 3nm GAA, A5 CFET까지의 예측 모델(PTM 등)을 ngspice용 라이브러리로 정리하고,
이를 이용해 링 오실레이터의 노드별 성능·배선 영향을 분석합니다.
HSPICE 넷리스트를 그대로 돌려 HSPICE 형식 결과(`.mt0`, `.lis`)를 얻는 Claude Code 스킬도 포함되어 있습니다.

## 구성

| 경로 | 내용 |
|---|---|
| [`pdk/ptm45/`](pdk/ptm45/README.md) | PTM 45nm HP/LP (BSIM4) 모델과 `.lib` 래퍼, NMOS Id-Vg·인버터 테스트 |
| [`pdk/ptm/`](pdk/ptm/README.md) | PTM 벌크 180–22nm (`ptm.lib`), PTM-MG FinFET 20–7nm (`ptmmg.lib`, BSIM-CMG/OSDI) |
| [`pdk/gaa/`](pdk/gaa/README.md) | 3nm GAA 나노시트(GT3), A5 CFET(MATRIX-A5) BSIM-CMG 111.2.1 모델 |
| [`ringosc/`](ringosc/README.md) | 21단 링 오실레이터: 배선 RC parasitic 분석, 노드별(180nm–A5) 비교, 레이아웃(GDS)·HTML 리포트 |
| [`.claude/skills/hspice-ngspice/`](.claude/skills/hspice-ngspice/SKILL.md) | HSPICE 넷리스트 → ngspice 실행 → HSPICE 형식 결과(`.mt0/.ma0/.ms0`, `.lis`, CSV) |
| `hspice-ngspice.skill` | 위 스킬의 설치용 패키지 |
| [`bench/model_speed/`](bench/model_speed/README.md) | 시뮬레이션 속도 비교: BSIM4 내장 vs OSDI, BSIM4 vs BSIM-CMG |
| `craft/` | RC 필터 인터랙티브 페이지(`rc-playground.html`)와 Playwright 스크린샷 스크립트 |
| `rc.sp`, `rc2.sp`, `rctest.py`, `test.py` | 초기 RC 회로 예제 (ahkab 극점/영점 해석) |
| `patches/` | ahkab 0.18을 Python 3.12+/NumPy 2에서 쓰기 위한 패치 |

## 빠른 시작

```bash
sudo apt-get install -y ngspice        # 또는 bash .claude/skills/hspice-ngspice/scripts/install_ngspice.sh

make ptm45      # PTM 45nm 모델 테스트 (NMOS Id-Vg, 인버터)
make ringosc    # 링 오실레이터 스윕 (결과: ringosc/results/)
make nodes      # 노드별 레이아웃 + 시뮬레이션 + HTML 리포트 (ringosc/report/index.html)
make gaa        # GAA/CFET 모델 테스트 (OSDI 지원 ngspice와 OpenVAF 필요)

make setup      # (선택) 패치된 ahkab 설치 후
make test       # rc.sp 극점/영점 해석
```

FinFET·GAA·CFET 모델(BSIM-CMG)은 ngspice-42 Ubuntu 패키지로는 돌릴 수 없습니다.
`--enable-osdi`로 빌드한 ngspice 45 이상과 [OpenVAF-Reloaded](https://github.com/OpenVAF/OpenVAF-Reloaded)가
필요합니다. 자세한 절차는 각 `pdk/*/README.md`에 있습니다.

## HSPICE 넷리스트 실행 (hspice-ngspice 스킬)

```bash
python3 .claude/skills/hspice-ngspice/scripts/hspice_run.py deck.sp -o out/deck -j 8
python3 .claude/skills/hspice-ngspice/scripts/spicepost.py compare hspice/deck.mt0 out/deck.mt0 --rtol 0.02
```

`.meas`, `.alter`, `.temp` 목록, `sweep`, AC의 `v()`/`vp()` 의미 차이, TNOM 25 °C 기본값을 자동으로 맞춰 줍니다.
지원 범위와 한계는 [`compat.md`](.claude/skills/hspice-ngspice/references/compat.md)를 참고하세요.
Claude Code에서는 "이 .sp 돌려줘"처럼 요청하면 스킬이 사용됩니다.

## 주요 결과

**21단 링 오실레이터, 레이아웃 parasitic 포함** (`ringosc/results_nodes/summary.txt`)

| 노드 | VDD [V] | f (배선 없음) [GHz] | f (레이아웃) [GHz] | 배선 손실 | 에너지/주기 [fJ] | 면적 [µm²] |
|---|---|---|---|---|---|---|
| 180nm bulk | 1.80 | 0.51 | 0.44 | 13% | 702 | 107 |
| 45nm HP | 1.00 | 3.42 | 2.69 | 21% | 27.6 | 6.69 |
| 22nm HP | 0.80 | 4.04 | 3.13 | 22% | 7.8 | 1.60 |
| 7nm FinFET HP | 0.70 | 40.6 | 23.0 | 43% | 1.9 | 0.59 |
| 3nm GAA HP | 0.70 | 6.8 | 6.0 | 12% | 6.7 | 0.26 |
| A5 CFET HP | 0.70 | 19.7 | 15.8 | 20% | 2.9 | 0.12 |

- 45nm에서는 단당 배선 1 µm(약 0.18 fF)만 붙어도 주파수가 16% 떨어집니다. 인버터 자체 부하가 약 1 fF로 작기 때문입니다.
- PTM-MG FinFET은 parasitic 커패시턴스가 거의 없어 낙관적인 결과가 나옵니다. GT3 GAA는 게이트 커패시턴스가 약 5배 커서 더 느립니다.
  자세한 내용은 [`pdk/gaa/README.md`](pdk/gaa/README.md)를 참고하세요.

## 모델 출처와 라이선스

- PTM / PTM-MG: Arizona State Univ. / Univ. of Minnesota ([mec.umn.edu/ptm](https://mec.umn.edu/ptm))
- GT3 3nm GAA: Georgia Tech, BSD-3 (`pdk/gaa/models/gt3/LICENSE`)
- MATRIX-A5 CFET: 학술·비상업 용도 한정이라 저장소에 포함하지 않았습니다. `pdk/gaa/tools/fetch_matrix.sh`로 받습니다.
- BSIM-CMG Verilog-A: ECL-2.0 (`pdk/*/osdi/*/LICENSE.txt`)

## 알려진 문제

- `test.py`는 아직 Python 2 문법이라 Python 3에서 실행되지 않습니다. `rctest.py`는 포팅을 마쳤습니다.
- `rc2.sp`에 소자 이름 `r_1_2`가 두 번 정의되어 있어, ngspice와 HSPICE 모두 오류를 냅니다.
