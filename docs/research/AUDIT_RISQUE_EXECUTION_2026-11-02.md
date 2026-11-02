# Audit du risque et du modèle d'exécution, moteurs BTC et or (2026-11-02)

Suite de `AUDIT_CODE_2026-11-02.md` (PR #27). Références de métier :
- FIA, *Best Practices for Automated Trading Risk Controls and System Safeguards* (2024) ;
- SEC Rule 15c3-5 (*Market Access Rule*) ;
- les contrôles pré-trade CME (*price banding*, *messaging limits*).

## 1. Contrôle pré-trade indépendant (`risk/risk_engine.py`, miroir Rust `native/dq_core/src/risk.rs`)

Ordre des contrôles : arrêt, empreinte des limites, moteur, champs finis, capital positif,
fraîcheur des données, prix de référence et collier, perte du jour, drawdown, pertes consécutives,
nombre de positions, stop du bon côté, notionnel, levier, perte prévue ≤ part du capital.

| Point | Pratique de référence | Verdict |
|---|---|---|
| Échec fermé sur toute exception | FIA §« fail-safe » | conforme |
| Collier de prix vs référence indépendante | CME *price banding*, 15c3-5 « erroneous orders » | conforme |
| Taille max, notionnel max, levier, perte max par position | FIA « order size / credit limits » | conforme |
| Limites figées et empreinte vérifiée à chaque ordre | 15c3-5 « controls under exclusive control » | conforme |
| Ordre de sortie (`reduces_exposure`) : passe sans limite | FIA : *reduce-only* ne doit **jamais** augmenter l'exposition | **écart** : rien ne vérifiait la quantité contre la position |
| Perte prévue = écart au stop + frais | les praticiens ajoutent le glissement au stop (gap) | à savoir : la perte réelle d'un stop sauté dépasse la perte prévue |

**Correction (passerelle FIX or, `fix/gateway.py`)** : une sortie est refusée
(`GATEWAY_REDUCE_EXCEEDS_POSITION`) dans trois cas :
- elle va dans le sens de la position ;
- il n'y a pas de position ;
- sa quantité dépasse la position moins les sorties déjà en attente du même côté.

Avant la correction, une « sortie » de vente sans position ouvrait une vente à découvert sur
l'or, même kill switch déclenché. Un test existant affirmait ce comportement : il est corrigé.
Côté OKX, le drapeau `reduceOnly` est envoyé à la bourse (`live/okx.py` l. 333), et c'est elle
qui fait respecter la règle.

## 2. Garde de teneur de marché (`risk/mm_guard.py`, miroir Rust `mm.rs`)

La garde vérifie :
- la taille par ordre ;
- l'inventaire au pire cas, ordres ouverts inclus ;
- le notionnel ;
- le collier en bps ;
- le débit d'ordres ;
- l'arrêt sur inventaire et sur drawdown.

C'est la liste FIA. La fenêtre de débit est fixe, pas glissante : jusqu'à 2 fois la limite
peut passer à la jonction de deux fenêtres. C'est sans risque aux réglages actuels (20 cotations/s).

## 3. Modèle d'exécution or (`simulation/xau_ecn.py`)

| Point | Avant | Référence | Correction |
|---|---|---|---|
| Commission | 10 USD par million échangé (hypothèse), soit 0,024 $/oz à 2 400 $ | mesurée par la sonde MT5 Dukascopy du 2026-10-29 : 0,20 $/oz par côté | `commission_per_oz = 0.20` (8× plus cher, comme en vrai) |
| Sharpe par minute | une valeur sur 60 secondes **ayant un tick**, donc des minutes de longueur inégale | rééchantillonnage sur l'horloge | dernière valeur à chaque frontière de minute |
| Annualisation | √525 600, soit 24 h/24 et 7 j/7 | l'or cote environ 23 h par jour, 5 jours par semaine | √(252 × 1 380) ; le Sharpe annualisé baisse d'environ 19 % |
| Remplissage | seulement si le marché traverse le prix (pas de file) | sonde MT5 : 8 traversées = 8 exécutions, 0 exécution sans traversée à 0,01 lot | conforme à ce que fait vraiment Dukascopy ; inchangé |
| Volatilité du quoter | EWMA, demi-vie 5 min, sur les variations de mid à 1 s | tutoriel hftbacktest : écart-type sur 10 min, pas de 100 ms | deux estimateurs standard ; EWMA (RiskMetrics) gardé |
| Frais maker | paramètre explicite par scénario (`mm_as_ofi.py`) | le tutoriel suppose une ristourne de −0,005 % | conforme ; sans ristourne, le teneur de marché perd (mesuré le 2026-10-29) |

## 4. Reste à lire ligne par ligne

`live/router.py` (le pré-contrôle a été lu : mode, droits, kill switch, réconciliation, cohérence
entre l'ordre et le contrôle de risque, entrées au marché interdites ; conforme), `paper/`,
`platform/`, `data/`.
