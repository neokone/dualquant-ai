# Phase 6 — régimes, walk-forward et ablation sur données SYNTHÉTIQUES

> Données synthétiques (marche aléatoire à régimes connus, seed de `config/global_config.yaml`) :
> aucune affirmation de marché. Ce rapport prouve la chaîne de sélection causale, la
> discipline d'essais et la porte d'ablation, pas une rentabilité. Tous les composants
> restent désactivés.

Commande : `poetry run python -I scripts/run_walkforward.py --dataset synthetic`. Registre : `research/experiments/phase6_synthetic.jsonl` (tête `2f756fd1a275502a`)
(+ `.plans.jsonl`, réservation avant exécution). Essais enregistrés : 168.

## Protocole

- 15000 barres de 0 days 00:01:00 par moteur ; walk-forward ancré, 4 plis, purge 200 barres ;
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
| ENGINE_A_CRYPTO | trend_ema_wf | DISABLED | SOFTWARE_TEST_ONLY | synthetic data: component stays disabled; DEGRADED: OOS -1.707467 <= reference -1.684471; DEGRADED: OOS -1.707467 <= buy_and_hold 0.268363; DEGRADED: wins 1/4 folds vs reference; STRESS: OOS -2.724619 <= reference -2.343741; STRESS: OOS -2.724619 <= flat 0.000000 |
| ENGINE_A_CRYPTO | trend_ema+rule_regime | DISABLED | SOFTWARE_TEST_ONLY | synthetic data: component stays disabled; DEGRADED: OOS -1.188895 <= buy_and_hold 0.268363; STRESS: OOS -1.618295 <= flat 0.000000 |
| ENGINE_A_CRYPTO | trend_ema+hmm_regime | DISABLED | SOFTWARE_TEST_ONLY | synthetic data: component stays disabled; DEGRADED: OOS -1.360956 <= buy_and_hold 0.268363; DEGRADED: wins 1/4 folds vs reference; DEGRADED: 25 OOS trades < 30; STRESS: OOS -2.160994 <= flat 0.000000; STRESS: wins 1/4 folds vs reference; STRESS: 24 OOS trades < 30 |
| ENGINE_B_GOLD | trend_ema_wf | DISABLED | SOFTWARE_TEST_ONLY | synthetic data: component stays disabled; DEGRADED: OOS 0.000000 <= reference 0.000000; DEGRADED: OOS 0.000000 <= buy_and_hold 0.000000; DEGRADED: wins 0/4 folds vs reference; DEGRADED: 0 OOS trades < 30; STRESS: OOS 0.000000 <= reference 0.000000; STRESS: OOS 0.000000 <= buy_and_hold 0.000000; STRESS: wins 0/4 folds vs reference; STRESS: 0 OOS trades < 30 |
| ENGINE_B_GOLD | trend_ema+rule_regime | DISABLED | SOFTWARE_TEST_ONLY | synthetic data: component stays disabled; DEGRADED: OOS 0.000000 <= reference 0.000000; DEGRADED: OOS 0.000000 <= buy_and_hold 0.000000; DEGRADED: wins 0/4 folds vs reference; DEGRADED: 0 OOS trades < 30; STRESS: OOS 0.000000 <= reference 0.000000; STRESS: OOS 0.000000 <= buy_and_hold 0.000000; STRESS: wins 0/4 folds vs reference; STRESS: 0 OOS trades < 30 |
| ENGINE_B_GOLD | trend_ema+hmm_regime | DISABLED | SOFTWARE_TEST_ONLY | synthetic data: component stays disabled; DEGRADED: OOS 0.000000 <= reference 0.000000; DEGRADED: OOS 0.000000 <= buy_and_hold 0.000000; DEGRADED: wins 0/4 folds vs reference; DEGRADED: 0 OOS trades < 30; STRESS: OOS 0.000000 <= reference 0.000000; STRESS: OOS 0.000000 <= buy_and_hold 0.000000; STRESS: wins 0/4 folds vs reference; STRESS: 0 OOS trades < 30 |

| engine          | component             | scenario   |   component_net |   reference_net | best_baseline         | folds_won   |   trades |
|:----------------|:----------------------|:-----------|----------------:|----------------:|:----------------------|:------------|---------:|
| ENGINE_A_CRYPTO | trend_ema_wf          | DEGRADED   |        -1.70747 |        -1.68447 | buy_and_hold 0.268363 | 1/4         |       50 |
| ENGINE_A_CRYPTO | trend_ema_wf          | STRESS     |        -2.72462 |        -2.34374 | flat 0.000000         | 2/4         |       49 |
| ENGINE_A_CRYPTO | trend_ema+rule_regime | DEGRADED   |        -1.1889  |        -1.68447 | buy_and_hold 0.268363 | 2/4         |       87 |
| ENGINE_A_CRYPTO | trend_ema+rule_regime | STRESS     |        -1.6183  |        -2.34374 | flat 0.000000         | 3/4         |       30 |
| ENGINE_A_CRYPTO | trend_ema+hmm_regime  | DEGRADED   |        -1.36096 |        -1.68447 | buy_and_hold 0.268363 | 1/4         |       25 |
| ENGINE_A_CRYPTO | trend_ema+hmm_regime  | STRESS     |        -2.16099 |        -2.34374 | flat 0.000000         | 1/4         |       24 |
| ENGINE_B_GOLD   | trend_ema_wf          | DEGRADED   |         0       |         0       | buy_and_hold 0.000000 | 0/4         |        0 |
| ENGINE_B_GOLD   | trend_ema_wf          | STRESS     |         0       |         0       | buy_and_hold 0.000000 | 0/4         |        0 |
| ENGINE_B_GOLD   | trend_ema+rule_regime | DEGRADED   |         0       |         0       | buy_and_hold 0.000000 | 0/4         |        0 |
| ENGINE_B_GOLD   | trend_ema+rule_regime | STRESS     |         0       |         0       | buy_and_hold 0.000000 | 0/4         |        0 |
| ENGINE_B_GOLD   | trend_ema+hmm_regime  | DEGRADED   |         0       |         0       | buy_and_hold 0.000000 | 0/4         |        0 |
| ENGINE_B_GOLD   | trend_ema+hmm_regime  | STRESS     |         0       |         0       | buy_and_hold 0.000000 | 0/4         |        0 |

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
| ENGINE_A_CRYPTO |      0 | trend_ema_wf          | DEGRADED   |        6 | -0.651109 |      0.195109 |  0        |   0.035  |
| ENGINE_A_CRYPTO |      0 | trend_ema_wf          | STRESS     |        5 | -0.62467  |      0.29273  |  0        |   0.0324 |
| ENGINE_A_CRYPTO |      0 | trend_ema             | DEGRADED   |        6 | -0.633273 |      0.190983 |  0        |   0.0341 |
| ENGINE_A_CRYPTO |      0 | trend_ema             | STRESS     |        5 | -0.687873 |      0.292573 |  0        |   0.0355 |
| ENGINE_A_CRYPTO |      0 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      0 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      0 | buy_and_hold          | DEGRADED   |        5 | -0.863855 |      0.191746 |  0.003559 |   0.0596 |
| ENGINE_A_CRYPTO |      0 | buy_and_hold          | STRESS     |        5 | -0.752569 |      0.299335 |  0.005694 |   0.0472 |
| ENGINE_A_CRYPTO |      0 | trend_ema+rule_regime | DEGRADED   |        6 | -0.616818 |      0.195058 |  0        |   0.0333 |
| ENGINE_A_CRYPTO |      0 | trend_ema+rule_regime | STRESS     |        5 | -0.636794 |      0.308894 |  0        |   0.033  |
| ENGINE_A_CRYPTO |      0 | trend_ema+hmm_regime  | DEGRADED   |        6 | -0.633273 |      0.190983 |  0        |   0.0341 |
| ENGINE_A_CRYPTO |      0 | trend_ema+hmm_regime  | STRESS     |        5 | -0.687873 |      0.292573 |  0        |   0.0355 |
| ENGINE_A_CRYPTO |      1 | trend_ema_wf          | DEGRADED   |       21 |  0.37361  |      0.411129 | -0.000969 |   0.046  |
| ENGINE_A_CRYPTO |      1 | trend_ema_wf          | STRESS     |       21 | -0.244031 |      0.762449 | -0.001938 |   0.0562 |
| ENGINE_A_CRYPTO |      1 | trend_ema             | DEGRADED   |        8 | -0.028054 |      0.267684 |  0        |   0.0378 |
| ENGINE_A_CRYPTO |      1 | trend_ema             | STRESS     |        8 | -0.425598 |      0.482288 |  0        |   0.0449 |
| ENGINE_A_CRYPTO |      1 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      1 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      1 | buy_and_hold          | DEGRADED   |        4 | -0.108334 |      0.155728 |  0.002746 |   0.0488 |
| ENGINE_A_CRYPTO |      1 | buy_and_hold          | STRESS     |        5 | -0.786923 |      0.288633 |  0        |   0.0393 |
| ENGINE_A_CRYPTO |      1 | trend_ema+rule_regime | DEGRADED   |        8 | -0.028054 |      0.267684 |  0        |   0.0378 |
| ENGINE_A_CRYPTO |      1 | trend_ema+rule_regime | STRESS     |        8 | -0.425598 |      0.482288 |  0        |   0.0449 |
| ENGINE_A_CRYPTO |      1 | trend_ema+hmm_regime  | DEGRADED   |        8 | -0.028054 |      0.267684 |  0        |   0.0378 |
| ENGINE_A_CRYPTO |      1 | trend_ema+hmm_regime  | STRESS     |        8 | -0.425598 |      0.482288 |  0        |   0.0449 |
| ENGINE_A_CRYPTO |      2 | trend_ema_wf          | DEGRADED   |       16 | -0.804021 |      0.502395 | -0.003064 |   0.0454 |
| ENGINE_A_CRYPTO |      2 | trend_ema_wf          | STRESS     |       16 | -1.05787  |      0.926815 | -0.005446 |   0.0636 |
| ENGINE_A_CRYPTO |      2 | trend_ema             | DEGRADED   |        5 | -0.451005 |      0.166635 |  0        |   0.0226 |
| ENGINE_A_CRYPTO |      2 | trend_ema             | STRESS     |        5 | -0.614032 |      0.310022 |  0        |   0.0307 |
| ENGINE_A_CRYPTO |      2 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      2 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      2 | buy_and_hold          | DEGRADED   |        0 |  2.07201  |      0.025167 |  0.017918 |   0.0932 |
| ENGINE_A_CRYPTO |      2 | buy_and_hold          | STRESS     |        0 |  1.56052  |      0.038718 |  0.027567 |   0.074  |
| ENGINE_A_CRYPTO |      2 | trend_ema+rule_regime | DEGRADED   |       62 |  0.060829 |      2.00709  | -0.00343  |   0.0736 |
| ENGINE_A_CRYPTO |      2 | trend_ema+rule_regime | STRESS     |        8 | -0.109978 |      0.476153 | -0.004085 |   0.0496 |
| ENGINE_A_CRYPTO |      2 | trend_ema+hmm_regime  | DEGRADED   |        5 | -0.451005 |      0.166635 |  0        |   0.0226 |
| ENGINE_A_CRYPTO |      2 | trend_ema+hmm_regime  | STRESS     |        5 | -0.614032 |      0.310022 |  0        |   0.0307 |
| ENGINE_A_CRYPTO |      3 | trend_ema_wf          | DEGRADED   |        7 | -0.625947 |      0.143547 |  0        |   0.0473 |
| ENGINE_A_CRYPTO |      3 | trend_ema_wf          | STRESS     |        7 | -0.79805  |      0.28285  |  0        |   0.0607 |
| ENGINE_A_CRYPTO |      3 | trend_ema             | DEGRADED   |        6 | -0.57214  |      0.12367  |  0        |   0.0627 |
| ENGINE_A_CRYPTO |      3 | trend_ema             | STRESS     |        6 | -0.616238 |      0.223468 |  0        |   0.0575 |
| ENGINE_A_CRYPTO |      3 | flat                  | DEGRADED   |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      3 | flat                  | STRESS     |        0 |  0        |      0        |  0        |   0      |
| ENGINE_A_CRYPTO |      3 | buy_and_hold          | DEGRADED   |        5 | -0.831463 |      0.096276 |  0.003487 |   0.0752 |
| ENGINE_A_CRYPTO |      3 | buy_and_hold          | STRESS     |        5 | -0.815286 |      0.169796 |  0.00558  |   0.0672 |
| ENGINE_A_CRYPTO |      3 | trend_ema+rule_regime | DEGRADED   |       11 | -0.604853 |      0.233003 |  0        |   0.0674 |
| ENGINE_A_CRYPTO |      3 | trend_ema+rule_regime | STRESS     |        9 | -0.445924 |      0.332204 |  0        |   0.0484 |
| ENGINE_A_CRYPTO |      3 | trend_ema+hmm_regime  | DEGRADED   |        6 | -0.248624 |      0.196324 |  0        |   0.0336 |
| ENGINE_A_CRYPTO |      3 | trend_ema+hmm_regime  | STRESS     |        6 | -0.433491 |      0.344121 |  0        |   0.037  |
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
