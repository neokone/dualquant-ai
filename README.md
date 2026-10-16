# DualQuant AI

Plateforme de R&D quantitative et de trading algorithmique à deux moteurs indépendants
(A — Crypto Futures, B — Or), développée selon la spécification maîtresse
`docs/spec/DUALQUANT_AI_MASTER_SPECIFICATION_V3_LIVE1.docx`.

Statut : socle déterministe en cours (voir `docs/FEATURE_MATRIX.md`). Aucun mode LIVE n'existe ni n'est activable par configuration.

## Démarrage

```bash
poetry install
poetry run pytest          # tests unitaires, causalité, isolation, propriétés
poetry run ruff check . && poetry run mypy src
```

Configuration validée au démarrage : `config/` (voir `src/dualquant/config/models.py`).
