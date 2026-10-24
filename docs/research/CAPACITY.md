# Capacité de la plateforme multi-abonnés (spec §17.8, livrable 35) — 2026-10-24

Banc : `scripts/load_test_platform.py` (profil complet). Résultats bruts :
`research/experiments/capacity_results.json`. Vrai HTTP, vraie base SQLite (`synchronous = FULL`),
réglages de production du serveur (limites par session, tenant et IP ; 32 requêtes admises à la
fois, attente d'admission 2 s ; refus 429 retenus 1 s). Aucune venue n'est appelée.

## 1. Conditions

| Élément | Valeur |
|---|---|
| Machine | conteneur de développement, 4 vCPU, 15,7 Go ; clients sur la même machine que le serveur |
| Logiciel | Python 3.13.16, SQLite 3.45.1, un processus serveur |
| Profils | P0 à P6 décrits en tête du script. Ce sont des hypothèses de charge à valider avec le propriétaire, pas des mesures d'utilisateurs réels |

Les clients partagent les 4 cœurs avec le serveur : les latences sous forte charge sont donc
pessimistes, et les débits ne sont pas ceux d'un serveur dédié.

## 2. Résultats

| Profil | Charge | Résultat | p50 / p95 / p99 (ms) | Serveur |
|---|---|---|---|---|
| P0 inscription | 5 000 comptes | 103 /s, 0 erreur | 38 / 47 / 54 | — |
| P1 activation | 1 000 connexions, abonnements, clés OKX démo | 1 000/1 000 complets, 35 réessais après 503 | connexion 1 094 / 1 965 / 3 436 | 3,5 cœurs (scrypt), 142 Mo, 198 threads |
| P1 webhooks | 2 399 livraisons signées (20 % en double) | 2 000 appliquées, 399 doublons reconnus, 832 /s | 60 / 84 / 104 | 0,9 cœur |
| Historique | 1 440 instantanés × 1 000 comptes (un jour à la minute) | 1,44 M lignes en 96 s | écriture d'un tick : 62 / 75 / 86 | — |
| P2 dashboard | 500 utilisateurs, rafraîchissement 2 s, 60 s | 14 968 requêtes, toutes 200, 250 /s | 2,2 / 18,9 / 43,2 | 0,4 cœur, 104 Mo, 505 threads |
| P3 saturation | 500 utilisateurs sans pause, 20 s | **479 /s**, 267 refus 503 (2,7 %) | 1 058 / 2 001 / 2 064 | 1,1 cœur (un seul cœur utile : verrou de l'interpréteur) |
| P4 pointe | P2 + 1 197 webhooks de renouvellement + un tenant qui inonde sur 20 connexions | autres abonnés : 14 665 requêtes toutes 200 ; webhooks : 1 000 appliqués, 197 doublons | autres : 4,0 / 353 / 570 ; webhooks : 347 / 622 / 904 | 0,5 cœur, 109 Mo |
| P5 arrêt brutal | `SIGKILL` puis redémarrage | premier service en 0,38 s, état identique (5 000 tenants, 3 000 paiements, 1,44 M lignes), 13 001 lignes d'audit revérifiées en 0,11 s | — | — |
| P6 contrôle des comptes | une passe sur 1 000 connexions (sonde instantanée) | 1 000 contrôlés en 0,99 s | — | côté plateforme seulement ; en production, 10 appels de venue par seconde |

Événements de paiement perdus sur l'ensemble du banc : **0** (3 000 attendus, 3 000 en base).
Erreurs internes du serveur : **0**. Taille de la base à la fin : 293 Mo.

## 3. Défauts trouvés par le banc et corrigés

| Défaut | Mesure avant | Correctif | Mesure après |
|---|---|---|---|
| Mémoire du hachage scrypt (16 Mo par appel, gardés par glibc dans les arènes de chaque thread) | ≈ 1 Go de RSS pendant la rafale de connexions de P1 | nombre de hachages simultanés borné au nombre de cœurs ; seuil `mmap` de glibc fixé à 1 Mo (`tune_allocator`) | 142 Mo |
| Un tenant qui inonde occupait le processus à refuser ses requêtes (66 268 refus 429 en 62 s) | autres abonnés : p50 129 ms, p95 450 ms | limite par session vérifiée avant la lecture en base ; refus 429 retenus 1 s **hors** admission, au plus 256 connexions retenues (au-delà, la connexion est fermée) | 980 refus, autres abonnés p50 4,0 ms |
| Historique de performances relu en entier à chaque vue | lecture proportionnelle à l'historique | statistiques cumulées (`performance_stats`) et lecture d'un point par fenêtre | vue en temps constant |
| Catalogue re-analysé à chaque requête | — | cache par version et empreinte | — |
| Clés en attente de validation pour toujours | aucun contrôleur | `AccountChecker` (en fond, rythmé, disjoncteur par venue) | P6 |
| `X-Forwarded-For` falsifiable, pas de contre-pression | — | dernière entrée seulement ; admission bornée avec 503 et `Retry-After` | P3 |

Reste en P4 un p95 de 353 ms pour les autres abonnés. **Explication inférée, non isolée par le
banc** : la rafale de 1 197 webhooks (écritures sérialisées, `fsync` à chaque transaction) occupe
les 32 places d'admission pendant environ 4,5 s sur les 60 s de la mesure ; le p50 de 4 ms montre
que le reste de la fenêtre est normal.

## 4. Coût par compte (unités, pas de dollars)

| Ressource | Mesure | Par compte |
|---|---|---|
| CPU, dashboard ouvert (rafraîchi toutes les 2 s) | 0,4 cœur pour 500 utilisateurs | ≈ 0,0008 cœur |
| Mémoire | 104 Mo pour 505 threads ouverts | un thread par connexion keep-alive ; la mémoire varie peu avec le nombre d'utilisateurs |
| Disque | 293 Mo pour 1,44 M instantanés et 5 000 comptes | ≈ 0,2 Ko par instantané, soit ≈ 0,3 Mo par compte et par jour à un instantané par minute |
| Connexion (scrypt) | 48 s de CPU pour 1 000 connexions | ≈ 0,05 s de CPU par connexion |

## 5. Limites et position de disponibilité

- **Plafond** : un processus Python traite ≈ 480 requêtes de dashboard par seconde, quel que soit le
  nombre de cœurs (verrou de l'interpréteur). Avec un rafraîchissement toutes les 2 s, cela fait
  ≈ 950 dashboards ouverts au plus ; au-delà, des 503 apparaissent (refus propres, sans perte).
- **Étape suivante, non testée ici** : plusieurs processus web derrière le proxy (SQLite en WAL
  permet des lectures concurrentes, une écriture à la fois), puis PostgreSQL si les écritures
  deviennent le goulot.
- **Disponibilité** : aucun SLA. Serveur unique ; un crash est rattrapé par systemd en moins d'une
  seconde mesurée sans perte de transaction confirmée ; une perte du disque se rattrape depuis la
  dernière sauvegarde vérifiée (`docs/OPERATIONS.md` §6).
- Non mesuré : réseau réel entre clients et serveur, proxy TLS, latence des venues réelles.
