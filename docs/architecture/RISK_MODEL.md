# Modèle de risque indépendant

Implémentation : `src/dualquant/risk/risk_engine.py` ; limites : `config/risk_limits.yaml` (une section par moteur). Tests : `tests/unit/test_risk_engine.py`, `tests/isolation/`.

## Principes

- **Fail-closed** : toute exception interne donne `ORDER_REFUSED / RISK_CHECK_ERROR`.
- **Limites protégées** : modèle Pydantic gelé ; le moteur épingle l'empreinte SHA-256 des limites à sa construction et refuse (`RISK_LIMITS_TAMPERED`) si elle change.
- **Lié à un moteur** : un ordre ou un compte d'un autre moteur est refusé (`RISK_ENGINE_MISMATCH`).
- **Aucune configuration ne peut activer TESTNET ni le réel** : seuls RESEARCH, SYNTHETIC_TEST, BACKTEST, PAPER, SHADOW sont sélectionnables.

## Contrôles, dans l'ordre

| Code | Règle |
|---|---|
| `RISK_HALTED` | arrêt d'urgence actif |
| `RISK_INVALID_ORDER` | côté, quantité, prix ou frais non finis ou non positifs |
| `RISK_NON_POSITIVE_EQUITY` | equity, equity de début de journée ou pic ≤ 0 |
| `RISK_STALE_DATA` | dernière donnée plus vieille que `max_data_staleness_ns`, ou datée dans le futur |
| `RISK_NO_REFERENCE_PRICE` | entrée sans prix de référence indépendant (carnet), ou prix non fini ou ≤ 0 |
| `RISK_PRICE_COLLAR` | prix d'entrée à plus de `max_price_deviation` (1 %) du prix de référence (fat-finger) |
| `RISK_DAILY_LOSS_LIMIT` | perte du jour ≥ `max_daily_loss` (nouvelles entrées seulement) |
| `RISK_DRAWDOWN_LIMIT` | drawdown depuis le pic ≥ `max_drawdown` |
| `RISK_CONSECUTIVE_LOSSES` | pertes consécutives ≥ plafond |
| `RISK_MAX_POSITIONS` | positions ouvertes ≥ plafond |
| `RISK_NO_EXIT_SCENARIO` | pas de stop, ou stop du mauvais côté |
| `RISK_NOTIONAL_LIMIT` | notionnel > `max_notional_usd` |
| `RISK_LEVERAGE_LIMIT` | (notionnel brut + ordre) / equity > `max_leverage` |
| `RISK_POSITION_LOSS_LIMIT` | perte planifiée au stop + frais aller-retour > `max_risk_per_position` × equity |

Les ordres qui réduisent l'exposition restent autorisés après une limite de perte, pour pouvoir sortir. Ils ne passent ni par le prix de référence ni par le garde-fou de prix : une sortie n'est jamais bloquée par un carnet absent ou décalé.

## Kill switch et watchdogs

`src/dualquant/risk/kill_switch.py`. Un déclenchement bloque les nouvelles entrées d'un périmètre (plateforme, moteur, venue, stratégie, tenant ou compte) ; sorties et stops de protection restent actifs. Le sort des positions ouvertes suit la limite protégée `kill_switch_positions` : `KEEP_PROTECTIVE_STOPS` (défaut) ou `FLATTEN`. Aucune remise à zéro automatique : `reset` exige un opérateur nommé et un motif, tous deux journalisés, et un déclenchement survit au redémarrage.

| Déclencheur | Limite protégée | Périmètre |
|---|---|---|
| Aucune donnée de marché | `heartbeat_timeout_ns` (10 min, ≥ `max_data_staleness_ns`) | moteur |
| Rejets de la venue | `max_order_rejects` (3) en `reject_window_ns` (1 h) | stratégie |
| Opérateur | — | tout périmètre |

Le watchdog est vérifié après les lectures de chaque cycle, et par un thread séparé dans `scripts/run_paper.py`, pour qu'une boucle bloquée déclenche aussi. Détails et mesures : `docs/architecture/HFT_ASSESSMENT.md`.

## Limites franchies avec une position ouverte

`RiskEngine.breach` est évalué à chaque barre par `DualQuantStrategy` : si la perte du jour ou le drawdown atteint sa limite alors qu'une position est ouverte, la position est fermée et ses ordres annulés. Le dépassement observé reste borné par l'exécution après la barre qui a franchi la limite (environ +0,3 point de drawdown dans les essais synthétiques).

`RISK_CONSECUTIVE_LOSSES` bloque toute nouvelle entrée pour le reste de l'exécution : il n'y a pas de remise à zéro automatique, une reprise est une décision humaine tracée.

## Limites connues

La perte planifiée est calculée au stop : elle n'inclut pas les gaps ni le slippage au-delà du stop (spec §6.2). Le modèle de slippage et de liquidation arrive en Phase 4 avec les moteurs Nautilus.
