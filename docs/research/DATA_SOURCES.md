# Sources de données réelles

## MEXC Futures, API publique (moteur A)

Base : `https://contract.mexc.com/api/v1/contract`. Seuls des GET publics sans clé sont utilisés (`src/dualquant/data/mexc.py`). Aucun appel d'ordre ni de compte n'existe dans le code.

| Endpoint | Usage | Constat au 2026-10-16 |
|---|---|---|
| `detail?symbol=BTC_USDT` | spec du contrat | contractSize 0,0001 BTC, priceUnit 0,1, volUnit 1, minVol 1, maxVol 400 000, taker 0,02 %, maker 0 %, marge initiale minimale 0,2 % (levier max 500x), maintenance 0,1 % au premier palier |
| `kline/BTC_USDT?interval=…&start=…&end=…` | bougies | `time` = ouverture (s) ; `end` inclusif ; au plus 2 000 barres par appel ; `open` = clôture précédente, `real*` = prix traités ; `vol` en contrats, `amount` en USDT. Profondeur : 1 min ≈ 30 jours, 5 min ≈ 1 an, 60 min ≥ 2 ans |
| `funding_rate/history` | funding observé | 1 618 règlements toutes les 8 h (00, 08, 16 UTC) du 2025-04-25 au 2026-10-16, taux moyen 0,0035 %, min −0,054 %, max 0,01 % |
| `depth/BTC_USDT?limit=1` | échantillon de spread | 20 échantillons : médiane 1 tick, max 1 tick (instantané, pas un historique) |

Les OHLC stockés sont les prix **traités** (`real*`) ; `open_continuous` garde l'ouverture continue de la venue.

## Instantanés figés (`data/raw/mexc/`)

L'historique 1 minute disparaît après environ 30 jours. Chaque acquisition est donc figée en `*.csv.gz` (gzip reproductible) avec un manifeste qui épingle le SHA-256 du fichier, le hash de contenu, le nombre de lignes, la plage, la source, la date de récupération et les constats qualité. `read_snapshot` revérifie tout et échoue en cas d'écart ; un instantané existant n'est jamais réécrit avec un autre contenu.

| Instantané | Lignes | Plage (UTC) | Qualité |
|---|---|---|---|
| `BTC_USDT_Min1_20260916T1801_20261016T2350` | 43 550 | 2026-09-16 18:01 → 2026-10-16 23:50 | aucun constat |
| `BTC_USDT_Min5_20251021T1905_20261016T2340` | 103 736 | 2025-10-21 19:05 → 2026-10-16 23:40 | 22 barres à volume nul (INFO) |
| `BTC_USDT_funding_20250425T1600_20261016T1600` | 1 618 | 2025-04-25 16:00 → 2026-10-16 16:00 | cycles de 8 h uniquement |
| `BTC_USDT_contract_detail_20261016.json` | — | réponse brute + échantillon de spread | — |
| `BTC_USDT_Min60_20200605T0300_20261022T0500` | 55 918 | 2020-06-05 03:00 → 2026-10-22 05:00 | 2 trous de couverture (2021-10-16, 2022-01-09, WARNING), 1 barre à volume nul |
| `ETH_USDT_Min60_20200605T0300_20261022T0500` | 55 918 | 2020-06-05 03:00 → 2026-10-22 05:00 | mêmes 2 trous, 2 barres à volume nul |
| `BTC_USDT_funding_20250430T1600_20261022T0000`, `ETH_USDT_funding_20250430T1600_20261022T0000` | 1 619 chacun | 2025-04-30 16:00 → 2026-10-22 00:00 | cycles de 8 h uniquement |
| `BTC_USDT_contract_detail_20261022.json`, `ETH_USDT_contract_detail_20261022.json` | — | réponse brute + spread | — |

Reproduire ou prolonger : `poetry run python -I scripts/acquire_mexc.py`. Une nouvelle acquisition crée de nouveaux instantanés, et les anciens restent intacts.

## Changement de frais du 2026-10-22

Le relevé du 2026-10-22 donne taker 0,04 % et maker 0,01 % pour BTC_USDT et ETH_USDT, contre 0,02 % et
0 % le 2026-10-16. La spec BTC passe en 1.1.0 et la spec ETH est créée (1.0.0), toutes deux avec ces
frais. Les rapports des Phases 5 à 7 restent calculés avec les frais du 2026-10-16 : comme aucune
stratégie n'y passait avec des frais plus bas, des frais plus hauts ne changent aucun verdict.

L'historique horaire remonte à 2020-06 (`--max-days 2400`), mais le funding publié ne couvre que
les 18 derniers mois environ. La R&D horaire suppose donc un funding adverse avant le 2025-04-30
(`docs/research/RND_HOURLY.md`).

## Limites déclarées

- Les frais et la spec sont ceux **observés le 2026-10-16**. Appliqués à des données antérieures, ils déclenchent l'indicateur `SPEC_APPLIED_RETROACTIVELY` dans chaque run. Ce sont les frais publics de base, pas ceux d'un compte.
- Aucun historique de carnet : le spread simulé (1 tick) est une estimation, pas une observation historique.
- La marge initiale de 5 % est un **choix** (levier 20x), pas une contrainte de la venue.
- Moteur B (XAUUSD) : aucun courtier choisi, aucune donnée réelle. La spec reste `ASSUMPTION`.
