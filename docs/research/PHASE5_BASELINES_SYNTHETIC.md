# Phase 5 — baselines et candidats sur données SYNTHÉTIQUES

> Données synthétiques (marche aléatoire, seed de `config/global_config.yaml`) :
> aucune affirmation de marché. Ce rapport prouve le fonctionnement de la chaîne
> et des protections, pas une rentabilité.

Commande : `poetry run python -I scripts/run_baselines.py --dataset synthetic` ; split chronologique 70 % IS / 30 % OOS ; paramètres pré-enregistrés (`src/dualquant/strategies/catalog.py`) ; capital et limites de risque de `config/`. Registre des essais : `research/experiments/phase5_synthetic.jsonl` (tête `bfcb21a70de891ce`).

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

| engine          | strategy         | split         | scenario   |   trades |    net_pnl |   commissions |   spread_est |      carry |   max_dd |   usd_per_s | top_refusal                     |
|:----------------|:-----------------|:--------------|:-----------|---------:|-----------:|--------------:|-------------:|-----------:|---------:|------------:|:--------------------------------|
| ENGINE_A_CRYPTO | flat             | IN_SAMPLE     | BASE       |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | IN_SAMPLE     | DEGRADED   |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | IN_SAMPLE     | STRESS     |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | OUT_OF_SAMPLE | BASE       |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | OUT_OF_SAMPLE | DEGRADED   |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | OUT_OF_SAMPLE | STRESS     |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | buy_and_hold     | IN_SAMPLE     | BASE       |        5 | -1.01589   |     0.085393  |      0.0007  | 0.00149084 |   0.0754 |   -2.42e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | buy_and_hold     | IN_SAMPLE     | DEGRADED   |        5 | -0.993336  |     0.12074   |      0.00066 | 0.00223626 |   0.0737 |   -2.37e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | buy_and_hold     | IN_SAMPLE     | STRESS     |        5 | -0.871465  |     0.217981  |      0.0015  | 0.00383358 |   0.0625 |   -2.08e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | buy_and_hold     | OUT_OF_SAMPLE | BASE       |        5 | -0.937986  |     0.101292  |      0.00084 | 0.00190416 |   0.0658 |   -5.21e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | buy_and_hold     | OUT_OF_SAMPLE | DEGRADED   |        5 | -0.923017  |     0.141078  |      0.00078 | 0.00253887 |   0.063  |   -5.13e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | buy_and_hold     | OUT_OF_SAMPLE | STRESS     |        5 | -0.90682   |     0.238717  |      0.00165 | 0.00444303 |   0.0579 |   -5.04e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | IN_SAMPLE     | BASE       |       30 |  0.40029   |     0.544479  |      0.00438 | 0.00181056 |   0.0641 |    9.53e-07 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | IN_SAMPLE     | DEGRADED   |       29 |  0.0669267 |     0.757867  |      0.00406 | 0.00237635 |   0.0633 |    1.59e-07 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | IN_SAMPLE     | STRESS     |        7 | -0.53861   |     0.355731  |      0.00245 | 0          |   0.0369 |   -1.28e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | OUT_OF_SAMPLE | BASE       |       48 | -1.5508    |     0.867367  |      0.00746 | 0.00160917 |   0.0816 |   -8.62e-06 | REFUSED:RISK_DAILY_LOSS_LIMIT   |
| ENGINE_A_CRYPTO | trend_ema        | OUT_OF_SAMPLE | DEGRADED   |        6 | -0.818128  |     0.167368  |      0.00092 | 0          |   0.0434 |   -4.55e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | OUT_OF_SAMPLE | STRESS     |        6 | -0.867015  |     0.298355  |      0.00205 | 0          |   0.0449 |   -4.82e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | IN_SAMPLE     | BASE       |       33 | -0.74813   |     0.60478   |      0.0048  | 0          |   0.0633 |   -1.78e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | IN_SAMPLE     | DEGRADED   |        5 | -0.524105  |     0.134435  |      0.00074 | 0          |   0.0283 |   -1.25e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | IN_SAMPLE     | STRESS     |        5 | -0.571101  |     0.232531  |      0.0016  | 0          |   0.0296 |   -1.36e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | OUT_OF_SAMPLE | BASE       |        5 | -0.621677  |     0.0900071 |      0.00074 | 0          |   0.032  |   -3.45e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | OUT_OF_SAMPLE | DEGRADED   |        5 | -0.62919   |     0.12771   |      0.0007  | 0          |   0.032  |   -3.5e-06  | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | OUT_OF_SAMPLE | STRESS     |       10 | -1.13633   |     0.443762  |      0.00305 | 0          |   0.0568 |   -6.32e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | mean_reversion_z | IN_SAMPLE     | BASE       |       48 | -0.6402    |     0.925717  |      0.00762 | 0.00170381 |   0.0741 |   -1.52e-06 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | mean_reversion_z | IN_SAMPLE     | DEGRADED   |       59 | -1.32682   |     1.58685   |      0.00866 | 0.00255572 |   0.1026 |   -3.16e-06 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | mean_reversion_z | IN_SAMPLE     | STRESS     |       42 | -1.64714   |     1.91168   |      0.013   | 0.00383358 |   0.1042 |   -3.92e-06 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | mean_reversion_z | OUT_OF_SAMPLE | BASE       |       36 | -1.46495   |     0.663103  |      0.00554 | 0          |   0.0797 |   -8.14e-06 | REFUSED:RISK_DAILY_LOSS_LIMIT   |
| ENGINE_A_CRYPTO | mean_reversion_z | OUT_OF_SAMPLE | DEGRADED   |       32 | -1.4752    |     0.838993  |      0.00468 | 0          |   0.0792 |   -8.2e-06  | REFUSED:RISK_DAILY_LOSS_LIMIT   |
| ENGINE_A_CRYPTO | mean_reversion_z | OUT_OF_SAMPLE | STRESS     |       29 | -1.61118   |     1.29414   |      0.009   | 0          |   0.0835 |   -8.95e-06 | REFUSED:RISK_DAILY_LOSS_LIMIT   |
| ENGINE_B_GOLD   | flat             | IN_SAMPLE     | BASE       |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | flat             | IN_SAMPLE     | DEGRADED   |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | flat             | IN_SAMPLE     | STRESS     |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | flat             | OUT_OF_SAMPLE | BASE       |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | flat             | OUT_OF_SAMPLE | DEGRADED   |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | flat             | OUT_OF_SAMPLE | STRESS     |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | buy_and_hold     | IN_SAMPLE     | BASE       |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | buy_and_hold     | IN_SAMPLE     | DEGRADED   |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | buy_and_hold     | IN_SAMPLE     | STRESS     |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | buy_and_hold     | OUT_OF_SAMPLE | BASE       |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | buy_and_hold     | OUT_OF_SAMPLE | DEGRADED   |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | buy_and_hold     | OUT_OF_SAMPLE | STRESS     |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | trend_ema        | IN_SAMPLE     | BASE       |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | trend_ema        | IN_SAMPLE     | DEGRADED   |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | trend_ema        | IN_SAMPLE     | STRESS     |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | trend_ema        | OUT_OF_SAMPLE | BASE       |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | trend_ema        | OUT_OF_SAMPLE | DEGRADED   |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | trend_ema        | OUT_OF_SAMPLE | STRESS     |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | range_breakout   | IN_SAMPLE     | BASE       |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | range_breakout   | IN_SAMPLE     | DEGRADED   |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | range_breakout   | IN_SAMPLE     | STRESS     |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | range_breakout   | OUT_OF_SAMPLE | BASE       |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | range_breakout   | OUT_OF_SAMPLE | DEGRADED   |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | range_breakout   | OUT_OF_SAMPLE | STRESS     |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | mean_reversion_z | IN_SAMPLE     | BASE       |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | mean_reversion_z | IN_SAMPLE     | DEGRADED   |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | mean_reversion_z | IN_SAMPLE     | STRESS     |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | mean_reversion_z | OUT_OF_SAMPLE | BASE       |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | mean_reversion_z | OUT_OF_SAMPLE | DEGRADED   |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
| ENGINE_B_GOLD   | mean_reversion_z | OUT_OF_SAMPLE | STRESS     |        0 |  0         |     0         |      0       | 0          |   0      |    0        |                                 |
