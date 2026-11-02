# Audit initial du dépôt — Phase 0

Date : 2026-10-16. Référence : spécification maîtresse V3 LIVE1, §2.1, §2.2 et §23 (Phase 0).

## 1. État du dépôt et commit de départ

| Élément | Constat (commande réellement exécutée) |
|---|---|
| Dépôt | `github.com/neokone/dualquant-ai`, privé |
| Contenu à l'accès | **vide** : `git clone --depth 1` → « You appear to have cloned an empty repository », aucune branche, aucun commit |
| Commit de départ | `284c098` sur `main` : amorçage créé pour cet audit (`README.md`, `.gitignore`), afin de permettre des PR |
| Branches distantes | `main` uniquement (créée par l'amorçage) |
| Fichiers non suivis / données / journaux | aucun |

## 2. Inventaire demandé par §2.2

| Rubrique | Résultat |
|---|---|
| Arborescence et modules | aucun module existant |
| Graphe d'import, composants non reliés | sans objet (aucun code) |
| Code dupliqué, fonctions vides, TODO | aucun |
| Dépendances installées | aucune déclarée ; aucun gestionnaire de paquets établi |
| Tests présents et résultats | aucun test |
| Points d'entrée effectifs | aucun |
| Flux de données | absent |
| Mode d'exécution actif | aucun ; **LIVE inexistant et donc inactif** |
| Configuration, variables d'environnement, secrets | aucun fichier de configuration ; aucun secret trouvé ; `.env` et `.env.*` ignorés par `.gitignore` |
| Données à ne pas écraser | aucune |

## 3. Environnement de travail observé

- Python 3.13.16, pip 24.0, Poetry disponible dans l'environnement d'exécution de Claude Code (pas nécessairement sur le serveur cible).
- Le serveur ou l'espace de déploiement réel n'a pas été inspecté : aucun accès fourni. L'état de déploiement est donc **non audité**.

## 4. Risques

| Risque | Niveau | Mesure |
|---|---|---|
| Écrasement de code existant | nul (dépôt vide) | sans objet |
| Fuite de secrets dans Git | à prévenir | `.gitignore` exclut `.env*`, `data/`, `reports/` ; `.env.example` seul autorisé |
| Gros jeux de données propriétaires versionnés | à prévenir | `data/` exclu de Git, stockage dédié à décider en Phase 1 |
| Activation accidentelle du LIVE | à prévenir | aucun code LIVE ; les portes §0.3 seront codées avant tout routeur d'ordres |
| Code existant ailleurs (autre dépôt, serveur) non vu | inconnu | à signaler par le propriétaire ; sinon le développement part de zéro |

## 5. Plan de sauvegarde

Le dépôt étant vide, aucune sauvegarde préalable n'est nécessaire. Chaque phase suivante passe par une branche et une PR, `main` n'est jamais réécrit.

## 6. Composants réutilisables / à corriger / à supprimer

Aucun. L'arborescence cible §19 peut être suivie sans migration, en ne créant que les fichiers réellement implémentés.

## 7. Plan par étapes et portes

| Phase | Livrable | Porte |
|---|---|---|
| 0 — Protection et inventaire | ce rapport, spec versionnée dans `docs/spec/` | **franchie** : inventaire fait, aucun changement destructif |
| 1 — Recherche technique | `docs/research/TECHNICAL_RESEARCH.md`, `SOURCES.md`, matrice comparative | technologies centrales justifiées |
| 2 — Spécification et contrats | schéma d'événements, horloges, unités, erreurs, limites de risque, critères | interfaces écrites avant implémentation |
| 3 — Socle déterministe | séquenceur événementiel, comptabilité, portefeuille virtuel, données synthétiques, tests d'invariants | tests du cœur réussis |
| 4+ | moteurs A et B, stratégies, validation, paper, SaaS, LIVE | selon §23 |

## 8. Matrice de statut (§22, point 37)

| Fonctionnalité | Statut |
|---|---|
| Audit initial | terminé |
| Recherche technique | non implémenté |
| Tout le reste du périmètre §22 | non implémenté |
