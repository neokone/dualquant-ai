# Phase 5 — baselines et candidats sur données SYNTHÉTIQUES

> Données synthétiques (marche aléatoire, seed de `config/global_config.yaml`) :
> aucune affirmation de marché. Ce rapport prouve le fonctionnement de la chaîne
> et des protections, pas une rentabilité.

Commande : `poetry run python -I scripts/run_baselines.py --bars 10000` ; split chronologique 70 % IS / 30 % OOS ; paramètres pré-enregistrés (`src/dualquant/strategies/catalog.py`) ; capital et limites de risque de `config/`. Registre des essais : `research/experiments/phase5_synthetic.jsonl`.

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
| ENGINE_A_CRYPTO | buy_and_hold     | IN_SAMPLE     | BASE       |        5 |  1.17694   |     0.104135  |      0.00086 |  0.0251651  |   0.1008 |    2.8e-06  | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | buy_and_hold     | IN_SAMPLE     | DEGRADED   |        5 |  0.699782  |     0.141599  |      0.00078 |  0.0330292  |   0.1025 |    1.67e-06 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | buy_and_hold     | IN_SAMPLE     | STRESS     |        5 |  0.263519  |     0.232219  |      0.0016  |  0.0566214  |   0.1011 |    6.28e-07 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | buy_and_hold     | OUT_OF_SAMPLE | BASE       |        5 | -0.960074  |     0.098664  |      0.00082 |  0.00544045 |   0.0705 |   -5.34e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | buy_and_hold     | OUT_OF_SAMPLE | DEGRADED   |        5 | -0.964388  |     0.140794  |      0.00078 |  0.00725393 |   0.0704 |   -5.36e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | buy_and_hold     | OUT_OF_SAMPLE | STRESS     |        5 | -0.944296  |     0.238241  |      0.00165 |  0.0126944  |   0.0644 |   -5.25e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | IN_SAMPLE     | BASE       |       26 | -0.707374  |     0.514629  |      0.00424 | -0.00608505 |   0.0517 |   -1.68e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | IN_SAMPLE     | DEGRADED   |       34 |  0.0758009 |     0.91366   |      0.00492 |  0.00775952 |   0.0608 |    1.81e-07 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | IN_SAMPLE     | STRESS     |       24 | -0.493839  |     1.12428   |      0.0075  |  0.0135792  |   0.0647 |   -1.18e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | OUT_OF_SAMPLE | BASE       |       49 | -1.35589   |     0.934977  |      0.00802 |  0.00517233 |   0.0816 |   -7.54e-06 | REFUSED:RISK_DAILY_LOSS_LIMIT   |
| ENGINE_A_CRYPTO | trend_ema        | OUT_OF_SAMPLE | DEGRADED   |       45 | -1.50309   |     1.18765   |      0.00678 |  0.00689644 |   0.0802 |   -8.35e-06 | REFUSED:RISK_DAILY_LOSS_LIMIT   |
| ENGINE_A_CRYPTO | trend_ema        | OUT_OF_SAMPLE | STRESS     |        6 | -0.866627  |     0.298317  |      0.00205 |  0          |   0.0473 |   -4.82e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | IN_SAMPLE     | BASE       |        5 | -0.575223  |     0.0969026 |      0.0008  |  0          |   0.0312 |   -1.37e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | IN_SAMPLE     | DEGRADED   |        5 | -0.593607  |     0.134447  |      0.00074 |  0          |   0.0316 |   -1.41e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | IN_SAMPLE     | STRESS     |        5 | -0.633244  |     0.232554  |      0.0016  |  0          |   0.0327 |   -1.51e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | OUT_OF_SAMPLE | BASE       |       32 | -1.5472    |     0.592421  |      0.00508 |  0.00459762 |   0.0774 |   -8.6e-06  | REFUSED:RISK_DAILY_LOSS_LIMIT   |
| ENGINE_A_CRYPTO | range_breakout   | OUT_OF_SAMPLE | DEGRADED   |       32 | -1.71288   |     0.832202  |      0.00476 |  0.00603438 |   0.0856 |   -9.52e-06 | REFUSED:RISK_DAILY_LOSS_LIMIT   |
| ENGINE_A_CRYPTO | range_breakout   | OUT_OF_SAMPLE | STRESS     |       22 | -1.32594   |     0.98274   |      0.00695 |  0          |   0.0696 |   -7.37e-06 | REFUSED:RISK_DAILY_LOSS_LIMIT   |
| ENGINE_A_CRYPTO | mean_reversion_z | IN_SAMPLE     | BASE       |       48 | -0.616638  |     0.92567   |      0.00762 |  0.00486804 |   0.0761 |   -1.47e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | mean_reversion_z | IN_SAMPLE     | DEGRADED   |       58 | -1.3388    |     1.54949   |      0.00846 |  0.00730206 |   0.1045 |   -3.19e-06 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | mean_reversion_z | IN_SAMPLE     | STRESS     |       39 | -1.60369   |     1.77515   |      0.0121  |  0.0109531  |   0.1034 |   -3.82e-06 | REFUSED:RISK_DRAWDOWN_LIMIT     |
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
