# Momentum cross-sectionnel hebdomadaire (9 perpétuels MEXC)

> Simulation historique sur données réelles MEXC (barres 1 h). Un résultat passé simulé n'est pas une promesse de résultat futur. Univers choisi le 2026-10-22 (survivants) : biais favorable.

Commande : `poetry run python -I scripts/run_xsmom_weekly.py` ; hypothèse `research/hypotheses/H-XSMOM_WEEKLY.yaml` ; plan de développement `fb01e9f2515d130f91e61668` réservé avant calcul ; résultats `research/experiments/xsmom_weekly_results.json`.

## Développement (2020-07-06 → 2025-05-01), 1 000 USD de capital fixe

| règle | net BASE | net DEGRADED | net STRESS | Sharpe DEGRADED | perte max DEGRADED | coûts DEGRADED | funding DEGRADED | transactions |
|:--|--:|--:|--:|--:|--:|--:|--:|--:|
| xs_mom_4w_ls | 670.10 | 330.17 | -625.15 | 0.18 | 500.31 | 203.96 | -738.03 | 1732 |
| xs_mom_4w_long_abs | 5599.39 | 5334.10 | 4590.53 | 1.33 | 855.54 | 163.86 | -569.68 | 698 |
| buy_and_hold_ew | 4947.59 | 4657.38 | 3799.94 | 1.14 | 1403.94 | 44.32 | -809.06 | 2151 |

- `xs_mom_4w_ls` : **REJECTED**, DSR 0.003 (152 essais) ; raisons : net STRESS -625.15 <= 0; Sharpe DEGRADED 0.18 <= buy_and_hold_ew 1.14; DSR 0.003 < 0.95
  - net DEGRADED par année : {'2020': 160.02, '2021': 339.29, '2022': 83.27, '2023': 52.61, '2024': -326.97, '2025': 21.95}
- `xs_mom_4w_long_abs` : **REJECTED**, DSR 0.417 (152 essais) ; raisons : DSR 0.418 < 0.95
  - net DEGRADED par année : {'2020': 678.71, '2021': 3046.88, '2022': -262.39, '2023': 1427.56, '2024': 807.99, '2025': -364.66}
- `buy_and_hold_ew` net DEGRADED par année : {'2020': 635.05, '2021': 3641.43, '2022': -1249.34, '2023': 980.7, '2024': 990.47, '2025': -340.93}

## Holdout

Aucune règle n'a passé tous les critères de développement : le holdout reste **fermé**.
## Lecture (2026-10-24)

- **Verdict : REJETÉ, holdout fermé**, selon les critères fixés avant calcul.
- La règle acheteuse (`xs_mom_4w_long_abs`) fait mieux que le panier à poids égaux sur chaque mesure : net, Sharpe 1,33 contre 1,14, perte maximale 856 contre 1 404 USD, et elle passe en USDT dans les marchés baissiers (2022 : −262 contre −1 249). Elle échoue sur le seul critère statistique : après 152 essais de tendance et de momentum, le Sharpe maximal attendu du hasard (1,42 annualisé) dépasse le sien. Sur 4,8 ans, son avantage n'est pas distinguable de la chance.
- Une part de son résultat vient du marché haussier lui-même (le panier gagne +4 657 USD) et l'univers est biaisé en sa faveur (survivants choisis en 2026).
- La version long-short, neutre au marché, ne gagne pas après coûts : le funding adverse supposé (−738 USD) et les coûts (−204 USD) absorbent l'effet.
- Ce qui permettrait de conclure sans ajouter d'essais : des données nouvelles, postérieures à la décision, c'est-à-dire une observation en temps réel préenregistrée (shadow ou démo), pas un nouveau réglage.
