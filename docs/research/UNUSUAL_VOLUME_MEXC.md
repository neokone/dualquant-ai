# Mouvements inhabituels : chocs de volume sur 9 perpétuels MEXC (spec §13)

> Simulation historique sur données réelles MEXC (barres 1 h). Un résultat passé simulé n'est pas une promesse de résultat futur. Univers choisi le 2026-10-22 (survivants) : biais favorable.

Commande : `poetry run python -I scripts/run_unusual_volume.py` ; hypothèse `research/hypotheses/H-UNUSUAL_VOLUME.yaml` (engagée avant tout calcul) ; plan `50ae82ad1644e93a875f7b83` réservé avant calcul ; résultats `research/experiments/unusual_volume_results.json`.

Interprétation fixée : volume inhabituel par rapport à la référence causale de l'actif ; n'identifie aucun intervenant et ne dit rien de ses intentions.

## Développement (2020-07-05 → 2025-05-01)

307 événements (z >= 4, un par actif et par 24 h) ; 0 écartés faute de barre d'entrée ou de sortie ; retour du volume sous z = 1 en 6.0 h (médiane).

Étude d'événement (rendement brut dans la direction de la barre de l'événement, entrée à l'ouverture suivante) :

| horizon | rendement moyen | t | n |
|:--|--:|--:|--:|
| +1h | -0.00022 | -0.15 | 307 |
| +4h | -0.00233 | -0.90 | 307 |
| +24h | 0.00471 | 0.75 | 307 |

| règle | événements | net BASE | net DEGRADED | net STRESS | moyenne/événement DEGRADED | placebo q95 | Sharpe DEGRADED | perte max DEGRADED |
|:--|--:|--:|--:|--:|--:|--:|--:|--:|
| volume_shock_continuation | 307 | 94.78 | 55.86 | -36.34 | 0.1820 | 0.2285 | 0.13 | 147.36 |
| volume_shock_reversal | 307 | -194.11 | -233.03 | -325.23 | -0.7591 | 0.2135 | -0.56 | 288.78 |

- `volume_shock_continuation` : **REJECTED**, DSR 0.001 (154 essais), part des placebos au moins aussi bons : 0.065 ; raisons : net STRESS -36.34 <= 0; mean per event 0.1820 <= placebo q95 0.2285; DSR 0.001 < 0.95
  - net DEGRADED par année : {'2020': 37.33, '2021': 82.49, '2022': 31.93, '2023': -44.01, '2024': -13.17, '2025': -38.71}
- `volume_shock_reversal` : **REJECTED**, DSR 0.000 (154 essais), part des placebos au moins aussi bons : 0.93 ; raisons : net DEGRADED -233.03 <= 0; net STRESS -325.23 <= 0; mean per event -0.7591 <= placebo q95 0.2135; DSR 0.000 < 0.95
  - net DEGRADED par année : {'2020': -67.76, '2021': -121.77, '2022': -82.91, '2023': 8.08, '2024': 0.36, '2025': 30.96}

## Holdout

Aucune règle n'a passé tous les critères de développement : le holdout reste **fermé**.

## Tests incomplets

- Grosses transactions, déséquilibre acheteur/vendeur et déséquilibre du carnet : fonctions écrites et testées (`src/dualquant/research/unusual.py`), mais aucune histoire de plusieurs années n'existe pour ces données ; test de valeur ajoutée **incomplet**.
- Open interest : aucune histoire disponible ; jamais reconstitué à partir des bougies ; test **incomplet**.
