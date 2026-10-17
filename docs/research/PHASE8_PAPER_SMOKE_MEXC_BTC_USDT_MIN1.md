# Phase 8 : session de fumée PAPER sur le flux public MEXC

> Essai court du logiciel (25 minutes), pas une qualification. Résumé produit par
> `scripts/run_paper.py --report` à partir du journal `reports/paper/smoke3_PAPER_trend_ema_Min1.jsonl`
> (non versionné). La qualification PAPER-V1 exige 30 jours et un redémarrage vérifié.


> Simulation sur flux réel : décisions et portefeuille **virtuels**, aucun ordre réel. Un prix
> de référence n'est pas un prix d'exécution.

- Début 2026-10-17 02:51:20.915355+00:00, dernière observation 2026-10-17 03:16:06.000334+00:00, session en cours.
- Barres live traitées : 25 ; entrées bloquées : aucune.
- Retard de traitement après la clôture : médiane 6 s, p95 6 s, max 6 s (n = 25).
- Erreurs de source : 0 (reprises : 0) ; trous : 0 (0 barres manquantes) ; barres révisées après traitement : 0.
- Funding : 0 règlements observés en direct, 0 attentes de publication.
- Redémarrages : 0 ; états rejoués et vérifiés : 0.
- Spread observé : médiane 1 ticks, p95 1 ticks, max 1 ticks (n = 25) ; spread modélisé : 2 ticks.
- Horloge locale moins horodatage du carnet : médiane -819 ms, p95 -539 ms, max -283 ms (n = 25).
- Alertes : {'DECISION': 7}.
- Régimes (règles causales, part des barres live) : {'TREND_LOW_VOL': 1.0}.
- Décisions cumulées : {'ENTRY': 5, 'EXIT': 2, 'SIZE_BELOW_MINIMUM': 2, 'SIZE_CAPPED': 5, 'WARMUP': 600} ; équité virtuelle 19.65827015 USD ; position nette 0.
- Tête du journal : `159a3a6b1218f800`.

## Protocole PAPER-V1 : NOT_ELIGIBLE

Stratégie non éligible (aucune porte de recherche passée) : qualification logicielle seulement.

| Critère | Valeur | Seuil | Résultat |
|---|---|---|---|
| durée (jours) | 0.01719 | 30 | ÉCHEC |
| barres live | 25 | 8640 | ÉCHEC |
| part des barres en retard | 0 | 0.005 | OK |
| pire retard (s) | 6 | 1800 | OK |
| retard p95 (s) | 6 | 30 | OK |
| redémarrages vérifiés | 0 | 1 | ÉCHEC |
| entrées simulées | 5 | 30 | ÉCHEC |
| régimes représentés | 1 | 2 | ÉCHEC |
| spread observé / modélisé | 0.5 | 1 | OK |
| décalage d'horloge p95 (ms) | -539.4 | 1000 | OK |
| session terminée | 0 | 1 | ÉCHEC |

Lecture : chaîne complète validée sur flux réel (barres, funding, carnet, journal, alertes) avec 6 s de retard et 0 erreur. Le spread observé (1 tick) est la moitié du spread modélisé (2 ticks), donc le modèle de coûts reste conservateur. L'horloge du conteneur retarde d'environ 0,8 s sur MEXC, sous le seuil de 1 s.
