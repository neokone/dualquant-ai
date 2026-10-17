# Phase 5 — baselines et candidats sur données RÉELLES (mexc_btc_usdt_min5)

> Simulation historique sur données réelles MEXC (`docs/research/DATA_SOURCES.md`) : spec et frais
> observés le 2026-10-16 appliqués rétroactivement, spread estimé à 1 tick, funding observé.
> Un résultat passé simulé n'est pas une promesse de résultat futur.

Données : BTC_USDT_Min5_20251021T1905_20261016T2340: 103736 bars of 0 days 00:05:00, 2025-10-21 19:05 → 2026-10-16 23:40 UTC ; 1080 règlements de funding observés.

Commande : `poetry run python -I scripts/run_baselines.py --dataset mexc_btc_usdt_min5` ; split chronologique 70 % IS / 30 % OOS ; paramètres pré-enregistrés (`src/dualquant/strategies/catalog.py`) ; capital et limites de risque de `config/`. Registre des essais : `research/experiments/phase5_mexc_btc_usdt_min5.jsonl` (tête `ef06a7d4663d22e7`).

## Verdicts

| Moteur | Candidat | Verdict | Raisons |
|---|---|---|---|
| ENGINE_A_CRYPTO | trend_ema | REJECTED | DEGRADED: 12 trades < 30; DEGRADED: OOS net -0.157446 <= best baseline 1.123932; STRESS: 12 trades < 30; STRESS: OOS net -0.325148 <= best baseline 0.675499 |
| ENGINE_A_CRYPTO | range_breakout | REJECTED | DEGRADED: 15 trades < 30; DEGRADED: OOS net 0.378120 <= best baseline 1.123932; STRESS: 15 trades < 30; STRESS: OOS net 0.139529 <= best baseline 0.675499 |
| ENGINE_A_CRYPTO | mean_reversion_z | REJECTED | DEGRADED: OOS net -2.017574 <= best baseline 1.123932; STRESS: OOS net -2.062790 <= best baseline 0.675499 |

## Résultats par essai

| engine          | strategy         | split         | scenario   |   trades |   net_pnl |   commissions |   spread_est |        carry |   max_dd |   usd_per_s | top_refusal                     |
|:----------------|:-----------------|:--------------|:-----------|---------:|----------:|--------------:|-------------:|-------------:|---------:|------------:|:--------------------------------|
| ENGINE_A_CRYPTO | flat             | IN_SAMPLE     | BASE       |        0 |  0        |     0         |      0       |  0           |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | IN_SAMPLE     | DEGRADED   |        0 |  0        |     0         |      0       |  0           |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | IN_SAMPLE     | STRESS     |        0 |  0        |     0         |      0       |  0           |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | OUT_OF_SAMPLE | BASE       |        0 |  0        |     0         |      0       |  0           |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | OUT_OF_SAMPLE | DEGRADED   |        0 |  0        |     0         |      0       |  0           |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | flat             | OUT_OF_SAMPLE | STRESS     |        0 |  0        |     0         |      0       |  0           |   0      |    0        |                                 |
| ENGINE_A_CRYPTO | buy_and_hold     | IN_SAMPLE     | BASE       |        5 | -1.27905  |     0.0695892 |      0.00032 | -0.000627647 |   0.064  |   -5.87e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | buy_and_hold     | IN_SAMPLE     | DEGRADED   |        5 | -1.31363  |     0.104384  |      0.00032 | -0.00094147  |   0.0657 |   -6.03e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | buy_and_hold     | IN_SAMPLE     | STRESS     |        5 | -1.11893  |     0.157263  |      0.0006  | -0.00243625  |   0.0559 |   -5.14e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | buy_and_hold     | OUT_OF_SAMPLE | BASE       |        8 |  1.10291  |     0.165139  |      0.00134 |  0.0560415   |   0.0987 |    1.18e-07 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | buy_and_hold     | OUT_OF_SAMPLE | DEGRADED   |        8 |  1.12393  |     0.233089  |      0.00126 |  0.0835788   |   0.0978 |    1.2e-07  | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | buy_and_hold     | OUT_OF_SAMPLE | STRESS     |        8 |  0.675499 |     0.384556  |      0.0026  |  0.142725    |   0.0936 |    7.24e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | IN_SAMPLE     | BASE       |       21 | -1.67959  |     0.408188  |      0.00186 | -0.00227575  |   0.1115 |   -7.71e-08 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | trend_ema        | IN_SAMPLE     | DEGRADED   |       11 | -0.446987 |     0.280724  |      0.00086 |  0.000343014 |   0.0493 |   -2.05e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | IN_SAMPLE     | STRESS     |       12 | -0.773086 |     0.57475   |      0.0022  |  0.000686027 |   0.065  |   -3.55e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | OUT_OF_SAMPLE | BASE       |       12 | -0.112315 |     0.159629  |      0.00132 | -0.000823425 |   0.0552 |   -1.2e-08  | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | OUT_OF_SAMPLE | DEGRADED   |       12 | -0.157446 |     0.22842   |      0.00126 | -0.000784195 |   0.0564 |   -1.69e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | trend_ema        | OUT_OF_SAMPLE | STRESS     |       12 | -0.325148 |     0.391545  |      0.0027  | -0.00162724  |   0.0516 |   -3.48e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | IN_SAMPLE     | BASE       |        7 | -0.327465 |     0.11282   |      0.00052 | -0.00216486  |   0.0363 |   -1.5e-08  | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | IN_SAMPLE     | DEGRADED   |        7 | -0.310454 |     0.156262  |      0.00048 | -0.00324729  |   0.0352 |   -1.43e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | IN_SAMPLE     | STRESS     |        7 | -0.308344 |     0.286489  |      0.0011  | -0.00649459  |   0.0352 |   -1.42e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | OUT_OF_SAMPLE | BASE       |       15 |  0.479109 |     0.245525  |      0.00204 | -0.00418427  |   0.0407 |    5.13e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | OUT_OF_SAMPLE | DEGRADED   |       15 |  0.37812  |     0.360985  |      0.002   | -0.00582546  |   0.0422 |    4.05e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | range_breakout   | OUT_OF_SAMPLE | STRESS     |       15 |  0.139529 |     0.599102  |      0.00415 | -0.0110518   |   0.0395 |    1.49e-08 | REFUSED:RISK_CONSECUTIVE_LOSSES |
| ENGINE_A_CRYPTO | mean_reversion_z | IN_SAMPLE     | BASE       |       83 | -1.89465  |     1.71247   |      0.00766 | -0.0068264   |   0.1044 |   -8.7e-08  | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | mean_reversion_z | IN_SAMPLE     | DEGRADED   |       61 | -2.05259  |     1.79556   |      0.0054  | -0.00130352  |   0.1026 |   -9.42e-08 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | mean_reversion_z | IN_SAMPLE     | STRESS     |       50 | -2.04241  |     2.23554   |      0.00845 |  0.0030908   |   0.1021 |   -9.38e-08 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | mean_reversion_z | OUT_OF_SAMPLE | BASE       |       41 | -2.02991  |     0.840042  |      0.00684 | -0.00768746  |   0.1015 |   -2.17e-07 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | mean_reversion_z | OUT_OF_SAMPLE | DEGRADED   |       41 | -2.01757  |     1.17093   |      0.00636 | -0.00975715  |   0.1009 |   -2.16e-07 | REFUSED:RISK_DRAWDOWN_LIMIT     |
| ENGINE_A_CRYPTO | mean_reversion_z | OUT_OF_SAMPLE | STRESS     |       37 | -2.06279  |     1.71094   |      0.01165 |  0           |   0.1031 |   -2.21e-07 | REFUSED:RISK_DRAWDOWN_LIMIT     |
