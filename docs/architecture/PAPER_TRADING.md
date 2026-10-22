# Paper et shadow trading (spec §14, §16, §23 Phase 8)

## Principe : un seul moteur

`EngineSession` (`src/dualquant/engines/runner.py`) assemble l'instrument, la venue simulée, les
coûts, la stratégie, le moteur de risque indépendant et la porte de marge. Le backtest l'alimente
en une fois (`run_all`) ; le paper l'alimente barre close par barre close (`feed`, mode
streaming de Nautilus, exécuté jusqu'à la clôture de la barre). Il n'existe pas de seconde
implémentation des règles.

Le test de parité (`tests/integration/test_paper.py`) fournit les mêmes barres réelles MEXC, la
même configuration et les mêmes seeds aux deux chemins. Les décisions et la courbe d'équité sont
**identiques**. La seule différence attendue est que le backtest ne clôture jamais sa dernière
barre ; le test lui donne donc une barre de plus.

## Ce qui diffère, et comment c'est mesuré

| Différence | Traitement | Journal |
|---|---|---|
| Barre traitée en retard (au-delà de `max_data_staleness_ns`) | aucune nouvelle entrée ; sorties, flatten et stops actifs | `BARS.blocked = LATE_DATA` |
| Trou dans la séquence de barres | entrées bloquées pendant `gap_cooldown_bars` | `DATA_GAP`, `blocked = DATA_GAP` |
| Funding pas encore publié | barres atteignant le règlement retenues, jamais de taux deviné | `FUNDING_WAIT`, `FUNDING` |
| Barre révisée par la venue après traitement | consignée, jamais réinjectée | `BAR_REVISED` |
| Coupure réseau ou erreur de l'API | consignée, nouvel essai au cycle suivant | `SOURCE_ERROR`, `SOURCE_RECOVERED` |
| Spread réel | carnet observé à chaque barre live, comparé au spread modélisé | `BOOK` |
| Horloge locale | réception du carnet moins son horodatage venue ; alerte au-delà de 2 s ; la garde horloge déclenche la plateforme au-delà de 1 s de retard, ou d'avance persistante | `BOOK.clock_skew_ms`, `BOOK.book_age_ms`, `CLOCK_SKEW`, `KILL_SWITCH_TRIP` |
| Kill switch déclenché (flux muet, rejets, portefeuille, horloge, opérateur) | entrées ouvertes annulées, aucune nouvelle entrée jusqu'à une remise à zéro nominative ; stops gardés ; `FLATTEN` ferme une fois | `KILL_SWITCH_TRIP`, `KILL_SWITCH_RESET`, `blocked = KILL_SWITCH`, `BARS.flatten`, `BARS.cancel_entries` |
| Carnet éloigné de la clôture de plus de `max_price_deviation` | entrée bloquée | `blocked = PRICE_COLLAR`, `BARS.book_mid` |
| Chronologie de chaque décision | données reçues, décision, ordre simulé après la latence modélisée | `STATE.audit` |
| Exécution | simulée comme en backtest : ordre au marché à la première cotation de la barre suivante | `STATE` |

## Redémarrage et intégrité

Le journal (`src/dualquant/paper/journal.py`) est en ajout seul, chaîné par SHA-256 et protégé par
un verrou exclusif (un seul processus écrivain). Toute ligne modifiée, réordonnée ou supprimée est
détectée à l'ouverture. Une dernière ligne coupée par un crash, jamais confirmée par `fsync`, est
mise de côté et la réparation elle-même est journalisée.

Au redémarrage, une session neuve rejoue les barres journalisées avec les mêmes décisions de
blocage et vérifie chaque empreinte d'état. Le moindre écart arrête la session
(`PAPER_REPLAY_MISMATCH`). Un journal écrit avec une autre configuration, spec, version ou limite
de risque est refusé (`JOURNAL_CONFIG_MISMATCH`), tout comme un journal de session terminée.

## Sécurité

- Seuls `PAPER` et `SHADOW` sont acceptés (`MODE_NOT_SIMULATED` sinon).
- La source ne fait que des lectures publiques : barres, funding, carnet. Le client MEXC refuse
  toute URL hors de l'API publique, et aucun appel d'ordre, de compte ou de clé n'existe. Un test
  vérifie l'absence de ces chemins dans `src/dualquant/paper` et `src/dualquant/data`.
- Les alertes portent le mode, la fraîcheur des données et la mention « SIMULÉ : intention simulée,
  aucun ordre réel ». Le prix de référence est la clôture de la barre, pas un prix d'exécution.
- `SHADOW` exécute le même calcul. Il sera branché en parallèle d'un futur service TESTNET ou
  LIVE_CANARY ; aucun service de ce type n'existe encore.

## Protocole pré-enregistré

`research/protocols/PAPER-V1.yaml` (fichier gardé) fixe la durée, le nombre de barres et
d'entrées, la part de retards, les régimes représentés, le rapport des spreads, le décalage
d'horloge et l'exigence d'un redémarrage vérifié. `evaluate_protocol` rend `PASS`, `FAIL` ou
`NOT_ELIGIBLE`. Aucune stratégie n'a passé les portes de recherche (Phases 6 et 7) : toute session
actuelle qualifie le logiciel, pas une stratégie.

Commande : `poetry run python -I scripts/run_paper.py --mode PAPER --strategy trend_ema --report reports/paper/RESUME.md`

## Transport

Par défaut (`--transport ws`), le carnet vient du WebSocket public MEXC (`src/dualquant/paper/stream.py`) tant qu'il a moins de 10 s ; sinon, repli REST. Une nouvelle barre poussée par la venue réveille la boucle. Les barres et le funding restent lus en REST, source de vérité. Le nom de la source ne change pas : un journal reprend avec l'un ou l'autre transport.
(Ctrl-C arrête le processus, la session reprend au lancement suivant ; `--finish` la termine).

## Supervision et hôte

`scripts/run_paper.py` partage un kill switch entre la session, le superviseur de portefeuille
(`src/dualquant/risk/portfolio.py`) et la garde horloge. Au démarrage, il affiche l'état de
l'horloge du noyau (discipline, borne d'erreur, périphériques PTP). `--cpu N` épingle la boucle
sur un cœur, isolé sur un hôte réglé par `deploy/host/tune_host.sh`.
