# Phase 7 — validation statistique sur données RÉELLES (mexc_btc_usdt_min5)

> Simulation historique sur données réelles MEXC (`docs/research/DATA_SOURCES.md`) : spec et frais
> observés le 2026-10-16 appliqués rétroactivement, spread estimé à 1 tick, funding observé.
> Le holdout final du plan Phase 6 reste verrouillé : aucun composant n'a passé l'ablation.

Données : BTC_USDT_Min5_20251021T1905_20261016T2340: 103736 bars of 0 days 00:05:00, 2025-10-21 19:05 → 2026-10-16 23:40 UTC ; région de sélection 87888 barres
(2025-10-21 19:05 → 2026-08-22 23:00 UTC).

Commande : `poetry run python -I scripts/run_validation.py --dataset mexc_btc_usdt_min5`. Moteur A seulement (le moteur B ne
peut pas trader avec 20 USD). Configurations : grille `trend_ema_wf` v1, coûts DEGRADED.

## Sélection et surajustement

Conventions : Sharpe **par barre** (non annualisé), rendements simples de l'équité ; DSR et PSR
selon Bailey et López de Prado (2012, 2014), PBO selon Bailey, Borwein, López de Prado et Zhu
(2017) ; IC par bootstrap stationnaire (Politis et Romano 1994, bloc moyen T^(1/3)). Le DSR avec N
brut est conservateur, car les configurations sont corrélées. Le CSCV ignore la dépendance entre blocs.

| mesure                                                 | réel (sélection Phase 6, hors holdout)       | nul : marche aléatoire, même volatilité                        |
|:-------------------------------------------------------|:---------------------------------------------|:---------------------------------------------------------------|
| barres / configurations                                | 87888 / 9                                    | 87888 / 9                                                      |
| meilleure config (fast, slow) sur la période           | (20, 120)                                    | (20, 120)                                                      |
| net meilleure config / référence 10-30 (USD, DEGRADED) | -0.5732 / -0.4470                            | -0.1535 / -1.2242                                              |
| transactions meilleure config                          | 6                                            | 14                                                             |
| Sharpe par barre                                       | -0.001932                                    | -0.0003252                                                     |
| PSR (SR* = 0)                                          | 0.277                                        | 0.462                                                          |
| DSR (N = 9 configs de la grille)                       | 0.179 (SR0 0.001067)                         | 0.076 (SR0 0.004513)                                           |
| DSR (N = 58 essais imputés aux hypothèses de tendance) | 0.137 (SR0 0.001637)                         | 0.016 (SR0 0.006922)                                           |
| PBO CSCV (10 blocs, 252 combinaisons)                  | non informatif (252 sans classement exclues) | non informatif (252 sans classement exclues)                   |
| P(perte OOS du meilleur IS)                            | 0.500                                        | 0.500                                                          |
| IC 95 % rendement moyen par barre                      | [-1.3e-06, 3.42e-07]                         | [-1.37e-06, 1.37e-06]                                          |
| IC 95 % Sharpe par barre                               | [-0.00641, 0.00314]                          | [-0.00722, 0.00679]                                            |
| voisins de grille : net min / moyen                    | -1.511 / -1.115                              | -0.6368 / -0.6315                                              |
| net meilleure config BASE / DEGRADED / STRESS          | -1.3012 / -0.5732 / -0.6153                  | -0.7991 / -0.1535 / -0.7773                                    |
| écart max ledger (USD)                                 | 6.3e-09                                      | 1.1e-08                                                        |
| barres à rendement non nul, meilleure config           | 152 / 87887                                  | 729 / 87887                                                    |
| refus du risque, meilleure config                      | REFUSED:RISK_CONSECUTIVE_LOSSES              | REFUSED:RISK_CONSECUTIVE_LOSSES, REFUSED:RISK_DAILY_LOSS_LIMIT |

Lecture : le meilleur des 9 réglages sur la période réelle fait -0.5732 USD net (DEGRADED) ; son DSR, avec les 58 essais imputés aux hypothèses de tendance sur ce jeu, vaut 0.137, donc en dessous du seuil de 0.95. Le jeu nul a la même
volatilité par barre que la période réelle mais aucune dérive : il montre ce que la sélection seule
produit. Aucune ouverture du holdout n'est justifiée tant que la porte d'ablation Phase 6 rejette
tous les composants.

Activité : la meilleure configuration n'a un rendement non nul que sur 152 des 87887 barres (REFUSED:RISK_CONSECUTIVE_LOSSES). La limite de
pertes consécutives arrête toute nouvelle entrée pour le reste du run, sans remise à zéro automatique
(`docs/architecture/RISK_MODEL.md`) : sur une longue période, ces statistiques décrivent surtout le
début de la période. Les combinaisons CSCV sans classement (toutes les configurations à plat sur une
moitié) sont exclues du PBO et comptées ; le PBO restant porte donc sur un sous-ensemble non
aléatoire des combinaisons. Le walk-forward de la Phase 6, qui relance un run par pli, reste la
mesure principale.

## Sondes de fuite temporelle (contrôles négatifs et positifs)

Pour chaque coupe (1/4, 1/2, 3/4), le futur est réécrit deux fois : miroir en log-prix et chemin
aléatoire. Une sortie qui change avant la coupe est une fuite.

| modèle                                             |   fuites détectées | attendu   | résultat   |
|:---------------------------------------------------|-------------------:|:----------|:-----------|
| flat                                               |                  0 | aucune    | OK         |
| buy_and_hold                                       |                  0 | aucune    | OK         |
| trend_ema                                          |                  0 | aucune    | OK         |
| range_breakout                                     |                  0 | aucune    | OK         |
| mean_reversion_z                                   |                  0 | aucune    | OK         |
| rule_regime                                        |                  0 | aucune    | OK         |
| hmm_regime (paramètres estimés avant la 1re coupe) |                  0 | aucune    | OK         |
| trend_ema+rule_regime                              |                  0 | aucune    | OK         |
| CONTRÔLE POSITIF : lit la clôture suivante         |                  4 | fuite     | OK         |
| CONTRÔLE POSITIF : moyenne de toute la série       |                  5 | fuite     | OK         |

## Ledger, positions et intégrité du registre

- 24 runs : chaque run vérifie que le PnL net du compte égale la somme
  des PnL réalisés de **tous** les cycles de position, plus le latent, moins le carry, et que les frais
  des positions égalent ceux des fills (`SystemFailure` sinon).
- Registres chaînés par hachage SHA-256 (modification, réordonnancement ou suppression interne
  détectés). Une troncature de queue n'est détectable que contre la tête publiée ici :

| registre                        |   essais | chaîne   | tête             |
|:--------------------------------|---------:|:---------|:-----------------|
| phase5_mexc_btc_usdt_min5.jsonl |       30 | intègre  | ef06a7d4663d22e7 |
| phase6_mexc_btc_usdt_min5.jsonl |       84 | intègre  | 9dc028a744fa04bc |

## Lacunes déclarées (non masquées)

- Une seule source (MEXC), un seul instrument, environ un an de barres 5 min ; spread estimé
  (pas d'historique de carnet), marge initiale `ASSUMPTION`, liquidation non simulée.
- Les sondes de fuite tournent sur les 20 000 premières barres de la région de sélection.
- Le moteur B est non testable économiquement à 20 USD avec les limites protégées actuelles.
- La CV purgée k-fold et la longueur de bloc optimale du bootstrap ne sont pas implémentées. Les
  sondes de fuite sont empiriques et finies.
- Aucune reprise après crash du moteur de simulation n'est testée au-delà de l'intégrité du registre
  (relevant de la Phase 8 : paper/shadow, redémarrage, perte de connexion).
