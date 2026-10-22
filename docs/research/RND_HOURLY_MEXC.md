# R&D stratégies sur barres horaires MEXC (BTC, ETH)

> Simulation historique sur données réelles MEXC. Spec et frais observés le 2026-10-22 appliqués
> rétroactivement ; funding observé depuis le 2025-04-30, **supposé adverse** avant (0,01 % par 8 h
> payé par toute position). Un résultat passé simulé n'est pas une promesse de résultat futur.

Commande : `poetry run python -I scripts/run_rnd.py` ; version de résultats 2 ; registre `research/experiments/rnd_hourly.jsonl` (tête `ef57baf8c021881a`, 72 essais enregistrés par cette exécution). Protocole et sources : `docs/research/RND_HOURLY.md`.

## Données et segments

- BTC_USDT_Min60_20200605T0300_20261022T0500: 55918 bars of 0 days 01:00:00, 2020-06-05 03:00 → 2026-10-22 05:00 UTC ; développement : 57 mois (2020-08 → 2025-04), dont 57 avec funding supposé ; holdout verrouillé : 17 mois (2025-05 → 2026-09).
- ETH_USDT_Min60_20200605T0300_20261022T0500: 55918 bars of 0 days 01:00:00, 2020-06-05 03:00 → 2026-10-22 05:00 UTC ; développement : 57 mois (2020-08 → 2025-04), dont 57 avec funding supposé ; holdout verrouillé : 17 mois (2025-05 → 2026-09).
- Capital de recherche 1000 USD par mois, limites protégées de `config/risk_limits.yaml` inchangées (notionnel ≤ 100 USD, donc l'entrée est plafonnée par le notionnel).

## Références (développement)

| données   | référence      |   net BASE |   net DEGRADED |   net STRESS |   trades |
|:----------|:---------------|-----------:|---------------:|-------------:|---------:|
| BTC_USDT  | flat           |       0    |           0    |         0    |        0 |
| BTC_USDT  | buy_and_hold_h |     141.58 |         118.83 |        51.83 |       39 |
| ETH_USDT  | flat           |       0    |           0    |         0    |        0 |
| ETH_USDT  | buy_and_hold_h |     102.94 |          86.28 |        40.96 |       37 |

## Candidats (développement)

DSR sur les rendements journaliers DEGRADED, N = 136 essais (20 configurations de cette R&D + 116 essais déjà imputés aux hypothèses de tendance), variance des Sharpe estimée sur les 20 configurations.

| données   | config           |   net BASE |   net DEGRADED |   net STRESS |   trades | années > 0   |   Sharpe ann. |   DSR | verdict   | raisons                                                                                                                                          |
|:----------|:-----------------|-----------:|---------------:|-------------:|---------:|:-------------|--------------:|------:|:----------|:-------------------------------------------------------------------------------------------------------------------------------------------------|
| BTC_USDT  | tsmom_1w_long    |      71.9  |          52.5  |        -0.76 |      159 | 4/6          |          0.3  |     0 | REJECTED  | DEGRADED: net 52.50 <= max(0, best baseline 118.83); STRESS: net -0.76 <= max(0, best baseline 51.83); DSR 0.0 < 0.95                            |
| BTC_USDT  | tsmom_1w_ls      |     -89.82 |        -122.78 |      -211.34 |      312 | 1/6          |         -0.55 |     0 | REJECTED  | DEGRADED: net -122.78 <= max(0, best baseline 118.83); STRESS: net -211.34 <= max(0, best baseline 51.83); positive in 1/6 years; DSR 0.0 < 0.95 |
| BTC_USDT  | tsmom_4w_long    |     199.03 |         181.15 |       135.56 |       78 | 4/6          |          1.07 |     0 | REJECTED  | DSR 0.0 < 0.95                                                                                                                                   |
| BTC_USDT  | tsmom_4w_ls      |     228.3  |         200.45 |       121.5  |      147 | 4/6          |          0.95 |     0 | REJECTED  | DSR 0.0 < 0.95                                                                                                                                   |
| BTC_USDT  | intraday_mom     |    -108.26 |        -150.72 |      -194.2  |     1004 | 0/6          |         -3.03 |     0 | REJECTED  | DEGRADED: net -150.72 <= max(0, best baseline 118.83); STRESS: net -194.20 <= max(0, best baseline 51.83); positive in 0/6 years; DSR 0.0 < 0.95 |
| BTC_USDT  | tod_21_23        |     -41.52 |         -96.84 |      -194.01 |     1396 | 0/6          |         -1.22 |     0 | REJECTED  | DEGRADED: net -96.84 <= max(0, best baseline 118.83); STRESS: net -194.01 <= max(0, best baseline 51.83); positive in 0/6 years; DSR 0.0 < 0.95  |
| BTC_USDT  | reversal_1h_long |     -81.96 |         -98.47 |      -145.29 |      414 | 0/6          |         -1.1  |     0 | REJECTED  | DEGRADED: net -98.47 <= max(0, best baseline 118.83); STRESS: net -145.29 <= max(0, best baseline 51.83); positive in 0/6 years; DSR 0.0 < 0.95  |
| BTC_USDT  | reversal_1h_ls   |    -161.18 |        -184.95 |      -266.61 |      756 | 1/6          |         -1.84 |     0 | REJECTED  | DEGRADED: net -184.95 <= max(0, best baseline 118.83); STRESS: net -266.61 <= max(0, best baseline 51.83); positive in 1/6 years; DSR 0.0 < 0.95 |
| BTC_USDT  | reversal_4h_long |    -107.84 |        -127.93 |      -189.33 |      494 | 2/6          |         -1.06 |     0 | REJECTED  | DEGRADED: net -127.93 <= max(0, best baseline 118.83); STRESS: net -189.33 <= max(0, best baseline 51.83); positive in 2/6 years; DSR 0.0 < 0.95 |
| BTC_USDT  | reversal_4h_ls   |    -270.09 |        -307.44 |      -381.66 |      917 | 0/6          |         -2.04 |     0 | REJECTED  | DEGRADED: net -307.44 <= max(0, best baseline 118.83); STRESS: net -381.66 <= max(0, best baseline 51.83); positive in 0/6 years; DSR 0.0 < 0.95 |
| ETH_USDT  | tsmom_1w_long    |     127.09 |         113.2  |        72.54 |      157 | 5/6          |          0.64 |     0 | REJECTED  | DSR 0.0 < 0.95                                                                                                                                   |
| ETH_USDT  | tsmom_1w_ls      |      78.84 |          56.14 |       -18.91 |      303 | 2/6          |          0.24 |     0 | REJECTED  | DEGRADED: net 56.14 <= max(0, best baseline 86.28); STRESS: net -18.91 <= max(0, best baseline 40.96); positive in 2/6 years; DSR 0.0 < 0.95     |
| ETH_USDT  | tsmom_4w_long    |     154.04 |         141.8  |       104.99 |       83 | 4/6          |          0.71 |     0 | REJECTED  | DSR 0.0 < 0.95                                                                                                                                   |
| ETH_USDT  | tsmom_4w_ls      |     120.69 |         100.72 |        32.02 |      154 | 4/6          |          0.44 |     0 | REJECTED  | STRESS: net 32.02 <= max(0, best baseline 40.96); DSR 0.0 < 0.95                                                                                 |
| ETH_USDT  | intraday_mom     |     -98.13 |        -127.41 |      -231.84 |     1139 | 0/6          |         -2.37 |     0 | REJECTED  | DEGRADED: net -127.41 <= max(0, best baseline 86.28); STRESS: net -231.84 <= max(0, best baseline 40.96); positive in 0/6 years; DSR 0.0 < 0.95  |
| ETH_USDT  | tod_21_23        |     -68.38 |        -120.23 |      -205.7  |     1347 | 1/6          |         -1.34 |     0 | REJECTED  | DEGRADED: net -120.23 <= max(0, best baseline 86.28); STRESS: net -205.70 <= max(0, best baseline 40.96); positive in 1/6 years; DSR 0.0 < 0.95  |
| ETH_USDT  | reversal_1h_long |     -91.24 |        -105.13 |      -145.73 |      395 | 0/6          |         -1.22 |     0 | REJECTED  | DEGRADED: net -105.13 <= max(0, best baseline 86.28); STRESS: net -145.73 <= max(0, best baseline 40.96); positive in 0/6 years; DSR 0.0 < 0.95  |
| ETH_USDT  | reversal_1h_ls   |    -128.06 |        -151.74 |      -222.62 |      728 | 0/6          |         -1.69 |     0 | REJECTED  | DEGRADED: net -151.74 <= max(0, best baseline 86.28); STRESS: net -222.62 <= max(0, best baseline 40.96); positive in 0/6 years; DSR 0.0 < 0.95  |
| ETH_USDT  | reversal_4h_long |    -103.08 |        -121.96 |      -180.85 |      529 | 1/6          |         -0.87 |     0 | REJECTED  | DEGRADED: net -121.96 <= max(0, best baseline 86.28); STRESS: net -180.85 <= max(0, best baseline 40.96); positive in 1/6 years; DSR 0.0 < 0.95  |
| ETH_USDT  | reversal_4h_ls   |    -200.98 |        -235.21 |      -329.77 |      976 | 0/6          |         -1.37 |     0 | REJECTED  | DEGRADED: net -235.21 <= max(0, best baseline 86.28); STRESS: net -329.77 <= max(0, best baseline 40.96); positive in 0/6 years; DSR 0.0 < 0.95  |

## Holdout

Aucun candidat n'a passé tous les critères de développement : le holdout reste **fermé**.

## Activité et limites de risque

| données   | config           | refus et fermetures du risque (DEGRADED)   |
|:----------|:-----------------|:-------------------------------------------|
| BTC_USDT  | buy_and_hold_h   | aucun                                      |
| BTC_USDT  | tsmom_1w_long    | {'REFUSED:RISK_CONSECUTIVE_LOSSES': 24}    |
| BTC_USDT  | tsmom_1w_ls      | {'REFUSED:RISK_CONSECUTIVE_LOSSES': 1621}  |
| BTC_USDT  | tsmom_4w_long    | aucun                                      |
| BTC_USDT  | tsmom_4w_ls      | {'REFUSED:RISK_CONSECUTIVE_LOSSES': 266}   |
| BTC_USDT  | intraday_mom     | {'REFUSED:RISK_CONSECUTIVE_LOSSES': 714}   |
| BTC_USDT  | tod_21_23        | {'REFUSED:RISK_CONSECUTIVE_LOSSES': 689}   |
| BTC_USDT  | reversal_1h_long | {'REFUSED:RISK_CONSECUTIVE_LOSSES': 1}     |
| BTC_USDT  | reversal_1h_ls   | {'REFUSED:RISK_CONSECUTIVE_LOSSES': 37}    |
| BTC_USDT  | reversal_4h_long | {'REFUSED:RISK_CONSECUTIVE_LOSSES': 97}    |
| BTC_USDT  | reversal_4h_ls   | {'REFUSED:RISK_CONSECUTIVE_LOSSES': 526}   |
| ETH_USDT  | buy_and_hold_h   | aucun                                      |
| ETH_USDT  | tsmom_1w_long    | aucun                                      |
| ETH_USDT  | tsmom_1w_ls      | {'REFUSED:RISK_CONSECUTIVE_LOSSES': 917}   |
| ETH_USDT  | tsmom_4w_long    | aucun                                      |
| ETH_USDT  | tsmom_4w_ls      | {'REFUSED:RISK_CONSECUTIVE_LOSSES': 1858}  |
| ETH_USDT  | intraday_mom     | {'REFUSED:RISK_CONSECUTIVE_LOSSES': 566}   |
| ETH_USDT  | tod_21_23        | {'REFUSED:RISK_CONSECUTIVE_LOSSES': 784}   |
| ETH_USDT  | reversal_1h_long | {'REFUSED:RISK_CONSECUTIVE_LOSSES': 13}    |
| ETH_USDT  | reversal_1h_ls   | {'REFUSED:RISK_CONSECUTIVE_LOSSES': 47}    |
| ETH_USDT  | reversal_4h_long | {'REFUSED:RISK_CONSECUTIVE_LOSSES': 45}    |
| ETH_USDT  | reversal_4h_ls   | {'REFUSED:RISK_CONSECUTIVE_LOSSES': 316}   |

## Capital déployable

- mexc_btc_usdt_min60 : distance médiane du stop 2 ATR = 1.55%, 4 ATR = 3.10%, 12 ATR = 9.30% du prix (développement).
- mexc_eth_usdt_min60 : distance médiane du stop 2 ATR = 1.97%, 4 ATR = 3.94%, 12 ATR = 11.83% du prix (développement).
- Avec 20 USD et 1 % de risque par position (0,18 USD utilisés), une position d'un contrat n'est permise que si la perte au stop plus les frais restent sous 0,18 USD : voir l'analyse de `docs/research/RND_HOURLY.md`.

## Lecture

- Le seul signal qui tient après coûts est le **momentum à 4 semaines sur BTC** (`tsmom_4w_long`,
  `tsmom_4w_ls`). Il bat l'achat passif sous DEGRADED et STRESS, avec plus de 30 transactions et
  4 années positives sur 6. Son Sharpe annualisé (1,07 et 0,95) reste toutefois sous le seuil
  qu'exige le nombre d'essais. Calculé à partir des Sharpe du tableau, ce seuil SR0 vaut environ
  3,1 avec N = 136, et encore 1,3 si l'on ne garde que la dispersion des 8 réglages de momentum.
  Le DSR est donc proche de 0 : **non validé**. Sans correction pour les essais multiples, la
  probabilité d'un Sharpe positif serait d'environ 0,99. C'est un indice, pas une preuve.
- Sur ETH, le momentum à 1 et 4 semaines est positif mais ne bat pas assez l'achat passif, ou
  échoue au DSR.
- Le momentum intrajournalier, la fenêtre 21:00-23:00 UTC et le retour à la moyenne à 1-4 h perdent
  sur toutes les années ou presque. Les frais d'un aller-retour quotidien (0,04 % × 2, × 1,5 sous
  DEGRADED) dépassent l'effet mesuré. Ces résultats confirment ici Baur et al. contre la règle
  horaire publiée.
- Les versions long/short sont presque toujours moins bonnes que les versions long seul, et elles
  déclenchent beaucoup plus souvent l'arrêt après 5 pertes consécutives.
- Toute la région de développement utilise le funding adverse supposé (aucun funding publié avant
  2025-04-30). Le holdout, avec le funding observé, reste fermé.
