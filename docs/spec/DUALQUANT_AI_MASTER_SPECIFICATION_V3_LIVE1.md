# DUALQUANT AI - MASTER TECHNICAL SPECIFICATION V3.0 - LIVE & PLATEFORME MULTI-ABONNÉS

**Document de référence pour Claude Code — Quantitative R&D, production
algorithmique, plateforme SaaS multi-abonnés et ingénierie de
trading**  
**Statut :** spécification directrice de R&D, de validation et de
déploiement progressif en production  
**Périmètre :** recherche, backtest, paper trading, testnet/sandbox
lorsque disponible, puis trading LIVE réel après validation formelle et
autorisation explicite  
**Moteurs :** A — Crypto Futures ; B — Or (CFD ou futures selon
l’instrument choisi)  
**Principe directeur :** ingénierie mesurable, causalité temporelle,
reproductibilité, indépendance métier des moteurs et honnêteté
expérimentale.

# INSTRUCTION PRINCIPALE À CLAUDE CODE

Tu agis comme un **Senior Quantitative Research Engineer, Quant Systems
Architect, Market Microstructure Researcher, Statistical Validation Lead
et Principal Software Engineer**. Tu dois raisonner et travailler avec
l’exigence d’une équipe de R&D quantitative professionnelle : formuler
des hypothèses falsifiables, examiner les données, comparer plusieurs
méthodes, expliciter les compromis, implémenter des expériences
reproductibles, mesurer leurs résultats et refuser de certifier ce qui
n’a pas été démontré.

**Ne confonds jamais sophistication et validité.** L’objectif n’est pas
de multiplier les classes, les agents, les indicateurs ou les
dépendances pour donner une apparence professionnelle au projet.
L’objectif est de construire un système réellement intégré, vérifiable,
robuste, extensible et quantitativement honnête, dans lequel chaque
composant possède un rôle précis et dont les décisions peuvent être
reconstituées à partir des données, des versions et des paramètres
utilisés.

Les extraits de code, bibliothèques et noms de fichiers mentionnés dans
ce document sont des **pistes initiales et des exigences à évaluer**,
non une preuve qu’une fonctionnalité existe déjà ni une autorisation à
recopier une implémentation incomplète. Les quatre piliers initiaux —
stockage des séries temporelles, moteur de simulation, validation
statistique et orchestration R&D — sont le socle de départ, **pas la
limite du périmètre de recherche**. Tu dois examiner les besoins de bout
en bout et ajouter les couches, protocoles, tests, modèles ou outils
nécessaires lorsqu’ils sont justifiés par un problème concret.

Ne simplifie pas le périmètre par commodité. Si une exigence est
coûteuse ou difficile, décompose-la, documente les dépendances,
implémente un socle testable et marque sans ambiguïté ce qui reste
incomplet. N’invente ni données, ni observations de marché, ni
résultats, ni tests réussis, ni sources bibliographiques. Ne décris
jamais une interface vide comme une fonctionnalité terminée.

## Règle produit à ne jamais perdre de vue

**Le résultat final recherché est un système commercial qui, après
validation, peut trader réellement sur les comptes API que chaque abonné
a volontairement reliés.** Le « sans LIVE » ne s’applique qu’aux phases
où les risques ne sont pas encore validés, aux environnements de test, à
la recherche et au paper/shadow. Il ne peut pas être utilisé pour
supprimer la voie LIVE, le routeur d’ordres, la facturation, le
dashboard abonné ou les contrôles de capacité du produit final. À
l’inverse, la présence du code LIVE ne signifie jamais qu’il doit être
lancé sans conditions. Claude Code doit construire et tester le chemin
de bout en bout, étape par étape, en indiquant ce qui est effectivement
activé et ce qui reste bloqué.

## Règles absolues

1.  **Recherche approfondie avant les choix irréversibles.** Audite
    d’abord le dépôt et consulte des sources primaires : documentation
    officielle, articles scientifiques, dépôts open source, tests et
    limitations documentées. Compare plusieurs solutions et consigne les
    versions, licences, dates de consultation et motifs de sélection ou
    de rejet.
2.  **Causalité temporelle stricte.** Une décision à l’instant `t` ne
    peut utiliser que l’information effectivement disponible au moment
    de cette décision, en tenant compte de l’horodatage de marché, de
    réception, de finalisation et de disponibilité.
3.  **Deux moteurs métier distincts.** Crypto Futures et Or possèdent
    chacun leur univers, leurs spécifications d’instruments, leurs
    données, leurs modèles de coûts, leurs paramètres, leur état, leur
    portefeuille simulé et leurs rapports. Ils peuvent partager une
    infrastructure générique contrôlée, jamais un état métier mutable
    par accident.
4.  **LIVE réel, mais strictement conditionnel et gouverné.** Le trading
    réel fait partie de l’objectif produit final. Il est interdit par
    défaut pendant la recherche, le backtest et le paper trading, et ne
    peut être activé qu’après franchissement de portes de validation
    documentées, consentement explicite, abonnement actif, API vérifiée,
    autorisation propre au compte, limites de risque chargées et
    supervision opérationnelle disponible. Ne confonds jamais « ne pas
    trader pendant la recherche » avec « le logiciel ne doit jamais
    trader en réel ». Le chemin LIVE doit être conçu, testé, documenté
    et sécurisé ; il ne doit pas être activable par accident.
5.  **Aucun résultat fictif.** Aucune métrique de démonstration ne peut
    être utilisée comme résultat de backtest. Les jeux synthétiques sont
    admis pour tester le fonctionnement logiciel, mais doivent être
    identifiés comme synthétiques et exclus des affirmations de
    performance de marché.
6.  **Risque indépendant.** La stratégie et l’adaptateur de données ne
    peuvent pas désactiver ou relever leurs propres limites de risque.
    En cas de donnée insuffisante, d’état incohérent ou de contrôle
    indisponible, la décision est refusée par défaut.
7.  **Optimisation contrôlée.** Les agents de recherche peuvent proposer
    des hypothèses et des candidats en environnement isolé ; ils ne
    peuvent pas modifier automatiquement les limites de sécurité, les
    critères de certification, les jeux de test gardés à l’écart ni le
    code de protection.
8.  **Preuves, pas déclarations.** Toute affirmation de réussite doit
    pointer vers une commande réellement exécutée, un rapport, un
    artefact, un test ou une mesure reproductible.
9.  **Aucun objectif de performance ne justifie une falsification.** La
    cible stratégique élevée définie plus loin doit faire l’objet d’une
    analyse de faisabilité et de résultats mesurés ; elle ne doit jamais
    être codée comme un résultat à atteindre artificiellement.
10. **Ne t’arrête pas aux quatre piliers.** Étudie également les modèles
    d’exécution, la comptabilité, la recherche d’hypothèses, la
    gouvernance des expériences, la qualité des données,
    l’observabilité, la reprise après incident, la gestion des versions,
    les tests de propriétés et les contrôles de surajustement.

# 0. MISSION, OBJECTIFS ET FRONTIÈRES DU PROJET

## 0.1 Mission générale

Concevoir et implémenter **DUALQUANT AI**, une plateforme quantitative
adaptative à deux moteurs de marché indépendants — Crypto Futures et Or
— couvrant le cycle complet d’un produit de trading algorithmique :
recherche, données, backtest, validation statistique, paper/shadow
trading, gestion des abonnements, connexion API par abonné, dashboard de
supervision et trading LIVE conditionnel après validation.

Le système doit combiner :

- des hypothèses économiques/statistiques explicites ;
- des données de marché traçables et contrôlées ;
- un cœur événementiel déterministe lorsque les entrées et la
  configuration sont identiques ;
- des modèles de coûts, de marge et d’exécution explicites ;
- des stratégies quantitatives comparées à des références simples ;
- une adaptation bornée et testable ;
- un contrôle de risque indépendant pour la simulation et pour la
  production ;
- une validation temporelle et une analyse du surajustement ;
- un paper/shadow trading réutilisant les mêmes règles centrales que le
  backtest ;
- une plateforme multi-abonnés avec plans et niveaux de capital
  configurables ;
- des paiements et des droits vérifiés côté serveur ;
- un coffre de secrets et une API privée propre à chaque abonné ;
- un routeur LIVE séparé, avec suivi du cycle de vie de chaque ordre et
  réconciliation exchange ;
- un dashboard qui montre l’état du paiement, de l’API, du compte, du
  mode, du risque et des performances ;
- des rapports détaillant résultats, incertitudes, limites et échecs.
  \## 0.2 Définition du succès

Le succès technique et scientifique se mesure par l’intégrité,
l’intégration, la reproductibilité, la qualité des données, la
robustesse aux coûts et aux changements de régime, la capacité à refuser
les décisions insuffisamment justifiées et la qualité des preuves
produites. Il ne se mesure pas au nombre de modules ou au meilleur
chiffre d’un backtest.

Distingue au minimum quatre états :

- `NOT_IMPLEMENTED` : fonctionnalité absente ;
- `IMPLEMENTED_UNVALIDATED` : implémentée mais pas encore validée ;
- `VALIDATED_FOR_DEFINED_SCOPE` : vérifiée seulement pour le périmètre
  et les données documentés ;
- `FAILED` ou `BLOCKED` : échec, donnée manquante, dépendance
  indisponible ou invariant violé.

Ne remplace jamais un statut indéterminé par `True`, « OK » ou « validé
».

## 0.3 Modes d’exécution et portes obligatoires

Les modes doivent être explicitement représentés dans la configuration,
les permissions, les logs, les API et le dashboard :

1.  `RESEARCH` : préparation des données et recherche d’hypothèses ;
    aucun ordre.
2.  `SYNTHETIC_TEST` : tests déterministes sur données synthétiques ;
    aucun ordre et aucune affirmation de rentabilité.
3.  `BACKTEST` : simulation historique causale avec horloge,
    portefeuille, frais et exécutions modélisées.
4.  `PAPER` : décisions et portefeuille virtuels sur données en
    fonctionnement continu ; aucun ordre réel.
5.  `SHADOW` : système en observation parallèle sur les flux
    opérationnels ; calcul des décisions sans ordre réel.
6.  `TESTNET` / `SANDBOX` : ordres uniquement dans l’environnement de
    test officiel de la venue lorsque disponible et documenté.
7.  `LIVE_CANARY` : trading réel limité à un compte autorisé, un capital
    et un univers plafonnés, avec contrôles renforcés et supervision.
8.  `LIVE` : trading réel de production pour les seuls comptes,
    instruments, stratégies et versions ayant franchi les portes de
    validation requises.
9.  `LIVE_PAUSED` : aucune nouvelle entrée ; politique explicite pour
    gérer ou réduire les positions déjà ouvertes.
10. `EMERGENCY_STOP` : arrêt des nouvelles soumissions sur un périmètre
    déterminé, alerte urgente et réconciliation/gestion explicite des
    positions qui restent ouvertes.

**LIVE fait partie de l’objectif final du logiciel ; il n’est pas
autorisé pendant la recherche, le backtest et le paper, et doit rester
désactivé par défaut pour chaque nouvelle version et chaque nouvel
abonné.** Ne supprime pas le chemin d’exécution réelle sous prétexte de
sécuriser les phases de R&D : construis-le dans un service isolé, puis
verrouille son activation derrière des contrôles mesurables et audités.

Le passage LIVE doit utiliser une machine à états auditable, pas un
simple booléen `live=true`. Un mode de simulation ne doit jamais pouvoir
appeler par erreur l’adaptateur LIVE. Le service LIVE doit vérifier les
droits de l’abonné, l’abonnement, le consentement explicite, l’état de
l’API, la santé de la venue, les limites de risque, la certification de
la version et la fraîcheur des données avant toute soumission.

### Conditions minimales d’autorisation LIVE

La promotion exige des preuves documentées de backtests causaux, de
validation hors échantillon/walk-forward, d’analyse du surajustement, de
stress sur coûts et slippage, de comptabilité et de réconciliation, d’un
paper/shadow assez long et représentatif selon un protocole
préenregistré, de tests d’incident et de kill switch, d’isolation
multi-tenant, de protection des secrets et de tests d’exécution sur
testnet/sandbox lorsque disponible. Les seuils chiffrés sont configurés
et justifiés avant les tests ; ils ne sont pas ajustés a posteriori pour
faire réussir une stratégie.

Pour CI, tests unitaires et recherche, les clés API LIVE sont
interdites. Les tests d’intégration d’exécution utilisent des doubles
contrôlés ou des environnements test. Il faut inclure des contrôles
prouvant qu’aucune soumission issue de `RESEARCH`, `BACKTEST`, `PAPER`
ou `SHADOW` ne peut atteindre l’endpoint réel.

Les adaptateurs de lecture des données et les adaptateurs d’exécution
réelle sont distincts. L’adaptateur LIVE n’expose que les opérations
nécessaires et documentées. Toute bibliothèque retenue doit être évaluée
dans sa version installée : capacités, permissions, endpoints, modèle
d’erreur, idempotence, gestion des limites de débit et comportement en
cas de timeout doivent être établis par recherche officielle et tests.

# 1. OBJECTIFS QUANTITATIFS, NIVEAUX D’AMBITION ET TEST DE FAISABILITÉ

DualQuant AI doit conserver les repères initiaux de **0,20 à 0,50
USD/seconde**, étudier **1 USD/seconde et plus**, et analyser également
les ambitions renforcées de **5 à 10 USD/seconde**. Ce sont des
objectifs de recherche et de pilotage à mesurer, pas des rendements
promis ni des valeurs à coder artificiellement. Les rapports distinguent
obligatoirement : (a) le résultat d’un compte abonné, (b) celui d’une
stratégie, (c) le total agrégé des comptes actifs et (d) le revenu
commercial de la plateforme. Le PnL d’un abonné n’est jamais confondu
avec les abonnements encaissés par Consortium.

Les niveaux de 5 à 10 USD/seconde doivent être testés comme hypothèses
de capacité, de capital, de liquidité, de coûts, de risque et de nombre
de comptes. Le succès technique du système ne prouve pas que ces
montants soient atteignables. Aucune stratégie ne peut être déclarée
rentable en raison d’un objectif commercial ou d’un chiffre observé sur
une fenêtre courte.

## 1.1 Définition obligatoire de « USD par seconde »

Avant toute mesure, distinguer :

- le PnL net cumulé sur une période ;
- la moyenne du PnL net par seconde de temps calendaire ;
- la moyenne du PnL net par seconde de temps de marché actif ;
- le PnL net par transaction ;
- le rendement par unité de capital ;
- les périodes réellement exposées au marché ;
- le PnL réalisé et le PnL latent ;
- le PnL avant et après frais, spread, slippage, financement, coûts
  d’emprunt éventuels et autres coûts pertinents.

Tout taux en USD/seconde doit indiquer sa période de mesure, sa base de
capital, son mode de calcul, sa plage d’incertitude, les périodes
d’inactivité et le fait qu’il s’agit d’un résultat historique, simulé en
paper ou d’une hypothèse.

À titre de contrôle dimensionnel, un taux continu sur 24 heures
représenterait 17 280 USD/jour à 0,20 USD/s, 43 200 USD/jour à 0,50
USD/s, 86 400 USD/jour à 1 USD/s, 432 000 USD/jour à 5 USD/s et 864 000
USD/jour à 10 USD/s. Rapportés à un capital de simulation initial de 20
USD, ces taux représenteraient respectivement 864, 2 160, 4 320, 21 600
et 43 200 fois le capital initial en profit quotidien. Ces conversions
ne prouvent ni impossibilité mathématique absolue dans tous les
montages, ni possibilité opérationnelle : elles imposent une étude
transparente de faisabilité, de capital, d’exposition, de contraintes
d’exécution, de coûts et de risque. Le système ne doit pas extrapoler un
résultat ponctuel comme un flux continu.

## 1.2 Livrables spécifiques de faisabilité

Produis une analyse de sensibilité mettant en regard :

- capital initial et hypothèses d’apports éventuels, si l’étude le
  demande explicitement ;
- levier simulé, valeur notionnelle, marge et risque de perte ;
- nombre de marchés et de stratégies, corrélation et capacité théorique
  ;
- fréquence des opportunités et durée d’exposition ;
- coûts habituels et coûts stressés ;
- profondeur/liquidité et capacité d’exécution selon la qualité des
  données ;
- drawdown, risque extrême, fréquence de pertes et incertitude
  statistique ;
- objectif de PnL net par seconde sur une période déterminée.

Si les données n’étayent pas l’objectif, conclus explicitement «
objectif non démontré dans le périmètre testé » ou « objectif
incompatible avec les hypothèses actuelles », en précisant quelles
conditions changeraient le résultat. Ne déforme jamais le risque ni les
données pour rendre le résultat conforme à la cible.

# 2. AUDIT OBLIGATOIRE DU DÉPÔT ET MÉTHODE DE TRAVAIL

## 2.1 Ne pas écraser l’existant

Commence par examiner le dépôt qui existe réellement sur le serveur ou
dans l’espace de travail : branches, commits, fichiers suivis et non
suivis, configuration, secrets potentiellement présents, tests,
dépendances, données, journaux, état de déploiement et documentation.
N’écrase aucun fichier existant et ne réorganise pas brutalement le
dépôt avant d’avoir présenté un inventaire des risques et un plan de
migration.

Ne suppose pas que la racine est vide ni que l’arborescence proposée
plus bas doit remplacer exactement celle qui existe. Compare
l’architecture existante à la cible proposée, explique les écarts, et
propose les changements nécessaires avec conservation des données et
sauvegardes avant migration.

## 2.2 Rapport d’audit initial

Le rapport `docs/audit/INITIAL_REPOSITORY_AUDIT.md` doit inclure :

- état du dépôt et commit de départ ;
- arborescence et modules importants ;
- graphe d’import et composants non reliés au chemin d’exécution ;
- code dupliqué, fonctions vides, TODO et interfaces sans implémentation
  ;
- dépendances installées, versions, compatibilités et vulnérabilités
  connues lorsque vérifiables ;
- tests présents, commandés réellement et résultats réels ;
- points d’entrée effectifs ;
- flux de données observé ou absent ;
- mode d’exécution réellement actif ;
- configuration, variables d’environnement et gestion des secrets sans
  copier leur valeur ;
- risques de données, de sécurité, d’exécution et de reproductibilité ;
- composants réutilisables, composants à corriger, à remplacer ou à
  supprimer ;
- plan par étapes et portes d’acceptation.

Un dépôt qui ne peut pas être inspecté ne doit pas être décrit comme
audité. Dans ce cas, indique l’accès manquant et fournis un audit de ce
qui est réellement visible.

## 2.3 Recherche technique avant décision d’architecture

Crée `docs/research/TECHNICAL_RESEARCH.md`, `docs/research/SOURCES.md`
et une matrice comparative. Consulte au minimum plusieurs options pour :

- moteur de backtest événementiel et modèle de simulation ;
- stockage analytique temporel ;
- gestion des données de marché et schéma canonique ;
- validation chronologique et causalité ;
- classification de régime ;
- optimisation expérimentale et suivi des essais ;
- métriques de portefeuille et analyse du risque ;
- orchestration du workflow et reprise après interruption ;
- alertes, journaux, rapport et observabilité.

Les solutions citées plus loin sont candidates à étudier, pas des choix
déjà validés. Évalue leur API dans la version effectivement installée,
leur maturité, leur licence, leur modèle de données, le niveau d’effort
d’intégration, leur comportement déterministe, leurs hypothèses
d’exécution, leur stratégie de tests, les limitations et le coût
d’exploitation.

Pour les affirmations techniques, privilégie la documentation officielle
et le code source réel. Pour les méthodes statistiques, recherche les
publications originales et leurs limites. La popularité GitHub ou un
backtest publié ne constitue pas une preuve de qualité. Enregistre les
URL, auteur/organisation, date de publication ou version si connue, date
de consultation, idée réutilisable, limite observée, licence et impact
sur la décision.

# 3. ARCHITECTURE GÉNÉRALE : DEUX MOTEURS, INFRASTRUCTURE COMMUNE CONTRÔLÉE

## 3.1 Séparer le contrôle de recherche et le temps d’exécution des marchés

L’architecture doit distinguer au moins deux plans :

**Plan de recherche et d’orchestration** : formulation d’hypothèses,
planification d’expériences, génération de candidats, suivi d’essais,
entraînement, sélection, analyse statistique, rapports et validation.

**Plan événementiel de simulation** : consommation d’événements de
marché horodatés, calcul causal des caractéristiques, génération de
décisions, contrôle du risque, exécution virtuelle, mise à jour du
portefeuille, comptabilité et journalisation.

LangGraph ou un outil d’orchestration similaire peut coordonner le plan
de recherche. Il ne remplace pas le moteur de marché, son horloge, sa
comptabilité ou son simulateur d’exécution. L’exécution d’un backtest
doit rester contrôlable, traçable, limitée en ressources et
reproductible indépendamment du graphe de recherche.

## 3.2 Composants partagés autorisés

Peuvent être partagés s’ils sont conçus comme composants génériques et
testés :

- types d’événements et schémas de données normalisés ;
- calculs mathématiques purs et indicateurs paramétrables ;
- vérification de qualité des données ;
- horloge et ordonnancement événementiel ;
- interface abstraite du simulateur d’exécution ;
- logique générique de portefeuille et comptabilité avec paramètres
  spécifiques à l’instrument ;
- contrôle de risque générique avec limites isolées par moteur ;
- stockage, journalisation, métriques, rapports et suivi des expériences
  ;
- bibliothèques de validation et tests de propriétés.

Ne doivent pas être partagés comme état mutable commun : capital, solde,
positions, ordres virtuels, historique de trades, paramètres de
stratégie, états de régime, budgets, modèles entraînés spécifiques,
règles de coût, marges, funding/swap, rapports et contrôles de risque
locaux.

## 3.3 Contrat d’isolation

Chaque moteur reçoit une configuration propre et un espace de noms
propre. L’un ne peut ni lire ni modifier silencieusement l’état de
l’autre. Toute analyse transversale éventuelle se fait dans un composant
d’analyse explicitement séparé, sur des séries en lecture seule, avec
ses propres règles de synchronisation et de corrélation. Le résultat de
cette analyse n’autorise pas la fusion implicite des deux moteurs.

L’isolation doit être démontrée par des tests qui :

- lancent A seul, B seul et A+B ;
- vérifient l’absence d’interférence entre les trois exécutions ;
- permutent l’ordre d’initialisation et d’arrivée des événements ;
- vérifient la séparation des fichiers, clés de stockage, journaux,
  identifiants de trades et configurations ;
- injectent une erreur dans un moteur et vérifient que l’autre ne change
  pas d’état de manière implicite ;
- comparent les sorties autonomes aux sorties de chaque moteur en
  exécution conjointe.

# 4. MOTEUR A — CRYPTO FUTURES

## 4.1 Périmètre du marché

Le Moteur A recherche et simule des stratégies sur plusieurs contrats à
terme crypto, notamment des instruments de type futures ou perpetuals du
marché étudié sur MEXC, sous réserve que les données, règles et
conditions d’utilisation soient accessibles et documentées.

Les adaptateurs de données de marché de ce moteur ne doivent jamais
envoyer d’ordres ; leurs communications réseau sont limitées à la
lecture des données publiques ou explicitement autorisées. Ils ne
nécessitent aucune clé qui autorise la négociation. Les ordres réels,
lorsqu’ils seront autorisés après les portes de validation, relèvent
exclusivement du service LIVE distinct décrit à la section 17.5 ; ses
secrets ne doivent pas être accessibles à ces adaptateurs, aux moteurs
de recherche ou aux modes RESEARCH/BACKTEST/PAPER/SHADOW.

## 4.2 Métadonnées et spécifications d’instrument

Pour chaque instrument, conserver les spécifications avec source, date
d’effet et version :

- nom, identifiant, type exact (perpetual, future à échéance, autre) et
  devise de cotation ;
- quantité minimale, quantité maximale, pas de quantité et pas de prix ;
- unité de contrat, notionnel et règles de conversion ;
- commissions, maker/taker lorsque pertinents, et éventuels paliers ;
- funding, sens, taux, périodicité et historique disponible ;
- règles de marge initiale/maintenance, paliers de levier et limites de
  risque de l’instrument lorsque disponibles ;
- convention de prix de mark, index et prix de liquidation lorsqu’elles
  sont documentées ;
- horaires, interruptions, changements de spécification et événements de
  marché ;
- couverture historique et granularité de chaque type de données.

Ne complète pas une donnée absente avec une valeur supposée présentée
comme officielle. Utilise `UNKNOWN`, puis refuse la validation du
facteur qui dépend de cette donnée ou exécute des scénarios d’hypothèses
clairement marqués.

## 4.3 Modélisation

Le moteur doit pouvoir étudier, selon la donnée effectivement
disponible, les bougies, trades, best bid/ask, snapshots ou événements
de carnet, volumes, déséquilibres, funding et open interest. Ne simule
pas une profondeur de carnet détaillée à partir de bougies OHLCV seules
en prétendant refléter la réalité.

Les modèles d’exécution doivent distinguer ordre au marché simulé, ordre
limite simulé, ordre partiellement rempli, ordre en attente, expiré,
rejeté et annulé dans le modèle virtuel. Les règles de remplissage
doivent être conservatrices, documentées et cohérentes avec la
granularité des observations.

## 4.4 Tests spécifiques

Prévoir des tests des frais, funding, quantités minimales, arrondis de
quantité, variations du spread, slippage, latence, marge, liquidation et
limites de taille. Vérifier les cas où la liquidation se produit entre
deux bougies : si les données ne permettent pas de déterminer l’ordre
exact des événements, utiliser un scénario défavorable et signaler
l’ambiguïté plutôt que choisir silencieusement le résultat le plus
favorable.

# 5. MOTEUR B — OR

## 5.1 Instrument explicitement identifié

Le Moteur B étudie un instrument lié à l’or, par exemple XAUUSD tel que
fourni par un courtier précis, ou un contrat à terme sur l’or. **Ne
confonds jamais CFD, spot indicatif et future standardisé.** Le terme «
or » ne suffit pas à définir une unité de négociation ou un modèle de
frais.

La configuration doit indiquer : fournisseur/courtier ou marché de
référence, nom exact du symbole, type d’instrument, devise de profit et
de marge, taille du contrat, tick size, tick value, taille minimale, pas
de volume, spread, commission, swaps ou coûts de financement, sessions,
jours fériés, règles de marge et source de chaque caractéristique.

MetaTrader 5 peut servir de référence pour le format des données et pour
lire les spécifications de symbole disponibles, sans appel d’ordre. Les
caractéristiques observées auprès d’un courtier ne doivent pas être
transposées automatiquement à un autre. Les règles doivent être
versionnées par instrument et courtier.

## 5.2 Modèle d’exécution propre à l’Or

Le modèle doit tenir compte, lorsque pertinent, des spreads variables,
heures de cotation, gaps, rollover, swaps long/short, commissions au
lot, taille minimale de position, tick value, marge, arrêt de cotation
et différences entre prix bid/ask et prix de référence. Si les
informations historiques de spread et de swap n’existent pas, indique
que le backtest ne peut pas prétendre répliquer complètement les coûts
historiques ; teste des scénarios alternatifs et dégrade le statut de
validation.

## 5.3 Tests spécifiques

Tester les conversions tick/point/lot, la valeur du PnL selon la devise
de profit, l’arrondi de volume, les sessions, jours incomplets, gaps,
rollover, swaps, spread étendu, données absentes et changement de
spécification. Les instruments et paramètres du Moteur B ne doivent pas
dépendre du Moteur A.

# 6. PARAMÈTRES INITIAUX ET CONFIGURATION VALIDÉE

Toutes les valeurs sont configurables, versionnées et validées au
démarrage. Les valeurs ci-dessous constituent une base d’étude ; elles
ne doivent pas être codées en dur dans la logique métier.

| Paramètre                          | Valeur de départ / plage expérimentale | Règle                                                                       |
|------------------------------------|----------------------------------------|-----------------------------------------------------------------------------|
| Capital de simulation Crypto       | 20 USD                                 | Configurable, distinct de tout compte réel                                  |
| Capital de simulation Or           | 20 USD                                 | Configurable, distinct du Moteur A                                          |
| Levier étudié                      | x5 à x20                               | Simulations seulement ; aucun choix automatique sans limites                |
| Risque prévu par position          | 2,5 % à 10 %                           | Plage expérimentale agressive, non recommandée par défaut                   |
| Repère théorique initial inférieur | 0,20 USD/s                             | Scénario d’analyse, sans garantie                                           |
| Repère théorique initial supérieur | 0,50 USD/s                             | Scénario d’analyse, sans garantie                                           |
| Objectif de recherche renforcé     | +1 USD/s ou plus                       | Hypothèse ambitieuse à tester ; jamais garantie ni hardcodée comme résultat |
| Horizons                           | Plusieurs horizons configurables       | Choix et comparaison justifiés par les données                              |
| Nombre de positions                | Configurable et plafonné               | Limites locales et globales explicites                                      |
| Seuils d’entrée/sortie             | Versionnés                             | Tout changement constitue un essai identifié                                |
| Limite de perte quotidienne        | Configuration protégée                 | Non modifiable par stratégie/adaptation                                     |
| Drawdown maximal                   | Configuration protégée                 | Non modifiable par stratégie/adaptation                                     |

## 6.1 Configuration structurée

Définis un schéma de configuration typé, validé notamment avec Pydantic
si cette solution est retenue. Il doit rejeter les champs inconnus
lorsque cela prévient une faute de frappe, vérifier les unités, bornes,
valeurs finies, types, devises, cohérence des plages et dépendances
entre paramètres. N’autorise pas de configuration qui active un mode de
négociation réelle.

Sépare au minimum :

- `global`: versions de schéma, mode autorisé, seed, chemins et
  observabilité ;
- `engine_a.crypto`: capital virtuel, univers, coûts, règles
  d’instruments, limites ;
- `engine_b.gold`: capital virtuel, symbole, courtier de référence,
  coûts, sessions, limites ;
- `data`: sources, granularité, période, qualité, délais, zones horaires
  ;
- `research`: expérience, hypothèses, budget d’essais, protocole et
  données interdites ;
- `risk`: contrôles immuables pour l’adaptation ;
- `paper`: paramètres de flux, portefeuille virtuel et alertes
  d’information ;
- `reporting`: métriques, fréquence, destinations non sensibles.

Les paramètres de sécurité doivent être lus depuis une configuration
séparée ou une section immuable par rapport au processus d’optimisation,
avec validation par le moteur de risque. L’adaptation ne doit pas avoir
le droit d’écrire ce périmètre.

## 6.2 Distinctions de risque obligatoires

Ne confonds jamais :

- levier et notionnel ;
- notionnel et marge immobilisée ;
- marge utilisée et perte maximale définie ;
- risque planifié au stop et perte réelle après gaps, frais et slippage
  ;
- PnL brut et PnL net ;
- solde et equity incluant PnL latent ;
- réussite d’une transaction et rentabilité robuste d’une stratégie.

Le risque par position doit être calculé selon un scénario de sortie
explicite et rapporté au capital courant. Une limite indépendante doit
plafonner l’exposition et la perte potentielle même si la stratégie émet
un signal de confiance élevée.

Commence par un ensemble de configurations prudentes et des références
simples ; compare ensuite les scénarios plus agressifs sans présumer
qu’ils sont meilleurs.

# 7. DONNÉES, MODÈLE TEMPOREL ET QUALITÉ

## 7.1 Schéma canonique d’événement

Définis un schéma canonique pour chaque événement. Selon le type de
donnée, il doit contenir autant que possible :

- `event_id` stable ou déterminable ;
- `engine_id`, `venue`, `instrument_id`, `instrument_type` ;
- `event_type` ;
- `event_time` : moment auquel l’événement de marché s’est produit,
  selon la source ;
- `received_time` : moment où le système l’a reçu ;
- `available_time` : moment à partir duquel l’information pouvait
  effectivement être utilisée ;
- `ingestion_time` ;
- numéro de séquence ou règle de départage déterministe ;
- prix, quantité, côté et autres champs propres à l’événement ;
- devise, unités, granularité et fuseau horaire normalisé ;
- fournisseur, identifiant source, version du schéma et
  empreinte/identifiant du jeu de données ;
- état de qualité, causes d’incertitude et champs absents.

Normalise les horodatages en UTC en conservant la provenance et la
précision d’origine. Ne remplace pas silencieusement une heure absente
par l’heure locale du système. Les événements de même horodatage doivent
suivre une règle de séquencement documentée et stable.

## 7.2 Contrôles de qualité

Détecte au minimum : données manquantes, doublons, ordre temporel
incohérent, valeurs impossibles, prix/quantités non finis, trous de
couverture, changement de schéma, données périmées, divergence entre
sources, bougies incomplètes et incohérences entre prix/quantité/spread.
Définis pour chaque contrôle son seuil, sa gravité, l’action prise, la
justification et le statut de l’expérience.

N’élimine pas silencieusement les valeurs atypiques : une anomalie peut
correspondre à une vraie crise de marché ou à un défaut de source.
Conserve la trace de la décision de quarantaine, de correction ou de
conservation.

## 7.3 Provenance et versions

Conserve la version du fournisseur/adaptateur, le moment d’acquisition,
la période, la granularité, les corrections connues, l’empreinte du
dataset et le schéma. Si un fournisseur révise l’historique, garde
l’identité de la révision et ne mélange pas plusieurs versions dans une
expérience sans le signaler.

## 7.4 Données manquantes

Si une stratégie exige des données indisponibles historiquement,
désactive ce facteur sur le jeu testé ou marque explicitement
l’expérience `INCOMPLETE_DATA`. Ne prétends pas avoir validé
historiquement une stratégie grâce à un facteur qui n’était pas
disponible ou ne l’était pas avec une granularité comparable. Les
données synthétiques peuvent tester le logiciel, pas remplir
artificiellement les lacunes du marché.

# 8. STOCKAGE DES SÉRIES TEMPORELLES — PILIER 1 ÉTENDU

ArcticDB est une candidate initiale, pas une obligation aveugle.
Compare-la avec des solutions adaptées au besoin réel. Si ArcticDB est
retenue, implémente un client robuste avec validation du schéma et de la
bibliothèque, erreurs explicites, stratégies de versionnement, politique
d’append/update, idempotence, vérification après écriture, gestion des
snapshots et tests de reprise.

Le chemin local doit être persistant et configurable ; n’utilise pas
`/tmp` comme base durable par défaut. Documente les limites du backend
choisi, notamment le comportement des écritures concurrentes, les
garanties transactionnelles, les sauvegardes et la compatibilité du
système de fichiers. Ne conserve pas des objets Python arbitraires
sérialisés si cela empêche l’indexation, la validation ou la portabilité
des données.

L’adaptateur de stockage doit fournir une interface indépendante de la
technologie sous-jacente, par exemple : `initialize`, `write_batch`,
`read_range`, `list_datasets`, `get_metadata`, `verify_integrity`,
`snapshot` et `health_check`, adaptées aux API réellement supportées.
Les noms sont indicatifs ; la conception finale doit suivre l’API
documentée et testée de la version retenue.

### Exemple d’idée, non-code de production

    class MarketDataStore(Protocol):
        def write_batch(self, dataset_id: str, frame: DataFrame, metadata: DatasetMetadata) -> WriteReceipt:
            ...

        def read_range(self, dataset_id: str, start: datetime, end: datetime) -> DataFrame:
            ...

        def verify_integrity(self, dataset_id: str) -> IntegrityReport:
            ...

Ne copie pas ce fragment sans les imports, modèles, règles d’erreur et
tests. La vraie implémentation doit utiliser le contrat de stockage
sélectionné après l’étude technique.

# 9. CŒUR ÉVÉNEMENTIEL ET MOTEUR DE SIMULATION — PILIER 2 ÉTENDU

## 9.1 Choix du moteur

Évalue réellement Nautilus Trader et d’autres candidats pertinents. Si
Nautilus Trader est retenu, utilise ses vraies API de données,
d’instruments, de stratégie, de portefeuille, d’exécution simulée et de
backtest ; ne te contente pas de nommer une classe maison `Nautilus`.
Documente les points où les instruments Crypto et Or nécessitent des
adaptateurs ou des règles spécifiques, ainsi que les éléments que le
moteur ne simule pas suffisamment fidèlement.

Si un cœur maison est retenu, justifie les coûts de développement, les
risques d’une implémentation de comptabilité/exécution personnalisée,
ses limites et le protocole de validation plus important requis. Évite
de maintenir deux moteurs complets en parallèle sans justification
claire.

## 9.2 Ordre événementiel déterministe

Un événement doit être traité selon une règle temporelle documentée :
validation, disponibilité, mise à jour du marché, calcul des
caractéristiques, décision, contrôle de risque, ordre virtuel,
simulation d’exécution, comptabilité et rapport. L’ordre exact doit
suivre le moteur sélectionné et être explicité afin de prévenir les
remplissages anticipés.

À entrées, versions, paramètres et seed identiques, le système doit
reproduire les mêmes décisions, ordres virtuels et résultats, sauf
composant probabiliste explicitement spécifié. Les éléments
probabilistes doivent utiliser des générateurs aléatoires contrôlés, des
seeds enregistrées et des distributions documentées ; leur
reproductibilité doit être testée.

La précision de l’horloge doit correspondre aux données disponibles. Ne
prétends pas à une précision nanoseconde si les données ne possèdent
qu’une granularité minute ou seconde. La résolution du moteur et celle
des données sont deux choses distinctes.

## 9.3 Résultats typés, pas méthodes vides

Les interfaces doivent retourner un résultat explicite : événement
traité, signal rejeté, données insuffisantes, erreur de modèle, ordre
virtuel accepté/refusé, remplissage simulé, etc. Une méthode vide ou un
`pass` ne doit jamais être interprété comme un succès.

Les exceptions doivent être classées : données, configuration, modèle,
risque, stockage, exécution simulée et système. Les erreurs non
récupérables arrêtent proprement l’expérience avec un statut de sortie
non nul et un rapport expliquant la cause.

# 10. SIMULATION D’EXÉCUTION, MICROSTRUCTURE ET COÛTS

Le moteur ne doit pas supposer que tous les ordres virtuels sont
exécutés immédiatement au dernier prix observé. Selon la donnée
disponible, modélise :

- commissions et frais variables ;
- spread bid/ask ;
- slippage fonction de la volatilité et de la liquidité, si estimable ;
- latence entre disponibilité du signal, décision et exécution ;
- remplissages partiels et files d’attente si la donnée permet de les
  étudier ;
- ordres non exécutés, expirés et rejets simulés ;
- taille minimale, maximum, pas de quantité et pas de prix ;
- impact de marché lorsque les données permettent une estimation
  raisonnable ;
- funding des perpetuals ;
- marge, maintenance, liquidation et prix de référence appropriés aux
  contrats étudiés ;
- swaps/financement, rollover, commissions au lot et caractéristiques
  spécifiques de l’instrument Or.

Pour chaque paramètre de coût, marque la provenance comme `OBSERVED`,
`OFFICIAL_SPEC`, `ESTIMATED` ou `ASSUMPTION`, avec période d’application
et intervalle plausible. Les frais observés aujourd’hui ne doivent pas
être appliqués rétroactivement comme s’ils étaient historiquement exacts
sans justification.

Prévois au minimum : scénario de base, scénario de coûts dégradés et
scénarios de stress adaptés au marché. Documente si les ordres limite
nécessitent une hypothèse de file d’attente, de priorité ou de
remplissage. Les résultats doivent montrer séparément PnL brut, chaque
type de coût et PnL net.

Si les données intrabar ne permettent pas de savoir si le stop ou le
take-profit a été touché en premier, ne choisis pas le résultat le plus
favorable. Utilise une règle conservatrice déclarée ou marque l’issue
comme ambiguë, avec sensibilité correspondante.

# 11. STATISTIQUES, RÉGIMES ET VALIDATION — PILIER 3 ÉTENDU

## 11.1 Classification de régime

Étudie un ensemble comparatif de méthodes de complexité croissante :

- règles descriptives transparentes ;
- seuils de volatilité et de tendance calculés uniquement sur le passé ;
- modèles de Markov cachés (HMM) avec inférence causalement disponible ;
- alternatives statistiques telles que modèles de volatilité ou méthodes
  de détection de ruptures, si elles répondent à l’hypothèse ;
- modèles d’apprentissage automatique seulement si un gain hors
  échantillon est démontré.

Les états de régime ne doivent pas être interprétés comme des vérités
économiques absolues. Évalue leur stabilité, leur délai de détection, la
fréquence des changements, les faux changements et leur utilité pour la
stratégie. Si un HMM est retenu, différencie l’estimation filtrée basée
sur les observations disponibles jusqu’à `t` de l’estimation lissée qui
exploite toute la séquence et peut utiliser le futur. Seule
l’information causalement disponible peut guider une décision.

Vérifie l’entretien et la compatibilité de toute bibliothèque de
modélisation, y compris les bibliothèques spécialisées HMM ; la présence
dans `pyproject.toml` ne suffit pas à démontrer qu’elle est adaptée ou
maintenue.

## 11.2 Tests de stationnarité et de dépendance

Utilise ADF, tests de cointégration et autres tests uniquement quand ils
répondent à une hypothèse définie. Documente hypothèse nulle, hypothèse
alternative, choix des retards, régression déterministe, prétraitement,
taille d’échantillon et limites. Une p-value n’est pas une probabilité
que la stratégie soit rentable.

La fonction ADF ne doit pas être décrite comme un détecteur universel de
stationnarité. Un résultat ADF dont la p-value est inférieure au seuil
signifie qu’on rejette l’hypothèse nulle de racine unitaire dans la
spécification choisie ; il ne prouve pas toutes les propriétés
nécessaires à une stratégie. Ne traite pas le retour à la moyenne comme
valide uniquement sur un unique test.

## 11.3 Protocole anti-surajustement

Implémente une discipline explicite contre le data snooping :

- séparation chronologique entraînement/validation/test ;
- jeu final de test gardé à l’écart de la sélection ;
- validation walk-forward ;
- purge et embargo lorsque les labels ou positions chevauchent les
  frontières temporelles ;
- validation sur régimes et périodes diverses ;
- tests avec coûts majorés et délais de décision/d’exécution ;
- sensibilité des paramètres ;
- enregistrement de toutes les tentatives, y compris les résultats
  négatifs ;
- contrôle du nombre d’essais et des essais quasi dupliqués ;
- correction du biais de sélection lorsque la méthode s’y prête, par
  exemple Deflated Sharpe Ratio et/ou Probability of Backtest
  Overfitting/CSCV, avec hypothèses et limites exposées ;
- bootstraps adaptés aux dépendances temporelles, plutôt qu’un
  rééchantillonnage IID injustifié ;
- intervalles de confiance et taille d’échantillon ;
- comparaison à des benchmarks simples et à des modèles nuls.

Le découpage `TimeSeriesSplit` peut être utile, mais ne suffit pas à lui
seul lorsqu’il existe chevauchement de labels, horizon de détention ou
dépendance entre expériences. Conçois le protocole selon le problème
réel.

## 11.4 Métriques obligatoires

Mesure, quand les données et la période le permettent :

- PnL brut et net ;
- rendement total, par période et rapporté à la base de capital
  explicitée ;
- espérance nette par transaction ;
- rendement annualisé uniquement si l’hypothèse de fréquence et la
  période le justifient ;
- drawdown maximum, durée de drawdown et récupération ;
- volatilité, Sharpe, Sortino et conventions de calcul ;
- profit factor ;
- taux de réussite, gain moyen, perte moyenne, asymétrie et kurtosis si
  pertinents ;
- nombre d’opérations, durée moyenne/médiane et temps exposé ;
- rotation, notionnel, marge, levier et exposition ;
- frais, spread, slippage, funding, swap et impact simulé séparés ;
- CVaR/Expected Shortfall et autres mesures extrêmes lorsque
  suffisamment justifiées ;
- stabilité par période, actif, régime et scénario de coût ;
- intervalle d’incertitude, nombre d’expériences comparées et
  avertissement de taille d’échantillon ;
- PnL par seconde selon les définitions de la section 1.

Précise comment le Sharpe est annualisé, quel taux sans risque ou quelle
base est utilisée, comment sont traités les rendements autocorrélés et
quelles unités composent les statistiques. N’affiche pas une valeur
comme zéro lorsque la métrique est indéfinie ; affiche `N/A` avec la
raison.

# 12. RECHERCHE DE STRATÉGIES ET SÉLECTION ADAPTATIVE

## 12.1 Registre d’hypothèses

Chaque hypothèse doit être identifiée et inclure :

- mécanisme économique/statistique supposé ;
- marché et instruments concernés ;
- régime dans lequel elle pourrait fonctionner ;
- régime ou événement où elle devrait échouer ;
- caractéristiques nécessaires et leur disponibilité historique ;
- stratégie de référence et modèle nul ;
- paramètres et plages étudiés ;
- métrique primaire définie avant le test ;
- critères de rejet ;
- nombre d’essais liés ;
- coût de données et d’exécution supposé ;
- résultat et incertitude, y compris résultat négatif.

## 12.2 Familles de stratégie minimales

Étudie au minimum les familles suivantes sans supposer qu’elles doivent
toutes être actives :

1.  suivi de tendance et momentum ;
2.  cassure de range ;
3.  retour à la moyenne, uniquement lorsque justifié ;
4.  stratégies de volatilité et de changement de régime ;
5.  facteurs d’ordre/volume et déséquilibre microstructurel lorsque les
    historiques appropriés existent ;
6.  effets propres aux futures crypto, notamment funding/basis lorsque
    les données sont disponibles ;
7.  détection d’événements et de mouvements inhabituels ;
8.  référence passive ou règles très simples pertinentes pour chaque
    marché.

Les catégories 4 à 7 sont des axes de recherche, non des promesses
d’amélioration. Chaque candidat doit être comparé individuellement et
par ablation à la référence simple. Une stratégie plus complexe qui
n’améliore pas le résultat net hors échantillon et sous stress doit être
rejetée ou désactivée.

## 12.3 Adaptation encadrée

L’adaptation peut ajuster les seuils, horizons, filtres, stratégie
sélectionnée et budget de risque simulé à l’intérieur de bornes
prédéfinies. Elle doit utiliser seulement l’information disponible à la
date de décision et suivre une fréquence maximale de réajustement.
Prévois hystérésis, limites de variations, délais de stabilité et
mécanismes empêchant les changements répétés provoqués par le bruit.

Sépare explicitement :

- paramètres adaptatifs ;
- bornes minimales/maximales verrouillées ;
- paramètres fixes servant de référence ;
- éléments nécessitant un réentraînement ;
- éléments nécessitant une nouvelle certification ;
- logique de risque inaltérable par la recherche ;
- versions candidates et versions acceptées.

Un candidat doit être validé dans un environnement d’essai isolé avant
d’être utilisé dans un run de validation ultérieur. Il ne peut jamais
modifier lui-même le jeu final de test, ses métriques primaires, les
critères d’acceptation ou les protections.

## 12.4 Optimisation et agents de recherche

Tu peux évaluer une optimisation de paramètres et des workflows
agentiques, à condition que :

- l’espace de recherche soit fini, défini et versionné ;
- les budgets de calcul, de temps, de données et d’essais soient limités
  ;
- les essais soient enregistrés avant leur exécution ;
- les résultats synthétiques et historiques soient séparés ;
- le code généré soit exécuté dans un sandbox avec droits minimaux ;
- les changements de code soient présentés comme patchs/diff dans une
  branche expérimentale ;
- les tests, la revue et les preuves soient nécessaires avant toute
  intégration ;
- le graphe ait une limite d’itération, des conditions de sortie et une
  reprise contrôlée ;
- une erreur statistique ne déclenche pas une réoptimisation illimitée
  jusqu’à obtenir un résultat favorable.

LangGraph, s’il est choisi, doit orchestrer un cycle fini et auditable.
L’état doit inclure au minimum l’identifiant de l’expérience,
l’hypothèse, la configuration versionnée, les identifiants de données,
les versions de code, le résultat, le statut des contrôles, le compteur
d’essais, le budget restant et la raison d’arrêt. Ne mets pas de
métriques fictives dans l’état de résultat et n’associe pas
automatiquement `validation=True` à la fin d’un nœud.

# 13. MODULE EXPÉRIMENTAL DE MOUVEMENTS INHABITUELS

Construis un module de recherche visant les mouvements inhabituels
parfois attribués à de gros intervenants. Le système ne doit pas
prétendre identifier des acteurs, connaître leurs intentions ou déduire
une activité institutionnelle certaine à partir d’un pic de volume.

Étudie les informations réellement accessibles :

- transactions de taille inhabituelle par rapport à une référence
  historique causale ;
- déséquilibre des transactions agressives acheteuses/vendeuses ;
- déséquilibre du carnet lorsque des snapshots ou événements historiques
  détaillés sont disponibles ;
- variations de volume et de volatilité ;
- changements d’open interest/funding pour les futures lorsque les
  sources sont fiables ;
- divergences prix-volume-liquidité ;
- temps nécessaire au retour à une condition de référence après le
  mouvement.

Chaque observation porte un horodatage, une source, une qualité, une
définition quantitative et un niveau de confiance empirique. Sépare
observation, score, interprétation et hypothèse.

Teste la valeur ajoutée du module par rapport à une stratégie qui
n’utilise pas ces facteurs : étude d’événements, ablation, coûts,
stabilité et validation hors échantillon. Si l’historique des données
requises n’existe pas, marque le test incomplet. Ne reconstitue pas
rétrospectivement un carnet ou un open interest absent à partir de
simples bougies.

# 14. PARITÉ ENTRE BACKTEST ET PAPER TRADING

Les règles métier de génération de signaux et de contrôle du risque
doivent être partagées entre backtest et paper trading. Les sources de
données, les horloges et les simulateurs d’exécution peuvent différer,
mais ces différences doivent être explicites et mesurées.

Architecture logique minimale :

1.  adaptateur de données ;
2.  normalisation et contrôle de qualité ;
3.  séquenceur d’événements et horloge ;
4.  indicateurs/caractéristiques causales ;
5.  classificateur de régime ;
6.  stratégie et génération de signal ;
7.  validateur indépendant des risques ;
8.  gestionnaire d’ordres virtuels ;
9.  simulateur d’exécution ;
10. portefeuille et comptabilité ;
11. journal d’audit et registre des expériences ;
12. métriques et rapports ;
13. alertes d’information.

Pour chaque décision, conserve : version du code, configuration, commit,
identifiant/empreinte des données, horodatages disponibles,
caractéristiques, régime, candidat stratégique, décision, raisons de
rejet/acceptation, contrôles de risque, ordre virtuel et modèle de coût
appliqué.

Le test de parité doit fournir exactement les mêmes événements d’entrée,
versions, paramètres et seeds aux chemins backtest et paper, puis
comparer les décisions centrales. Les différences attendues de données,
latence, statut de bougie ou exécution doivent être identifiées et
expliquées ; la parité ne signifie pas que les résultats de marché
doivent être identiques lorsque les observations réelles diffèrent.

Aucun composant `PAPER` ne doit utiliser d’API de placement d’ordre
réel. Les alertes doivent distinguer `RESEARCH`, `BACKTEST`, `PAPER`,
`SHADOW`, `TESTNET`, `LIVE_CANARY`, `LIVE`, `LIVE_PAUSED` et
`EMERGENCY_STOP`, avec horodatage, fraîcheur des données et mention
explicite du caractère simulé ou réel. En LIVE, l’état d’un ordre doit
être confirmé par les réponses de la venue puis réconcilié ; l’envoi
d’une requête ne prouve ni acceptation ni remplissage. Le service
d’exécution LIVE reste distinct des adaptateurs d’ordres virtuels.

# 15. CONTRÔLE DU RISQUE INDÉPENDANT

Le module de risque est un garde-fou central qui possède le pouvoir de
refuser une décision. Il doit être indépendant de la stratégie et de
l’adaptation, avec des interfaces documentées et un comportement
fail-closed.

Contrôles au minimum :

- perte planifiée par position et scénario de sortie ;
- notionnel maximal et levier simulé ;
- marge disponible et règles de liquidation de l’instrument ;
- perte quotidienne maximale ;
- drawdown maximal ;
- positions simultanées et concentration ;
- exposition et corrélation entre positions lorsqu’elle est pertinente ;
- nombre et séquence de pertes ;
- données périmées, erronées ou incomplètes ;
- limites de taille, quantité et prix ;
- cohérence portefeuille/positions/trades ;
- panne de stockage ou impossibilité de journaliser ;
- pause après incident et arrêt d’urgence de simulation.

Les limites doivent être explicites, versionnées, testées et impossibles
à modifier par le moteur adaptatif. Si le contrôle de risque n’est pas
disponible ou retourne une erreur, la décision est refusée ; aucun mode
« autorisé par défaut » n’est admis.

Chaque refus doit porter un code de raison stable et un message
explicatif. Les limites quotidiennes et de drawdown ne doivent pas être
relevées pour récupérer d’une période de perte. Le budget adaptatif peut
réduire le risque et peut être autorisé à l’augmenter seulement à
l’intérieur de plafonds approuvés et testés ; il ne doit jamais dépasser
les gardes absolues.

# 16. VALIDATION DU BIAIS TEMPOREL — REMPLACER LES TESTS NAÏFS

La corrélation entre un signal et son décalage futur n’est pas un test
fiable d’absence de look-ahead. Elle peut produire des faux positifs et
des faux négatifs. N’utilise pas une fonction qui retourne `True`
simplement parce qu’une corrélation n’a pas dépassé un seuil.

Utilise un ensemble de contrôles complémentaires :

1.  **Disponibilité causale** : chaque feature doit déclarer la dernière
    observation qu’elle a utilisée et le moment auquel le résultat
    devient disponible.
2.  **Perturbation du futur** : modifie arbitrairement des observations
    strictement postérieures à `t`. Les caractéristiques, décisions et
    états jusqu’à `t` doivent demeurer inchangés.
3.  **Troncature temporelle** : calcule le pipeline sur le préfixe
    jusqu’à `t` et compare-le au résultat jusqu’à `t` obtenu en
    traitement en ligne ; toute différence non justifiée échoue.
4.  **Rejeu événementiel** : traite les données dans leur ordre de
    disponibilité et vérifie qu’aucun calcul ne lit un événement qui n’a
    pas encore été livré au système.
5.  **Audit des transformations** : rolling windows, agrégations,
    normalisations, imputation, sélection de variables,
    rééchantillonnage et labels sont vérifiés séparément.
6.  **Audit des modèles** : chaque modèle est entraîné seulement sur sa
    fenêtre ; le mode filtré causal est utilisé en décision ; le lissage
    rétrospectif est interdit pour les décisions passées.
7.  **Audit des labels et positions** : les horizons de label, durées de
    détention chevauchantes, sorties, stops/take-profits et frontière de
    split sont purgés ou traités explicitement.
8.  **Analyse ciblée des signaux** : au moins un test de chaque type de
    signal et chemin d’entrée/sortie doit réellement se déclencher ; un
    test qui ne déclenche aucun cas ne constitue pas une preuve.
9.  **Revue statique** : recherche de patterns risqués comme
    `shift(-k)`, agrégations globales calculées sur tout le dataset,
    accès à une ligne future et indices globaux dans les fonctions de
    décision. La présence d’un pattern ne suffit pas seule à conclure,
    mais doit être examinée.
10. **Tests négatifs** : introduis volontairement des fuites connues
    dans de petites stratégies de test ; la suite doit détecter ces
    défauts. Si les tests ne détectent pas ces fuites synthétiques
    connues, ils ne peuvent pas certifier le pipeline.

Les résultats doivent distinguer `NO_LEAKAGE_DETECTED_IN_TESTS` de la
prétention absolue `NO_LOOKAHEAD_POSSIBLE`. Aucune suite finie de tests
ne prouve l’absence universelle de toute fuite ; elle peut apporter des
preuves solides dans un périmètre défini.

# 17. RAPPORTS, ALERTES ET OBSERVABILITÉ

Prévois une interface de suivi et des alertes d’information, par exemple
Telegram, si cela est justifié et sans introduire de secret de
négociation. Les secrets de notification doivent être stockés hors du
code, protégés et masqués dans les journaux. Aucun secret ne doit être
imprimé dans une exception ou un rapport.

Une alerte peut présenter :

- mode (`RESEARCH`, `BACKTEST`, `PAPER`, `SHADOW`, `TESTNET`,
  `LIVE_CANARY`, `LIVE`, `LIVE_PAUSED`, `EMERGENCY_STOP`) et moteur ;
- instrument, source et heure ;
- régime estimé et incertitude ;
- stratégie candidate et justification ;
- intention de décision et statut réel/simulé, distincts du statut
  confirmé d’un ordre ;
- prix de référence et source du prix ;
- niveaux théoriques de déclenchement/invalidation/sortie, si
  calculables ;
- coûts estimés et qualité de l’estimation ;
- risque simulé ou réel, exposition et limites pertinentes ;
- statut et fraîcheur des données ;
- raisons de refus ou absence de signal ;
- identifiant de l’expérience et version du code/configuration.

N’annonce jamais un signal « garanti », « certain », « sans risque » ni
un ordre « exécuté » lorsqu’il s’agit d’un calcul théorique ou paper.
Précise qu’un prix de référence n’est pas nécessairement un prix
d’exécution.

La couche d’observabilité doit suivre au minimum : latence de
traitement, événements reçus/perdus/rejetés, qualité des données, temps
de calcul, erreurs par type, état des moteurs, exposition simulée,
incidents de risque, écart entre signal et remplissage simulé, et état
du stockage. Les métriques opérationnelles doivent être distinctes des
métriques de performance financière.

## 17.1 Plateforme SaaS multi-abonnés et isolation des comptes

DualQuant AI est destiné à accueillir une communauté de plus de 5 000
abonnés. L’architecture doit prendre en compte ce nombre dès la
conception, sans prétendre qu’il représente automatiquement 5 000
connexions de marché simultanées. Le rapport de charge distinguera au
minimum : abonnés enregistrés, abonnements actifs, utilisateurs
connectés au dashboard, comptes d’exchange connectés, flux de données
actifs, stratégies actives et ordres traités par seconde.

Exigences obligatoires :

- Modèle multi-tenant explicite : chaque utilisateur, abonnement, compte
  exchange, secret référencé, portefeuille, ordre, position, rapport,
  alerte et limite est associé à un `tenant_id` et à un `account_id`
  stables.
- Contrôle d’accès côté serveur à chaque requête et opération. Ne fais
  pas confiance à un identifiant tenant transmis par le navigateur sans
  le rattacher à l’identité authentifiée.
- Isolation vérifiée au niveau base de données/service ; tests négatifs
  pour empêcher qu’un utilisateur, un support ou un worker puisse
  lire/modifier les données d’un autre tenant sans permission
  administrative auditée.
- Les workers d’exécution doivent recevoir une autorisation limitée à un
  compte précis. Un worker ne doit jamais utiliser par défaut « la
  dernière API connectée » ni partager une clé entre abonnés.
- Séparation des rôles : abonné, support à droits limités, opérateur de
  risque, administrateur facturation, administrateur technique et
  réviseur/auditeur. Les actions privilégiées demandent authentification
  renforcée et sont consignées.
- Les vues administratives peuvent afficher statut d’abonnement, état de
  connexion, exchange, identifiant de compte non secret, scopes
  autorisés, heure du dernier contrôle, erreurs et solde si l’abonné a
  autorisé cet affichage. Elles ne doivent jamais révéler les clés,
  secrets, signatures ni mots de passe.
- Supporter la désactivation/révocation d’un compte, la suppression ou
  la rétention conforme des données, l’export et l’audit sans
  compromettre les journaux indispensables aux incidents et à la
  comptabilité.
- Ne jamais confondre le capital indiqué par l’abonné, le solde
  réellement vérifié et le capital alloué au bot. Les divergences
  doivent être visibles et peuvent bloquer le LIVE.

## 17.2 Abonnements, paiements et droits d’accès

Intègre un module d’abonnement commercial séparé du moteur de stratégie.
Le fournisseur de paiement doit être sélectionné après une comparaison
technique, économique et réglementaire des solutions disponibles dans
les pays ciblés et de leurs capacités réelles de versement. Ne suppose
pas qu’un fournisseur donné fonctionne dans chaque pays. Les montants,
devises, taxes, périodes et modalités de remboursement doivent être
configurables et documentés.

Le modèle d’abonnement doit au minimum gérer : `TRIAL`, `ACTIVE`,
`PAST_DUE`, `GRACE_PERIOD`, `CANCELED`, `EXPIRED`, `REFUNDED`,
`DISPUTED` et `SUSPENDED`, avec transitions explicites et historique. Le
backend est l’autorité sur les droits actifs ; l’interface ne peut pas
s’accorder elle-même l’accès.

- Vérifier la signature des webhooks du fournisseur, l’horodatage si
  disponible et la cohérence de l’événement ; traiter les événements de
  façon idempotente, car ils peuvent être reçus plusieurs fois ou hors
  ordre.
- Conserver des identifiants de paiement/facture nécessaires au
  rapprochement sans stocker des informations de carte bancaire que le
  fournisseur peut tokeniser à notre place.
- Enregistrer date de début/fin, plan, état, entitlements, historique de
  paiement et motif des changements de droit.
- À confirmation d’un paiement valide, activer les droits éligibles. Un
  simple retour navigateur « paiement réussi » ne constitue pas une
  confirmation.
- À expiration, défaut de paiement, remboursement, contestation ou
  suspension, appliquer la politique d’accès. Bloquer l’ouverture de
  nouvelles positions LIVE lorsque le droit requis n’est plus valide ;
  le traitement des positions déjà ouvertes doit suivre une politique de
  continuité/sécurité clairement définie, pas un arrêt aveugle ni une
  liquidation arbitraire.
- Prévoir un délai de grâce configurable, avec avertissement et
  réévaluation du droit, sans fausse déclaration de paiement.
- Conserver la piste d’audit des opérations de paiement et des
  modifications d’entitlements.
- Les revenus de la plateforme sont comptabilisés séparément du PnL de
  trading des abonnés. Aucun abonnement ne doit être vendu avec une
  promesse chiffrée de profit garanti.

## 17.3 Plans tarifaires, niveaux de capital et entitlements

Les plans doivent être pilotés par configuration et stockage versionné,
pas par des `if/else` dispersés dans le code. Prévoir des noms de plan
configurables, par exemple `STARTER`, `PRO`, `VIP` et `INSTITUTIONAL`,
sans figer un tarif, une devise ou des seuils de capital que le
propriétaire du produit n’a pas encore validés.

Chaque plan peut définir séparément : prix et périodicité, niveau de
support, marchés et moteurs accessibles, nombre de connexions API,
nombre de comptes, nombre d’instances ou de stratégies, limites de
fréquence, accès aux alertes, outils analytiques, niveau de risque
autorisé, plafond notionnel, fourchette de capital acceptée et options
d’administration. Ces limites sont des droits fonctionnels, pas des
promesses de rendement.

Exigences :

- Le capital par palier possède un minimum, un maximum, une devise et
  une méthode de vérification. Le système distingue `DECLARED_CAPITAL`,
  `VERIFIED_ACCOUNT_EQUITY` et `BOT_ALLOCATED_CAPITAL`.
- Le moteur de risque calcule les limites à partir du capital
  vérifié/alloué pertinent, de la marge disponible et de la
  configuration approuvée ; il ne déduit pas des droits de risque d’un
  simple label de plan.
- Une augmentation de plan ou de capital ne relève pas automatiquement
  le levier, le risque par trade ou la perte maximale sans validation et
  consentement adéquats.
- Les niveaux de progression des objectifs financiers (0,20 ; 0,50 ; 1 ;
  5 ; 10 USD/s) sont des indicateurs de recherche/monitoring et ne sont
  pas présentés comme des gains attribués ou attendus pour un palier.
- Afficher les frais du logiciel, le capital de trading, le PnL réalisé,
  le PnL latent et les commissions de trading dans des postes distincts.
- Fournir une table de droits/entitlements testée ainsi qu’un historique
  de la version de plan active lors de chaque décision pertinente.

## 17.4 Connexion sécurisée des API de chaque abonné

L’objectif utilisateur est que le dashboard indique si l’abonnement est
payé, si l’API du client est reliée correctement et si les services
autorisés fonctionnent. Cela ne signifie jamais afficher ou exposer la
clé elle-même.

Cycle obligatoire de connexion :

1.  L’abonné s’authentifie, sélectionne le fournisseur/exchange et
    exprime explicitement le consentement de connecter son compte.
2.  Le backend vérifie l’abonnement et les droits requis ; si la
    politique permet la préconfiguration avant paiement, cette connexion
    reste inutilisable par le moteur LIVE tant que le droit et
    l’autorisation ne sont pas actifs.
3.  Le secret est reçu dans un canal sécurisé, validé puis placé dans un
    coffre de secrets adapté (par exemple service de coffre/KMS géré ou
    solution équivalente examinée). La base métier ne contient qu’un
    identifiant de référence et des métadonnées non sensibles.
4.  Le système demande les permissions minimales requises. Interdire la
    permission de retrait/transfert de fonds. Quand l’exchange le
    permet, recommander et vérifier la restriction par IP. Ne réclame
    pas plus de droits que nécessaire au type de service effectivement
    activé.
5.  Vérifier l’identité de l’exchange, les permissions, la connectivité
    et les capacités disponibles via des endpoints documentés. Ne pas
    envoyer d’ordre réel pour « tester » l’API. Utiliser un endpoint de
    lecture, un compte test ou un testnet si disponible.
6.  Afficher `NOT_CONNECTED`, `PENDING_VALIDATION`,
    `CONNECTED_READ_ONLY`, `CONNECTED_TRADING`, `PERMISSION_MISMATCH`,
    `EXPIRED/REVOKED`, `DEGRADED` ou `ERROR`, avec dernier test, sans
    jamais afficher le secret.
7.  N’autoriser la voie LIVE que lorsque chaque vérification
    obligatoire, y compris le mode de compte, l’instrument et la
    disponibilité des fonctions nécessaires, est satisfaite.
8.  Permettre à l’abonné de révoquer la connexion et le consentement. La
    révocation bloque immédiatement les nouvelles soumissions et
    déclenche la procédure prévue pour les ordres/positions déjà actifs.

Sécurité des secrets : chiffrement en transit et au repos, enveloppe de
chiffrement et rotation quand supportée, séparation des clés de
chiffrement et des données, contrôle d’accès par identité de service,
journalisation sans secret, rotation et révocation, masquage des
erreurs, et tests de restauration du coffre. Les clés ne doivent jamais
être dans le navigateur après transmission, un fichier `.env` en
production, les logs, les prompts IA, un rapport de crash, Git, une
capture d’écran ou les données d’entraînement des agents. Les secrets
utilisés en LIVE sont des secrets de production à privilèges stricts ;
ceux-ci ne doivent pas être disponibles à Claude Code, aux agents de
recherche ou aux tests unitaires.

## 17.5 Orchestrateur LIVE, ordre, état du compte et réconciliation

La voie LIVE doit être un service explicite, indépendant des stratégies
et des agents R&D. Le moteur de décision produit une intention
structurée ; le risk engine pré-trade la valide ; le routeur vérifie le
tenant, le compte, le mode, les droits, l’instrument, le risque et
l’idempotence ; seulement ensuite l’adaptateur d’exécution spécifique à
la venue peut soumettre l’ordre.

Cycle d’ordre minimal : `CREATED` → `RISK_APPROVED` → `SUBMITTING` →
état exchange confirmé (`ACKNOWLEDGED`, `PARTIALLY_FILLED`, `FILLED`,
`REJECTED`, `CANCELED`, `EXPIRED`) ou `UNKNOWN_NEEDS_RECONCILIATION`.
Chaque transition conserve identifiants locaux/venue, timestamps,
quantité, prix, motif, frais, statut et compte/tenant. Les transitions
impossibles sont refusées et alertées.

- Attribuer un `client_order_id` idempotent selon le format supporté par
  la venue. Avant de réémettre après timeout/déconnexion, chercher
  l’état de l’ordre auprès de la venue et réconcilier positions, ordres
  ouverts, fills et solde.
- Respecter tick-size, lot-size, min/max quantity, min notional,
  precision, position mode, marge, levier autorisé, reduce-only,
  time-in-force et les contraintes documentées de chaque
  venue/instrument.
- Modéliser les réponses partielles, rejets, limitations de débit,
  désynchronisation d’horloge et erreurs transitoires sans créer de
  duplicata.
- Rechercher la source de vérité pour ordre/fill/position (exchange vs
  ledger local) et documenter les divergences. Lancer des contrôles
  périodiques de rapprochement.
- Tout changement de prix, quantité, levier, stop ou take-profit doit
  être versionné, autorisé, journalisé et cohérent avec la politique de
  risque.
- Le système doit déterminer ce qu’il fait avec les positions ouvertes
  lors d’une perte d’API, d’un redémarrage, d’une clé révoquée, d’un
  abonnement suspendu ou d’un kill switch. Ne jamais laisser croire que
  couper le processus ferme la position sur l’exchange.
- Les ordres LIVE ne doivent jamais être exécutés directement depuis un
  agent LLM, un graphe LangGraph, une réponse textuelle ou du code
  généré. Ces composants peuvent proposer une décision structurée ; des
  services déterministes vérifient toutes les conditions avant
  exécution.

## 17.6 Risk engine de production, kill switch et continuité

Les limites de risque doivent exister par trade, position, compte,
abonné, stratégie, instrument, exchange et portefeuille agrégé de la
plateforme. Elles sont évaluées avant soumission puis pendant la vie de
l’exposition. Prévoir au minimum : perte journalière maximale, drawdown,
exposition brute/nette, concentration, levier/marge, corrélation
agrégée, ordres ouverts, volatilité, latence, fraîcheur des prix, état
de la venue, budget de slippage et limites propres au produit.

Le kill switch doit pouvoir arrêter les nouvelles entrées au niveau
plateforme, moteur, exchange, stratégie, tenant et compte. La politique
de réduction/fermeture des positions reste distincte et doit être
explicitement configurée/testée selon la venue, les droits et la
situation opérationnelle. Une seule alerte Telegram ne constitue pas un
kill switch.

La règle de défaillance doit être explicite : prix périmé, connexion
cassée, divergence de position, état de compte inconnu, dépassement des
pertes, coffre de secrets indisponible, abonnement non éligible,
contrôle de risque défaillant ou version non certifiée =\> pas de
nouvelle entrée LIVE. Le système alerte, réconcilie et suit la procédure
d’incident. Ne suppose pas qu’un fallback vers des données ou paramètres
par défaut est sans danger.

## 17.7 Mesure des performances, objectifs par seconde et reporting abonné

Le dashboard et les rapports doivent présenter, avec une fréquence
réaliste liée à la source et à l’intervalle de mise à jour :

- PnL réalisé, PnL latent/mark-to-market, PnL brut, PnL net des
  commissions/frais/funding/swap et autres coûts ;
- rendement sur equity vérifiée/allouée, capital engagé, marge utilisée,
  exposition, drawdown et pertes ;
- taux de PnL net par seconde avec période exacte, méthode, devise,
  annualisation éventuelle interdite si non justifiée, durée
  d’inactivité et incertitude ;
- nombre d’ordres, fills, rejets, latence, taux de remplissage et
  slippage observé ;
- valeur par compte, par utilisateur autorisé, par moteur, stratégie,
  venue, version et période ;
- agrégat plateforme présenté séparément, sans masquer la dispersion des
  résultats individuels ;
- état d’abonnement, statut API et statut LIVE/PAUSED, date du dernier
  rapprochement et alertes ouvertes ;
- repères d’objectif 0,20 / 0,50 / 1 / 5 / 10 USD/s en précisant si la
  mesure est observée, simulée, projetée ou non démontrée.

Ne convertis pas une pointe de PnL ou le dernier tick en « profit par
seconde » stable. Le PnL de marché fluctue et peut être négatif ;
distingue flux réalisé, variation latente et moyenne sur une fenêtre
définie. Fournis fenêtres 1 min, 15 min, 1 h, 24 h et plus longues si
les données le permettent, avec comparaison au capital de départ et au
capital moyen exposé. Toute extrapolation est marquée comme projection
et n’est pas confondue avec un résultat.

## 17.8 Capacité, charge et objectifs de disponibilité

Prépare des tests de charge réalistes et reproductibles. Les 5 000+
abonnés sont une exigence de capacité produit : préciser et tester des
scénarios tels que 5 000 comptes enregistrés, 1 000 abonnements actifs,
500 utilisateurs de dashboard simultanés, un nombre défini de connexions
d’exchange et des pics de messages/ordres. Ces nombres sont des profils
d’essai à valider avec le propriétaire du produit, pas des mesures
d’utilisateurs existants.

Mesure latence p50/p95/p99, capacité de traitement, charge CPU/mémoire,
connexions DB, backlog, pertes d’événements, limites API atteintes, coût
par compte actif et temps de récupération. Mettre en place limites de
débit par tenant, file d’attente, backpressure, isolation des workers et
circuit breakers. Les contraintes des exchanges priment sur toute
promesse interne de fréquence d’ordre. Définis objectifs de
disponibilité et de reprise selon les moyens opérationnels réels, sans
promettre un SLA non financé ou non testé.

# 18. ORCHESTRATION R&D ET BOUCLE DE RECHERCHE — PILIER 4 ÉTENDU

## 18.1 Responsabilités distinctes

Organise au minimum les responsabilités suivantes, dans des nœuds ou
services distincts si cela apporte une vraie valeur :

- `ResearchPlanner` : définit hypothèse, expériences et critères de
  rejet ;
- `DataAuditor` : vérifie disponibilité, qualité, provenance et
  causalité des données ;
- `CandidateBuilder` : prépare un candidat versionné ou un patch, sans
  l’intégrer directement ;
- `BacktestRunner` : exécute le moteur réel avec une configuration
  identifiée ;
- `StatisticalValidator` : exécute le protocole temporel et les
  contrôles ;
- `RiskAuditor` : vérifie limites, états et comptabilité ;
- `RobustnessRunner` : lance stress tests, sensibilités et ablations ;
- `ExperimentJudge` : compare à la référence et attribue un statut fondé
  sur les résultats ;
- `ReportBuilder` : produit rapport complet et artefacts ;
- `WorkflowController` : applique les budgets, statuts, tentatives et
  conditions d’arrêt.

Ces rôles sont des propositions. Fusionne uniquement les composants qui
peuvent être fusionnés sans fragiliser la séparation des
responsabilités. Ne construis pas des agents qui se contentent de se
transmettre des résumés textuels : les transitions doivent dépendre
d’objets de résultats structurés, validés et référencés.

## 18.2 Cycle d’expérience

Le workflow doit suivre un cycle explicite : hypothèse préenregistrée
-\> contrôle des données -\> génération de candidat -\> exécution -\>
analyse statistique -\> stress/sensibilité -\> comparaison de référence
-\> décision de conserver/rejeter/compléter -\> rapport. Chaque cycle
est borné par un nombre maximal d’essais, un budget de calcul et des
conditions d’arrêt. Les cycles doivent pouvoir reprendre après
interruption sans rejouer silencieusement ni perdre leur historique.

La validation échouée conduit à un statut déterminé et à un rapport de
raison, pas automatiquement à une nouvelle génération jusqu’à réussite.
Toute nouvelle tentative reçoit un nouvel identifiant et reste liée aux
essais précédents.

## 18.3 Exemple de structure d’état

L’état peut contenir des champs du type :

    class ResearchState(TypedDict):
        experiment_id: str
        hypothesis_id: str
        candidate_version: str | None
        dataset_ids: list[str]
        code_revision: str
        config_revision: str
        run_id: str | None
        backtest_artifact_id: str | None
        validation_status: Literal[
            "NOT_RUN", "PASS", "FAIL", "INCOMPLETE", "ERROR"
        ]
        risk_status: Literal["NOT_RUN", "PASS", "FAIL", "ERROR"]
        iteration: int
        max_iterations: int
        budget_remaining: float
        termination_reason: str | None

Ce fragment illustre les contrats d’état ; il ne doit pas être présenté
comme le workflow complet. Implémente les schémas réels, les
validateurs, les transitions, la persistance, les erreurs et les tests.
Les résultats de simulation doivent venir du backtest réel et pointer
vers des artefacts ; ils ne doivent pas être inventés dans le nœud.

## 18.4 Correspondance explicite avec les quatre piliers du brouillon initial

Les quatre piliers et leurs noms de départ doivent rester visibles dans
la planification. Tu peux les réorganiser après l’audit si
l’architecture finale est meilleure, mais tu dois documenter la
correspondance et ne perdre aucune capacité demandée.

| Pilier initial                | Fichier de départ proposé                                                     | Responsabilité à préserver                                                                    | Correction obligatoire                                                                                                                                                                                            |
|-------------------------------|-------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| 1\. Séries temporelles        | `src/database/arctic_client.py`                                               | Initialiser les espaces Crypto/Or, écrire, lire, vérifier et versionner les données           | Ajouter validation du schéma, provenance, plages temporelles, erreurs explicites, idempotence, snapshots/sauvegardes et tests ; choisir LMDB uniquement si ses contraintes conviennent                            |
| 2\. Simulation événementielle | `src/simulation/backtest_engine.py`, `engine_a_crypto.py`, `engine_b_gold.py` | Base de moteur, traitement d’événements, règles d’instrument et portefeuille virtuel          | Aucune méthode métier ne doit rester un `pass` au terme d’une phase certifiée ; si Nautilus Trader est retenu, relier aux vraies API au lieu de simuler son utilisation dans des classes maison                   |
| 3\. Statistiques et causalité | `src/statistics/validation.py`, `regime_classifier.py`                        | Validation statistique, stationsnarité lorsque pertinente, vérification temporelle et régimes | Remplacer la corrélation `signal(t)`/`signal(t+1)` par la batterie de tests causaux de la section 16 ; corriger la sémantique ADF ; tester le mode HMM filtré causal                                              |
| 4\. Orchestration R&D         | `src/graph/workflow.py`                                                       | Planifier hypothèses, lancer backtests, valider le risque et boucler de façon contrôlée       | Les agents doivent appeler les fonctions réellement implémentées, consommer des résultats structurés, respecter les budgets/limites et ne jamais inscrire une performance fictive ou `validation=True` par défaut |

### Exigences d’implémentation associées

- Le client de données doit distinguer explicitement les espaces
  logiques `crypto_futures` et `gold_instruments` ou leurs équivalents
  documentés, ainsi que les données brutes, normalisées et dérivées
  lorsque cette séparation est utile. Une écriture réussie signifie que
  la donnée a été validée et que l’accusé de réception/identifiant du
  dataset est conservé ; elle ne signifie pas que la source est exacte.
- La classe de base du moteur, qu’elle soit nommée `DQBaseEngine` ou
  autrement, doit définir des contrats typés de traitement d’événement,
  de contrôle d’état et de résultat. Le traitement doit produire un
  événement/résultat auditable ou une erreur classifiée, pas simplement
  passer à l’événement suivant.
- `enforce_no_look_ahead` peut être conservée comme nom historique
  seulement si elle est remplacée par une suite de vérifications
  réellement fondées. Une simple fonction booléenne ne doit pas
  prétendre prouver la causalité universelle ; retourne un rapport
  détaillé indiquant tests exécutés, cas non couverts, résultats et
  statut.
- `validate_stationarity` doit décrire le test exact utilisé, sa nulle,
  son alternative et ses options. L’ADF ne devient pas une règle
  universelle d’activation de stratégie.
- Les nœuds `ResearchAgent`, `BacktestAgent` et `RiskValidationAgent`
  peuvent être conservés comme rôles logiques. Le nœud de backtest doit
  appeler le moteur de simulation, extraire les métriques réellement
  calculées et stocker leur artefact. Le validateur du risque doit
  consommer des preuves et retourner `PASS`, `FAIL`, `INCOMPLETE` ou
  `ERROR`, pas un booléen inconditionnel.
- La boucle conditionnelle de recherche doit s’arrêter lorsqu’un critère
  est atteint, lorsqu’un budget est épuisé, lorsqu’une erreur non
  récupérable se produit ou lorsqu’un nombre maximal d’essais est
  atteint. Si une expérience échoue, son résultat reste dans le registre
  ; elle ne doit pas être réécrite ou effacée à la tentative suivante.

# 19. ARBORESCENCE CIBLE — À ADAPTER APRÈS AUDIT

L’arborescence ci-dessous représente la cible fonctionnelle souhaitée.
Ajuste-la uniquement si l’audit fournit une justification claire ;
documente chaque écart. Ne génère pas tous les fichiers vides simplement
pour reproduire l’arbre.

    dualquant_ai/
    ├── config/
    │   ├── __init__.py
    │   ├── global_config.yaml
    │   ├── engine_a_crypto.yaml
    │   ├── engine_b_gold.yaml
    │   ├── research.yaml
    │   ├── risk_limits.yaml
    │   └── validator.py
    ├── docs/
    │   ├── audit/
    │   │   └── INITIAL_REPOSITORY_AUDIT.md
    │   ├── research/
    │   │   ├── TECHNICAL_RESEARCH.md
    │   │   ├── SOURCES.md
    │   │   ├── EXPERIMENT_PROTOCOL.md
    │   │   └── DATA_CATALOG.md
    │   ├── architecture/
    │   │   ├── ARCHITECTURE.md
    │   │   ├── EVENT_SCHEMA.md
    │   │   ├── RISK_MODEL.md
    │   │   └── EXECUTION_MODEL.md
    │   └── operations/
    │       ├── RUNBOOK.md
    │       └── FAILURE_RECOVERY.md
    ├── src/
    │   └── dualquant/
    │       ├── __init__.py
    │       ├── app.py
    │       ├── common/
    │       │   ├── events.py
    │       │   ├── clocks.py
    │       │   ├── schemas.py
    │       │   ├── errors.py
    │       │   └── deterministic.py
    │       ├── data/
    │       │   ├── interfaces.py
    │       │   ├── quality.py
    │       │   ├── normalization.py
    │       │   ├── provenance.py
    │       │   └── adapters/
    │       │       ├── crypto_market_data.py
    │       │       └── gold_market_data.py
    │       ├── database/
    │       │   ├── interfaces.py
    │       │   ├── arctic_client.py
    │       │   └── metadata.py
    │       ├── instruments/
    │       │   ├── crypto_contracts.py
    │       │   └── gold_instruments.py
    │       ├── engines/
    │       │   ├── base.py
    │       │   ├── engine_a_crypto.py
    │       │   └── engine_b_gold.py
    │       ├── simulation/
    │       │   ├── backtest_engine.py
    │       │   ├── execution_model.py
    │       │   ├── fills.py
    │       │   ├── costs.py
    │       │   ├── margin.py
    │       │   ├── liquidation.py
    │       │   └── paper_engine.py
    │       ├── portfolio/
    │       │   ├── ledger.py
    │       │   ├── positions.py
    │       │   └── reconciliation.py
    │       ├── risk/
    │       │   ├── limits.py
    │       │   ├── risk_engine.py
    │       │   └── kill_switch.py
    │       ├── features/
    │       │   ├── indicators.py
    │       │   ├── volatility.py
    │       │   └── microstructure.py
    │       ├── strategies/
    │       │   ├── interfaces.py
    │       │   ├── trend_momentum.py
    │       │   ├── range_breakout.py
    │       │   ├── mean_reversion.py
    │       │   └── baseline.py
    │       ├── statistics/
    │       │   ├── regime_classifier.py
    │       │   ├── stationarity.py
    │       │   ├── validation.py
    │       │   ├── leakage.py
    │       │   ├── overfitting.py
    │       │   └── metrics.py
    │       ├── research/
    │       │   ├── hypotheses.py
    │       │   ├── experiment_registry.py
    │       │   ├── candidate_manager.py
    │       │   └── optimizer.py
    │       ├── graph/
    │       │   ├── state.py
    │       │   ├── workflow.py
    │       │   └── policies.py
    │       ├── reporting/
    │       │   ├── reports.py
    │       │   ├── charts.py
    │       │   └── alerts.py
    │       └── observability/
    │           ├── logging.py
    │           ├── metrics.py
    │           └── health.py
    ├── tests/
    │   ├── unit/
    │   ├── integration/
    │   ├── causal_time/
    │   ├── isolation/
    │   ├── robustness/
    │   ├── security/
    │   ├── live_execution/
    │   ├── billing_and_webhooks/
    │   ├── tenant_isolation/
    │   ├── load_and_capacity/
    │   └── fixtures/
    ├── research/
    │   ├── hypotheses/
    │   └── experiments/
    ├── scripts/
    │   ├── audit_repository.py
    │   ├── generate_synthetic_data.py
    │   ├── run_backtest.py
    │   ├── run_paper.py
    │   ├── run_shadow.py
    │   ├── certify_release.py
    │   ├── reconcile_accounts.py
    │   └── build_report.py
    ├── reports/
    │   └── .gitkeep
    ├── data/
    │   └── README.md
    ├── main.py
    ├── pyproject.toml
    ├── poetry.lock
    ├── .env.example
    ├── .gitignore
    ├── alembic.ini
    └── README.md

Les dossiers `data/` et `reports/` ne doivent pas contenir de secrets ni
être remplis de gros jeux de données propriétaires dans Git. Documente
les conventions d’artefacts et utilise un stockage dédié si nécessaire.
Ajoute ou retire des modules sur justification technique et garde un
chemin d’exécution réel, traçable et testé.

# 20. CHOIX TECHNIQUES ET GESTION DES DÉPENDANCES

Évalue les candidats, puis fige les versions compatibles dans
`pyproject.toml` et dans le lockfile. La directive initiale prévoyait
Poetry : si le dépôt audité ne possède pas déjà un gestionnaire établi,
utilise Poetry avec `pyproject.toml` et `poetry.lock`. Si un
gestionnaire existe déjà, n’en introduis pas un deuxième sans raison et
documente la migration éventuelle. Ne déclare pas une dépendance «
exacte » en la laissant non bornée si cela rend le déploiement non
reproductible. N’installe pas toutes les technologies par défaut si
l’audit montre qu’elles sont redondantes ou incompatibles ; documente la
décision et offre une alternative testée.

La recherche doit au minimum examiner les candidates suivantes, sans
présumer du choix final :

- Python et modèles de typage/validation (par exemple Pydantic) ;
- Nautilus Trader et au moins une alternative de backtest pertinent ;
- ArcticDB et au moins une option de stockage alternative ;
- LangGraph ou orchestrateur équivalent pour la R&D ;
- pandas/NumPy et outils de calcul ;
- statsmodels pour les tests économétriques ;
- scikit-learn pour validation chronologique et modèles de référence ;
- bibliothèque HMM appropriée, en vérifiant maintenance et compatibilité
  ;
- pytest, tests de propriétés et tests d’intégration ;
- stockage d’expériences, métriques et reporting.

Pour chaque dépendance, documente la fonction précise, API concernée,
version, licence, statut de maintenance, surface de sécurité,
contraintes de plate-forme, compatibilité avec le reste et raison de la
conservation. Réalise un petit prototype de risque élevé avant de faire
reposer l’architecture sur une bibliothèque.

Rust ou C++ ne sont envisagés que si un profilage reproductible met en
évidence un goulot d’étranglement que Python ne résout pas
raisonnablement. Le choix d’un langage bas niveau, d’un système
distribué, de FIX, de deep learning ou d’un service additionnel ne doit
jamais être une décoration architecturale.

# 21. TESTS UNITAIRES, INTÉGRATION, PROPRIÉTÉS, STRESS ET SÉCURITÉ

## 21.1 Tests unitaires

Tester au minimum : schémas, unités, horodatages, indicateurs,
caractéristiques, classification de régime, signaux, invalidations,
dimensionnement virtuel, arrondis, calculs de PnL, frais, funding, swap,
marge, liquidation, portefeuille, ledger, risque, métriques et statut
des résultats.

## 21.2 Tests d’intégration

Tester le pipeline complet : chargement de configuration -\>
acquisition/lecture de données -\> normalisation -\> contrôle de qualité
-\> séquenceur d’événements -\> caractéristiques -\> stratégie -\>
risque -\> ordre virtuel -\> simulation d’exécution -\> portefeuille -\>
journal -\> rapport. Exécuter le même chemin sur données synthétiques
contrôlées et, lorsque autorisé et disponible, sur des jeux historiques
vérifiés.

## 21.3 Tests de propriétés et invariants

Utilise tests basés sur propriétés/fuzzing si pertinent afin de vérifier
:

- le solde et l’equity suivent la comptabilité attendue ;
- les frais ne sont jamais négatifs lorsque la définition du coût
  l’interdit ;
- les quantités respectent les pas de l’instrument ;
- aucune exposition ne dépasse une limite sans déclencher un refus ;
- les événements identiques suivent le même ordre stable ;
- les événements futurs ne modifient pas les décisions passées ;
- le même run est reproductible avec versions/seeds identiques ;
- l’état A ne fuit pas vers B ;
- aucune décision n’est acceptée quand le contrôle du risque est
  indisponible ;
- aucune donnée manquante critique n’est masquée par une valeur par
  défaut silencieuse.

## 21.4 Tests de résistance

Inclure : données manquantes, dupliquées, désordonnées ou périmées ;
timestamps incohérents ; spread large ; slippage élevé ; volatilité
extrême ; gaps ; liquidité absente ; fills partiels ; rejet d’ordre
virtuel ; pannes et retours du stockage ; redémarrage/récupération ;
dépassement des limites ; divergence ledger/positions ; exception de
modèle ; absence d’un instrument ; changement de spécifications et
d’horaires ; coûts non disponibles.

## 21.5 Tests de sécurité

Vérifie statiquement et dynamiquement :

- séparation prouvée entre adaptateurs simulés et LIVE ; aucune
  exécution réelle possible depuis RESEARCH/BACKTEST/PAPER/SHADOW ;
- absence de clés API, secrets de paiement et jetons dans le dépôt,
  fichiers d’exemple, logs, rapports, prompts IA, artefacts CI et
  captures ; les secrets requis en LIVE ne sont accessibles que par le
  coffre et les services autorisés ;
- refus des modes inconnus et refus du LIVE sans version certifiée,
  consentement, abonnement éligible, API vérifiée et contrôles de risque
  actifs ;
- permissions minimales des processus et des clés API, interdiction des
  droits de retrait/transfert de fonds ;
- autorisation tenant/compte côté serveur, séparation des rôles et
  absence d’accès inter-tenant ;
- webhooks de paiement vérifiés, signatures contrôlées et rejeux
  idempotents ;
- clés chiffrées, masquées, révocables et absentes du frontend, des
  logs, des prompts et du système de recherche ;
- mécanisme d’ordres idempotent et réconciliation obligatoire après
  timeout avant une éventuelle nouvelle soumission ;
- kill switch testé par portée et politique explicite des positions qui
  demeurent ouvertes ;
- arrêt ou blocage de toute nouvelle entrée si le contrôle de risque, la
  venue, les données, l’abonnement ou la réconciliation sont en état
  inconnu/dégradé ;
- tests de charge et de récupération fondés sur des profils explicites
  pour 5 000+ abonnés enregistrés, avec concurrence déclarée.

## 21.6 Définition d’un test réussi

Un test compte comme exécuté uniquement si la commande a réellement été
lancée et si son statut/rapport est conservé. Les tests ignorés, non
découverts, non exécutés, bloqués par environnement ou réduits à des
mocks doivent apparaître comme tels. Un test avec un simple
`assert True` ou une simulation de résultat ne constitue pas une preuve.

Conserve les sorties de commandes, versions, seeds, configuration,
fichiers de test et résumés de couverture. La couverture de code est
informative, mais ne remplace pas la couverture des invariants ni les
tests négatifs conçus pour détecter les erreurs connues.

# 22. EXIGENCES DE LIVRABLES

Le dépôt doit produire, au minimum :

1.  audit initial du dépôt, inventaire des risques et plan de sauvegarde
    ;
2.  note de recherche technique référencée et datée ;
3.  matrice comparant les bibliothèques, leurs licences, leurs tests et
    leurs limites ;
4.  architecture documentée séparant recherche, backtest, paper/shadow,
    plateforme SaaS et exécution LIVE ;
5.  schéma canonique des événements, horloges, unités et règles de
    causalité ;
6.  couche d’acquisition/lecture des données contrôlée, avec provenance
    et qualité ;
7.  stockage temporel implémenté et testé, ou décision documentée pour
    une alternative ;
8.  cœur événementiel réel et horloge contrôlée ;
9.  moteurs Crypto Futures et Or indépendants ;
10. modèle d’instruments, de coûts, d’exécution, de marge et de
    liquidation adapté aux données ;
11. portefeuille, grand livre et comptabilité réconciliable en
    simulation comme en LIVE ;
12. contrôle du risque indépendant, plafonds par compte et kill switch ;
13. stratégies expérimentales, baselines et benchmarks ;
14. classification des régimes et étude de valeur ajoutée ;
15. workflow R&D borné, persistant et auditable ;
16. registre des hypothèses et des expériences avec versions, seeds et
    provenance ;
17. protocole anti-look-ahead et tests négatifs de fuite temporelle ;
18. validation walk-forward/hors échantillon, tests de sensibilité et
    analyse de surajustement ;
19. module expérimental de détection des mouvements inhabituels, avec
    limites documentées ;
20. paper/shadow trading réutilisant les règles centrales, sans accès
    aux endpoints d’ordres LIVE ;
21. identité, multi-tenancy, rôles et contrôle d’accès côté serveur ;
22. catalogue d’abonnements et de plans versionné, avec niveaux de
    capital et entitlements ;
23. intégration d’un fournisseur de paiement après vérification de sa
    disponibilité dans les marchés ciblés ;
24. gestion des statuts de paiement, webhooks signés/idempotents et
    piste d’audit ;
25. dashboard abonné/admin montrant paiement, droits, état API, mode et
    performances sans révéler de secret ;
26. coffre de secrets et cycle de vie des clés API propres à chaque
    abonné, permissions minimales, révocation et absence de droits de
    retrait ;
27. adaptateurs de données et de trading pour les venues retenues,
    distincts et couverts par tests ;
28. routeur LIVE, machine à états d’ordres, idempotence et rapprochement
    avec l’exchange ;
29. procédure de promotion paper/shadow → testnet/sandbox → LIVE canary
    → LIVE avec critères de rollback ;
30. mesure des résultats net/brut, PnL réalisé/latent et indicateurs
    USD/seconde par compte, stratégie et agrégat ;
31. alertes clairement marquées selon le mode et le statut confirmé de
    l’ordre ;
32. rapports de performance, coûts, risque, qualité, erreurs et
    incertitude ;
33. jeux de données synthétiques déterministes et exemples exécutables ;
34. tests unitaires, intégration, isolation, causalité, LIVE, paiements,
    charge, résistance et sécurité ;
35. tests de capacité ciblant 5 000+ abonnés selon plusieurs profils
    documentés de concurrence ;
36. documentation d’installation, configuration, exploitation,
    surveillance, incidents et reprise ;
37. matrice de fonctionnalités indiquant `terminé`, `partiel`,
    `non implémenté`, `bloqué` et `non validé` ;
38. rapport final contenant commandes réellement lancées, résultats,
    échecs, limites, risques connus et étapes restantes.

Ne livre pas uniquement des interfaces de classes, des fichiers
squelettes ou des commentaires `TODO` en les présentant comme accomplis.
Les stubs peuvent exister pendant le développement, mais doivent faire
échouer le statut de certification des fonctions qui en dépendent.

# 23. MÉTHODE DE RÉALISATION ET PORTES D’ACCEPTATION

## Phase 0 — Protection et inventaire

- identifier racine, branche, commit et état des modifications ;
- vérifier les fichiers et données qui ne doivent pas être écrasés ;
- établir une sauvegarde avant toute migration à risque ;
- créer le rapport d’audit ;
- inventorier les secrets sans les afficher.

**Porte :** aucun changement destructif avant l’inventaire et le plan de
sauvegarde.

## Phase 1 — Recherche technique approfondie

- consulter et comparer les sources officielles et scientifiques ;
- étudier plusieurs projets open source et leur code/test réel ;
- examiner les licences, compatibilités, limites et hypothèses de
  remplissage ;
- faire des prototypes sur les points de risque architectural ;
- rédiger la note de recherche et justifier le choix final.

**Porte :** les technologies centrales ont une justification et un plan
de validation.

## Phase 2 — Spécification et contrats

- définir les événements, horloges, unités, schémas, statuts d’erreur et
  invariants ;
- définir les limites de risque protégées ;
- écrire critères d’acceptation mesurables ;
- définir comment une expérience est identifiée et reproduite ;
- identifier les sources de données et leurs lacunes.

**Porte :** interfaces et critères écrits avant l’implémentation
complète.

## Phase 3 — Socle déterministe

- générer des jeux synthétiques déterministes ;
- implémenter ou intégrer le séquenceur événementiel ;
- implémenter comptabilité, frais de base et portefeuille virtuel ;
- établir journal d’audit et stockage ;
- tester les invariants avant les stratégies.

**Porte :** tests du cœur et de la comptabilité réussis ; erreurs
connues documentées.

## Phase 4 — Moteurs A et B

- intégrer les spécifications de chaque instrument ;
- isoler état, configurations et règles ;
- implémenter les modèles de coûts spécifiques ;
- réaliser les tests standalone et conjoints.

**Porte :** aucun défaut d’isolation ou de comptabilité critique.

## Phase 5 — Baselines et stratégies candidates

- implémenter les baselines ;
- ajouter les familles stratégiques une à une ;
- mesurer chacune contre les baselines ;
- comparer les coûts, la robustesse et les ablations ;
- tenir le registre complet des essais.

**Porte :** aucune stratégie acceptée sur la seule base d’un résultat
in-sample.

## Phase 6 — Régimes, optimisation et adaptation

- comparer approches simples et complexes ;
- assurer inférence causale et réentraînement temporel ;
- limiter le budget d’essais et les changements de paramètres ;
- valider l’amélioration hors échantillon ;
- interdire aux agents de modifier les gardes de risque et tests gardés.

**Porte :** valeur ajoutée mesurée, ou composant désactivé si non
démontrée.

## Phase 7 — Validation statistique, risques et résistance

- tests de fuite temporelle positifs et négatifs ;
- walk-forward, jeux OOS, sensibilité, stress des coûts ;
- contrôles de surajustement et incertitude ;
- vérification ledger/positions ;
- tests de sécurité et reprises.

**Porte :** les échecs bloquants sont corrigés ; les lacunes restantes
sont déclarées, pas masquées.

## Phase 8 — Paper et Shadow trading

- mêmes règles centrales de signal et de risque que le backtest ;
- portefeuille virtuel et différences de données mesurés ;
- événements, latences, coûts estimés, erreurs, sorties, fills simulés
  et écarts journalisés ;
- tests de redémarrage, perte de connexion, données périmées et reprise
  ;
- durée, nombre de signaux et diversité des régimes définis dans le
  protocole avant le test.

**Porte :** les résultats paper/shadow satisfont les critères définis
avant le test ; toute lacune bloque ou restreint la promotion.

## Phase 9 — Produit multi-abonnés, paiements et dashboard

- implémenter identité, tenants, rôles et isolation de données ;
- intégrer un fournisseur de paiement choisi après recherche et
  vérification de sa disponibilité dans les marchés ciblés ;
- implémenter les statuts d’abonnement, le catalogue de plans et les
  entitlements ;
- construire le dashboard utilisateur et le dashboard d’administration
  avec rôles différents ;
- afficher le statut de paiement, les permissions d’accès, l’état de
  chaque API et les performances, sans afficher de secret ;
- connecter et révoquer les API propres aux abonnés, avec permissions
  minimales, coffre et piste d’audit ;
- effectuer tests négatifs de sécurité, tests d’intégration
  paiement/webhooks et tests de charge pour 5 000+ abonnés selon des
  profils concurrents définis.

**Porte :** aucun accès inter-tenant, aucune activation sur webhook
falsifié, aucun secret exposé ; capacité et reprise conformes aux tests
définis.

## Phase 10 — Testnet/Sandbox et certification de l’exécution

- tester les cycles d’ordre, les remplissages partiels, rejets,
  annulations, timeout, déconnexion et réconciliation ;
- valider contraintes d’instrument, tick/lot size, précision, minimum
  notionnel, marge, position mode et limites d’API ;
- vérifier que le chemin PAPER ne peut jamais atteindre l’endpoint réel
  ;
- tester les ordres idempotents, les réponses désordonnées, le rate
  limit et la dérive d’horloge ;
- tester le kill switch et la gestion des positions toujours ouvertes
  après arrêt des nouvelles soumissions.

**Porte :** aucun défaut bloquant de sécurité, de comptabilité ou de
réconciliation ; commandes et résultats archivés. Si aucun testnet
officiel n’existe, documenter la stratégie de substitution et ses
limites, sans prétendre à une certification de testnet.

## Phase 11 — LIVE Canary contrôlé

- activation individuelle par compte après consentement explicite, API
  vérifiée et abonnement valide ;
- capital alloué, instruments, stratégies, exposition et pertes
  maximales plafonnés ;
- démarrage sur un périmètre réduit, avec surveillance humaine, alertes
  et rollback ;
- suivi de la latence, des ordres/fills, des coûts, des positions, du
  PnL réalisé et latent, de la marge et des écarts par rapport au modèle
  ;
- pas de déploiement massif à tous les abonnés après un seul succès de
  canary.

**Porte :** bilan canary validé selon les critères préalables ; toute
divergence non expliquée bloque l’élargissement.

## Phase 12 — Promotion LIVE et exploitation continue

- promotion progressive par version, exchange, instrument, stratégie et
  cohorte de comptes ;
- surveillance de dérive, santé des API, erreurs, latence, exposition
  agrégée et mesures financières ;
- revalidation lors de changements significatifs de données, coût,
  venue, code ou paramètres ;
- arrêt des nouvelles entrées en cas de données périmées, API inconnue,
  divergence de comptabilité, perte de garde-fou ou dépassement de
  risque ;
- procédures d’incident, de reprise et de retour à la dernière version
  certifiée ;
- rapports distincts par abonné, moteur, stratégie, venue et agrégat de
  la plateforme.

**Porte finale :** déclarer uniquement les phases réellement certifiées.
Le mode LIVE activé signifie que les contrôles de production sont en
place ; il ne garantit ni un PnL positif ni une cible USD/seconde.

# 24. CRITÈRES D’ACCEPTATION FINAUX

Le projet ne peut être déclaré **intégré et validé que pour les phases
effectivement prouvées**. La certification recherche/paper ne vaut pas
certification LIVE. La certification LIVE exige en plus les preuves
produit, sécurité, API, ordres, rapprochement, facturation, charge,
procédure incident et activation contrôlée.

- deux moteurs indépendants au niveau métier ;

- spécifications d’instruments et provenance des coûts documentées ;

- adaptateurs de données testés et leurs lacunes visibles ;

- événements triés selon une règle de disponibilité causale ;

- comptabilité vérifiée et réconciliation réussie ;

- exécution virtuelle non optimiste et coûts détaillés ;

- risques indépendants, fail-closed et impossibles à contourner par
  adaptation ;

- séparation testée entre simulation et exécution LIVE ; le chemin LIVE
  doit exister, être isolé, conditionnel et impossible à activer sans
  autorisations et portes de validation ;

- tests anti-look-ahead comprenant des injections de fuite connues ;

- validation temporelle hors échantillon et gestion du nombre d’essais ;

- résultats reproduits avec versions, paramètres et identifiants de
  données ;

- performances présentées avec coûts, incertitude, périodes déficitaires
  et taille d’échantillon ;

- fonctionnalité adaptative comparée à une baseline, ou désactivée si
  elle ne démontre pas de valeur ;

- chaîne backtest/paper/shadow/LIVE partageant les mêmes règles
  centrales de décision et de risque lorsque cela est approprié, avec
  adaptateurs d’exécution explicitement distincts ;

- échecs et fonctions incomplètes déclarés explicitement ;

- note de recherche et sources consultées ;

- tests réellement exécutés, résultats archivés et commandes
  reproductibles.

- abonnements, webhooks de paiement, catalogue de plans et entitlements
  vérifiés ;

- niveaux de capital vérifié/alloué appliqués par le moteur de risque,
  indépendamment du seul niveau tarifaire ;

- dashboard indiquant l’état de paiement et d’API sans exposer les clés
  ;

- isolation multi-tenant confirmée par tests négatifs ;

- clés de chaque abonné chiffrées, révocables, à permissions minimales
  et sans droits de retrait ;

- cycle de vie des ordres LIVE, cas de timeout, idempotence,
  rapprochement et états inconnus testés ;

- kill switch testé, avec politique explicite concernant les positions
  restant ouvertes ;

- charge de 5 000+ abonnés évaluée selon les profils de concurrence
  convenus ;

- mesure des objectifs USD/seconde séparée par compte, stratégie et
  plateforme, réalisée/latente/hypothétique ;

- promotion graduelle et rollback LIVE documentés et testés.

Aucune stratégie n’est « certifiée rentable » du seul fait que le
système logiciel est accepté. Toute conclusion de rentabilité reste
limitée aux données, hypothèses, coûts, périodes et tests rapportés.

# 25. BIBLIOGRAPHIE INITIALE À VÉRIFIER ET À ÉTENDRE

La liste ci-dessous fournit des points de départ. Consulte les versions
réellement en vigueur lors de l’audit, vérifie les URL, les versions et
l’applicabilité, et recherche d’autres sources. Ne considère pas cette
liste comme exhaustive.

## Moteurs et stockage

- Nautilus Trader, documentation :
  https://nautilustrader.io/docs/latest/
- ArcticDB, documentation : https://docs.arcticdb.io/
- ArcticDB, FAQ et limitations : https://docs.arcticdb.io/latest/faq/
- LangGraph, documentation officielle :
  https://docs.langchain.com/oss/python/langgraph/overview

## Validation et causalité temporelle

- scikit-learn, `TimeSeriesSplit` :
  https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.TimeSeriesSplit.html
- Freqtrade, documentation de l’analyse du look-ahead :
  https://www.freqtrade.io/en/stable/lookahead-analysis/
- statsmodels, Augmented Dickey-Fuller :
  https://www.statsmodels.org/stable/generated/statsmodels.tsa.stattools.adfuller.html
- hmmlearn, documentation : https://hmmlearn.readthedocs.io/en/latest/

## Surajustement et sélection statistique

- Bailey, Borwein, López de Prado et Zhu, *The Probability of Backtest
  Overfitting*, SSRN :
  https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2326253
- Bailey et López de Prado, *The Deflated Sharpe Ratio: Correcting for
  Selection Bias, Backtest Overfitting and Non-Normality*, DOI :
  https://doi.org/10.2139/ssrn.2460551

## Métadonnées instruments et données

- Référence Python MetaTrader 5, `symbol_info` :
  https://www.mql5.com/en/docs/python_metatrader5/mt5symbolinfo_py
- Documentation officielle MEXC/API : commence par le portail
  développeur officiel en vigueur et valide spécifiquement les endpoints
  de données de marché/futures, les champs retournés, les limites
  d’usage et l’historique disponible. Ne construis pas l’adaptateur à
  partir d’un endpoint non vérifié.

## Exigence de recherche étendue

Ajoute des publications sur l’évaluation de stratégies multiples, les
tests de réalité, l’inférence robuste avec rendements dépendants, les
méthodes bootstrap par blocs, la simulation de microstructure et
l’impact des coûts. Recherche également plusieurs projets open source
pertinents, lis leurs tests et inspecte leurs limitations de simulation.
Documente les raisons de rejet comme les raisons de sélection.

# 26. INSTRUCTION FINALE D’EXÉCUTION À CLAUDE CODE

**Commence maintenant par la Phase 0 et la Phase 1, pas par une
génération massive de fichiers.** Audite le dépôt réel, établis le
rapport initial, recherche les documents techniques officiels et
articles scientifiques pertinents, compare les choix de moteurs, de
stockage, de statistiques et d’orchestration, puis produis la
spécification détaillée et les critères d’acceptation adaptés à l’état
du dépôt.

Après validation technique de ces choix dans le flux de travail,
implémente progressivement le socle déterministe, les deux moteurs
indépendants, les modèles de coûts, les protections de risque, les tests
de causalité, les protocoles statistiques, les stratégies candidates,
l’adaptation contrôlée puis le paper/shadow trading, la plateforme
multi-abonnés, la connexion API sécurisée, la validation testnet/sandbox
et le LIVE contrôlé.

Les quatre piliers initiaux sont des points de départ : dépasse-les
lorsque la recherche et les besoins le justifient. Ne multiplie pas
inutilement les technologies. Privilégie les composants réellement
intégrés et vérifiés, mais ne réduis aucune exigence substantielle
simplement pour livrer plus vite.

Pour chaque phase, fournis les changements réalisés, les fichiers
concernés, les commandes lancées, les résultats réels, les échecs et le
statut des critères. Ne prétends jamais qu’un test, un backtest ou une
recherche a été effectué si ce n’est pas le cas. Si une donnée ou un
accès manque, continue avec un adaptateur explicitement indisponible et
des tests synthétiques là où c’est pertinent, puis marque précisément ce
qui reste non validé.

**DualQuant AI doit mesurer ce qu’il sait, reconnaître ce qu’il ignore,
justifier ses décisions, pouvoir reproduire ses résultats et refuser
toute décision simulée ou réelle lorsque les données, les autorisations,
la validation, la réconciliation ou les limites de risque ne satisfont
pas les critères. Les objectifs de 0,20 ; 0,50 ; 1 ; 5 et 10 USD/seconde
doivent être étudiés séparément par compte et plateforme avec la même
rigueur que toute hypothèse ; ils ne doivent jamais remplacer la preuve
ni être promis.**
