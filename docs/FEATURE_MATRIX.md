# Matrice de fonctionnalités (spec §22, point 37)

Statuts : `terminé`, `partiel`, `non implémenté`, `bloqué`, `non validé`.

| # | Livrable | Statut | Preuve |
|---|---|---|---|
| 1 | Audit initial | terminé | `docs/audit/INITIAL_REPOSITORY_AUDIT.md` |
| 2-3 | Note de recherche, matrice | partiel | `docs/research/TECHNICAL_RESEARCH.md` |
| 5 | Schéma d'événements, horloges, causalité | terminé (socle) | `docs/architecture/EVENT_SCHEMA.md`, tests `causal_time` |
| 6 | Acquisition de données contrôlée | partiel : contrôles qualité seulement, aucun adaptateur de venue | `src/dualquant/data/quality.py` |
| 7 | Stockage temporel testé | terminé (socle ArcticDB LMDB) | `src/dualquant/database/store.py`, tests |
| 8 | Cœur événementiel et horloge | terminé (socle) : horloge causale + boucle Nautilus par moteur | `src/dualquant/engines/runner.py` |
| 9 | Moteurs A et B indépendants | terminé (socle), isolation testée A, B, A+B, B+A, injection d'erreur | `tests/isolation/` |
| 10 | Instruments, coûts, exécution, marge, liquidation | partiel : specs versionnées avec provenance, spread, frais, glissement, latence, funding/swaps, porte de marge, 3 scénarios ; liquidation et sessions non implémentées ; specs non vérifiées | `docs/architecture/EXECUTION_MODEL.md` |
| 12 | Risque indépendant, kill switch | partiel : pré-trade et halt en simulation | `docs/architecture/RISK_MODEL.md` |
| 33 | Données synthétiques déterministes | terminé | `src/dualquant/data/synthetic.py` |
| 34 | Tests | partiel : unitaires, causalité, isolation, propriétés | `poetry run pytest` |
| 4, 11, 13-32, 35-38 | Reste du périmètre | non implémenté | — |
