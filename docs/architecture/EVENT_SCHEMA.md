# Schéma canonique des événements et causalité

Implémentation : `src/dualquant/common/events.py`, `src/dualquant/common/clocks.py`. Tests : `tests/unit/test_events.py`, `tests/causal_time/`.

## Horodatages

Entiers en nanosecondes UTC depuis l'époque Unix (résolution native de Nautilus Trader). La précision réelle de la source est portée par `time_precision_ns` : une barre 1 minute a `time_precision_ns = 60e9` et ne prétend pas à la nanoseconde.

| Champ | Sens | Invariant vérifié à la construction |
|---|---|---|
| `event_time` | moment de marché selon la source (pour une barre : **fin** de la barre) | ≥ 0 |
| `received_time` | réception par le système | ≥ `event_time` |
| `available_time` | moment à partir duquel une décision peut l'utiliser | ≥ `received_time` |
| `ingestion_time` | écriture dans le stockage | ≥ `received_time` |

Prix et quantités en `Decimal`, finis et non négatifs ; un prix nul est refusé pour une barre ou un trade. Champs inconnus refusés, objets immuables.

## Identité et ordre

- `event_id` : SHA-256 du contenu (hors `ingestion_time` et statut qualité), donc stable entre ré-ingestions.
- Ordre de traitement total et stable : `(available_time, event_time, venue, sequence, event_id)`. Les doublons sont refusés, jamais fusionnés.

## Garde causale

`SimulationClock` est monotone : un retour en arrière lève `CausalityViolation(CLOCK_REWIND)`, non récupérable. `CausalGuard` ne libère un événement qu'à partir de son `available_time` ; l'utiliser plus tôt lève `CausalityViolation(LOOKAHEAD)`. Le test négatif `test_event_not_usable_before_available_time` le démontre.
