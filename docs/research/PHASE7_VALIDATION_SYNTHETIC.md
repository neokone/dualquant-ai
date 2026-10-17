# Phase 7 — validation statistique sur données SYNTHÉTIQUES

> Données synthétiques : ces chiffres valident les outils (contrôle nul compris), pas une
> stratégie. Le holdout final de la Phase 6 reste verrouillé : aucun composant n'a été activé.

Commande : `poetry run python -I scripts/run_validation.py`. Moteur A seulement (le moteur B ne
peut pas trader avec 20 USD). Configurations : grille `trend_ema_wf` v1, coûts DEGRADED.

## Sélection et surajustement

Conventions : Sharpe **par barre** (non annualisé), rendements simples de l'équité ; DSR et PSR
selon Bailey et López de Prado (2012, 2014), PBO selon Bailey, Borwein, López de Prado et Zhu
(2017) ; IC par bootstrap stationnaire (Politis et Romano 1994, bloc moyen T^(1/3)). Le DSR avec N
brut est conservateur, car les configurations sont corrélées. Le CSCV ignore la dépendance entre blocs.

| mesure                                                  | régimes (Phase 6, hors holdout)                                                             | nul : marche aléatoire sans dérive   |
|:--------------------------------------------------------|:--------------------------------------------------------------------------------------------|:-------------------------------------|
| barres / configurations                                 | 12550 / 9                                                                                   | 12550 / 9                            |
| meilleure config (fast, slow) sur la période            | (5, 60)                                                                                     | (5, 60)                              |
| net meilleure config / référence 10-30 (USD, DEGRADED)  | -0.6284 / -0.8382                                                                           | 0.6562 / -0.5841                     |
| transactions meilleure config                           | 7                                                                                           | 18                                   |
| Sharpe par barre                                        | -0.01134                                                                                    | 0.005445                             |
| PSR (SR* = 0)                                           | 0.0982                                                                                      | 0.729                                |
| DSR (N = 9 configs de la grille)                        | 0.017 (SR0 0.007256)                                                                        | 0.318 (SR0 0.009685)                 |
| DSR (N = 116 essais imputés aux hypothèses de tendance) | 0.004 (SR0 0.01232)                                                                         | 0.109 (SR0 0.01645)                  |
| PBO CSCV (10 blocs, 252 combinaisons)                   | 0.500 (112 sans classement exclues)                                                         | 0.000 (182 sans classement exclues)  |
| P(perte OOS du meilleur IS)                             | 0.778                                                                                       | 0.222                                |
| IC 95 % rendement moyen par barre                       | [-7.61e-06, 9.29e-07]                                                                       | [-4.71e-06, 1.17e-05]                |
| IC 95 % Sharpe par barre                                | [-0.0305, 0.00583]                                                                          | [-0.0101, 0.0234]                    |
| voisins de grille : net min / moyen                     | -0.936 / -0.8532                                                                            | -0.9037 / -0.7981                    |
| net meilleure config BASE / DEGRADED / STRESS           | -0.6701 / -0.6284 / -0.7546                                                                 | 0.7271 / 0.6562 / 0.1851             |
| écart max ledger (USD)                                  | 0.0e+00                                                                                     | 5.0e-11                              |
| barres à rendement non nul, meilleure config            | 129 / 12549                                                                                 | 617 / 12549                          |
| refus du risque, meilleure config                       | REFUSED:RISK_CONSECUTIVE_LOSSES, REFUSED:RISK_DAILY_LOSS_LIMIT, REFUSED:RISK_LEVERAGE_LIMIT | REFUSED:RISK_CONSECUTIVE_LOSSES      |

Lecture : sur le jeu nul, aucune configuration n'a d'avantage par construction. Une seule réalisation
peut donner n'importe quel PBO ; sur 16 réalisations de bruit, le test unitaire vérifie une moyenne
proche de 0,5. Sur les deux jeux, le DSR reste loin du seuil de 0,95 qui serait exigé, en plus de la
porte d'ablation, avant d'ouvrir le holdout. Un net positif sur le jeu nul (meilleur de 9) illustre
exactement le biais de sélection que le DSR corrige.

Activité : la meilleure configuration n'a un rendement non nul que sur 129 des 12549 barres (REFUSED:RISK_CONSECUTIVE_LOSSES, REFUSED:RISK_DAILY_LOSS_LIMIT, REFUSED:RISK_LEVERAGE_LIMIT). La limite de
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
| CONTRÔLE POSITIF : lit la clôture suivante         |                  3 | fuite     | OK         |
| CONTRÔLE POSITIF : moyenne de toute la série       |                  6 | fuite     | OK         |

## Ledger, positions et intégrité du registre

- 24 runs : chaque run vérifie que le PnL net du compte égale la somme
  des PnL réalisés de **tous** les cycles de position, plus le latent, moins le carry, et que les frais
  des positions égalent ceux des fills (`SystemFailure` sinon).
- Registres chaînés par hachage SHA-256 (modification, réordonnancement ou suppression interne
  détectés). Une troncature de queue n'est détectable que contre la tête publiée ici :

| registre               |   essais | chaîne   | tête             |
|:-----------------------|---------:|:---------|:-----------------|
| phase5_synthetic.jsonl |       60 | intègre  | 2b19d9ab6c1bfd50 |
| phase6_synthetic.jsonl |      168 | intègre  | 1224e03040801e01 |

## Échecs bloquants corrigés dans cette phase

- Commissions, exposition et nombre de positions **sous-estimés** en mode NETTING. Nautilus
  réutilise un identifiant de position, et seul le dernier cycle était compté. C'est corrigé
  (instantanés de position inclus), avec un rapprochement ledger qui échoue en cas d'écart. Les
  rapports des Phases 5 et 6 ont été régénérés. Le PnL net était déjà exact (lu sur le compte).

## Lacunes déclarées (non masquées)

- Aucune donnée de marché réelle. Les specs d'instruments sont `ASSUMPTION` ; la liquidation et
  les sessions de l'or ne sont pas simulées.
- Le moteur B est non testable économiquement à 20 USD avec les limites protégées actuelles.
- La CV purgée k-fold et la longueur de bloc optimale du bootstrap ne sont pas implémentées. Les
  sondes de fuite sont empiriques et finies.
- Aucune reprise après crash du moteur de simulation n'est testée au-delà de l'intégrité du registre
  (relevant de la Phase 8 : paper/shadow, redémarrage, perte de connexion).
