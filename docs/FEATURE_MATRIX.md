# Matrice de fonctionnalités (spec §22, point 37)

Statuts : `terminé`, `partiel`, `non implémenté`, `bloqué`, `non validé`.

| # | Livrable | Statut | Preuve |
|---|---|---|---|
| 1 | Audit initial | terminé | `docs/audit/INITIAL_REPOSITORY_AUDIT.md` |
| 2-3 | Note de recherche, matrice | partiel | `docs/research/TECHNICAL_RESEARCH.md` |
| 5 | Schéma d'événements, horloges, causalité | terminé (socle) | `docs/architecture/EVENT_SCHEMA.md`, tests `causal_time` |
| 6 | Acquisition de données contrôlée | partiel : adaptateur public MEXC en lecture seule (reprises, validation), instantanés immuables vérifiés, BTC_USDT 1 min/5 min/funding ; rien pour l'or | `src/dualquant/data/mexc.py`, `docs/research/DATA_SOURCES.md` |
| 7 | Stockage temporel testé | terminé (socle ArcticDB LMDB) | `src/dualquant/database/store.py`, tests |
| 8 | Cœur événementiel et horloge | terminé (socle) : horloge causale + boucle Nautilus par moteur | `src/dualquant/engines/runner.py` |
| 9 | Moteurs A et B indépendants | terminé (socle), isolation testée A, B, A+B, B+A, injection d'erreur | `tests/isolation/` |
| 10 | Instruments, coûts, exécution, marge, liquidation | partiel : specs versionnées avec provenance, spread, frais, glissement, latence, funding/swaps, porte de marge, 3 scénarios ; funding observé pour le moteur A ; spec A observée le 2026-10-16 ; liquidation et sessions non implémentées ; spec B non vérifiée | `docs/architecture/EXECUTION_MODEL.md` |
| 12 | Risque indépendant, kill switch | partiel : pré-trade sur chaque ordre (dont garde-fou de prix), flatten sur limite franchie, kill switch par périmètre partagé (watchdog de flux en thread séparé, rejets, annulation des entrées), superviseur de portefeuille (perte du jour, notionnel et levier bruts plateforme), garde horloge (noyau, PTP, venue) ; pas de kill switch LIVE (aucun chemin LIVE) | `docs/architecture/RISK_MODEL.md`, `docs/architecture/HFT_ASSESSMENT.md` |
| 13 | Stratégies expérimentales, baselines | partiel : modèle nul, achat passif, tendance EMA, cassure de range, retour à la moyenne ; toutes `REJECTED` sur BTC_USDT 5 min réel (MEXC, un an) | `src/dualquant/strategies/` |
| 16 | Registre des hypothèses et des expériences | terminé (socle) : hypothèses validées, registre en ajout seul, budget d'essais | `docs/research/EXPERIMENT_PROTOCOL.md` |
| 18 | Validation hors échantillon | partiel : split IS/OOS, walk-forward purgé avec holdout verrouillé, porte d'acceptation et porte d'ablation ; DSR, PBO/CSCV, bootstrap stationnaire, stabilité de voisinage ; exécutée sur données synthétiques et réelles ; CV purgée k-fold non implémentée | `src/dualquant/research/` |
| 11 | Régimes | partiel : règles causales avec hystérésis, HMM filtré estimé par pli, diagnostics ; aucun composant activé : tous `DISABLED` sur données synthétiques et sur BTC_USDT 5 min réel | `src/dualquant/regimes/`, `docs/research/EXPERIMENT_PROTOCOL.md` |
| 17 | Optimisation et adaptation encadrées | partiel : espace fini versionné, réservation des essais avant exécution, adaptation bornée (hystérésis, refroidissement, plafond), fichiers gardés | `src/dualquant/research/` |
| 30, 32 | Métriques, USD/seconde, rapports | partiel : métriques §11.4 principales, USD/s calendaire et exposé ; rapport Markdown | `src/dualquant/statistics/metrics.py` |
| 33 | Données synthétiques déterministes | terminé | `src/dualquant/data/synthetic.py` |
| 34 | Tests | partiel : unitaires, causalité, isolation, propriétés, sondes de fuite avec contrôles positifs, rapprochement ledger, intégrité du registre | `poetry run pytest` |
| 20 | Paper/shadow trading réutilisant les règles centrales | partiel : même moteur que le backtest (parité exacte testée), flux public MEXC en lecture seule, journal chaîné avec reprise vérifiée, blocage sur données en retard ou trouées, funding observé en direct, spread et horloge mesurés, protocole PAPER-V1 pré-enregistré ; aucune session de qualification de 30 jours encore menée | `docs/architecture/PAPER_TRADING.md` |
| — | Passerelle d'exécution or (FIX 4.4, document HFT §6.1) | partiel : codec, session avec séquences persistées et récupération, passerelle derrière le risque et le kill switch, LP simulé ; transport réel refusé, aucun compte courtier | `docs/architecture/FIX_GATEWAY.md` |
| — | Hôte basse latence (document HFT §5) | partiel : script de réglage (isolcpus, HugePages, C-states, PTP via chrony), vérificateur en lecture seule, épinglage CPU ; aucun serveur loué | `deploy/host/README.md` |
| — | Inférence ONNX (document HFT §6.2) | partiel : modèle épinglé, budget de latence supervisé ; aucun modèle validé | `src/dualquant/strategies/onnx_signal.py` |
| — | R&D des stratégies HFT sur données tick (MEXC, OKX, Bitget) | fait : client Tardis vérifié par SHA-256, OFI causal, backtest preneur à la latence, backtest maker avec file d'attente (hftbacktest) ; OFI preneur, micro-price, market making GLFT et arbitrage inter-venues rejetés, aucune stratégie HFT validée | `docs/research/HFT_STRATEGY_RND.md` |
| — | Market making Avellaneda-Stoikov/GLFT + OFI, maker 0 %, garde Tier 1 (consigne du 2026-10-23) | partiel : MEXC Futures rejeté (sélection adverse supérieure au spread, même à maker 0 %) ; MEXC Spot (maker 0 %, 6 h enregistrées en direct) rejeté aussi ; moteur Or sous FIX testé sur ticks synthétiques seulement | `docs/research/MM_AS_OFI_XAU_ECN.md` |
| — | Portage du funding spot / perpétuel (MEXC, 9 cryptos, depuis 2025-04) | testé : +2,0 % par an en maker, sous la référence dépôt USDT 4 %, et short à 2x liquidé sur 6 actifs sans rééquilibrage ; non validé | `docs/research/FUNDING_CARRY_MEXC.md` |
| 4, 14-15, 19, 21-29, 31, 35-38 | Reste du périmètre | non implémenté | — |
