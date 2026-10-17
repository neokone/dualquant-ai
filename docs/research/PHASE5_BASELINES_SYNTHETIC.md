# Phase 5 — baselines et candidats sur données SYNTHÉTIQUES

> Données synthétiques (marche aléatoire, seed de `config/global_config.yaml`) :
> aucune affirmation de marché. Ce rapport prouve le fonctionnement de la chaîne
> et des protections, pas une rentabilité.

Commande : `poetry run python -I scripts/run_baselines.py --dataset synthetic` ; split chronologique 70 % IS / 30 % OOS ; paramètres pré-enregistrés (`src/dualquant/strategies/catalog.py`) ; capital et limites de risque de `config/`. Registre des essais : `research/experiments/phase5_synthetic.jsonl` (tête `2b19d9ab6c1bfd50`).

## Verdicts

| Moteur | Candidat | Verdict | Raisons |
|---|---|---|---|
| ENGINE_A_CRYPTO | trend_ema | SOFTWARE_TEST_ONLY | synthetic data: no market claim possible |
| ENGINE_A_CRYPTO | range_breakout | SOFTWARE_TEST_ONLY | synthetic data: no market claim possible |
| ENGINE_A_CRYPTO | mean_reversion_z | SOFTWARE_TEST_ONLY | synthetic data: no market claim possible |
| ENGINE_B_GOLD | trend_ema | SOFTWARE_TEST_ONLY | synthetic data: no market claim possible |
| ENGINE_B_GOLD | range_breakout | SOFTWARE_TEST_ONLY | synthetic data: no market claim possible |
| ENGINE_B_GOLD | mean_reversion_z | SOFTWARE_TEST_ONLY | synthetic data: no market claim possible |

## Résultats par essai

| engine          | strategy         | split         | scenario   |   trades |    net_pnl |   commissions |   spread_est |       carry |   max_dd |   usd_per_s | top_refusal                     |
|:----------------|:-----------------|:--------------|:-----------|---------:|-----------:|--------------:|-------------:|------------:|---------:|------------:|:--------------------------------|
| ENGINE_A_CRYPTO | flat             | IN_SAMPLE     | BASE       |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | IN_SAMPLE     | DEGRADED   |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | IN_SAMPLE     | STRESS     |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | OUT_OF_SAMPLE | BASE       |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | OUT_OF_SAMPLE | DEGRADED   |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | OUT_OF_SAMPLE | STRESS     |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | buy_and_hold     | IN_SAMPLE     | BASE       |        5 |  1.20006   |     0.096972  |      0.0008  |  0.00880778 |   0.1013 |    2.86e-06 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | buy_and_hold     | IN_SAMPLE     | DEGRADED   |        5 |  0.721251  |     0.141599  |      0.00078 |  0.0115602  |   0.102  |    1.72e-06 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | buy_and_hold     | IN_SAMPLE     | STRESS     |        5 |  0.300323  |     0.232219  |      0.0016  |  0.0198175  |   0.1003 |    7.15e-07 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | buy_and_hold     | OUT_OF_SAMPLE | BASE       |        5 | -0.956538  |     0.098664  |      0.00082 |  0.00190416 |   0.0703 |   -5.32e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | buy_and_hold     | OUT_OF_SAMPLE | DEGRADED   |        5 | -0.959673  |     0.140794  |      0.00078 |  0.00253887 |   0.0702 |   -5.33e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | buy_and_hold     | OUT_OF_SAMPLE | STRESS     |        5 | -0.936044  |     0.238241  |      0.00165 |  0.00444303 |   0.064  |   -5.2e-06  | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | IN_SAMPLE     | BASE       |       26 | -0.711329  |     0.514629  |      0.00424 | -0.00212977 |   0.0519 |   -1.69e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | IN_SAMPLE     | DEGRADED   |       34 |  0.0808446 |     0.91366   |      0.00492 |  0.00271583 |   0.0608 |    1.93e-07 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | IN_SAMPLE     | STRESS     |       24 | -0.485013  |     1.12428   |      0.0075  |  0.00475271 |   0.0647 |   -1.15e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | OUT_OF_SAMPLE | BASE       |       49 | -1.35253   |     0.934977  |      0.00802 |  0.00181031 |   0.0816 |   -7.52e-06 | REFUSED:RISK_DAILY_LOSS_LIMIT   |
| ENGINE_A_CRYPTO | trend_ema        | OUT_OF_SAMPLE | DEGRADED   |       45 | -1.4986    |     1.18765   |      0.00678 |  0.00241375 |   0.08   |   -8.33e-06 | REFUSED:RISK_DAILY_LOSS_LIMIT   |
| ENGINE_A_CRYPTO | trend_ema        | OUT_OF_SAMPLE | STRESS     |        6 | -0.866627  |     0.298317  |      0.00205 |  0          |   0.0473 |   -4.82e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | IN_SAMPLE     | BASE       |        5 | -0.575223  |     0.0969026 |      0.0008  |  0          |   0.0312 |   -1.37e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | IN_SAMPLE     | DEGRADED   |        5 | -0.593607  |     0.134447  |      0.00074 |  0          |   0.0316 |   -1.41e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | IN_SAMPLE     | STRESS     |        5 | -0.633244  |     0.232554  |      0.0016  |  0          |   0.0327 |   -1.51e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | OUT_OF_SAMPLE | BASE       |       32 | -1.54421   |     0.592421  |      0.00508 |  0.00160917 |   0.0772 |   -8.58e-06 | REFUSED:RISK_DAILY_LOSS_LIMIT   |
| ENGINE_A_CRYPTO | range_breakout   | OUT_OF_SAMPLE | DEGRADED   |       32 | -1.70895   |     0.832202  |      0.00476 |  0.00211203 |   0.0854 |   -9.5e-06  | REFUSED:RISK_DAILY_LOSS_LIMIT   |
| ENGINE_A_CRYPTO | range_breakout   | OUT_OF_SAMPLE | STRESS     |       22 | -1.32594   |     0.98274   |      0.00695 |  0          |   0.0696 |   -7.37e-06 | REFUSED:RISK_DAILY_LOSS_LIMIT   |
| ENGINE_A_CRYPTO | mean_reversion_z | IN_SAMPLE     | BASE       |       48 | -0.613474  |     0.92567   |      0.00762 |  0.00170381 |   0.0761 |   -1.46e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | mean_reversion_z | IN_SAMPLE     | DEGRADED   |       58 | -1.33406   |     1.54949   |      0.00846 |  0.00255572 |   0.1043 |   -3.18e-06 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | mean_reversion_z | IN_SAMPLE     | STRESS     |       39 | -1.59657   |     1.77515   |      0.0121  |  0.00383358 |   0.103  |   -3.8e-06  | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | mean_reversion_z | OUT_OF_SAMPLE | BASE       |       39 | -1.39376   |     0.717478  |      0.00598 |  0          |   0.078  |   -7.75e-06 | REFUSED:RISK_DAILY_LOSS_LIMIT   |
| ENGINE_A_CRYPTO | mean_reversion_z | OUT_OF_SAMPLE | DEGRADED   |       35 | -1.50139   |     0.906394  |      0.00504 |  0          |   0.0822 |   -8.34e-06 | REFUSED:RISK_DAILY_LOSS_LIMIT   |
| ENGINE_A_CRYPTO | mean_reversion_z | OUT_OF_SAMPLE | STRESS     |       29 | -1.58238   |     1.28936   |      0.00895 |  0          |   0.0836 |   -8.79e-06 | REFUSED:RISK_DAILY_LOSS_LIMIT   |
| ENGINE_B_GOLD   | flat             | IN_SAMPLE     | BASE       |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | flat             | IN_SAMPLE     | DEGRADED   |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | flat             | IN_SAMPLE     | STRESS     |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | flat             | OUT_OF_SAMPLE | BASE       |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | flat             | OUT_OF_SAMPLE | DEGRADED   |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | flat             | OUT_OF_SAMPLE | STRESS     |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | buy_and_hold     | IN_SAMPLE     | BASE       |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | buy_and_hold     | IN_SAMPLE     | DEGRADED   |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | buy_and_hold     | IN_SAMPLE     | STRESS     |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | buy_and_hold     | OUT_OF_SAMPLE | BASE       |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | buy_and_hold     | OUT_OF_SAMPLE | DEGRADED   |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | buy_and_hold     | OUT_OF_SAMPLE | STRESS     |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | trend_ema        | IN_SAMPLE     | BASE       |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | trend_ema        | IN_SAMPLE     | DEGRADED   |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | trend_ema        | IN_SAMPLE     | STRESS     |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | trend_ema        | OUT_OF_SAMPLE | BASE       |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | trend_ema        | OUT_OF_SAMPLE | DEGRADED   |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | trend_ema        | OUT_OF_SAMPLE | STRESS     |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | range_breakout   | IN_SAMPLE     | BASE       |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | range_breakout   | IN_SAMPLE     | DEGRADED   |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | range_breakout   | IN_SAMPLE     | STRESS     |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | range_breakout   | OUT_OF_SAMPLE | BASE       |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | range_breakout   | OUT_OF_SAMPLE | DEGRADED   |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | range_breakout   | OUT_OF_SAMPLE | STRESS     |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | mean_reversion_z | IN_SAMPLE     | BASE       |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | mean_reversion_z | IN_SAMPLE     | DEGRADED   |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | mean_reversion_z | IN_SAMPLE     | STRESS     |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | mean_reversion_z | OUT_OF_SAMPLE | BASE       |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | mean_reversion_z | OUT_OF_SAMPLE | DEGRADED   |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | mean_reversion_z | OUT_OF_SAMPLE | STRESS     |        0 |  0         |     0         |      0       |  0          |   0      |    0        |                                 |
