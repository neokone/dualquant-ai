# Évaluation du document « DualQuant IA HFT » (2026-10-22)

Source : `docs/spec/DualQuant_IA_HFT.docx`, transmis par Roi le 2026-10-22. Ce document décrit une architecture HFT sub-milliseconde : Rust ou C++20,
Aeron IPC, contournement du noyau (DPDK, ef_vi), FPGA cloud (AWS F1/F2), colocation et FIX
(OnixS). Ses marqueurs « [cite: N] » ne renvoient à aucune référence. Chaque proposition a donc
été jugée sur nos mesures et sur ce que la venue permet réellement.

## Contraintes mesurées

| Mesure | Valeur | Origine |
|---|---|---|
| Aller-retour REST public MEXC Futures | 370 à 680 ms | mesuré depuis le conteneur de recherche, 2026-10-22 |
| Ouverture WebSocket `wss://contract.mexc.com/edge` | environ 0,8 s, puis poussées en continu | mesuré, même jour |
| Fréquence des poussées `push.ticker` | environ une toutes les 2,6 s (73 en 3 min) | session de fumée paper, Min1 |
| Contrôle de risque pré-trade (Python, `RiskEngine.check`) | environ 15 µs par ordre | `timeit`, 20 000 appels |
| Frais MEXC Futures | taker 0,04 %, maker 0,01 % | page des frais MEXC, 2026-10-22 |
| Capital de départ | 20 USD ; notionnel protégé ≤ 100 USD | `config/risk_limits.yaml` |

MEXC ne propose ni colocation ni FIX. La latence réseau se compte en centaines de
millisecondes, soit environ 10⁴ fois les 15 µs du contrôle de risque. Gagner des microsecondes
dans le processus ne change donc rien au délai de bout en bout. À 0,04 % de frais taker par
côté, une stratégie qui prend la liquidité doit capter plus de 0,08 % par aller-retour avant
tout autre coût. Aucune règle intraday testée ne le fait (`docs/research/RND_HOURLY_MEXC.md`).

Le document le dit lui-même (§1.1) : un PnL fixe par seconde est irréalisable. Ce point est
exact et reste la règle du projet : aucun rendement n'est promis.

## Adopté maintenant

| Proposition du document | Implémentation | Tests |
|---|---|---|
| Disjoncteur autonome (kill switch) | `src/dualquant/risk/kill_switch.py` : périmètres plateforme, moteur, venue, stratégie, tenant, compte ; un déclenchement bloque les nouvelles entrées, les sorties et stops restent actifs ; politique protégée `kill_switch_positions` (garder les stops ou tout fermer) ; remise à zéro uniquement par un opérateur nommé avec un motif, journalisée | `tests/unit/test_kill_switch.py`, `tests/integration/test_paper_kill_switch.py` |
| Watchdog de flux | `HeartbeatWatchdog` : plus de `heartbeat_timeout_ns` (10 min, protégé) sans donnée de marché déclenche le moteur ; vérifié dans la boucle et par un thread séparé (`WatchdogThread`), donc une boucle bloquée déclenche aussi | idem |
| Garde-fou de prix (fat-finger) | `RiskEngine` : une entrée sans prix de référence indépendant est refusée (`RISK_NO_REFERENCE_PRICE`), et une entrée à plus de `max_price_deviation` (1 %, protégé) du carnet est refusée (`RISK_PRICE_COLLAR`) ; en paper, la barre est bloquée `PRICE_COLLAR` si le carnet a bougé de plus de 1 % | `tests/unit/test_risk_engine.py` |
| Surveillance des rejets | `RejectWindow` : `max_order_rejects` (3) rejets de la venue en `reject_window_ns` (1 h) arrêtent les entrées de la stratégie et déclenchent son périmètre | `tests/unit/test_kill_switch.py` |
| Horodatage d'audit | chaque `STATE` du journal porte `data_received_at`, `decided_at` et `simulated_order_at` ; le rapport en tire la latence de décision | `tests/integration/test_paper_kill_switch.py` |
| Flux poussé au lieu de requêtes | `src/dualquant/paper/stream.py` : WebSocket public MEXC (ticker et kline), ping, reconnexion avec backoff plafonné, messages validés ; le carnet n'est servi que s'il a moins de 10 s, sinon repli REST. REST reste la source de vérité des barres et du funding | `tests/unit/test_mexc_stream.py` ; fumée live du 2026-10-22 : 34 carnets servis par le flux, 7 par REST, 0 message invalide |

Les nouvelles limites sont dans `config/risk_limits.yaml`, fichier gardé : les changer exige de
régénérer le manifeste dans la même PR.

## Différé, et pourquoi

| Proposition | Décision | Raison |
|---|---|---|
| FPGA cloud (AWS F1/F2, OCI) | non | sans colocation, le réseau domine d'un facteur 10⁴ ; coût horaire sans rapport avec 20 USD de capital |
| Contournement du noyau (DPDK, ef_vi, ENA Express) | non | même raison ; aucun accès réseau dédié à la venue |
| FIX (OnixS) | non | MEXC n'offre pas de FIX |
| Réécriture Rust ou C++20 du cœur | non | Nautilus Trader a déjà un cœur Rust ; notre chemin critique Python mesure environ 15 µs |
| Aeron IPC, LMAX Disruptor | non | un seul processus par moteur ; le bus Nautilus suffit |
| Market making, arbitrage sub-milliseconde | non | impossible sans colocation, avec 0,01 % de frais maker et une latence de plusieurs centaines de ms |

Ces choix seront revus si l'une de ces conditions change : capital nettement supérieur, venue
avec colocation ou FIX, ou stratégie validée dont la rentabilité dépend de la latence.

## Commandes

- Session paper avec flux WebSocket (défaut) : `poetry run python -I scripts/run_paper.py --transport ws`
- Remise à zéro après vérification : `poetry run python -I scripts/run_paper.py --reset-kill-switch ENGINE:ENGINE_A_CRYPTO --operator <nom> --reason "<motif>"`
