# Mise en œuvre du document « DualQuant IA HFT » (2026-10-22)

Source : `docs/spec/DualQuant_IA_HFT.docx`, transmis par Roi le 2026-10-22. Le document décrit une
architecture HFT sub-milliseconde multi-actifs : cœur Rust ou C++20, Aeron IPC, contournement du
noyau, FPGA cloud, serveurs bare metal réglés, PTP, FIX pour l'or et le forex, WebSocket pour les
cryptos, inférence ONNX et trois niveaux de risque. Ses marqueurs « [cite: N] » ne renvoient à
aucune référence ; les latences annoncées n'ont donc pas été reprises, seules nos mesures font foi.

Ce fichier suit le document section par section. Chaque proposition est **faite** (fichier et
test), **en cours** (PR ouverte), ou **impossible d'ici**, avec la raison et ce qui la débloque.

## Mesures de référence

| Mesure | Valeur | Origine |
|---|---|---|
| Aller-retour REST public MEXC Futures | 370 à 680 ms | conteneur de recherche, 2026-10-22 |
| Poussées WebSocket `push.ticker` | environ une toutes les 2,6 s | session paper, Min1 |
| Écart horloge locale moins horodatage MEXC, à la réception | environ +500 ms (latence réseau comprise) | `BOOK.clock_skew_ms`, session du 2026-10-22 |
| Horloge du noyau de ce conteneur | non disciplinée, borne d'erreur 16 s, aucun périphérique PTP | `read_kernel_clock()` |
| Contrôle de risque pré-trade (Python) | environ 15 µs par ordre | `timeit`, 20 000 appels |
| Inférence ONNX (petit modèle de test, un thread) | p50 4,7 µs, p99 16 µs | `perf_counter_ns` sur `OnnxSignal.update`, 2026-10-22 |
| Frais MEXC Futures | taker 0,04 %, maker 0,01 % | page des frais MEXC, 2026-10-22 |

## §1 Vision et microstructure

- **§1.1 PnL par seconde fixe : irréalisable.** Le document le dit lui-même ; c'est la règle du
  projet. Aucun rendement n'est promis, l'USD/s est une mesure a posteriori
  (`src/dualquant/statistics/metrics.py`).

## §2 Directives d'ingénierie

| Directive | Statut | Où |
|---|---|---|
| Travail linéaire, sans agents parallèles | fait | règle de travail du projet |
| Zéro allocation sur le chemin chaud, tampons préalloués | fait pour l'inférence (tampon `float32` préalloué, décalage en place) et le codec FIX (un seul tampon de réception) ; le cœur de risque passe en Rust préalloué dans la PR suivante | `strategies/onnx_signal.py`, `fix/codec.py` |
| Cœur d'exécution et de risque en Rust ou C++ | en cours : contrôle pré-trade de niveau 1 en Rust, vérifié à l'identique contre le moteur Python | PR suivante |
| HLS pour FPGA | impossible d'ici | voir §4 |
| Aeron IPC en mémoire partagée | en cours : anneau SPSC sans verrou en mémoire partagée | PR suivante |
| Contournement du noyau | impossible d'ici | voir §5 |

## §3 Architecture logicielle de bas niveau

- **§3.1 Rust / C++20.** Nautilus Trader 1.231 a déjà un cœur Rust (moteur de matching, horloge,
  bus). Notre code ajouté au-dessus mesure 15 µs par contrôle de risque. Le contrôle pré-trade
  passe en Rust (objectif du §7.1 : moins d'une microseconde), avec un test différentiel qui
  exige le même verdict que le moteur Python sur des ordres tirés au hasard : deux
  implémentations qui divergent seraient pires qu'une lente.
- **§3.2 Aeron IPC, LMAX Disruptor.** Un moteur tourne dans un seul processus ; le bus Nautilus
  y suffit. Entre processus (moteur et superviseur), un anneau SPSC en mémoire partagée remplace
  un socket local.

## §4 Accélération FPGA (AWS F1/F2, OCI)

Impossible d'ici, et sans effet sur le résultat tant que la venue n'est pas colocalisée :

- il faut un compte AWS ou OCI de Roi, une instance F2 facturée à l'heure et la chaîne Vivado
  sous licence ; aucun de ces éléments n'est dans ce conteneur ;
- un module HLS non synthétisé et non mesuré sur la carte serait du code non vérifié, présenté
  comme fini ; la règle du projet l'interdit ;
- MEXC n'offre pas de colocation : le réseau (centaines de ms) pèse 10⁵ fois les 0,5 µs promis.

Débloqué par : un compte cloud avec F2, une venue colocalisée (CME Aurora, Equinix LD4) et une
stratégie validée dont le gain dépend de la latence.

## §5 Infrastructure et noyau

| Proposition | Statut | Où |
|---|---|---|
| §5.1, §5.2 serveurs OCI ou AWS bare metal | impossible d'ici : compte et paiement de Roi | `deploy/host/README.md` donne la cible |
| §5.3 isolcpus, nohz_full, rcu_nocbs, IRQ hors cœurs isolés | fait : script de réglage, à sec par défaut | `deploy/host/tune_host.sh` |
| §5.3 C-states, gouverneur `performance`, SMT coupé | fait | idem |
| §5.3 HugePages, THP désactivé, swappiness 0 | fait | idem |
| Vérification de l'hôte, en lecture seule | fait, chaque point PASS, FAIL ou UNKNOWN | `src/dualquant/ops/host_check.py`, `scripts/check_host.py --strict`, `tests/unit/test_host_check.py` |
| Boucle de trading épinglée sur un cœur isolé | fait | `scripts/run_paper.py --cpu N` |
| DPDK, ef_vi, ENA Express | impossible d'ici : carte réseau dédiée et accès direct à la venue ; aucun gain contre une API publique à 400 ms | — |
| Ajout critique : PTP / IEEE 1588 | fait : garde horloge (discipline du noyau par `adjtimex`, périphériques `/sys/class/ptp`, contrôle croisé avec l'horloge de la venue) ; chrony sur l'horloge matérielle de la carte quand elle existe | `src/dualquant/risk/clock_guard.py`, `tests/unit/test_clock_guard.py` |

La garde horloge déclenche le périmètre plateforme si l'horloge locale retarde sur la venue de
plus de `max_clock_error_ns` (1 s, protégé), si elle avance au-delà sur les 5 derniers
échantillons (un paquet lent isolé ne compte pas), ou si le noyau annonce une borne d'erreur
supérieure. `require_kernel_sync` (protégé) exige en plus une horloge disciplinée : à activer sur
un hôte de production avec PTP, pas ici où le noyau n'est pas discipliné.

## §6 Passerelles et protocoles

| Proposition | Statut | Où |
|---|---|---|
| §6.1 or et forex en FIX 4.4 | fait : codec, session (logon, heartbeat, TestRequest, séquences persistées, récupération de trou, PossDup, GapFill), passerelle d'ordres derrière le risque et le kill switch, fournisseur de liquidité simulé | `src/dualquant/fix/`, `docs/architecture/FIX_GATEWAY.md`, `tests/integration/test_fix_gateway.py` |
| §6.1 OnixS ou llfix | non retenu : licence payante (OnixS) ; notre codec est vérifié par ses tests et le moteur reste remplaçable derrière `Transport` | — |
| §6.1 colocation Equinix LD4, LPs (Integral, Swissquote, LMAX) | impossible d'ici : contrat avec un courtier ou un LP au nom de Roi | — |
| §6.1 cryptos en WebSocket | fait : flux public MEXC, ping, reconnexion, validation, repli REST | `src/dualquant/paper/stream.py` |
| §6.2 inférence ONNX < 500 µs sur le flux | fait : modèle épinglé par SHA-256, un thread, tampon préalloué, budget de latence supervisé ; p99 mesuré 16 µs | `src/dualquant/strategies/onnx_signal.py`, `tests/unit/test_onnx_signal.py` |

La passerelle FIX refuse tout transport non simulé (`LIVE_NOT_ENABLED`) : aucun chemin d'ordre
réel n'existe, conformément aux portes de la spec. La passerelle est prête pour un courtier
d'or dès que Roi ouvre le compte et que les portes LIVE sont franchies.

Aucun modèle ONNX n'est validé : la porte de recherche s'applique comme aux autres signaux. Un
modèle n'est chargé que si son empreinte correspond à celle de son entrée au registre.

## §7 Risque en trois niveaux

| Niveau | Statut | Où |
|---|---|---|
| §7.1 pré-trade sur chaque ordre : notionnel, levier, garde-fou de prix, perte au stop, données périmées | fait (Python, 15 µs) ; version Rust en cours | `src/dualquant/risk/risk_engine.py` |
| §7.2 supervision asynchrone du portefeuille | fait : chaque moteur publie un instantané ; perte du jour plateforme (5 %), notionnel brut (200 USD), levier brut (5), instantané périmé ou malformé | `src/dualquant/risk/portfolio.py`, `tests/unit/test_portfolio_supervisor.py` |
| §7.2 surveillance des rejets | fait : 3 rejets en 1 h coupent la stratégie ; la passerelle FIX coupe la venue | `risk/kill_switch.py`, `fix/gateway.py` |
| §7.3 disjoncteur autonome | fait : thread watchdog indépendant de la boucle, kill switch partagé par tous les moteurs, la passerelle et le superviseur ; un déclenchement annule les ordres d'entrée en cours, garde les stops et sorties ; remise à zéro nominative journalisée | `risk/kill_switch.py`, `strategies/strategy.py`, `tests/integration/test_paper_kill_switch.py` |
| §7.3 fil direct sur la carte réseau | impossible d'ici : même raison que §4 et §5 | — |

## §8 Matrice de performance

Les latences du tableau du document ne sont pas sourcées. Celles que nous pouvons mesurer sont
dans « Mesures de référence » ci-dessus ; les autres attendent le matériel correspondant.

## §9 Plan d'action

| Étape du document | Statut |
|---|---|
| Squelette Rust préalloué | en cours (contrôle de niveau 1) |
| Modules HLS pour F1 | impossible d'ici (§4) |
| Structures sans verrou (SPSC, Aeron) | en cours |
| Connecteurs FIX et WebSocket | faits (§6) |
| Kill switch autonome | fait (§7.3) |
| Réglage OS bare metal | fait (§5.3) ; DPDK impossible d'ici |

## Commandes

- Session paper : `poetry run python -I scripts/run_paper.py --transport ws [--cpu 3]`
- Vérification d'un hôte : `poetry run python -I scripts/check_host.py --strict`
- Réglage d'un hôte dédié (à sec, puis `--apply` en root) : `deploy/host/tune_host.sh`
- Remise à zéro : `poetry run python -I scripts/run_paper.py --reset-kill-switch ENGINE:ENGINE_A_CRYPTO --operator <nom> --reason "<motif>"`
