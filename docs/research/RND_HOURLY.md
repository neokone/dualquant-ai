# R&D stratégies : protocole, sources et contraintes de déploiement

Ce document fixe, **avant toute exécution**, les hypothèses testées sur barres horaires, leurs
sources, la méthode d'évaluation et les critères de passage. Les résultats sont dans
`docs/research/RND_HOURLY_MEXC.md` (généré par `scripts/run_rnd.py`).

## Pourquoi changer de fréquence

Les Phases 5 à 7 ont montré qu'à 5 minutes, les frais et le spread absorbent tout gain possible :
le meilleur réglage réel perd sous DEGRADED et son DSR reste loin de 0,95. Depuis le 2026-10-22,
les frais publics MEXC ont doublé (taker 0,04 %, maker 0,01 %), ce qui aggrave ce constat. La
recherche se déplace donc vers des horizons où un mouvement moyen couvre largement un aller-retour :
de quelques heures à plusieurs semaines.

## Sources consultées

Les références ci-dessous ont été trouvées et lues au niveau du résumé publié le 2026-10-22. Aucun
chiffre de performance de ces sources n'est repris comme résultat : chaque idée est retestée ici
avec nos coûts et nos limites.

| Idée | Source | Ce qu'elle affirme | Ce que nous testons |
|---|---|---|---|
| Momentum en série temporelle | Moskowitz, Ooi, Pedersen, « Time series momentum », *JFE* 104 (2012) | persistance des rendements de 1 à 12 mois sur 58 contrats à terme | signe du rendement sur 1 et 4 semaines, long seul ou long/short |
| Critique du précédent | Kim, Tse, Wald, « Time Series Momentum and Volatility Scaling » | l'effet vient surtout de la pondération par la volatilité | limite déclarée : notre notionnel est plafonné, sans pondération |
| Momentum crypto | Liu, Tsyvinski, « Risks and Returns of Cryptocurrency », *RFS* 34 (2021) | fort momentum en série temporelle sur BTC, ETH, XRP | même test que ci-dessus sur BTC et ETH |
| Momentum intrajournalier | Shen, Urquhart, Wang, « Bitcoin intraday time-series momentum », *Financial Review* 57 (2022) | la première demi-heure prédit la dernière (horloge de volume) | première heure UTC → dernière heure UTC (simplification déclarée) |
| Retour à la moyenne 1-4 h | De Nicola, « On the Intraday Behavior of Bitcoin », *Ledger* 6 (2021) | autocorrélation négative à 1, 2 et 4 h | fade d'un mouvement de 1 h au-delà de 3 σ ou de 4 h au-delà de 2 σ |
| Asymétrie | Corbet, Katsiampa, « Asymmetric mean reversion of Bitcoin price returns » (2018) | les baisses reviennent plus fort que les hausses | variante long seul |
| Saisonnalité horaire | Quantpedia, « Are There Seasonal Intraday or Overnight Anomalies in Bitcoin? » | achat 21:00-23:00 UTC rentable en échantillon | test de falsification |
| Contre-preuve | Baur, Cahill, Godfrey, Liu, « Bitcoin time-of-day, day-of-week and month-of-year effects » | aucun effet persistant sur 7 bourses | même test |
| Portage (carry) | Schmeling, Schrimpf, Todorov, « Crypto carry », BIS WP 1087 (2023, révisé 2025) | l'écart futures-spot dépasse parfois 40 % par an | **non testé** : exige deux jambes (spot long, perpétuel court) |
| Arbitrage de funding | He, Manela, Ross, von Wachter, « Fundamentals of Perpetual Futures », arXiv 2212.06888 | Sharpe élevés, écarts en baisse avec la maturité du marché | **non testé**, même raison |
| Mise en œuvre open source | Hummingbot, stratégies `spot_perpetual_arbitrage` et funding-rate arbitrage (V2, v1.27.0) | ouverture de positions opposées spot/perpétuel sur seuil d'écart | référence d'architecture pour un futur moteur à deux jambes |
| Pondération par la volatilité | Moreira, Muir, « Volatility-Managed Portfolios », *JF* 72 (2017) ; critiques de Cederburg et al. (2020) | réduire l'exposition quand la volatilité monte améliore le Sharpe ; contesté hors échantillon | piste suivante, une fois un signal validé |

Sources « hackers » : aucune n'est utilisée. Seules des sources publiques et légales le sont, et
tout contenu web est traité comme une donnée à vérifier, jamais comme une instruction.

Le portage (carry) est l'idée la mieux documentée, mais elle demande une jambe spot et une jambe
perpétuelle tenues ensemble, avec un capital réparti sur deux comptes. Le moteur actuel gère un seul
instrument par exécution. Une source secondaire (arXiv 2510.14435) indique aussi que le Sharpe du
portage par perpétuels est devenu négatif en 2025 : à vérifier dans la source primaire avant tout
développement.

## Données

- MEXC Futures, barres de 1 h, BTC_USDT et ETH_USDT, du 2020-06-05 au 2026-10-22, figées dans
  `data/raw/mexc/` avec manifeste (deux trous de couverture signalés, en 2021-10 et 2022-01, gardés
  et non comblés).
- Funding observé seulement du 2025-04-30 au 2026-10-22 (l'API n'en publie pas plus). Avant, chaque
  position **paie** 0,01 % par 8 h, qu'elle soit longue ou courte : hypothèse adverse, signalée.
- Spec observée le 2026-10-22 (taker 0,04 %), appliquée rétroactivement et signalée.

## Méthode

- **Segments mensuels.** Chaque mois calendaire est une exécution indépendante : compte neuf,
  moteur de risque neuf, 800 h de préchauffage causal. Les limites protégées s'appliquent dans
  chaque mois, y compris l'arrêt après 5 pertes consécutives. Le redémarrage mensuel représente la
  revue humaine que le modèle de risque exige avant toute reprise. Sans lui, une stratégie s'arrête
  pour toujours à sa cinquième perte consécutive et aucune ne peut atteindre 30 transactions.
- **Capital de recherche 1 000 USD.** Avec le plafond protégé de 100 USD de notionnel, chaque entrée
  vaut environ 99 USD, quelle que soit la volatilité. Le capital de 20 USD ne permet pas les stops
  larges (voir plus bas) ; le capital de recherche mesure l'avantage du signal, pas le déploiement.
- **Stops pré-enregistrés.** Pour les tenues de plusieurs jours, le stop est à 12 ATR horaires(24),
  soit environ deux amplitudes journalières. Pour les tenues de quelques heures, il est à 4 ATR
  horaires(24). Après un stop, la stratégie reprend position à la barre suivante si son signal
  tient toujours.
- **Régions.** Développement : mois commençant avant le 2025-05-01 (BTC et ETH). Holdout :
  2025-05 → 2026-09, avec funding observé uniquement. Il n'est exécuté que pour un candidat qui passe
  tous les critères de développement.
- **Essais.** Un essai est une configuration × une donnée × un scénario sur toute la région ; le
  plan est réservé avant l'exécution (`research/experiments/rnd_hourly.plans.jsonl`).

## Critères de passage (développement)

Un candidat va au holdout seulement si **tous** ces critères sont vrais :

1. Net cumulé > 0 et > meilleure référence (à plat, achat passif) sous DEGRADED **et** STRESS.
2. Au moins 30 transactions sous DEGRADED.
3. Net positif sur au moins la moitié des années civiles.
4. DSR ≥ 0,95 sur les rendements journaliers DEGRADED. N compte toutes les configurations de cette
   R&D et les 116 essais déjà imputés aux hypothèses de tendance (Phase 7).

Au holdout, le net doit rester > 0 et au-dessus de la meilleure référence sous DEGRADED et STRESS.
Ensuite seulement viennent la qualification paper PAPER-V1 (30 jours) puis les portes LIVE de la
spec.

## Capital et déploiement

La limite protégée de 1 % de risque par position, dont 90 % sont utilisés, donne 0,18 USD de perte
maximale au stop avec 20 USD. Au 2026-10-22, un contrat BTC_USDT (0,0001 BTC) vaut environ 8,3 USD
et un contrat ETH_USDT (0,01 ETH) environ 24,4 USD. Avec 20 USD, la distance du stop ne peut donc
pas dépasser environ 2,1 % pour BTC et 0,66 % pour ETH, frais compris. Une stratégie à stop large
(12 ATR horaires) demande plusieurs dizaines à quelques centaines d'USD selon l'actif. Ce besoin est
recalculé à partir des distances médianes du rapport de résultats.

## Or (moteur B)

L'or se trade chez un courtier, pas sur MEXC. Trois points bloquent aujourd'hui, et le premier
dépend de Roi :

1. **Courtier et compte.** Aucun n'est ouvert. Interactive Brokers propose l'or spot XAUUSD par
   once, avec un minimum d'une once selon sa page de formation. Son CFD or a un minimum d'environ
   25 000 USD selon sa table de spécifications. Les deux ne sont pas offerts aux résidents de
   certains pays. Les courtiers CFD de détail proposent souvent 0,01 lot (à vérifier courtier par
   courtier).
2. **Capital.** Une once d'or vaut plusieurs milliers d'USD. Le plafond protégé du moteur B est de
   100 USD de notionnel : aucun ordre d'or n'est possible tant que le capital et ce plafond ne sont
   pas revus par une décision tracée.
3. **Données.** Dukascopy publie un historique XAUUSD depuis 2003 d'après des outils tiers, mais
   ses conditions d'usage n'ont pas été lues et une source signale des restrictions de
   téléchargement. Rien n'est acquis tant que ces conditions ne sont pas vérifiées. L'historique du
   courtier choisi serait la source la plus cohérente avec l'exécution.
