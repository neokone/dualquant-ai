# Note de recherche technique — Phase 1 (statut : partiel)

Date : 2026-10-16. Référence : spec §2.3, §8, §9.1, §20, §23 Phase 1.

Cette note ne contient que ce qui a été **réellement vérifié** dans cette session : disponibilité des paquets sur PyPI, installation sous Python 3.13, licences lues dans les métadonnées installées et un prototype d'aller-retour. Les comparaisons d'API approfondies, les articles scientifiques et la lecture du code source des candidats restent à faire ; ils sont listés en §6. Aucun choix ci-dessous n'est définitif.

## 1. Environnement vérifié

- Python 3.13.16, Poetry disponible. Le dépôt n'ayant aucun gestionnaire établi (audit Phase 0), **Poetry** sera utilisé conformément à §20.
- Résolution conjointe pip réussie pour : nautilus_trader 1.231.0, arcticdb 6.28.0, duckdb 1.5.6, pydantic 2.14.1, statsmodels 0.15.0, scikit-learn 1.9.1, hmmlearn 0.3.3, langgraph 1.2.16, numpy 2.5.4.
- **Contrainte de compatibilité observée** : arcticdb 6.28.0 exige `pandas<3`, nautilus_trader exige `pandas>=2.3.3,<4`. La pile commune est donc figée sur **pandas 2.3.x** tant qu'ArcticDB est retenu.

## 2. Prototype de risque exécuté

Commande : `python -I scripts/prototypes/phase1_stack_probe.py` (données synthétiques, seed 0).

| Mesure | Résultat réel |
|---|---|
| ArcticDB LMDB, écriture de 1 000 000 lignes horodatées UTC | 0,045 s |
| ArcticDB, lecture d'une plage de 1 001 lignes | 0,0028 s, fuseau UTC conservé |
| Import `nautilus_trader.backtest.engine.BacktestEngine` | OK |
| DuckDB requête triviale | OK |

Limite : machine de développement, un seul passage, pas de concurrence. Ce n'est pas un benchmark.

Commande : `python -I scripts/prototypes/phase1_nautilus_two_engines.py` (barres 1 minute synthétiques, 5 000 par moteur, stratégie d'exemple `EMACross` de Nautilus, utilisée uniquement comme générateur d'ordres).

| Moteur | Instrument | Barres | Fills | Total final du compte (synthétique) |
|---|---|---|---|---|
| A — Crypto Futures | `BTCUSDT-PERP.BINANCE` (fournisseur de test Nautilus), compte MARGIN, NETTING | 5 000 | 440 | 99 965,17 USDT |
| B — Or | `XAUUSD.SIM`, `Cfd` défini dans le prototype, marge 5 %, frais 1 pb | 5 000 | 420 | 100 035,11 USD |

Deux passages successifs donnent des fills et soldes identiques (empreinte des fills comparée) : **déterminisme vérifié** sur ce cas. Chaque moteur tourne dans sa propre instance `BacktestEngine` avec son propre `TraderId`, venue, compte et cache : aucun état métier partagé.
Les montants ci-dessus ne sont pas des performances de marché.

## 3. Stockage temporel (§8)

| Critère | ArcticDB 6.28.0 | DuckDB 1.5.6 + Parquet |
|---|---|---|
| Licence (lue) | Business Source License 1.1 ; usage en production autorisé **sauf** comme « Database Service » ; chaque version passe en Apache 2.0 deux ans après sa sortie | MIT selon le dépôt officiel (champ licence vide dans les métadonnées pip, à confirmer) |
| Versionnement natif | oui (`list_versions`, snapshots) | non natif, à construire (fichiers datés + manifeste) |
| Lecture par plage temporelle | oui, testé | oui via filtres SQL |
| Contrainte | impose pandas<3 | aucune observée |

**Décision provisoire** : ArcticDB (backend LMDB local, chemin persistant configurable, jamais `/tmp` par défaut) derrière une interface `MarketDataStore` indépendante de la technologie, avec DuckDB/Parquet comme alternative documentée.
**Point juridique à faire valider par le propriétaire** : la plateforme SaaS ne doit pas exposer ArcticDB comme service de base de données aux abonnés ; un usage interne semble couvert par l'Additional Use Grant, mais ce n'est pas un avis juridique.

## 4. Moteur événementiel (§9.1)

| Critère | Nautilus Trader 1.231.0 | Cœur maison minimal |
|---|---|---|
| Licence (lue) | LGPL-3.0-or-later (usage comme bibliothèque compatible avec un produit propriétaire, sous réserve des obligations LGPL) | propriété du projet |
| Maturité | moteur événementiel, comptabilité, marge et chemin LIVE intégrés | à écrire et valider entièrement |
| Risque | courbe d'apprentissage, API à vérifier sur la version installée | risque élevé sur la comptabilité et les fills (§9.1) |

**Décision** : Nautilus Trader, avec ses vraies API (`BacktestEngine`, instruments `CryptoPerpetual` / `Cfd`, comptes MARGIN, rapports de fills). Le prototype de bout en bout est passé (§2). Pas de deuxième moteur complet en parallèle ; DualQuant ajoute autour de Nautilus ce qu'il ne fournit pas : schéma canonique et provenance des données, contrôles de qualité, risque indépendant, registre d'expériences, validation statistique.
Constats Phase 4 (voir `docs/architecture/EXECUTION_MODEL.md`) : levier implicite x10 sur la marge et marge non bloquante pour les ordres au marché, corrigés côté DualQuant. Limites à traiter : exécution sur barres (le prix de fill dépend du modèle de barre, à confronter aux ticks/quotes), financement des perpétuels, swaps overnight et horaires de séance de l'Or, liquidation.

## 5. Autres briques

| Besoin | Candidat retenu provisoirement | Licence lue | Alternative à évaluer |
|---|---|---|---|
| Schémas, validation | Pydantic 2.14.1 | MIT | msgspec (déjà tiré par nautilus) |
| Tests économétriques | statsmodels 0.15.0 | BSD-3-Clause | — |
| Validation chronologique, modèles de référence | scikit-learn 1.9.1 | BSD-3-Clause | — |
| Régimes HMM | hmmlearn 0.3.3 | non renseignée dans les métadonnées, à vérifier | modèles de Markov de statsmodels |
| Orchestration R&D | LangGraph 1.2.16 | MIT | orchestrateur simple maison + état persistant |
| Tests | pytest 9.1.1, Hypothesis 6.170.1 | à lire à l'installation | — |
| Suivi d'expériences | à décider | — | MLflow 3.17.1 vs registre maison en ArcticDB/DuckDB |

> Décision Phase 6 : hmmlearn n'est pas adopté tant que son entretien n'est pas vérifié. Un HMM gaussien filtré est implémenté en NumPy dans `src/dualquant/regimes/hmm.py`, avec tests de causalité.

## 6. Reste à faire pour clore la Phase 1

1. ~~Prototype Nautilus deux moteurs~~ fait (§2) ; reste la vérification fine de l'ordre des événements, des frais et de la marge contre la documentation.
2. Lecture de la documentation officielle et du code de test de Nautilus, ArcticDB et DuckDB sur les versions installées.
3. Sources scientifiques de validation (walk-forward, purge/embargo, probabilité de surajustement, Deflated Sharpe Ratio) avec références exactes.
4. Décision sur le suivi d'expériences et l'orchestrateur.
5. Matrice comparative finale et passage de la porte Phase 1.
