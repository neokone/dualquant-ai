# Architecture de DualQuant AI (spec §22, livrable 4)

Cinq zones séparées, du laboratoire à l'argent réel. Une zone ne peut appeler que les zones à sa
gauche ; rien dans la recherche, le backtest ou le paper ne sait envoyer un ordre réel.

```
 recherche ──► backtest ──► paper / shadow ──► plateforme SaaS ──► exécution LIVE
 (hypothèses,   (moteur       (même moteur,      (abonnés, plans,     (modes audités,
  registre,      Nautilus,     flux public,       paiements, coffre,   routeur, OKX ;
  workflow)      coûts)        aucun ordre)       dashboard)           démo d'abord)
```

## 1. Recherche

| Élément | Code | Rôle |
|---|---|---|
| Hypothèses pré-enregistrées | `research/hypotheses/*.yaml`, `research/registry.py` | mécanisme, critères de rejet, budget d'essais, engagés avant calcul |
| Registre d'essais | `TrialRegistry` (JSONL chaîné SHA-256) | réservation de chaque plan avant exécution ; budget par hypothèse |
| Workflow borné | `research/workflow.py` | cycle §18.2, résultats structurés, artefacts hachés, reprise après crash |
| Validation | `statistics/`, `research/walkforward.py`, `research/ablation.py` | walk-forward purgé, holdout verrouillé, DSR, PBO/CSCV, bootstrap, placebo |
| Régimes | `regimes/` | règles causales et HMM filtré ; activés seulement s'ils apportent une valeur mesurée |
| Mouvements inhabituels | `research/unusual.py` | observation, score, interprétation et hypothèse séparés (§13) |

Protocole : `docs/research/EXPERIMENT_PROTOCOL.md`. Résultats : `docs/research/`.

## 2. Backtest

`engines/runner.py` assemble une `EngineSession` : instrument versionné, venue simulée Nautilus
Trader, coûts (`simulation/`), stratégie, risque indépendant (`risk/`) et porte de marge. Les moteurs
A (crypto) et B (or) sont isolés (tests `tests/isolation/`). Le grand livre est rapproché à chaque
fin de run : un écart (`ledger_gap`, frais) au-delà de la tolérance arrête le run (`LEDGER_MISMATCH`). Modèle d'exécution :
`EXECUTION_MODEL.md`. Risque : `RISK_MODEL.md`. Événements et horloges : `EVENT_SCHEMA.md`.

## 3. Paper / shadow

`paper/` alimente la **même** `EngineSession` barre par barre avec le flux public MEXC (lecture
seule). Parité exacte avec le backtest testée. Journal chaîné, reprise vérifiée, kill switch.
Aucun client d'ordres n'est importé dans ce paquet. Détails : `PAPER_TRADING.md`.

## 4. Plateforme SaaS

`platform/` porte l'état commercial, jamais dans un moteur : tenants, rôles, sessions, catalogue
de plans versionné, abonnements et webhooks signés, trois capitaux, coffre de secrets, connexions
API, alertes, performances, dashboard HTTP. Protections de charge (`platform/resilience.py`) et
contrôle de fond des comptes (`platform/workers.py`). Détails : `PLATFORM.md`. Capacité :
`docs/research/CAPACITY.md`.

La seule sortie vers l'exécution est `LiveAccess.decide`, qui produit une `AccountAuthorization`
pour **un** compte (venue, environnements, instruments, plafonds, abonnement actif) avec la liste
des blocages. Un droit perdu passe le routeur en `REDUCE_ONLY`.

## 5. Exécution LIVE

| Élément | Code | Rôle |
|---|---|---|
| Modes | `live/modes.py` | 10 modes ; LIVE est un état d'une machine auditée, jamais un booléen ; preuves épinglées SHA-256 ; `live_enabled` faux par défaut ; un redémarrage repart en `LIVE_PAUSED` |
| Routeur | `live/router.py` | idempotence par identifiant client, machine à états d'ordres, rapprochement avec l'exchange, `REDUCE_ONLY` |
| Adaptateur OKX | `live/okx.py` | REST signé, limites de débit par endpoint, en-tête démo en `TESTNET`, classification des erreurs |
| Or (FIX) | `fix/` | codec et session FIX 4.4, LP **simulé** ; aucun transport réel |

Le passage à l'argent réel exige : une hypothèse `ACCEPTED_FOR_NEXT_PHASE` dans le registre (aucune
à ce jour), la version de code certifiée, les preuves épinglées, le consentement du titulaire avec
second facteur, une clé restreinte à l'IP, et la décision `LiveAccess` sans blocage. Rien de cela
n'est contournable par configuration.

## Processus en production

| Processus | Lance | Accès |
|---|---|---|
| Serveur web | `scripts/run_platform.py` | base plateforme, coffre via le contrôleur de comptes ; localhost derrière le proxy TLS |
| Contrôleur de comptes | thread de `run_platform.py` (`AccountChecker`) | endpoints de **lecture** des venues, au rythme de 10 appels/s, disjoncteur par venue |
| Paper | `scripts/run_paper.py` | flux public seulement |
| Worker LIVE | `scripts/okx_demo_round_trip.py` (démo) | une autorisation de compte, une identité de service au coffre |

Limite connue : le coffre et le serveur web partagent aujourd'hui un processus ; la séparation est
logique (identité de service), pas un cloisonnement d'OS. Le worker LIVE doit tourner dans un
processus (ou hôte) distinct, avec la KEK fournie par un KMS (`OPERATIONS.md`).
