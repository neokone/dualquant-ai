# Exploitation de la plateforme (spec §22, livrable 36)

Installation, configuration, surveillance, incidents et reprise d'un serveur unique. Les chiffres
cités viennent du banc de capacité (`docs/research/CAPACITY.md`) ; aucun SLA n'est promis.

## 1. Installation

Serveur Linux (Ubuntu 24.04 testé en CI), Python 3.13, Poetry 2.

```bash
sudo useradd --system --home /opt/dualquant --shell /usr/sbin/nologin dualquant
sudo -u dualquant git clone https://github.com/neokone/dualquant-ai /opt/dualquant/app
cd /opt/dualquant/app && sudo -u dualquant poetry install --only main
sudo install -d -o dualquant -m 0700 /var/lib/dualquant/platform /etc/dualquant /var/backups/dualquant
```

Trois emplacements séparés, jamais dans le dépôt :

| Emplacement | Contenu | Droits |
|---|---|---|
| `/var/lib/dualquant/platform` | `platform.db`, `vault/vault.db` | 0700, utilisateur `dualquant` |
| `/etc/dualquant/keyring.json` | KEK (développement) ; en production un KMS derrière le protocole `Keyring` | 0600 ; refusé sinon |
| `/var/backups/dualquant` | sauvegardes (sans le trousseau) | 0700 |

Premier compte d'administration (mot de passe lu au terminal, second facteur enrôlé à la première
connexion) :

```bash
sudo -u dualquant poetry run python scripts/run_platform.py \
  --data /var/lib/dualquant/platform --keyring /etc/dualquant/keyring.json --bootstrap-admin admin@example.com
```

## 2. Configuration

| Réglage | Où | Remarque |
|---|---|---|
| Plans, prix, paliers de capital | `config/platform/plans.yaml` | aucun plan n'est vendable tant que le propriétaire n'a pas fixé prix et paliers (`owner_validated`) ; chaque changement publie une nouvelle version |
| Politique de facturation | `config/platform/billing_policy.yaml` | essai, retard, grâce, tolérance des webhooks |
| Secrets de webhook Stripe | variable `DQ_STRIPE_WEBHOOK_SECRETS` (plusieurs, séparés par des virgules, pendant une rotation) | jamais dans un fichier du dépôt |
| Clés OKX démo du worker de test | `OKX_DEMO_API_KEY`, `OKX_DEMO_SECRET`, `OKX_DEMO_PASSPHRASE` | démo seulement ; aucune clé de production n'est lue par le code de test |
| Compte MT5 démo (sonde de la CI) | secrets GitHub Actions `MT5_DEMO_LOGIN`, `MT5_DEMO_PASSWORD`, `MT5_DEMO_SERVER` | jamais dans la conversation ni dans le dépôt |

Les clés API des abonnés n'apparaissent dans aucune configuration : elles entrent par le dashboard,
vont directement au coffre et ne sont lisibles que par l'identité de service autorisée.

## 3. Service systemd

`/etc/systemd/system/dualquant-platform.service` :

```ini
[Unit]
Description=DualQuant platform (dashboard, webhooks, account checks)
After=network-online.target

[Service]
User=dualquant
WorkingDirectory=/opt/dualquant/app
EnvironmentFile=/etc/dualquant/platform.env
ExecStart=/opt/dualquant/app/.venv/bin/python scripts/run_platform.py --data /var/lib/dualquant/platform --keyring /etc/dualquant/keyring.json
Restart=on-failure
RestartSec=2
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=/var/lib/dualquant/platform /etc/dualquant
MemoryMax=1G
TasksMax=2048

[Install]
WantedBy=multi-user.target
```

`/etc/dualquant/platform.env` (0600) contient `DQ_STRIPE_WEBHOOK_SECRETS=...`. `TasksMax` couvre un
thread par connexion keep-alive (505 threads mesurés pour 500 utilisateurs simultanés).

## 4. Proxy TLS

Le serveur n'écoute que sur `127.0.0.1:8080` ; le cookie de session est `Secure`, il ne circule donc
qu'en HTTPS. nginx :

```nginx
server {
    listen 443 ssl http2;
    server_name app.example.com;
    ssl_certificate     /etc/letsencrypt/live/app.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/app.example.com/privkey.pem;
    add_header Strict-Transport-Security "max-age=31536000" always;
    client_max_body_size 64k;
    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header X-Forwarded-For $remote_addr;   # remplace, n'ajoute pas
        proxy_read_timeout 30s;
        limit_req zone=dq burst=40 nodelay;   # recommandé, non testé par le banc
    }
}
```

avec, dans le bloc `http` : `limit_req_zone $binary_remote_addr zone=dq:10m rate=20r/s;`. Cette limite
par IP en amont est une défense de plus ; les limites du serveur (session, tenant, connexions par IP)
restent celles qui ont été mesurées.

Le serveur prend la **dernière** entrée de `X-Forwarded-For` ; le proxy doit l'écrire lui-même
(`$remote_addr`), sinon un client pourrait choisir son adresse et contourner la limite de connexions
par IP. Le webhook Stripe se configure sur `https://app.example.com/api/webhooks/stripe`.

## 5. Surveillance

| Signal | Source | Seuil d'action |
|---|---|---|
| Disponibilité | `GET /healthz` toutes les 30 s | 2 échecs de suite |
| Saturation | réponses 503 `OVERLOADED` dans les journaux du proxy | > 1 % sur 5 min : ajouter de la capacité |
| Abus | réponses 429 par tenant | un tenant au plafond en continu : contacter, suspendre si besoin |
| Webhooks | 400 `WEBHOOK_SIGNATURE` ou `WEBHOOK_STALE` | tout cas : secret ou horloge à vérifier |
| Comptes | connexions `DEGRADED`, `ERROR` ou `PERMISSION_MISMATCH` (vue admin) | venue en panne (disjoncteur ouvert) ou clé à refaire |
| Équité vérifiée | âge de `VERIFIED_ACCOUNT_EQUITY` | au-delà de la politique, le LIVE est bloqué automatiquement |
| Piste d'audit | `scripts/platform_admin.py verify-audit` chaque nuit | tout échec : incident de sécurité |
| Disque | taille de `platform.db` (≈ 0,2 Go par million d'instantanés de performance : 293 Mo mesurés pour 1,44 M) | 80 % du volume |
| Horloge | `chronyc tracking` | décalage > 100 ms (signatures et TOTP en dépendent) |

## 6. Sauvegarde et restauration

```bash
D=/var/lib/dualquant/platform K=/etc/dualquant/keyring.json
B=/var/backups/dualquant/$(date -u +%Y%m%dT%H%M)
poetry run python scripts/platform_admin.py backup --data $D --keyring $K --dest $B
poetry run python scripts/platform_admin.py verify-backup --keyring $K --src $B
```

La sauvegarde est cohérente pendant que le serveur tourne (API de sauvegarde SQLite) et ne contient
que du chiffré pour les secrets. Le trousseau se sauvegarde **à part**, hors ligne. Une sauvegarde
non vérifiée ne compte pas : `verify-backup` restaure dans un répertoire temporaire, re-hache la
piste d'audit et ouvre chaque secret. Objectif de point de reprise : la fréquence des sauvegardes
(par exemple toutes les heures) pour une perte du disque ; zéro transaction confirmée perdue pour un
arrêt brutal (`synchronous = FULL`, vérifié par le banc P5).

Restauration : arrêter le service, copier `platform.db` et `vault.db` de la sauvegarde dans `$D`
(`vault.db` sous `vault/`), redémarrer ; le serveur vérifie le schéma à l'ouverture et refuse une
base d'une autre version.

## 7. Incidents

| Situation | Action |
|---|---|
| Venue en panne ou en maintenance | rien à faire : le disjoncteur suspend les appels à cette venue (5 échecs, pause de 30 s, un essai ensuite) ; les comptes passent `DEGRADED` puis se rétablissent au contrôle suivant |
| Surcharge (503) | vérifier le CPU ; un processus traite environ 480 `/api/me` par seconde (banc P3) ; au-delà, voir §8 |
| Fuite suspectée d'un secret d'abonné | révoquer la connexion (dashboard ou opérateur risque) : le secret est détruit et les workers prévenus immédiatement ; demander une nouvelle clé |
| Fuite suspectée de la KEK | `platform_admin.py rotate-kek --retire-old` : nouvelle KEK, re-chiffrement de chaque clé de données, retrait de l'ancienne ; refaire une sauvegarde (les anciennes ne s'ouvrent plus sans l'ancienne KEK) |
| Rotation du secret de webhook | mettre l'ancien et le nouveau dans `DQ_STRIPE_WEBHOOK_SECRETS`, redémarrer, basculer chez Stripe, retirer l'ancien |
| Litige ou impayé | automatique : `DISPUTED` / `PAST_DUE` bloquent les nouvelles positions LIVE (`REDUCE_ONLY`) |
| Tenant abusif ou compromis | `POST /api/admin/tenants/{id}/suspend` (second facteur requis) : sessions coupées, plus de nouvelle exposition |
| Problème d'exécution LIVE | mode `EMERGENCY_STOP` (machine des modes) : seules les réductions passent ; un redémarrage repart en `LIVE_PAUSED` |
| Piste d'audit cassée | incident de sécurité : isoler le serveur, restaurer la dernière sauvegarde vérifiée, comparer |
| Crash du processus | systemd redémarre ; premier service rendu en 0,38 s mesuré après un `SIGKILL` (banc P5), état intact |

## 8. Capacité et limites

Un serveur, un processus, une base SQLite. Mesuré sur 4 vCPU : 5 000 comptes, 1 000 abonnements,
500 dashboards ouverts (rafraîchis toutes les 2 s) avec un p99 de 43 ms. La limite est le
processus Python unique (un cœur). Les étapes suivantes, non testées ici : plusieurs processus web
derrière le proxy (lecture concurrente possible en WAL, une seule écriture à la fois), puis
PostgreSQL si les écritures deviennent le goulot. Détails et chiffres : `docs/research/CAPACITY.md`.
