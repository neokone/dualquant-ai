# Phase 6 — régimes, walk-forward et ablation sur données RÉELLES (mexc_btc_usdt_min5)

> Simulation historique sur données réelles MEXC (`docs/research/DATA_SOURCES.md`) : spec et frais
> observés le 2026-10-16 appliqués rétroactivement, spread estimé à 1 tick, funding observé.
> Un résultat passé simulé n'est pas une promesse de résultat futur.

Données : BTC_USDT_Min5_20251021T1905_20261016T2340: 103736 bars of 0 days 00:05:00, 2025-10-21 19:05 → 2026-10-16 23:40 UTC.

Commande : `poetry run python -I scripts/run_walkforward.py --dataset mexc_btc_usdt_min5`. Registre : `research/experiments/phase6_mexc_btc_usdt_min5.jsonl` (tête `9dc028a744fa04bc`)
(+ `.plans.jsonl`, réservation avant exécution). Essais enregistrés : 84.

## Protocole

- 103736 barres de 0 days 00:05:00 par moteur ; walk-forward ancré, 4 plis, purge 288 barres ;
  holdout final verrouillé `[88176, 103736)`, jamais utilisé ici (plan `b48e6f5f9f357255`).
- Chaque fenêtre de test reçoit 600 barres antérieures de préchauffage causal, sans ordre.
- Espace de recherche `trend_ema_wf` v1 (`756da684a654cc36`) : {'fast': (5, 10, 20), 'slow': (30, 60, 120)} ; sélection sur le net
  d'entraînement sous DEGRADED, test sous DEGRADED, STRESS.
- Adaptation bornée : hystérésis 0.2 USD, refroidissement 1 pli, au plus 2 changements ; référence fixe {'fast': 10, 'slow': 30}.
- HMM : 2 états gaussiens estimés sur le pli d'entraînement seul, filtrage causal en test.
- Limites de risque et fichiers gardés vérifiés avant et après le run (empreintes inchangées).

|   fold | train      | test           |
|-------:|:-----------|:---------------|
|      0 | [0, 31120) | [31408, 45528) |
|      1 | [0, 45240) | [45528, 59648) |
|      2 | [0, 59360) | [59648, 73768) |
|      3 | [0, 73480) | [73768, 87888) |

## Décisions d'ablation

| Moteur | Composant | Décision | Verdict | Raisons |
|---|---|---|---|---|
| ENGINE_A_CRYPTO | trend_ema_wf | DISABLED | REJECTED | DEGRADED: OOS -2.626057 <= reference -2.626057; DEGRADED: OOS -2.626057 <= flat 0.000000; DEGRADED: wins 0/4 folds vs reference; STRESS: OOS -2.967365 <= reference -2.967365; STRESS: OOS -2.967365 <= flat 0.000000; STRESS: wins 0/4 folds vs reference |
| ENGINE_A_CRYPTO | trend_ema+rule_regime | DISABLED | REJECTED | DEGRADED: OOS -1.949810 <= flat 0.000000; STRESS: OOS -2.718754 <= flat 0.000000 |
| ENGINE_A_CRYPTO | trend_ema+hmm_regime | DISABLED | REJECTED | DEGRADED: OOS -1.876617 <= flat 0.000000; STRESS: OOS -3.058539 <= reference -2.967365; STRESS: OOS -3.058539 <= flat 0.000000 |

| engine          | component             | scenario   |   component_net |   reference_net | best_baseline   | folds_won   |   trades |
|:----------------|:----------------------|:-----------|----------------:|----------------:|:----------------|:------------|---------:|
| ENGINE_A_CRYPTO | trend_ema_wf          | DEGRADED   |        -2.62606 |        -2.62606 | flat 0.000000   | 0/4         |       44 |
| ENGINE_A_CRYPTO | trend_ema_wf          | STRESS     |        -2.96737 |        -2.96737 | flat 0.000000   | 0/4         |       37 |
| ENGINE_A_CRYPTO | trend_ema+rule_regime | DEGRADED   |        -1.94981 |        -2.62606 | flat 0.000000   | 2/4         |       97 |
| ENGINE_A_CRYPTO | trend_ema+rule_regime | STRESS     |        -2.71875 |        -2.96737 | flat 0.000000   | 2/4         |       77 |
| ENGINE_A_CRYPTO | trend_ema+hmm_regime  | DEGRADED   |        -1.87662 |        -2.62606 | flat 0.000000   | 3/4         |       58 |
| ENGINE_A_CRYPTO | trend_ema+hmm_regime  | STRESS     |        -3.05854 |        -2.96737 | flat 0.000000   | 2/4         |       47 |


## Sélection walk-forward par pli

| engine          |   fold | chosen                   | best_in_train           | changed   | reason                        |
|:----------------|-------:|:-------------------------|:------------------------|:----------|:------------------------------|
| ENGINE_A_CRYPTO |      0 | {"fast": 10, "slow": 30} | {"fast": 5, "slow": 30} | False     | improvement within hysteresis |
| ENGINE_A_CRYPTO |      1 | {"fast": 10, "slow": 30} | {"fast": 5, "slow": 30} | False     | improvement within hysteresis |
| ENGINE_A_CRYPTO |      2 | {"fast": 10, "slow": 30} | {"fast": 5, "slow": 30} | False     | improvement within hysteresis |
| ENGINE_A_CRYPTO |      3 | {"fast": 10, "slow": 30} | {"fast": 5, "slow": 30} | False     | improvement within hysteresis |

## Diagnostics de régime (fenêtres de test, aucune vérité connue sur données réelles)

Sans vérité de référence, seule la stabilité (changements, durée) est mesurable.

| engine          |   fold | classifier            | agreement   |   switches |   true_changes |   detected | mean_delay_bars   |   false_switches |
|:----------------|-------:|:----------------------|:------------|-----------:|---------------:|-----------:|:------------------|-----------------:|
| ENGINE_A_CRYPTO |      0 | rule_regime (axe vol) |             |        100 |              0 |          0 | N/A (no change)   |                0 |
| ENGINE_A_CRYPTO |      0 | hmm_regime            |             |       1034 |              0 |          0 | N/A (no change)   |                0 |
| ENGINE_A_CRYPTO |      1 | rule_regime (axe vol) |             |         98 |              0 |          0 | N/A (no change)   |                0 |
| ENGINE_A_CRYPTO |      1 | hmm_regime            |             |        616 |              0 |          0 | N/A (no change)   |                0 |
| ENGINE_A_CRYPTO |      2 | rule_regime (axe vol) |             |         98 |              0 |          0 | N/A (no change)   |                0 |
| ENGINE_A_CRYPTO |      2 | hmm_regime            |             |        814 |              0 |          0 | N/A (no change)   |                0 |
| ENGINE_A_CRYPTO |      3 | rule_regime (axe vol) |             |         96 |              0 |          0 | N/A (no change)   |                0 |
| ENGINE_A_CRYPTO |      3 | hmm_regime            |             |        478 |              0 |          0 | N/A (no change)   |                0 |

## Résultats OOS par pli

| engine          |   fold | strategy              | scenario   |   trades |   net_pnl |   commissions |     carry |   max_dd |
|:----------------|-------:|:----------------------|:-----------|---------:|----------:|--------------:|----------:|---------:|
| ENGINE_A_CRYPTO |      0 | trend_ema_wf          | DEGRADED   |        6 | -0.317139 |      0.124673 |  0.001766 |   0.0267 |
| ENGINE_A_CRYPTO |      0 | trend_ema_wf          | STRESS     |        6 | -0.379354 |      0.216102 |  0.003532 |   0.0281 |
| ENGINE_A_CRYPTO |      0 | trend_ema             | DEGRADED   |        6 | -0.317139 |      0.124673 |  0.001766 |   0.0267 |
| ENGINE_A_CRYPTO |      0 | trend_ema             | STRESS     |        6 | -0.379354 |      0.216102 |  0.003532 |   0.0281 |
| ENGINE_A_CRYPTO |      0 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      0 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      0 | buy_and_hold          | DEGRADED   |        5 | -0.833988 |      0.091589 | -0.006841 |   0.0957 |
| ENGINE_A_CRYPTO |      0 | buy_and_hold          | STRESS     |        5 | -0.868793 |      0.158048 | -0.010945 |   0.0862 |
| ENGINE_A_CRYPTO |      0 | trend_ema+rule_regime | DEGRADED   |       51 |  1.54662  |      0.989352 |  0.007244 |   0.0523 |
| ENGINE_A_CRYPTO |      0 | trend_ema+rule_regime | STRESS     |       41 |  0.282308 |      1.26504  |  0.014297 |   0.0602 |
| ENGINE_A_CRYPTO |      0 | trend_ema+hmm_regime  | DEGRADED   |       10 | -0.25969  |      0.22023  |  0        |   0.0258 |
| ENGINE_A_CRYPTO |      0 | trend_ema+hmm_regime  | STRESS     |        9 | -0.329671 |      0.332471 |  0        |   0.0235 |
| ENGINE_A_CRYPTO |      1 | trend_ema_wf          | DEGRADED   |       17 | -0.909224 |      0.529842 |  0.004542 |   0.0718 |
| ENGINE_A_CRYPTO |      1 | trend_ema_wf          | STRESS     |       17 | -1.34391  |      0.85875  |  0.006853 |   0.0846 |
| ENGINE_A_CRYPTO |      1 | trend_ema             | DEGRADED   |       17 | -0.909224 |      0.529842 |  0.004542 |   0.0718 |
| ENGINE_A_CRYPTO |      1 | trend_ema             | STRESS     |       17 | -1.34391  |      0.85875  |  0.006853 |   0.0846 |
| ENGINE_A_CRYPTO |      1 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      1 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      1 | buy_and_hold          | DEGRADED   |        5 | -1.30163  |      0.183296 |  0.002075 |   0.0681 |
| ENGINE_A_CRYPTO |      1 | buy_and_hold          | STRESS     |        5 | -1.21097  |      0.294809 |  0.003631 |   0.062  |
| ENGINE_A_CRYPTO |      1 | trend_ema+rule_regime | DEGRADED   |       10 | -0.892396 |      0.355961 |  0.002866 |   0.0542 |
| ENGINE_A_CRYPTO |      1 | trend_ema+rule_regime | STRESS     |       10 | -0.905683 |      0.583828 |  0.005015 |   0.0499 |
| ENGINE_A_CRYPTO |      1 | trend_ema+hmm_regime  | DEGRADED   |        9 | -0.060789 |      0.344254 |  0.002866 |   0.0348 |
| ENGINE_A_CRYPTO |      1 | trend_ema+hmm_regime  | STRESS     |        9 | -0.324838 |      0.560483 |  0.005015 |   0.036  |
| ENGINE_A_CRYPTO |      2 | trend_ema_wf          | DEGRADED   |       15 | -1.13502  |      0.634686 | -2e-05    |   0.0822 |
| ENGINE_A_CRYPTO |      2 | trend_ema_wf          | STRESS     |        8 | -0.814108 |      0.646783 | -0.006185 |   0.047  |
| ENGINE_A_CRYPTO |      2 | trend_ema             | DEGRADED   |       15 | -1.13502  |      0.634686 | -2e-05    |   0.0822 |
| ENGINE_A_CRYPTO |      2 | trend_ema             | STRESS     |        8 | -0.814108 |      0.646783 | -0.006185 |   0.047  |
| ENGINE_A_CRYPTO |      2 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      2 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      2 | buy_and_hold          | DEGRADED   |        5 | -1.01432  |      0.182013 |  0.005624 |   0.0532 |
| ENGINE_A_CRYPTO |      2 | buy_and_hold          | STRESS     |        5 | -1.50007  |      0.317355 |  0.010896 |   0.075  |
| ENGINE_A_CRYPTO |      2 | trend_ema+rule_regime | DEGRADED   |       15 | -1.18934  |      0.550467 |  0.003928 |   0.0683 |
| ENGINE_A_CRYPTO |      2 | trend_ema+rule_regime | STRESS     |       15 | -1.34269  |      0.876006 |  0.006539 |   0.0731 |
| ENGINE_A_CRYPTO |      2 | trend_ema+hmm_regime  | DEGRADED   |       11 | -0.780311 |      0.505352 | -0.004041 |   0.0665 |
| ENGINE_A_CRYPTO |      2 | trend_ema+hmm_regime  | STRESS     |        8 | -0.814108 |      0.646783 | -0.006185 |   0.047  |
| ENGINE_A_CRYPTO |      3 | trend_ema_wf          | DEGRADED   |        6 | -0.264678 |      0.256267 | -1.9e-05  |   0.0447 |
| ENGINE_A_CRYPTO |      3 | trend_ema_wf          | STRESS     |        6 | -0.429989 |      0.399453 |  0.000426 |   0.0437 |
| ENGINE_A_CRYPTO |      3 | trend_ema             | DEGRADED   |        6 | -0.264678 |      0.256267 | -1.9e-05  |   0.0447 |
| ENGINE_A_CRYPTO |      3 | trend_ema             | STRESS     |        6 | -0.429989 |      0.399453 |  0.000426 |   0.0437 |
| ENGINE_A_CRYPTO |      3 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      3 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      3 | buy_and_hold          | DEGRADED   |        5 | -0.925224 |      0.166145 |  0.008179 |   0.0463 |
| ENGINE_A_CRYPTO |      3 | buy_and_hold          | STRESS     |        5 | -0.964114 |      0.271853 |  0.014541 |   0.0482 |
| ENGINE_A_CRYPTO |      3 | trend_ema+rule_regime | DEGRADED   |       21 | -1.4147   |      0.748514 |  0.000517 |   0.0883 |
| ENGINE_A_CRYPTO |      3 | trend_ema+rule_regime | STRESS     |       11 | -0.752684 |      0.619218 |  0.000426 |   0.0543 |
| ENGINE_A_CRYPTO |      3 | trend_ema+hmm_regime  | DEGRADED   |       28 | -0.775826 |      0.890659 | -0.010373 |   0.0786 |
| ENGINE_A_CRYPTO |      3 | trend_ema+hmm_regime  | STRESS     |       21 | -1.58992  |      1.16524  | -0.006385 |   0.106  |
