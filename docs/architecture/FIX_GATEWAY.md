# Passerelle FIX 4.4 (or et forex, document HFT §6.1)

Code : `src/dualquant/fix/` ; tests : `tests/unit/test_fix_codec.py`, `tests/integration/test_fix_gateway.py`.

L'or (moteur B) ne passe pas par MEXC : il passe par un courtier ou un fournisseur de liquidité
(LP) en FIX. Aucun compte n'existe encore ; la passerelle est donc testée contre un LP simulé en
mémoire, et **tout transport non simulé est refusé** (`LIVE_NOT_ENABLED`) tant que les portes
LIVE de la spec ne sont pas franchies.

## Couches

| Couche | Fichier | Rôle |
|---|---|---|
| Codec | `codec.py` | encodage, décodage incrémental d'un flux (`FixParser`), `BodyLength` (9) et `CheckSum` (10) vérifiés ; tout message mal formé lève `FixFormatError` |
| Session | `session.py` | logon, logout, heartbeat, TestRequest, numéros de séquence persistés avec `fsync` (`SeqStore`), récupération de trou par ResendRequest, renvoi des ordres en PossDup et des messages d'administration en GapFill |
| Passerelle | `gateway.py` | ordres NewOrderSingle et OrderCancelRequest derrière le kill switch et le `RiskEngine` du moteur B ; suivi des ordres par ExecutionReport |
| LP simulé | `simulator.py` | accepteur FIX en mémoire : exécutions, rejets, pertes de messages, silence, octets bruts |

## Règles de session

- Séquence reçue en avance : les messages sont mis de côté, une ResendRequest part, puis tout est
  traité dans l'ordre, une seule fois (test `test_sequence_gap_is_recovered_in_order_exactly_once`).
- Séquence reçue trop basse sans PossDup, flux illisible : fatal, session coupée.
- Silence de 1,2 intervalle de heartbeat : TestRequest ; sans réponse un intervalle plus tard,
  session coupée (`HEARTBEAT_LOST`).
- Les numéros de séquence et les ordres envoyés survivent à un redémarrage du processus.

## Règles d'ordre

1. Kill switch : une entrée est refusée si un périmètre couvrant la venue, le moteur ou la
   stratégie est déclenché (`GATEWAY_KILL_SWITCH`). Une sortie (réduction d'exposition) passe
   toujours.
2. Session active exigée (`GATEWAY_SESSION_NOT_ACTIVE`).
3. Contrôle de risque complet du moteur B (notionnel, levier, garde-fou de prix, stop, données).

Ordres au marché en `IOC` ; ordres limites en `DAY`. Un déclenchement du kill switch annule les
entrées encore ouvertes et garde les sorties.

## Déclenchements du périmètre venue (EXCHANGE)

| Cause | Raison journalisée |
|---|---|
| Session perdue (sauf logout volontaire) | `FIX_SESSION_LOST: ...` |
| ExecutionReport pour un ordre inconnu | `UNKNOWN_ORDER` |
| Quantité exécutée supérieure à l'ordre | `OVERFILL` |
| `max_order_rejects` rejets en `reject_window_ns` | `REJECT_RATE ...` |

## Pour passer à un vrai courtier

Il faudra, dans cet ordre : un compte ouvert par Roi, les identifiants `SenderCompID` et
`TargetCompID` fournis par le courtier, son dictionnaire FIX (champs propres), un transport TCP+TLS
implémentant `Transport` avec `simulated = False`, la recette sur l'environnement de test du
courtier, puis les portes LIVE de la spec. Aucune de ces étapes n'est faite.
