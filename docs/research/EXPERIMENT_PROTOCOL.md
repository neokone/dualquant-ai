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

`DualQuantStrategy` : signal causal sur barre close → stop à `stop_atr × ATR` → taille telle que la perte au stop plus les frais aller-retour reste sous `risk_fraction × max_risk_per_position × equity`, puis plafonnée au notionnel et au levier protégés (marge de 1 %, `SIZE_CAPPED`) → `RiskEngine.check` → porte de marge → ordre au marché, puis stop-market `reduce_only` posé dès le fill. À chaque barre, si une limite de perte quotidienne ou de drawdown est franchie avec une position ouverte, la position est **fermée** (`FLATTEN:<raison>`).

## Résultat actuel

`docs/research/PHASE5_BASELINES_SYNTHETIC.md` : 60 essais sur données synthétiques, tous les candidats sont `SOFTWARE_TEST_ONLY`. Le moteur B ne trade pas avec 20 USD : le lot minimal dépasse le notionnel protégé de 100 USD. Aucun résultat de marché n'existe tant que des données réelles ne sont pas acquises.

Sur données réelles (`docs/research/PHASE5_BASELINES_MEXC_BTC_USDT_MIN5.md`, BTC_USDT 5 min MEXC, 2025-10-21 → 2026-10-16, funding observé) : `trend_ema`, `range_breakout` et `mean_reversion_z` sont **`REJECTED`**. Aucun ne bat la meilleure baseline OOS (achat passif, 1,12 USD sous DEGRADED), et les deux premiers ont moins de 30 transactions. L'achat passif est arrêté par la limite de pertes consécutives, comme prévu (pas de remise à zéro automatique).

# Phase 6 : régimes, walk-forward, adaptation et ablation

## Régimes (spec §11.1)

| Méthode | Fichier | Information utilisée à `t` |
|---|---|---|
| Règles : écart EMA 20/100 rapporté à l'ATR (tendance), volatilité réalisée 60 barres contre ses quantiles des 500 valeurs *précédentes* (volatilité), hystérésis entrée/sortie et confirmation de 5 barres | `src/dualquant/regimes/rules.py` | barres closes jusqu'à `t` |
| HMM gaussien 2 états sur les rendements log, estimé par Baum-Welch sur le pli d'entraînement seul, états ordonnés par variance, hystérésis de probabilité 0,7 / 0,3 | `src/dualquant/regimes/hmm.py` | probabilité **filtrée** P(état_t \| x_1..x_t) |

La probabilité **lissée** (`smoothed_posteriors`) utilise le futur : elle n'existe que pour les diagnostics et le test de contrôle négatif, et aucun chemin de décision ne l'appelle. Le HMM est implémenté en NumPy (environ 150 lignes testées) plutôt que par une dépendance, car l'entretien d'une bibliothèque HMM tierce n'a pas été vérifié dans cette phase. Les diagnostics (`regimes/diagnostics.py`) mesurent l'accord avec une vérité connue (données synthétiques seulement), les changements, le délai de détection et les faux changements.

## Walk-forward (spec §11.3)

`research/walkforward.py` découpe la série en plis ancrés ou glissants, avec `purge` barres exclues entre l'entraînement et le test, et un **holdout final verrouillé** en fin de série, séparé lui aussi par une purge. Les invariants sont revérifiés par `WalkForwardPlan.check()` et par un test de propriétés. Chaque fenêtre de test reçoit des barres antérieures de préchauffage causal (`trade_start_ns`) : les indicateurs se remplissent, mais aucun ordre ni point d'équité n'est produit avant la clôture de la première barre de test.

## Recherche et adaptation bornées (spec §12.3, §12.4)

- `research/search.py` : espace fini, versionné et haché (au plus `max_combinations`).
- `TrialRegistry.reserve` : le plan complet (grille × plis + OOS) est **réservé avant toute exécution** et imputé immédiatement au budget de l'hypothèse ; un essai planifié hors réservation, ou au-delà, est refusé.
- `research/adaptation.py` : à chaque pli, la politique ne voit que les scores d'entraînement de ce pli. Elle change de paramètres seulement si le gain dépasse l'hystérésis, au plus `max_changes` fois et jamais pendant le refroidissement. En cas d'égalité, elle garde le choix courant. Les limites de risque ne sont pas des paramètres.
- `research/guards.py` + `config/guarded_files.sha256` : le run refuse de démarrer si une garde de risque, la porte d'acceptation ou un test gardé a changé ; la CI échoue aussi. Les empreintes des limites de risque sont comparées avant et après le run.

## Porte d'ablation (`research/ablation.py`)

Un composant est `ENABLED` seulement si, sur données réelles, la somme de son net OOS sur les plis bat la référence qu'il modifie **et** la meilleure baseline sous DEGRADED et STRESS, qu'il gagne au moins la moitié des plis contre la référence, et qu'il compte au moins 30 transactions OOS. Sinon il est `DISABLED` avec ses raisons. Des données synthétiques donnent toujours `DISABLED` / `SOFTWARE_TEST_ONLY`.

## Résultat actuel

`docs/research/PHASE6_WALKFORWARD_SYNTHETIC.md` : 168 essais synthétiques. L'optimisation walk-forward, le filtre de régime par règles et le filtre HMM sont tous **désactivés**. Sous STRESS, aucun ne bat ni la référence fixe ni le modèle nul, en plus du statut synthétique. Le holdout n'a pas été ouvert.

Sur données réelles (`docs/research/PHASE6_WALKFORWARD_MEXC_BTC_USDT_MIN5.md`, 84 essais, 4 plis ancrés, purge d'un jour, holdout final verrouillé à 15 %) : les trois composants sont **`DISABLED`**. Le net OOS cumulé est de −2,63 USD pour la référence, −1,95 avec le filtre par règles et −1,88 avec le filtre HMM sous DEGRADED, tous sous le modèle nul. La sélection walk-forward garde la référence à chaque pli (gain dans l'hystérésis). Le HMM change d'état des centaines de fois par pli sur des rendements 5 min : instable, non utilisable tel quel. Le holdout n'a pas été ouvert.

# Phase 7 : validation statistique et résistance

| Contrôle | Fichier | Hypothèses et limites |
|---|---|---|
| PSR et Deflated Sharpe Ratio | `src/dualquant/statistics/overfitting.py` | Sharpe par période ; corrige asymétrie et kurtosis, pas l'autocorrélation ; N brut conservateur quand les essais sont corrélés |
| PBO par CSCV | idem | blocs contigus, toutes les combinaisons moitié/moitié ; ignore la dépendance entre blocs |
| Stabilité de voisinage | idem | voisins à un pas sur un axe de la grille |
| IC par bootstrap stationnaire | `src/dualquant/statistics/bootstrap.py` | bloc moyen T^(1/3) déclaré, intervalle percentile, au moins 20 observations |
| Sonde de fuite empirique | `src/dualquant/statistics/leakage.py` | futur réécrit (miroir et aléatoire) à plusieurs coupes ; contrôles positifs obligatoires |
| Rapprochement ledger | `src/dualquant/engines/runner.py` (`_reconcile`) | net du compte = réalisé de tous les cycles + latent − carry ; frais positions = frais fills ; sinon `SystemFailure` |
| Registre chaîné | `src/dualquant/research/registry.py` | SHA-256 de la ligne précédente ; la troncature de queue se vérifie contre la tête publiée |

**Règle de promotion ajoutée :** avant d'ouvrir le holdout, un composant doit passer la porte d'ablation **et** avoir un DSR ≥ 0,95 calculé avec le nombre d'essais imputés à son hypothèse.

Résultat actuel : `docs/research/PHASE7_VALIDATION_SYNTHETIC.md`. Aucun DSR n'approche le seuil, toutes les sondes de fuite sont correctes, les contrôles positifs sont détectés et tous les runs se rapprochent du ledger.

Sur données réelles (`docs/research/PHASE7_VALIDATION_MEXC_BTC_USDT_MIN5.md`, région de sélection seule, 87 888 barres) : le meilleur des 9 réglages `trend_ema` perd 0,57 USD sous DEGRADED et son DSR, avec 58 essais imputés, vaut 0,137, loin de 0,95. Aucune sonde de fuite ne se déclenche et les deux contrôles positifs sont détectés.

**Correction du PBO.** Une stratégie arrêtée par `RISK_CONSECUTIVE_LOSSES` reste à plat jusqu'à la fin du run. Les combinaisons CSCV où toutes les configurations sont à plat sur une moitié n'ont pas de classement, et les compter tirait le PBO vers 0,5. Elles sont désormais exclues et comptées (`n_degenerate`) ; le PBO vaut `None` si aucune n'est informative. Sur un an de données réelles, toutes les combinaisons sont dans ce cas : le PBO n'y est pas informatif, et le walk-forward par pli reste la mesure principale.
