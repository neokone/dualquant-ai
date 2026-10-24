# Plateforme multi-abonnés (spec §17.1-17.4, phase 9)

Code : `src/dualquant/platform/`. Tests : `tests/unit/test_platform.py` (porte de la phase 9).

## Trois magasins séparés

| Magasin | Contenu | Clé |
|---|---|---|
| `platform.db` (SQLite WAL) | tenants, utilisateurs, rôles, sessions (hash du jeton), catalogues de plans, abonnements et historique, événements de paiement, factures, capitaux, connexions API (référence du secret seulement), alertes, piste d'audit chaînée | aucune |
| `vault.db` | secrets chiffrés : clé de données AES-256-GCM par secret, elle-même chiffrée par une KEK ; données associées = référence, tenant, compte, type, version | KEK |
| Trousseau de KEK | `LocalKeyring` (fichier 0600) en développement ; KMS géré en production derrière le même protocole `Keyring` | — |

Lire un seul des trois ne révèle aucun secret. Un blob déplacé sur une autre ligne ne se déchiffre pas.

## Contrôle d'accès

- Le `Principal` vient du jeton de session, jamais d'un identifiant envoyé par le client.
- `IdentityService.authorize` est la porte unique. Un abonné n'atteint que son tenant. Le personnel
  (tenant `platform`) atteint les autres tenants par une permission inter-tenant, toujours auditée.
- Rôles : `SUBSCRIBER`, `SUPPORT` (statuts non secrets), `RISK_OPERATOR`, `BILLING_ADMIN`,
  `TECH_ADMIN`, `AUDITOR`. Les permissions privilégiées (risque, facturation, technique, audit)
  exigent un second facteur TOTP (RFC 6238) de moins de 15 minutes. Un code TOTP ne sert qu'une fois.
- Mots de passe scrypt, verrouillage de 15 minutes après 5 échecs, même message d'erreur pour un
  compte inconnu, un mauvais mot de passe ou un compte verrouillé. Sessions de 12 h, révocables.
  Désactiver un tenant coupe ses sessions immédiatement.

## Abonnements et droits

États : `PENDING_PAYMENT`, `TRIAL`, `ACTIVE`, `PAST_DUE`, `GRACE_PERIOD`, `CANCELED`, `EXPIRED`,
`REFUNDED`, `DISPUTED`, `SUSPENDED`, avec une table de transitions explicite et un historique (motif,
version du plan). Seul un webhook vérifié active des droits (voir `docs/research/PAYMENT_PROVIDERS.md`).
Politique (`config/platform/billing_policy.yaml`) : essai sans LIVE, retard de paiement qui bloque
les nouvelles positions LIVE, délai de grâce, puis expiration.

Quand un droit est perdu, la politique est `REDUCE_ONLY` : le routeur refuse toute nouvelle exposition
mais laisse passer les sorties et réductions (`LiveRouter.update_authorization`). Aucune liquidation
arbitraire.

## Plans et capitaux

Le catalogue (`config/platform/plans.yaml`) est versionné et stocké avec son hash ; un abonnement garde
la version sous laquelle il a été vendu. Aucun prix ni palier de capital n'est validé par le
propriétaire, donc aucun plan n'est vendable. Les trois capitaux restent distincts :
`DECLARED_CAPITAL`, `VERIFIED_ACCOUNT_EQUITY` (lu sur l'exchange) et `BOT_ALLOCATED_CAPITAL`. Une
divergence, une équité périmée ou une allocation hors palier bloque le LIVE.

## Connexions API et exécution

Cycle : consentement → droits vérifiés → secret scellé au coffre → contrôle par endpoint de lecture
(`GET /api/v5/account/config` chez OKX) → statut `CONNECTED_TRADING`, `CONNECTED_READ_ONLY`,
`PERMISSION_MISMATCH` (clé capable de retrait), `ERROR`, `DEGRADED`, `REVOKED`. Aucun ordre n'est
envoyé pour « tester » une clé. Les erreurs gardent un code, jamais le message de la venue.
La révocation détruit le secret (crypto-effacement) et prévient les workers sur-le-champ.

`LiveAccess.decide` produit une `AccountAuthorization` pour un seul compte, avec la liste des
blocages. En production, il faut en plus le consentement à l'argent réel (avec second facteur) et
une clé restreinte à l'IP du serveur. `worker_grant` ne délivre l'accès au coffre que pour ce compte.

## Limites connues

- Le coffre et les services tournent dans le même processus : la séparation par identité de
  service est logique, pas un cloisonnement de processus. En production, le worker d'exécution et
  le serveur web doivent être des processus (ou hôtes) distincts, et la KEK doit venir d'un KMS.
- SQLite convient à un serveur unique. Les tests de charge (`docs/research/CAPACITY.md`) donnent ses
  limites ; au-delà, le schéma se transpose sur PostgreSQL.
