# Phase 6 — régimes, walk-forward et ablation sur données RÉELLES (mexc_btc_usdt_min5)

> Simulation historique sur données réelles MEXC (`docs/research/DATA_SOURCES.md`) : spec et frais
> observés le 2026-10-16 appliqués rétroactivement, spread estimé à 1 tick, funding observé.
> Un résultat passé simulé n'est pas une promesse de résultat futur.

Données : BTC_USDT_Min5_20251021T1905_20261016T2340: 103736 bars of 0 days 00:05:00, 2025-10-21 19:05 → 2026-10-16 23:40 UTC.

Commande : `poetry run python -I scripts/run_walkforward.py --dataset mexc_btc_usdt_min5`. Registre : `research/experiments/phase6_mexc_btc_usdt_min5.jsonl` (tête `6ff228acc3698d32`)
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
| ENGINE_A_CRYPTO | trend_ema_wf | DISABLED | REJECTED | DEGRADED: OOS -2.150423 <= reference -2.150423; DEGRADED: OOS -2.150423 <= flat 0.000000; DEGRADED: wins 0/4 folds vs reference; STRESS: OOS -2.745711 <= reference -2.745711; STRESS: OOS -2.745711 <= flat 0.000000; STRESS: wins 0/4 folds vs reference |
| ENGINE_A_CRYPTO | trend_ema+rule_regime | DISABLED | REJECTED | DEGRADED: OOS -2.448008 <= reference -2.150423; DEGRADED: OOS -2.448008 <= flat 0.000000; STRESS: OOS -4.382319 <= reference -2.745711; STRESS: OOS -4.382319 <= flat 0.000000; STRESS: wins 1/4 folds vs reference |
| ENGINE_A_CRYPTO | trend_ema+hmm_regime | DISABLED | REJECTED | DEGRADED: OOS -2.092181 <= flat 0.000000; STRESS: OOS -2.210432 <= flat 0.000000 |

| engine          | component             | scenario   |   component_net |   reference_net | best_baseline   | folds_won   |   trades |
|:----------------|:----------------------|:-----------|----------------:|----------------:|:----------------|:------------|---------:|
| ENGINE_A_CRYPTO | trend_ema_wf          | DEGRADED   |        -2.15042 |        -2.15042 | flat 0.000000   | 0/4         |       42 |
| ENGINE_A_CRYPTO | trend_ema_wf          | STRESS     |        -2.74571 |        -2.74571 | flat 0.000000   | 0/4         |       40 |
| ENGINE_A_CRYPTO | trend_ema+rule_regime | DEGRADED   |        -2.44801 |        -2.15042 | flat 0.000000   | 2/4         |       68 |
| ENGINE_A_CRYPTO | trend_ema+rule_regime | STRESS     |        -4.38232 |        -2.74571 | flat 0.000000   | 1/4         |       67 |
| ENGINE_A_CRYPTO | trend_ema+hmm_regime  | DEGRADED   |        -2.09218 |        -2.15042 | flat 0.000000   | 3/4         |       48 |
| ENGINE_A_CRYPTO | trend_ema+hmm_regime  | STRESS     |        -2.21043 |        -2.74571 | flat 0.000000   | 3/4         |       41 |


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
| ENGINE_A_CRYPTO |      0 | trend_ema_wf          | DEGRADED   |        6 | -0.410005 |      0.124689 |  0.001766 |   0.029  |
| ENGINE_A_CRYPTO |      0 | trend_ema_wf          | STRESS     |        6 | -0.456119 |      0.216127 |  0.003532 |   0.03   |
| ENGINE_A_CRYPTO |      0 | trend_ema             | DEGRADED   |        6 | -0.410005 |      0.124689 |  0.001766 |   0.029  |
| ENGINE_A_CRYPTO |      0 | trend_ema             | STRESS     |        6 | -0.456119 |      0.216127 |  0.003532 |   0.03   |
| ENGINE_A_CRYPTO |      0 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      0 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      0 | buy_and_hold          | DEGRADED   |        7 | -0.985857 |      0.141168 | -0.006841 |   0.1007 |
| ENGINE_A_CRYPTO |      0 | buy_and_hold          | STRESS     |        5 | -0.874758 |      0.166263 | -0.010945 |   0.084  |
| ENGINE_A_CRYPTO |      0 | trend_ema+rule_regime | DEGRADED   |       24 |  0.053211 |      0.414429 |  0.00743  |   0.0553 |
| ENGINE_A_CRYPTO |      0 | trend_ema+rule_regime | STRESS     |       24 | -0.474553 |      0.736754 |  0.010949 |   0.0703 |
| ENGINE_A_CRYPTO |      0 | trend_ema+hmm_regime  | DEGRADED   |       10 | -0.347603 |      0.216113 |  0        |   0.0237 |
| ENGINE_A_CRYPTO |      0 | trend_ema+hmm_regime  | STRESS     |       10 | -0.483951 |      0.374042 |  0        |   0.0274 |
| ENGINE_A_CRYPTO |      1 | trend_ema_wf          | DEGRADED   |        9 | -0.394217 |      0.264201 |  0.000716 |   0.0374 |
| ENGINE_A_CRYPTO |      1 | trend_ema_wf          | STRESS     |        9 | -0.490708 |      0.512426 |  0.003582 |   0.0399 |
| ENGINE_A_CRYPTO |      1 | trend_ema             | DEGRADED   |        9 | -0.394217 |      0.264201 |  0.000716 |   0.0374 |
| ENGINE_A_CRYPTO |      1 | trend_ema             | STRESS     |        9 | -0.490708 |      0.512426 |  0.003582 |   0.0399 |
| ENGINE_A_CRYPTO |      1 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      1 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      1 | buy_and_hold          | DEGRADED   |        5 | -1.44204  |      0.183276 |  0.002075 |   0.0731 |
| ENGINE_A_CRYPTO |      1 | buy_and_hold          | STRESS     |        5 | -1.32036  |      0.294778 |  0.003631 |   0.066  |
| ENGINE_A_CRYPTO |      1 | trend_ema+rule_regime | DEGRADED   |       10 | -0.796123 |      0.304007 |  0.002866 |   0.0411 |
| ENGINE_A_CRYPTO |      1 | trend_ema+rule_regime | STRESS     |       10 | -1.03573  |      0.535881 |  0.005015 |   0.0534 |
| ENGINE_A_CRYPTO |      1 | trend_ema+hmm_regime  | DEGRADED   |        9 | -0.343827 |      0.256291 |  0.002866 |   0.0259 |
| ENGINE_A_CRYPTO |      1 | trend_ema+hmm_regime  | STRESS     |        9 | -0.433114 |      0.504509 |  0.005015 |   0.0346 |
| ENGINE_A_CRYPTO |      2 | trend_ema_wf          | DEGRADED   |       20 | -1.26398  |      0.705121 | -0.00016  |   0.0775 |
| ENGINE_A_CRYPTO |      2 | trend_ema_wf          | STRESS     |       18 | -1.37667  |      1.02584  |  0.005977 |   0.0701 |
| ENGINE_A_CRYPTO |      2 | trend_ema             | DEGRADED   |       20 | -1.26398  |      0.705121 | -0.00016  |   0.0775 |
| ENGINE_A_CRYPTO |      2 | trend_ema             | STRESS     |       18 | -1.37667  |      1.02584  |  0.005977 |   0.0701 |
| ENGINE_A_CRYPTO |      2 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      2 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      2 | buy_and_hold          | DEGRADED   |        5 | -1.14779  |      0.18214  |  0.005624 |   0.0579 |
| ENGINE_A_CRYPTO |      2 | buy_and_hold          | STRESS     |        5 | -1.51501  |      0.298527 |  0.011505 |   0.0758 |
| ENGINE_A_CRYPTO |      2 | trend_ema+rule_regime | DEGRADED   |       15 | -1.12435  |      0.433316 |  0.003928 |   0.065  |
| ENGINE_A_CRYPTO |      2 | trend_ema+rule_regime | STRESS     |       15 | -1.324    |      0.819831 |  0.006539 |   0.0721 |
| ENGINE_A_CRYPTO |      2 | trend_ema+hmm_regime  | DEGRADED   |       21 | -1.408    |      0.732664 | -0.00016  |   0.0846 |
| ENGINE_A_CRYPTO |      2 | trend_ema+hmm_regime  | STRESS     |       14 | -0.946945 |      0.8133   | -0.000725 |   0.049  |
| ENGINE_A_CRYPTO |      3 | trend_ema_wf          | DEGRADED   |        7 | -0.08222  |      0.214731 | -0.001682 |   0.0345 |
| ENGINE_A_CRYPTO |      3 | trend_ema_wf          | STRESS     |        7 | -0.422212 |      0.414326 |  0.000426 |   0.0426 |
| ENGINE_A_CRYPTO |      3 | trend_ema             | DEGRADED   |        7 | -0.08222  |      0.214731 | -0.001682 |   0.0345 |
| ENGINE_A_CRYPTO |      3 | trend_ema             | STRESS     |        7 | -0.422212 |      0.414326 |  0.000426 |   0.0426 |
| ENGINE_A_CRYPTO |      3 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      3 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      3 | buy_and_hold          | DEGRADED   |        5 | -1.03278  |      0.16615  |  0.008179 |   0.0516 |
| ENGINE_A_CRYPTO |      3 | buy_and_hold          | STRESS     |        5 | -1.02046  |      0.271887 |  0.014541 |   0.051  |
| ENGINE_A_CRYPTO |      3 | trend_ema+rule_regime | DEGRADED   |       19 | -0.580742 |      0.573617 | -0.000314 |   0.0464 |
| ENGINE_A_CRYPTO |      3 | trend_ema+rule_regime | STRESS     |       18 | -1.54804  |      0.939105 | -0.006385 |   0.0883 |
| ENGINE_A_CRYPTO |      3 | trend_ema+hmm_regime  | DEGRADED   |        8 |  0.007252 |      0.260099 |  5.9e-05  |   0.0345 |
| ENGINE_A_CRYPTO |      3 | trend_ema+hmm_regime  | STRESS     |        8 | -0.346422 |      0.474856 |  0.000426 |   0.0425 |
