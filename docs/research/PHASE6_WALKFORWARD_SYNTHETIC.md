# Phase 6 — régimes, walk-forward et ablation sur données SYNTHÉTIQUES

> Données synthétiques (marche aléatoire à régimes connus, seed de `config/global_config.yaml`) :
> aucune affirmation de marché. Ce rapport prouve la chaîne de sélection causale, la
> discipline d'essais et la porte d'ablation, pas une rentabilité. Tous les composants
> restent désactivés.

Commande : `poetry run python -I scripts/run_walkforward.py`. Registre : `research/experiments/phase6_synthetic.jsonl`
(+ `.plans.jsonl`, réservation avant exécution). Essais enregistrés : 168.

## Protocole

- 15000 barres 1 minute par moteur ; walk-forward ancré, 4 plis, purge 200 barres ;
  holdout final verrouillé `[12750, 15000)`, jamais utilisé ici (plan `fc3544f99d6e097d`).
- Chaque fenêtre de test reçoit 600 barres antérieures de préchauffage causal, sans ordre.
- Espace de recherche `trend_ema_wf` v1 (`756da684a654cc36`) : {'fast': (5, 10, 20), 'slow': (30, 60, 120)} ; sélection sur le net
  d'entraînement sous DEGRADED, test sous DEGRADED, STRESS.
- Adaptation bornée : hystérésis 0.2 USD, refroidissement 1 pli, au plus 2 changements ; référence fixe {'fast': 10, 'slow': 30}.
- HMM : 2 états gaussiens estimés sur le pli d'entraînement seul, filtrage causal en test.
- Limites de risque et fichiers gardés vérifiés avant et après le run (empreintes inchangées).

|   fold | train      | test           |
|-------:|:-----------|:---------------|
|      0 | [0, 4000)  | [4200, 6287)   |
|      1 | [0, 6087)  | [6287, 8374)   |
|      2 | [0, 8174)  | [8374, 10461)  |
|      3 | [0, 10261) | [10461, 12548) |

## Décisions d'ablation

| Moteur | Composant | Décision | Verdict | Raisons |
|---|---|---|---|---|
| ENGINE_A_CRYPTO | trend_ema_wf | DISABLED | SOFTWARE_TEST_ONLY | synthetic data: component stays disabled; DEGRADED: OOS -1.828939 <= buy_and_hold 0.292081; STRESS: OOS -2.368109 <= reference -2.337714; STRESS: OOS -2.368109 <= flat 0.000000 |
| ENGINE_A_CRYPTO | trend_ema+rule_regime | DISABLED | SOFTWARE_TEST_ONLY | synthetic data: component stays disabled; DEGRADED: OOS -0.910441 <= buy_and_hold 0.292081; STRESS: OOS -3.049894 <= reference -2.337714; STRESS: OOS -3.049894 <= flat 0.000000; STRESS: wins 1/4 folds vs reference |
| ENGINE_A_CRYPTO | trend_ema+hmm_regime | DISABLED | SOFTWARE_TEST_ONLY | synthetic data: component stays disabled; DEGRADED: OOS -2.446407 <= buy_and_hold 0.292081; DEGRADED: wins 1/4 folds vs reference; DEGRADED: 28 OOS trades < 30; STRESS: OOS -2.191268 <= flat 0.000000; STRESS: wins 1/4 folds vs reference; STRESS: 23 OOS trades < 30 |
| ENGINE_B_GOLD | trend_ema_wf | DISABLED | SOFTWARE_TEST_ONLY | synthetic data: component stays disabled; DEGRADED: OOS 0.000000 <= reference 0.000000; DEGRADED: OOS 0.000000 <= buy_and_hold 0.000000; DEGRADED: wins 0/4 folds vs reference; DEGRADED: 0 OOS trades < 30; STRESS: OOS 0.000000 <= reference 0.000000; STRESS: OOS 0.000000 <= buy_and_hold 0.000000; STRESS: wins 0/4 folds vs reference; STRESS: 0 OOS trades < 30 |
| ENGINE_B_GOLD | trend_ema+rule_regime | DISABLED | SOFTWARE_TEST_ONLY | synthetic data: component stays disabled; DEGRADED: OOS 0.000000 <= reference 0.000000; DEGRADED: OOS 0.000000 <= buy_and_hold 0.000000; DEGRADED: wins 0/4 folds vs reference; DEGRADED: 0 OOS trades < 30; STRESS: OOS 0.000000 <= reference 0.000000; STRESS: OOS 0.000000 <= buy_and_hold 0.000000; STRESS: wins 0/4 folds vs reference; STRESS: 0 OOS trades < 30 |
| ENGINE_B_GOLD | trend_ema+hmm_regime | DISABLED | SOFTWARE_TEST_ONLY | synthetic data: component stays disabled; DEGRADED: OOS 0.000000 <= reference 0.000000; DEGRADED: OOS 0.000000 <= buy_and_hold 0.000000; DEGRADED: wins 0/4 folds vs reference; DEGRADED: 0 OOS trades < 30; STRESS: OOS 0.000000 <= reference 0.000000; STRESS: OOS 0.000000 <= buy_and_hold 0.000000; STRESS: wins 0/4 folds vs reference; STRESS: 0 OOS trades < 30 |

| engine          | component             | scenario   |   component_net |   reference_net | best_baseline         | folds_won   |   trades |
|:----------------|:----------------------|:-----------|----------------:|----------------:|:----------------------|:------------|---------:|
| ENGINE_A_CRYPTO | trend_ema_wf          | DEGRADED   |       -1.82894  |        -2.57894 | buy_and_hold 0.292081 | 3/4         |       38 |
| ENGINE_A_CRYPTO | trend_ema_wf          | STRESS     |       -2.36811  |        -2.33771 | flat 0.000000         | 2/4         |       38 |
| ENGINE_A_CRYPTO | trend_ema+rule_regime | DEGRADED   |       -0.910441 |        -2.57894 | buy_and_hold 0.292081 | 2/4         |       79 |
| ENGINE_A_CRYPTO | trend_ema+rule_regime | STRESS     |       -3.04989  |        -2.33771 | flat 0.000000         | 1/4         |       70 |
| ENGINE_A_CRYPTO | trend_ema+hmm_regime  | DEGRADED   |       -2.44641  |        -2.57894 | buy_and_hold 0.292081 | 1/4         |       28 |
| ENGINE_A_CRYPTO | trend_ema+hmm_regime  | STRESS     |       -2.19127  |        -2.33771 | flat 0.000000         | 1/4         |       23 |
| ENGINE_B_GOLD   | trend_ema_wf          | DEGRADED   |        0        |         0       | buy_and_hold 0.000000 | 0/4         |        0 |
| ENGINE_B_GOLD   | trend_ema_wf          | STRESS     |        0        |         0       | buy_and_hold 0.000000 | 0/4         |        0 |
| ENGINE_B_GOLD   | trend_ema+rule_regime | DEGRADED   |        0        |         0       | buy_and_hold 0.000000 | 0/4         |        0 |
| ENGINE_B_GOLD   | trend_ema+rule_regime | STRESS     |        0        |         0       | buy_and_hold 0.000000 | 0/4         |        0 |
| ENGINE_B_GOLD   | trend_ema+hmm_regime  | DEGRADED   |        0        |         0       | buy_and_hold 0.000000 | 0/4         |        0 |
| ENGINE_B_GOLD   | trend_ema+hmm_regime  | STRESS     |        0        |         0       | buy_and_hold 0.000000 | 0/4         |        0 |

> ENGINE_B_GOLD : aucune transaction OOS, toutes stratégies confondues. Constat déjà établi en Phase 5 : avec 20 USD et les limites protégées, la taille minimale de l'instrument dépasse le budget de risque.

## Sélection walk-forward par pli

| engine          |   fold | chosen                   | best_in_train            | changed   | reason                                |
|:----------------|-------:|:-------------------------|:-------------------------|:----------|:--------------------------------------|
| ENGINE_A_CRYPTO |      0 | {"fast": 5, "slow": 60}  | {"fast": 5, "slow": 60}  | True      | switched: train gain above hysteresis |
| ENGINE_A_CRYPTO |      1 | {"fast": 5, "slow": 60}  | {"fast": 5, "slow": 60}  | False     | current is best in train              |
| ENGINE_A_CRYPTO |      2 | {"fast": 5, "slow": 60}  | {"fast": 5, "slow": 60}  | False     | current is best in train              |
| ENGINE_A_CRYPTO |      3 | {"fast": 5, "slow": 60}  | {"fast": 5, "slow": 60}  | False     | current is best in train              |
| ENGINE_B_GOLD   |      0 | {"fast": 10, "slow": 30} | {"fast": 10, "slow": 30} | False     | current is best in train              |
| ENGINE_B_GOLD   |      1 | {"fast": 10, "slow": 30} | {"fast": 10, "slow": 30} | False     | current is best in train              |
| ENGINE_B_GOLD   |      2 | {"fast": 10, "slow": 30} | {"fast": 10, "slow": 30} | False     | current is best in train              |
| ENGINE_B_GOLD   |      3 | {"fast": 10, "slow": 30} | {"fast": 10, "slow": 30} | False     | current is best in train              |

## Diagnostics de régime (fenêtres de test, vérité synthétique connue)

La règle compare la volatilité à ses quantiles passés sur 500 barres : elle mesure une volatilité
*relative* et s'accorde donc moins avec une vérité absolue que le HMM estimé sur l'entraînement.
Le générateur synthétique est lui-même gaussien à deux variances : il correspond exactement au
modèle HMM, ce qui le favorise. Ce n'est pas une preuve sur des marchés réels.

| engine          |   fold | classifier            |   agreement |   switches |   true_changes |   detected | mean_delay_bars   |   false_switches |
|:----------------|-------:|:----------------------|------------:|-----------:|---------------:|-----------:|:------------------|-----------------:|
| ENGINE_A_CRYPTO |      0 | rule_regime (axe vol) |       0.628 |         22 |              0 |          0 | N/A (no change)   |               11 |
| ENGINE_A_CRYPTO |      0 | hmm_regime            |       1     |          0 |              0 |          0 | N/A (no change)   |                0 |
| ENGINE_A_CRYPTO |      1 | rule_regime (axe vol) |       0.581 |         12 |              2 |          2 | 2.0               |                6 |
| ENGINE_A_CRYPTO |      1 | hmm_regime            |       0.991 |          2 |              2 |          2 | 9.5               |                0 |
| ENGINE_A_CRYPTO |      2 | rule_regime (axe vol) |       0.614 |         28 |              0 |          0 | N/A (no change)   |               14 |
| ENGINE_A_CRYPTO |      2 | hmm_regime            |       1     |          0 |              0 |          0 | N/A (no change)   |                0 |
| ENGINE_A_CRYPTO |      3 | rule_regime (axe vol) |       0.69  |         22 |              2 |          2 | 3.0               |               11 |
| ENGINE_A_CRYPTO |      3 | hmm_regime            |       0.996 |          2 |              2 |          2 | 4.5               |                0 |
| ENGINE_B_GOLD   |      0 | rule_regime (axe vol) |       0.659 |         33 |              0 |          0 | N/A (no change)   |               17 |
| ENGINE_B_GOLD   |      0 | hmm_regime            |       1     |          0 |              0 |          0 | N/A (no change)   |                0 |
| ENGINE_B_GOLD   |      1 | rule_regime (axe vol) |       0.613 |         27 |              2 |          2 | 13.5              |               12 |
| ENGINE_B_GOLD   |      1 | hmm_regime            |       0.995 |          2 |              2 |          2 | 5.5               |                0 |
| ENGINE_B_GOLD   |      2 | rule_regime (axe vol) |       0.562 |         27 |              0 |          0 | N/A (no change)   |               14 |
| ENGINE_B_GOLD   |      2 | hmm_regime            |       1     |          0 |              0 |          0 | N/A (no change)   |                0 |
| ENGINE_B_GOLD   |      3 | rule_regime (axe vol) |       0.645 |         29 |              2 |          2 | 3.5               |               14 |
| ENGINE_B_GOLD   |      3 | hmm_regime            |       0.995 |          2 |              2 |          2 | 5.0               |                0 |

## Résultats OOS par pli

| engine          |   fold | strategy              | scenario   |   trades |   net_pnl |   commissions |     carry |   max_dd |
|:----------------|-------:|:----------------------|:-----------|---------:|----------:|--------------:|----------:|---------:|
| ENGINE_A_CRYPTO |      0 | trend_ema_wf          | DEGRADED   |        5 | -0.693826 |      0.036522 |  0        |   0.0352 |
| ENGINE_A_CRYPTO |      0 | trend_ema_wf          | STRESS     |        5 | -0.659636 |      0.056777 |  0        |   0.033  |
| ENGINE_A_CRYPTO |      0 | trend_ema             | DEGRADED   |       10 | -1.32848  |      0.040715 |  0        |   0.0669 |
| ENGINE_A_CRYPTO |      0 | trend_ema             | STRESS     |        5 | -0.688566 |      0.065098 |  0        |   0.0373 |
| ENGINE_A_CRYPTO |      0 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      0 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      0 | buy_and_hold          | DEGRADED   |        5 | -0.838494 |      0.037941 |  0.010168 |   0.0596 |
| ENGINE_A_CRYPTO |      0 | buy_and_hold          | STRESS     |        5 | -0.718036 |      0.056489 |  0.016268 |   0.0469 |
| ENGINE_A_CRYPTO |      0 | trend_ema+rule_regime | DEGRADED   |        5 | -0.609886 |      0.044671 |  0        |   0.031  |
| ENGINE_A_CRYPTO |      0 | trend_ema+rule_regime | STRESS     |        5 | -0.653014 |      0.064977 |  0        |   0.0327 |
| ENGINE_A_CRYPTO |      0 | trend_ema+hmm_regime  | DEGRADED   |       10 | -1.32848  |      0.040715 |  0        |   0.0669 |
| ENGINE_A_CRYPTO |      0 | trend_ema+hmm_regime  | STRESS     |        5 | -0.688566 |      0.065098 |  0        |   0.0373 |
| ENGINE_A_CRYPTO |      1 | trend_ema_wf          | DEGRADED   |       21 |  0.169027 |      0.018526 | -0.002769 |   0.0512 |
| ENGINE_A_CRYPTO |      1 | trend_ema_wf          | STRESS     |       21 | -0.296802 |      0.029642 | -0.005538 |   0.0584 |
| ENGINE_A_CRYPTO |      1 | trend_ema             | DEGRADED   |        7 |  0.056332 |      0.048829 |  0        |   0.034  |
| ENGINE_A_CRYPTO |      1 | trend_ema             | STRESS     |        7 | -0.245632 |      0.075121 |  0        |   0.0363 |
| ENGINE_A_CRYPTO |      1 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      1 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      1 | buy_and_hold          | DEGRADED   |        4 | -0.012953 |      0.007535 |  0.007845 |   0.0486 |
| ENGINE_A_CRYPTO |      1 | buy_and_hold          | STRESS     |        5 | -0.778581 |      0.022647 |  0        |   0.0389 |
| ENGINE_A_CRYPTO |      1 | trend_ema+rule_regime | DEGRADED   |        7 |  0.056332 |      0.048829 |  0        |   0.034  |
| ENGINE_A_CRYPTO |      1 | trend_ema+rule_regime | STRESS     |        7 | -0.245632 |      0.075121 |  0        |   0.0363 |
| ENGINE_A_CRYPTO |      1 | trend_ema+hmm_regime  | DEGRADED   |        7 |  0.056332 |      0.048829 |  0        |   0.034  |
| ENGINE_A_CRYPTO |      1 | trend_ema+hmm_regime  | STRESS     |        7 | -0.245632 |      0.075121 |  0        |   0.0363 |
| ENGINE_A_CRYPTO |      2 | trend_ema_wf          | DEGRADED   |        5 | -0.634142 |      0.038708 |  0        |   0.0317 |
| ENGINE_A_CRYPTO |      2 | trend_ema_wf          | STRESS     |        5 | -0.660027 |      0.061933 |  0        |   0.033  |
| ENGINE_A_CRYPTO |      2 | trend_ema             | DEGRADED   |        5 | -0.801932 |      0.038942 |  0        |   0.0401 |
| ENGINE_A_CRYPTO |      2 | trend_ema             | STRESS     |        5 | -0.788847 |      0.062306 |  0        |   0.0394 |
| ENGINE_A_CRYPTO |      2 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      2 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      2 | buy_and_hold          | DEGRADED   |        0 |  2.05291  |      0.025162 |  0.051195 |   0.0939 |
| ENGINE_A_CRYPTO |      2 | buy_and_hold          | STRESS     |        0 |  1.52023  |      0.038711 |  0.078762 |   0.0752 |
| ENGINE_A_CRYPTO |      2 | trend_ema+rule_regime | DEGRADED   |       48 |  0.805328 |      0.039527 | -0.010685 |   0.0574 |
| ENGINE_A_CRYPTO |      2 | trend_ema+rule_regime | STRESS     |       41 | -1.04442  |      0.063947 | -0.03138  |   0.0945 |
| ENGINE_A_CRYPTO |      2 | trend_ema+hmm_regime  | DEGRADED   |        5 | -0.801932 |      0.038942 |  0        |   0.0401 |
| ENGINE_A_CRYPTO |      2 | trend_ema+hmm_regime  | STRESS     |        5 | -0.788847 |      0.062306 |  0        |   0.0394 |
| ENGINE_A_CRYPTO |      3 | trend_ema_wf          | DEGRADED   |        7 | -0.669998 |      0.015976 |  0        |   0.0703 |
| ENGINE_A_CRYPTO |      3 | trend_ema_wf          | STRESS     |        7 | -0.751644 |      0.027762 |  0        |   0.0623 |
| ENGINE_A_CRYPTO |      3 | trend_ema             | DEGRADED   |        6 | -0.504867 |      0.015976 |  0        |   0.0586 |
| ENGINE_A_CRYPTO |      3 | trend_ema             | STRESS     |        6 | -0.614668 |      0.023964 |  0        |   0.0567 |
| ENGINE_A_CRYPTO |      3 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      3 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      3 | buy_and_hold          | DEGRADED   |        5 | -0.909383 |      0.017244 |  0.009963 |   0.0782 |
| ENGINE_A_CRYPTO |      3 | buy_and_hold          | STRESS     |        5 | -0.849191 |      0.027591 |  0.015941 |   0.0682 |
| ENGINE_A_CRYPTO |      3 | trend_ema+rule_regime | DEGRADED   |       19 | -1.16221  |      0.020774 |  0        |   0.0896 |
| ENGINE_A_CRYPTO |      3 | trend_ema+rule_regime | STRESS     |       17 | -1.10683  |      0.034624 |  0        |   0.0786 |
| ENGINE_A_CRYPTO |      3 | trend_ema+hmm_regime  | DEGRADED   |        6 | -0.37233  |      0.039212 |  0        |   0.0383 |
| ENGINE_A_CRYPTO |      3 | trend_ema+hmm_regime  | STRESS     |        6 | -0.468222 |      0.065353 |  0        |   0.0377 |
| ENGINE_B_GOLD   |      0 | trend_ema_wf          | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      0 | trend_ema_wf          | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      0 | trend_ema             | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      0 | trend_ema             | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      0 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      0 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      0 | buy_and_hold          | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      0 | buy_and_hold          | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      0 | trend_ema+rule_regime | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      0 | trend_ema+rule_regime | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      0 | trend_ema+hmm_regime  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      0 | trend_ema+hmm_regime  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      1 | trend_ema_wf          | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      1 | trend_ema_wf          | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      1 | trend_ema             | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      1 | trend_ema             | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      1 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      1 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      1 | buy_and_hold          | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      1 | buy_and_hold          | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      1 | trend_ema+rule_regime | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      1 | trend_ema+rule_regime | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      1 | trend_ema+hmm_regime  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      1 | trend_ema+hmm_regime  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      2 | trend_ema_wf          | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      2 | trend_ema_wf          | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      2 | trend_ema             | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      2 | trend_ema             | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      2 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      2 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      2 | buy_and_hold          | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      2 | buy_and_hold          | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      2 | trend_ema+rule_regime | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      2 | trend_ema+rule_regime | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      2 | trend_ema+hmm_regime  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      2 | trend_ema+hmm_regime  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      3 | trend_ema_wf          | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      3 | trend_ema_wf          | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      3 | trend_ema             | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      3 | trend_ema             | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      3 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      3 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      3 | buy_and_hold          | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      3 | buy_and_hold          | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      3 | trend_ema+rule_regime | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      3 | trend_ema+rule_regime | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      3 | trend_ema+hmm_regime  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_B_GOLD   |      3 | trend_ema+hmm_regime  | STRESS     |        0 |  0        |      0        |  0        |   0      |
