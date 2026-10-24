# DualQuant AI

Plateforme de R&D quantitative et de trading algorithmique à deux moteurs indépendants
(A — Crypto Futures, B — Or), développée selon la spécification maîtresse
`docs/spec/DUALQUANT_AI_MASTER_SPECIFICATION_V3_LIVE1.docx`.

Statut : logiciel complet, testé ; **aucune stratégie validée**, donc aucun trading en argent réel
possible (le mode LIVE exige une hypothèse acceptée, des preuves épinglées et le consentement du
titulaire). État par livrable : `docs/FEATURE_MATRIX.md`. Bilan : `docs/FINAL_REPORT.md`.

## Démarrage

```bash
poetry install
poetry run pytest          # tests unitaires, causalité, isolation, propriétés, plateforme, charge
poetry run ruff check . && poetry run mypy src
```

Configuration validée au démarrage : `config/` (voir `src/dualquant/config/models.py`).

## Où lire

| Sujet | Document |
|---|---|
| Architecture (recherche, backtest, paper, SaaS, LIVE) | `docs/architecture/ARCHITECTURE.md` |
| Protocole de recherche et résultats | `docs/research/EXPERIMENT_PROTOCOL.md`, `docs/research/` |
| Plateforme multi-abonnés | `docs/architecture/PLATFORM.md` |
| Capacité mesurée | `docs/research/CAPACITY.md` |
| Exploitation (installation, sauvegarde, incidents) | `docs/OPERATIONS.md` |
