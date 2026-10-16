# Protocole d'expérience (Phase 5)

Implémentation : `src/dualquant/research/registry.py`, `src/dualquant/strategies/`, `scripts/run_baselines.py`. Tests : `tests/unit/test_registry.py`, `tests/integration/test_strategy_risk.py`.

## Avant tout test

1. Chaque hypothèse est un fichier `research/hypotheses/H-*.yaml` validé (mécanisme, régime attendu et régime d'échec, modèle nul, baselines, plages de paramètres, métrique primaire, critères de rejet, budget d'essais, coûts supposés), conformément à §12.1.
2. Les paramètres testés sont **pré-enregistrés** dans `src/dualquant/strategies/catalog.py`. Changer un paramètre crée un nouvel essai compté dans le budget.

## Exécution

- Split chronologique : 70 % in-sample, 30 % out-of-sample, sans recouvrement ; les indicateurs repartent de zéro sur chaque segment, rien ne traverse la frontière.
- Trois scénarios de coûts par segment : BASE, DEGRADED, STRESS.
- Chaque exécution est enregistrée dans un registre JSON Lines **en ajout seul** (`research/experiments/*.jsonl`) avec hypothèse, paramètres, split, scénario, `run_id` (empreinte de la spec, des données, de la seed, du capital, de la stratégie et de la version), drapeaux de validation.
- Le registre refuse un essai au-delà du budget de l'hypothèse (`TRIAL_BUDGET_EXHAUSTED`) ou pour une hypothèse non enregistrée.

## Décision d'acceptation (`evaluate_candidate`)

| Situation | Verdict |
|---|---|
| Données synthétiques | `SOFTWARE_TEST_ONLY`, jamais d'acceptation |
| Aucun essai OOS | `NOT_VALIDATED` (un résultat in-sample seul ne suffit jamais) |
| Moins de 30 trades OOS dans un scénario requis | `NOT_VALIDATED` |
| Net OOS ≤ meilleure baseline (plat ou achat passif) en DEGRADED ou STRESS | `REJECTED` |
| Bat les baselines OOS en DEGRADED **et** STRESS avec assez de trades | `ACCEPTED_FOR_NEXT_PHASE` (validation statistique de la Phase 7 encore requise) |

## Stratégie d'exécution commune

`DualQuantStrategy` : signal causal sur barre close → stop à `stop_atr × ATR` → taille telle que la perte au stop plus les frais aller-retour reste sous `risk_fraction × max_risk_per_position × equity` → `RiskEngine.check` → porte de marge → ordre au marché, puis stop-market `reduce_only` posé dès le fill. À chaque barre, si une limite de perte quotidienne ou de drawdown est franchie avec une position ouverte, la position est **fermée** (`FLATTEN:<raison>`).

## Résultat actuel

`docs/research/PHASE5_BASELINES_SYNTHETIC.md` : 60 essais sur données synthétiques, tous les candidats sont `SOFTWARE_TEST_ONLY`. Le moteur B ne trade pas avec 20 USD : le lot minimal dépasse le notionnel protégé de 100 USD. Aucun résultat de marché n'existe tant que des données réelles ne sont pas acquises.
