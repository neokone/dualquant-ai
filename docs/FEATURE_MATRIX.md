# Matrice de fonctionnalités (spec §22, point 37)

Statuts : `terminé`, `partiel`, `non implémenté`, `bloqué`, `non validé`.

| # | Livrable | Statut | Preuve |
|---|---|---|---|
| 1 | Audit initial | terminé | `docs/audit/INITIAL_REPOSITORY_AUDIT.md` |
| 2-3 | Note de recherche, matrice | partiel | `docs/research/TECHNICAL_RESEARCH.md` |
| 5 | Schéma d'événements, horloges, causalité | terminé (socle) | `docs/architecture/EVENT_SCHEMA.md`, tests `causal_time` |
| 6 | Acquisition de données contrôlée | partiel : contrôles qualité seulement, aucun adaptateur de venue | `src/dualquant/data/quality.py` |
| 7 | Stockage temporel testé | terminé (socle ArcticDB LMDB) | `src/dualquant/database/store.py`, tests |
| 8 | Cœur événementiel et horloge | partiel : horloge et ordre déterministe ; boucle via Nautilus en Phase 4 | prototype `scripts/prototypes/` |
| 9-10 | Moteurs A/B, coûts, marge, liquidation | non implémenté (prototype Nautilus seulement) | — |
| 12 | Risque indépendant, kill switch | partiel : pré-trade et halt en simulation | `docs/architecture/RISK_MODEL.md` |
| 33 | Données synthétiques déterministes | terminé | `src/dualquant/data/synthetic.py` |
| 34 | Tests | partiel : unitaires, causalité, isolation, propriétés | `poetry run pytest` |
| 4, 11, 13-32, 35-38 | Reste du périmètre | non implémenté | — |
