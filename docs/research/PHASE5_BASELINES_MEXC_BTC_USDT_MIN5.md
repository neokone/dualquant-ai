# Phase 5 — baselines et candidats sur données RÉELLES (mexc_btc_usdt_min5)

> Simulation historique sur données réelles MEXC (`docs/research/DATA_SOURCES.md`) : spec et frais
> observés le 2026-10-16 appliqués rétroactivement, spread estimé à 1 tick, funding observé.
> Un résultat passé simulé n'est pas une promesse de résultat futur.

Données : BTC_USDT_Min5_20251021T1905_20261016T2340: 103736 bars of 0 days 00:05:00, 2025-10-21 19:05 → 2026-10-16 23:40 UTC ; 1080 règlements de funding observés.

Commande : `poetry run python -I scripts/run_baselines.py --dataset mexc_btc_usdt_min5` ; split chronologique 70 % IS / 30 % OOS ; paramètres pré-enregistrés (`src/dualquant/strategies/catalog.py`) ; capital et limites de risque de `config/`. Registre des essais : `research/experiments/phase5_mexc_btc_usdt_min5.jsonl` (tête `e90c026ca03b9ea8`).

## Verdicts

| Moteur | Candidat | Verdict | Raisons |
|---|---|---|---|
| ENGINE_A_CRYPTO | trend_ema | REJECTED | DEGRADED: 15 trades < 30; DEGRADED: OOS net -0.241637 <= best baseline 0.000000; STRESS: 5 trades < 30; STRESS: OOS net -0.626820 <= best baseline 0.000000 |
| ENGINE_A_CRYPTO | range_breakout | NOT_VALIDATED | DEGRADED: 15 trades < 30; STRESS: 15 trades < 30 |
| ENGINE_A_CRYPTO | mean_reversion_z | REJECTED | DEGRADED: OOS net -2.026584 <= best baseline 0.000000; STRESS: OOS net -2.026248 <= best baseline 0.000000 |

## Résultats par essai

| engine          | strategy         | split         | scenario   |   trades |    net_pnl |   commissions |   spread_est |        carry |   max_dd |   usd_per_s | top_refusal                     |
|:----------------|:-----------------|:--------------|:-----------|---------:|-----------:|--------------:|-------------:|-------------:|---------:|------------:|:--------------------------------|
| ENGINE_A_CRYPTO | flat             | IN_SAMPLE     | BASE       |        0 |  0         |     0         |      0       |  0           |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | IN_SAMPLE     | DEGRADED   |        0 |  0         |     0         |      0       |  0           |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | IN_SAMPLE     | STRESS     |        0 |  0         |     0         |      0       |  0           |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | OUT_OF_SAMPLE | BASE       |        0 |  0         |     0         |      0       |  0           |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | OUT_OF_SAMPLE | DEGRADED   |        0 |  0         |     0         |      0       |  0           |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | OUT_OF_SAMPLE | STRESS     |        0 |  0         |     0         |      0       |  0           |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | buy_and_hold     | IN_SAMPLE     | BASE       |        5 | -1.17145   |     0.0611184 |      0.00028 | -0.00108278  |   0.0586 |   -5.38e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | buy_and_hold     | IN_SAMPLE     | DEGRADED   |        5 | -1.20157   |     0.0916777 |      0.00028 | -0.00162417  |   0.0601 |   -5.52e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | buy_and_hold     | IN_SAMPLE     | STRESS     |        5 | -1.10066   |     0.157252  |      0.0006  | -0.00243625  |   0.055  |   -5.05e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | buy_and_hold     | OUT_OF_SAMPLE | BASE       |       10 | -0.732508  |     0.186078  |      0.00152 |  0.0421794   |   0.104  |   -7.85e-08 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | buy_and_hold     | OUT_OF_SAMPLE | DEGRADED   |       10 | -1.11132   |     0.252868  |      0.00138 |  0.0535301   |   0.1029 |   -1.19e-07 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | buy_and_hold     | OUT_OF_SAMPLE | STRESS     |       10 | -0.998142  |     0.440305  |      0.003   |  0.105126    |   0.098  |   -1.07e-07 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | IN_SAMPLE     | BASE       |       11 | -0.266728  |     0.200209  |      0.00092 |  0.000499372 |   0.0422 |   -1.22e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | IN_SAMPLE     | DEGRADED   |       11 | -0.291835  |     0.287332  |      0.00088 |  0.000343016 |   0.0447 |   -1.34e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | IN_SAMPLE     | STRESS     |       11 | -0.400982  |     0.522346  |      0.002   |  0.000686031 |   0.0476 |   -1.84e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | OUT_OF_SAMPLE | BASE       |       15 | -0.165927  |     0.20728   |      0.00172 | -0.00162249  |   0.0555 |   -1.78e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | OUT_OF_SAMPLE | DEGRADED   |       15 | -0.241637  |     0.299899  |      0.00166 | -0.00198279  |   0.0576 |   -2.59e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | OUT_OF_SAMPLE | STRESS     |        5 | -0.62682   |     0.183497  |      0.0013  | -0.00179752  |   0.0413 |   -6.71e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | IN_SAMPLE     | BASE       |        7 | -0.269886  |     0.112821  |      0.00052 | -0.00216486  |   0.0356 |   -1.24e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | IN_SAMPLE     | DEGRADED   |        7 | -0.268506  |     0.156264  |      0.00048 | -0.00324729  |   0.0353 |   -1.23e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | IN_SAMPLE     | STRESS     |        7 | -0.312082  |     0.286527  |      0.0011  | -0.00649459  |   0.0366 |   -1.43e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | OUT_OF_SAMPLE | BASE       |       15 |  0.35023   |     0.245504  |      0.00204 | -0.00418411  |   0.0418 |    3.75e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | OUT_OF_SAMPLE | DEGRADED   |       15 |  0.253818  |     0.357438  |      0.00198 | -0.00582523  |   0.0434 |    2.72e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | OUT_OF_SAMPLE | STRESS     |       15 |  0.0395882 |     0.591652  |      0.0041  | -0.0100907   |   0.0404 |    4.24e-09 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | mean_reversion_z | IN_SAMPLE     | BASE       |       67 | -2.11008   |     1.44744   |      0.00652 |  0.000491783 |   0.1055 |   -9.69e-08 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | mean_reversion_z | IN_SAMPLE     | DEGRADED   |       60 | -2.02848   |     1.80432   |      0.00544 |  0.000737674 |   0.1014 |   -9.31e-08 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | mean_reversion_z | IN_SAMPLE     | STRESS     |       46 | -2.02904   |     1.96689   |      0.00745 |  0.00490008  |   0.1015 |   -9.31e-08 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | mean_reversion_z | OUT_OF_SAMPLE | BASE       |       40 | -2.03251   |     0.847695  |      0.00686 | -0.00591342  |   0.1016 |   -2.18e-07 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | mean_reversion_z | OUT_OF_SAMPLE | DEGRADED   |       38 | -2.02658   |     1.12562   |      0.00608 |  0           |   0.1013 |   -2.17e-07 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | mean_reversion_z | OUT_OF_SAMPLE | STRESS     |       34 | -2.02625   |     1.57963   |      0.0107  |  0           |   0.1013 |   -2.17e-07 | REFUSED:RISK_DRAWDOWN_LIMIT     |
