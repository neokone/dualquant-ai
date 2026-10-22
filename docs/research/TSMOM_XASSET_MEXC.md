# Réplication multi-actifs du momentum à 4 semaines (MEXC, barres horaires)

> Simulation historique sur données réelles MEXC. Specs et frais observés le 2026-10-22 appliqués
> rétroactivement, frais relevés au plancher public 0,01 % / 0,04 % là où MEXC affiche 0 % ;
> funding **supposé adverse** (0,01 % par 8 h payé par toute position) avant les observations.
> Un résultat passé simulé n'est pas une promesse de résultat futur.

Commande : `poetry run python -I scripts/run_tsmom_xasset.py` ; version de résultats 2 ; registre `tsmom_xasset.jsonl` (tête `ca3a800c418d8b0d`). Hypothèse : `research/hypotheses/H-TSMOM_XASSET.yaml`.

## Données

- ZEC_USDT_Min60_20200629T1000_20261022T1000: 53826 bars of 0 days 01:00:00, 2020-06-29 10:00 → 2026-10-22 10:00 UTC ; développement 56 mois (2020-09 → 2025-04) ; holdout verrouillé 17 mois.
- SOL_USDT_Min60_20200925T0600_20261022T1000: 53232 bars of 0 days 01:00:00, 2020-09-25 06:00 → 2026-10-22 10:00 UTC ; développement 54 mois (2020-11 → 2025-04) ; holdout verrouillé 17 mois.
- XRP_USDT_Min60_20200619T1000_20261022T1000: 55091 bars of 0 days 01:00:00, 2020-06-19 10:00 → 2026-10-22 10:00 UTC ; développement 57 mois (2020-08 → 2025-04) ; holdout verrouillé 17 mois.
- NEAR_USDT_Min60_20201015T0800_20261022T1000: 52749 bars of 0 days 01:00:00, 2020-10-15 08:00 → 2026-10-22 10:00 UTC ; développement 53 mois (2020-12 → 2025-04) ; holdout verrouillé 17 mois.
- AVAX_USDT_Min60_20200923T0800_20261022T1000: 53276 bars of 0 days 01:00:00, 2020-09-23 08:00 → 2026-10-22 10:00 UTC ; développement 54 mois (2020-11 → 2025-04) ; holdout verrouillé 17 mois.
- AAVE_USDT_Min60_20201016T0700_20261022T1000: 52725 bars of 0 days 01:00:00, 2020-10-16 07:00 → 2026-10-22 10:00 UTC ; développement 53 mois (2020-12 → 2025-04) ; holdout verrouillé 17 mois.
- DOGE_USDT_Min60_20201026T0600_20261022T1000: 52486 bars of 0 days 01:00:00, 2020-10-26 06:00 → 2026-10-22 10:00 UTC ; développement 53 mois (2020-12 → 2025-04) ; holdout verrouillé 17 mois.

## Portefeuille équipondéré (critère principal, développement)

Net en USD pour 1 000 USD par actif (moyenne journalière des actifs actifs ce jour-là). DSR sur les rendements journaliers DEGRADED du portefeuille, N = 150 essais (2 règles x 7 actifs + 136 antérieurs), variance des Sharpe estimée sur les 14 séries par actif.

| règle            |   net BASE |   net DEGRADED |   net STRESS |   Sharpe ann. |   DSR | actifs gagnants   | verdict   | raisons                                                                                                                                                                                 |
|:-----------------|-----------:|---------------:|-------------:|--------------:|------:|:------------------|:----------|:----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| xa_tsmom_4w_long |     284.41 |          270   |       239.08 |          1.43 | 0.527 | 3/7               | REJECTED  | DSR 0.527 < 0.95; bat sa référence sur 3/7 actifs < 4                                                                                                                                   |
| xa_tsmom_4w_ls   |     247.76 |          231.8 |       174.22 |          1.12 | 0.239 | 2/7               | REJECTED  | portefeuille DEGRADED: net 231.80 <= max(0, buy_and_hold 257.54); portefeuille STRESS: net 174.22 <= max(0, buy_and_hold 210.38); DSR 0.239 < 0.95; bat sa référence sur 2/7 actifs < 4 |

| référence      |   net BASE |   net DEGRADED |   net STRESS |
|:---------------|-----------:|---------------:|-------------:|
| flat           |       0    |           0    |         0    |
| buy_and_hold_h |     273.51 |         257.54 |       210.38 |

## Par actif (développement)

| actif     | règle            |   net DEGRADED |   net STRESS |   buy & hold STRESS |   trades |   Sharpe ann. | bat sa référence (STRESS)   |
|:----------|:-----------------|---------------:|-------------:|--------------------:|---------:|--------------:|:----------------------------|
| ZEC_USDT  | xa_tsmom_4w_long |         -26.39 |       -55.06 |             -110.46 |       70 |         -0.13 | non                         |
| SOL_USDT  | xa_tsmom_4w_long |         341.81 |       311.55 |              205.44 |       63 |          1.63 | oui                         |
| XRP_USDT  | xa_tsmom_4w_long |         292.75 |       253.93 |              318.4  |       83 |          0.92 | non                         |
| NEAR_USDT | xa_tsmom_4w_long |         184.63 |       160.83 |               22.86 |       55 |          0.91 | oui                         |
| AVAX_USDT | xa_tsmom_4w_long |         240.87 |       213.26 |              215.51 |       74 |          0.81 | non                         |
| AAVE_USDT | xa_tsmom_4w_long |          72.11 |        46.05 |                0.72 |       67 |          0.36 | oui                         |
| DOGE_USDT | xa_tsmom_4w_long |         735.56 |       704.36 |              766.5  |       67 |          0.86 | non                         |
| ZEC_USDT  | xa_tsmom_4w_ls   |         -69.94 |      -130.63 |             -110.46 |      137 |         -0.27 | non                         |
| SOL_USDT  | xa_tsmom_4w_ls   |         351.36 |       293.75 |              205.44 |      130 |          1.39 | oui                         |
| XRP_USDT  | xa_tsmom_4w_ls   |         195.87 |       117.8  |              318.4  |      163 |          0.53 | non                         |
| NEAR_USDT | xa_tsmom_4w_ls   |         170.08 |       117.48 |               22.86 |      119 |          0.66 | oui                         |
| AVAX_USDT | xa_tsmom_4w_ls   |         235.42 |       207.28 |              215.51 |      141 |          0.73 | non                         |
| AAVE_USDT | xa_tsmom_4w_ls   |          30.11 |       -18.32 |                0.72 |      132 |          0.12 | non                         |
| DOGE_USDT | xa_tsmom_4w_ls   |         680.34 |       618.26 |              766.5  |      132 |          0.78 | non                         |

Corrélation des PnL journaliers de `xa_tsmom_4w_long` entre actifs : médiane 0.23, min 0.01, max 0.40.

## Holdout

Aucune règle n'a passé tous les critères de développement : le holdout reste **fermé**.
## Lecture (2026-10-22)

- **Verdict : REJETÉ, holdout fermé.** Aucune des deux règles ne passe tous les critères fixés d'avance.
- La version long seule bat le portefeuille buy-and-hold sous DEGRADED (270 contre 258 USD) et STRESS (239 contre 210 USD), avec un Sharpe annualisé de 1,43 et des PnL peu corrélés entre actifs (médiane 0,23). Mais son DSR est de 0,53, loin de 0,95 une fois comptés les 150 essais, et elle ne bat sa référence que sur 3 actifs sur 7.
- Une grande part du gain vient de l'exposition au marché crypto en hausse sur 2020-2025, pas d'un avantage propre à la règle : buy-and-hold fait presque autant.
- La version long/short est moins bonne que buy-and-hold : vendre à découvert les altcoins a coûté en frais et en funding adverse supposé.
- Conséquence : rien n'est promu. Le momentum crypto reste une piste, mais il faudrait plus d'actifs ou plus d'histoire pour atteindre le seuil statistique, et non des paramètres ajustés sur ces résultats.
