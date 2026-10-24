# Market making Avellaneda-Stoikov + OFI (crypto) et moteur Or sous FIX (2026-10-23)

Réponse à la consigne de Roi du 2026-10-23 : abandonner le scalping preneur, faire du market
making Avellaneda-Stoikov avec risque d'inventaire, exploiter le maker à 0 %, protéger les
cotations par l'OFI, configurer le moteur Or (XAU/USD, spread ECN 0,1 à 0,3, exécution FIX,
LD4), valider sur le Sharpe et la capture d'alpha, garde Tier 1 sous la microseconde et kill
switch d'inventaire, puis relancer la validation sur les deux moteurs.

## Réponse courte

- **Ce qui est construit et testé** : un teneur de marché GLFT (forme fermée
  d'Avellaneda-Stoikov) avec retrait OFI, en backtest à file d'attente (hftbacktest) pour la
  crypto et en rejeu FIX complet pour l'Or ; une garde d'inventaire Tier 1 en Rust (11 ns par
  contrôle, kill switch inventaire et drawdown) appelée avant chaque cotation dans les deux
  moteurs ; un enregistreur du carnet MEXC Spot (maker 0 %) et son convertisseur.
- **Crypto, MEXC Futures (H-MM_AS_OFI)** : rejetée. Le spread capté est réel (+51 à +254
  ticks par transaction à 5 ms), mais le prix part contre la position juste après (−29 à −72
  ticks une seconde plus tard) : la sélection adverse coûte plus que le spread, même à maker 0 %.
- **Crypto, MEXC Spot maker 0 % (H-MM_SPOT_MEXC)** : rejetée sur 6 h de carnet enregistré en
  direct. Aucun des 96 essais ne gagne sur la moitié de développement (les 68 qui traitent
  perdent), à 5 comme à 400 ms, sur BTC comme sur ETH ; le maker gratuit ne compense pas la sélection adverse (§5).
- **Crypto, MEXC Spot protégé par le mid OKX (H-MM_LEADLAG_OKX)** : rejetée sur 4h08 de
  carnets MEXC et OKX enregistrés en même temps. Le signal OKX aide en développement à 5 ms
  (19 réglages positifs sur 36, contre 0 sur 96 sans lui), mais le test est négatif sur BTC
  (−0,0005 USDT) comme sur ETH (−0,0104 USDT) à maker 0 %, et tout est négatif à 400 ms (§5 bis).
- **Un défaut du backtest a été trouvé et corrigé en cours de route** (§3, transparence) : il
  rendait un réglage ETH faussement positif. Les résultats ci-dessous sont ceux du code corrigé.
- **Or, vraies cotations Tickmill (H-MM_XAU_TICKMILL)** : rejetée. Le moteur fonctionne de bout
  en bout (FIX 4.4, latence simulée, garde Tier 1, kill switch). Rejoué sur 10 jours de ticks
  XAUUSD du compte démo Tickmill, il perd 4,99 USD à 0,1 ms et 4,94 USD à 50 ms, puis le kill
  switch de drawdown (5 USD) l'arrête. Une cotation MT5 n'est remplie que quand le prix du
  courtier la traverse, donc quand il part contre la position : les markouts sont négatifs à
  1, 10 et 60 s (§6).
- **Sur la métrique** : le Sharpe instantané et la capture d'alpha sont mesurés et rapportés,
  mais changer de métrique ne change pas le signe : un PnL net négatif donne un Sharpe négatif.
  Le test était déjà non directionnel (teneur de marché, position plafonnée).

## 1. Le modèle

Guéant, Lehalle et Fernandez-Tapia (2013) donnent la forme fermée du modèle
d'Avellaneda-Stoikov (2008) avec inventaire borné. Avec une intensité d'exécution
λ(δ) = A·e^(−kδ) à la distance δ du mid :

    c1 = ln(1 + γ/k) / γ,   c2 = sqrt(γ / (2Ak) · (1 + γ/k)^(k/γ + 1))
    demi-spread = c1 + c2·σ/2,   décalage = c2·σ par lot d'inventaire

A et k sont calibrés sur les jours de développement (distance des transactions au mid),
σ est la volatilité à 1 s mise à jour en ligne (demi-vie 5 min). Le prix de réservation est
décalé de `ofi_weight × prévision OFI` (Cont, Kukanov et Stoikov 2014, OFI amorti sur 1 s et
normalisé par la profondeur) ; avec `pull`, le côté menacé est retiré quand le mouvement prévu
dépasse la moitié du demi-spread. C'est l'usage professionnel de l'OFI : protéger les
cotations, pas déclencher des ordres preneurs.

Code : `research/hft/mm_as_ofi.py` (crypto, numba), `src/dualquant/strategies/glft_quoter.py`
(moteurs à passerelle : Or).

## 2. Garde Tier 1 et kill switch

`native/dq_core/src/mm.rs` (Rust, entiers en point fixe, aucune allocation) contrôle chaque
cotation avant envoi, dans cet ordre : session arrêtée ; validité ; taille ; **inventaire au
pire cas** (position + ordres ouverts du même côté + nouvel ordre) ; notionnel ; collier de
prix autour du mid ; débit d'ordres par fenêtre. Le kill switch se verrouille si |position|
dépasse la limite de kill ou si la perte depuis le plus haut d'équité dépasse la limite de
drawdown : toutes les cotations sont annulées, la position est soldée par un ordre IOC réduisant
l'exposition, puis plus rien n'est envoyé.

- Latence mesurée (`cargo run --release --example bench`) : 10,6 ns en moyenne pour la garde,
  p99 53 ns, p99,9 71 ns (minuterie comprise) ; 12 ns appelée depuis numba. Largement sous la
  microseconde demandée.
- Le miroir Python (`src/dualquant/risk/mm_guard.py`) rejoue chaque décision ;
  `DualMmGuard` verrouille CHECK_ERROR à la première divergence. Test différentiel : 24 000
  appels identiques (`tests/integration/test_mm_guard.py`).
- Dans le moteur Or, la garde est branchée dans `FixOrderGateway.submit_quote` (ordres limit
  post-only, ExecInst 6) et `mark()` déclenche le kill switch de la stratégie.

## 3. MEXC Futures : H-MM_AS_OFI (48 réglages pré-enregistrés)

Données : Tardis MEXC Futures BTC_USDT, développement 2026-07-01 et 08-01, test 09-01 et
10-01 (carnet L2 complet et transactions). Grille : γ ∈ {0,01 ; 0,05 ; 0,2 ; 1} × poids OFI
{0, 1, 3} × retrait {non, oui} × latence d'ordre {5 ms (serveur à Tokyo), 400 ms (mesurée
d'ici)}. Maker 0 % pour la sélection (scénario demandé), 0,01 % (barème réel) rapporté, taker
0,04 %. File d'attente probabiliste (puissance 3), sans remplissage partiel.

Calibration : A = 0,371 transaction/s, k = 0,00923 par tick, σ = 34,1 ticks/√s, pente OFI 2,75.

| | 5 ms | 400 ms |
|---|---|---|
| Réglages qui traitent, PnL dev (maker 0 %) | 18 sur 24, tous négatifs (−1,83 à −0,07 USDT) | 20 sur 24, tous négatifs (−1,77 à −0,03 USDT) |
| Réglage choisi (meilleur PnL dev = 0 : ne traite pas) | γ = 1, sans OFI ni retrait | γ = 1, OFI ×1, sans retrait |
| PnL test maker 0 % / 0,01 % | 0 / 0 (aucune transaction) | 0 / 0 (aucune transaction) |

Le réglage à γ = 1 ne traite pas parce que son décalage d'inventaire pousse ses cotations hors
du collier de prix de la garde (refus de type 6). Diagnostic des réglages qui traitent : capture
de spread +51 à +254 ticks par transaction à 5 ms (+36 à +161 à 400 ms), markout à 1 s −29 à
−72 ticks (−37 à −292 à 400 ms), à 60 s −57 à −291 ticks. Les cotations remplies sont celles que
des acteurs plus rapides choisissent de prendre ; le flux MEXC Futures est agrégé (environ
100 ms entre deux états du carnet), ce qui borne la réactivité de l'OFI. Aucun réglage n'a de
PnL de développement positif, et le critère « PnL test > 0 à 5 ms » échoue : **rejetée**.

Transparence :
- **Défaut corrigé (trouvé sur le premier passage spot).** Pendant la latence, hftbacktest montre
  un ordre neuf avec le statut NONE et la requête NEW jusqu'à son accusé ; la boucle ne comptait
  que les ordres au statut NEW. Elle ne voyait donc pas ses cotations en vol : à 400 ms elle en
  empilait plusieurs du même côté (des milliers de refus d'inventaire, des kills) et la garde
  sous-estimait l'inventaire au pire cas. Après un kill, un seul IOC soldait la position
  du moment, et les cotations encore en vol remplies ensuite restaient en portefeuille (jusqu'à
  48 lots, quatre fois la limite), valorisées en fin de segment : un pari directionnel caché.
  Correction (`research/hft/mm_as_ofi.py`) : un ordre compte dès son envoi ; un côté n'est
  recoté qu'une fois l'ordre précédent disparu ; après un kill, la boucle annule et solde par IOC
  jusqu'à position nulle (vérifié : kill forcé, position finale 0). Les deux hypothèses ont été
  relancées avec le même plan réservé ; les résultats d'avant sont gardés
  (`mm_as_ofi_results_run2_defect.json`, `mm_spot_mexc_results_run1_defect.json`). Le passage
  défectueux donnait ETH spot à 400 ms positif en test (+0,20 USDT à maker 0 %, −0,53 USDT à
  0,01 %), avec un kill et 16 lots restants à la fin de chaque segment : ce gain venait de
  l'inventaire non soldé, pas du market making. Le verdict futures ne change pas.
- Une première exécution des futures (run 1) a été refaite après un retour à la ligne de formatage qui a
  changé l'ordre d'une somme flottante dans le calcul de l'OFI : 44 des 48 PnL de
  développement ont bougé légèrement et le réglage choisi à 400 ms est passé de (γ 1, OFI ×1,
  sans retrait ; dev +0,27 ; test −1,65 / −5,23) à celui du tableau. Le verdict est le même.
- Un essai sur un jour de développement a servi à vérifier la chaîne avant la réservation ;
  aucun jour de test n'a été lu avant.

## 4. MEXC Spot : données et préparation de H-MM_SPOT_MEXC

Frais vérifiés sur l'API officielle (`/api/v3/exchangeInfo`, 2026-10-23) : BTCUSDT et ETHUSDT
makerCommission 0, takerCommission 0,0005, tick 0,01. OKX spot ne propose pas de maker à 0 %
au barème standard ; MEXC spot est donc la venue du scénario.

Pas d'historique accessible : Tardis (MEXC Spot depuis 2026-06-25) renvoie désormais un
blocage Cloudflare depuis ce serveur, non contourné. Le carnet est donc **enregistré en direct**
depuis le WebSocket public (`scripts/record_mexc_spot.py`) : diffs L2 agrégés et transactions
toutes les 10 ms (protobuf, schémas officiels Apache 2.0), instantané REST à la connexion et
toutes les 10 min. 6 h, de 04:31 à 10:31 UTC ; développement 04:31-07:31, test 07:31-10:31
(806 Mo de trames, manifeste `research/data_manifests/mexc_spot_20261023.json`). MEXC ferme
la connexion toutes les 2 h : deux reconnexions (06:31, 08:31), chacune suivie d'une
reconstruction depuis l'instantané pris à la reconnexion ; chaque moitié est donc faite de deux
segments rejoués séparément, à inventaire nul au départ.

Reconstruction (`src/dualquant/data/mexc_spot.py`, tests `tests/unit/test_mexc_spot.py`) :
- par numéro de version : le premier diff doit couvrir la version de l'instantané + 1, chaque
  suivant doit commencer à la version précédente + 1 ; sinon c'est un trou, le carnet est
  abandonné et reconstruit depuis l'instantané suivant ;
- chaque instantané enregistré est comparé niveau par niveau au carnet reconstruit (hors
  niveaux touchés par le diff en cours) : sur les 6 h, 33 instantanés vérifiés par actif,
  0 écart à moins de 1 % du mid, 0 carnet croisé ; les 2 trous sont les reconnexions. Au-delà (≥ 3,5 % du mid sur BTC), des niveaux profonds restent
  périmés car le flux ne les met pas à jour : sans effet sur des cotations à quelques ticks ;
- l'instantané REST est servi avec 2000 niveaux par côté (5000 demandés).

Sens des transactions : le champ `tradeType` du flux agrégé ne concorde avec le côté du carnet
où la transaction s'imprime qu'une fois sur deux (52 %, quel que soit le décalage d'horloge
testé de −0,5 s à +1 s ; 54 % sur les 6 h). Il ne peut donc pas être le côté preneur documenté. Le convertisseur
utilise la règle des cotations sur le carnet reconstruit (Lee et Ready 1991) : au prix
vendeur ou au-dessus = achat, au prix acheteur ou en dessous = vente, règle du tick entre les
deux. La concordance est comptée dans le manifeste.

Latence : ce serveur reçoit le flux environ 120 ms après son `sendTime` (médiane). Deux flux
sont construits par fenêtre : `colo` (sendTime + 2,5 ms, un client hébergé près de MEXC) pour
les réglages à 5 ms, `recorded` (le flux tel que reçu ici) pour les réglages à 400 ms.

Ajustement décidé avant réservation, sur la première demi-heure de développement seulement :
sur le spot, le mid bouge de plusieurs ticks à chaque mise à jour de 10 ms ; recoter à chaque
tick d'écart faisait refuser des milliers de cotations par la limite de débit de la garde
(50 par seconde). Une cotation est donc gardée tant qu'elle reste à moins d'un quart du
demi-spread de sa cible (`requote_tolerance` = 0,25 ; 0 sur les futures, donc les résultats du
§3 sont inchangés).

## 5. MEXC Spot : résultats de H-MM_SPOT_MEXC (96 essais réservés avant la conversion)

Calibration sur le développement : BTCUSDT A = 0,141/s, k = 0,0074 par tick, σ = 54 ticks/√s ;
ETHUSDT A = 0,120/s, k = 0,119, σ = 2,9 ticks/√s. Sur BTC, le tick de 0,01 USDT est minuscule
devant les mouvements (σ ≈ 0,54 USDT/√s) : le modèle cote large et traite peu.

| | BTCUSDT 5 ms | BTCUSDT 400 ms | ETHUSDT 5 ms | ETHUSDT 400 ms |
|---|---|---|---|---|
| Réglages qui traitent (dev) | 12 sur 24 | 12 sur 24 | 20 sur 24 | 24 sur 24 |
| PnL dev des réglages qui traitent | tous négatifs | tous négatifs | tous négatifs | tous négatifs |
| Capture de spread par transaction | +249 à +601 ticks | +192 à +421 | +7,8 à +51,5 | +5,7 à +32,4 |
| Markout à 1 s | −310 à −1595 ticks | −268 à −386 | −11 à −40 | −2,9 à −24 |
| Sharpe par minute (dev) | −0,08 à −0,03 | −0,20 à −0,04 | −0,10 à −0,01 | −0,23 à +0,01 |
| Test, maker 0 % / 0,01 % (USDT) | 0 / 0 (ne traite pas) | −0,0003 / −0,0019 | 0 / 0 (ne traite pas) | −0,0083 / −0,0184 |

Aucun kill, inventaire final au plus 2 lots, aucun refus de la garde dans le code corrigé.
À 5 ms, le meilleur réglage de développement est un réglage qui ne traite pas (PnL 0) ; le
critère « PnL test > 0 à 5 ms sur BTCUSDT et ETHUSDT » échoue, le Sharpe test est ≤ 0 :
**rejetée**. Le maker à 0 % ne suffit pas : le spread capté est positif, mais le prix part contre la
transaction juste après et la perte qui suit coûte davantage.

Limite : 6 h d'un seul vendredi (2026-10-23). Un résultat positif aurait demandé des semaines
de données ; un rejet aussi net (aucun des 96 essais positif en développement) ne dépend pas de la durée.

## 5 bis. MEXC Spot protégé par OKX : résultats de H-MM_LEADLAG_OKX (72 essais réservés avant la conversion)

Même teneur de marché qu'au §5, mais le prix de réservation suit l'écart de mid OKX moins MEXC
(moins sa moyenne sur 60 s), et le côté menacé est retiré quand cet écart dépasse θ fois le
demi-spread. MEXC et OKX ont été enregistrés en même temps sur la même horloge, le
2026-10-23 de 17:43 à 21:51 UTC. Le plan prévoyait 6 h ; un redémarrage de l'hôte a coupé
l'enregistrement à 4h08. La règle réservée (première moitié développement, seconde moitié
test) s'applique telle quelle : 2h04 de chaque côté.

Calibration sur le développement : BTCUSDT A = 0,211/s, k = 0,0076 par tick, σ = 24,7 ticks/√s ;
ETHUSDT A = 0,278/s, k = 0,222, σ = 1,40 ticks/√s.

| | BTCUSDT 5 ms | BTCUSDT 400 ms | ETHUSDT 5 ms | ETHUSDT 400 ms |
|---|---|---|---|---|
| Réglages positifs en développement | 6 sur 18 | 0 sur 18 | 13 sur 18 | 0 sur 18 |
| Réglage choisi (γ, w, θ) | 0,05 / 1,0 / 0,25 | 1,0 / 0,5 / 0,25 | 0,2 / 1,0 / 0,25 | 1,0 / 1,0 / 0,25 |
| PnL développement du réglage choisi | +0,0137 | 0 (ne traite pas) | +0,0140 | −0,0535 |
| Transactions sur le test | 12 | 0 | 119 | 133 |
| Test, maker 0 % (USDT) | −0,0005 | 0 | −0,0104 | −0,0457 |
| Test, maker 0,01 % (USDT) | −0,0103 | 0 | −0,0960 | −0,1415 |

Aucun kill, aucun refus de la garde. Le signal OKX contient de l'information à 5 ms : sans lui
(§5), aucun des 96 essais n'était positif en développement ; avec lui, 19 réglages sur 36 le
sont. Mais le gain ne tient pas sur la seconde moitié : sur ETH, le dernier tiers du test
(52 transactions, markout à 1 s de −4,3 ticks) efface les deux premiers. À 400 ms, la latence
mange l'avance d'OKX et tout est négatif, ce qui confirme que l'avance mesurée (100 à 300 ms)
n'est exploitable qu'avec un client hébergé près de MEXC. Le critère « PnL test > 0 à 5 ms sur
BTCUSDT et ETHUSDT » échoue : **rejetée**.

Limite : 4h08 d'un seul vendredi soir, 12 transactions test sur BTC. Une nouvelle hypothèse
(plusieurs jours enregistrés, plan réservé à nouveau) serait nécessaire pour savoir si l'effet de
développement est réel ; ce rejet ne l'autorise pas à être re-testé sur les mêmes données.

## 6. Moteur Or (XAU/USD)

Données. Les conditions d'utilisation de Dukascopy (consultées le 2026-10-23, sections 2 à 4)
interdisent les robots et l'aspiration, la constitution d'une base de données sans accord écrit,
et limitent l'usage à un usage personnel non commercial. Rien n'est téléchargé. Le lecteur
`read_bi5` lit des fichiers `.bi5` qu'une personne aurait exportés avec l'accord de Dukascopy
(ou un flux converti au même format). Les 3 fichiers d'essai consultés plus tôt ont été
supprimés ; ils montraient un spread médian de 0,60 USD et des volumes constants, donc inutiles
pour calibrer une file d'attente.

Spread ECN dynamique (`EcnSpreadModel`) : plancher + terme de volatilité à 1 s (60 s causales),
+0,06 USD hors séances Londres/New York, borné à [0,10 ; 0,30] **USD par once**, posé sur la
grille de 0,01. Interprétation : « 0,1 à 0,3 pips » avec un pip de 0,01 USD donnerait un spread
inférieur au tick, ce qui n'existe pas ; avec un pip de 0,10 USD (convention de certains
courtiers) ce serait 0,01 à 0,03 USD, plus étroit que les ECN publiés. 0,10 à 0,30 USD est la
fourchette réaliste d'un ECN or.

Exécution FIX : cotations GLFT → `FixOrderGateway.submit_quote` (kill switch, session ACTIVE,
garde Tier 1 double Python + Rust) → octets FIX 4.4 sur `DelayedTransport` (latence aller
simulée sur l'horloge du rejeu) → `FixAcceptorSim`, qui remplit une cotation au repos à son
propre prix quand le marché rejoué la traverse. Un ordre ne peut pas être rempli avant d'avoir
atteint la venue (compté : `fills_before_latency` = 0). La passerelle refuse tout transport non
simulé.

LD4 : 100 µs aller ± 20 µs est une **hypothèse** (même salle Equinix, cross-connect, carte
réseau à contournement du noyau), pas une mesure. OnixS est commercial ; llfix (édition open
source MIT, C++, en-têtes seuls) n'est pas intégré : la passerelle FIX du projet est en Python
et un moteur C++ ne se justifie qu'une fois un hébergement LD4 et un fournisseur de liquidité
réels disponibles.

Rejeu de 6 h synthétiques (`scripts/run_xau_ecn.py --hours 6`,
`research/experiments/xau_ecn_software_test.json`) : 86 400 ticks, spread médian 0,15 USD,
70 137 cotations, 10 transactions, 0 divergence de garde, 0 transaction avant la latence,
inventaire maximal 0,02 once (limite 0,04), 0 kill. Le test de kill (`tests/integration/
test_xau_ecn.py`) vérifie qu'après déclenchement plus aucune cotation ne part et que la
position est soldée. Sans transactions réelles, seules les traversées remplissent : le PnL
(−0,15 USD) ne dit rien de la stratégie. **Verdict : SOFTWARE_TEST_ONLY.**

### Vraies cotations : H-MM_XAU_TICKMILL (pré-enregistrée avant le premier rejeu)

Données : ticks bid/ask XAUUSD du compte démo Tickmill, exportés par le terminal MT5 (artefact
`export-mt5-20` du 2026-10-17, 2026-10-05 → 2026-10-16), convertis par
`scripts/import_mt5_export.py`. Décalage serveur mesuré : +3 h (heure d'été d'Europe de l'Est),
confirmé par 9 réouvertures quotidiennes concordantes. 2 519 197 ticks lus, 2 482 817 rejoués
(`read_mt5_csv` retire les horodatages répétés et les cotations croisées ou vides). Spread du
courtier tel qu'enregistré : 0,08 USD minimum et médian, 9,92 USD maximum. Réglage unique, celui du
test logiciel, fixé avant le rejeu ; deux essais réservés (latence 0,1 et 50 ms).

| | 0,1 ms | 50 ms |
|---|---:|---:|
| PnL net (USD) | −4,99 | −4,94 |
| Commission (USD) | 1,21 | 1,16 |
| Transactions | 2 930 | 2 798 |
| Cotations envoyées | 82 569 | 79 239 |
| Écart au mid du tick de remplissage (USD/once) | −0,127 | −0,123 |
| Markout 1 s / 10 s / 60 s (USD/once) | −0,126 / −0,130 / −0,140 | −0,123 / −0,129 / −0,136 |
| Sharpe des PnL par minute | −0,136 | −0,125 |
| Kill switch (drawdown 5 USD) | 1 | 1 |
| Divergences de garde / transactions avant la latence | 0 / 0 | 0 / 0 |

Fichiers : `research/experiments/xau_mt5_0.1ms.json` et `xau_mt5_50ms.json`.

Lecture. Le mécanisme est celui d'un ordre limite MT5 sur CFD : il est rempli quand la cotation
du courtier le traverse, pas parce qu'un acheteur vient le prendre. Sans file d'attente ni
transactions, chaque remplissage arrive donc quand le prix vient de passer de l'autre côté de
l'ordre, et il continue dans ce sens (markouts plus négatifs à 60 s qu'à 1 s). Réduire la
latence de 50 ms à 0,1 ms ne change rien : la perte vient du mécanisme de remplissage, pas du
délai. Le kill switch a fait son travail : il a coupé les cotations à 5 USD de perte et envoyé
l'ordre de sortie. Les deux critères de rejet (PnL net ≤ 0 et Sharpe par minute ≤ 0 à 0,1 ms) sont
atteints : **H-MM_XAU_TICKMILL est rejetée.** Ce résultat juge la tenue de marché sur un compte
MT5 de détail ; il ne dit rien d'un ECN où l'ordre attend dans une file et se fait prendre par un
flux, ce qu'aucune donnée disponible ici ne permet de rejouer.

## 7. Ce que Roi doit fournir pour aller plus loin

1. Or : une source de ticks XAU/USD légale (accord écrit Dukascopy, ou flux d'un courtier ou
   fournisseur de liquidité ECN), idéalement avec les transactions ; un compte chez ce
   fournisseur pour la session FIX ; un hébergement à LD4 pour mesurer la latence.
   Voie ouverte le 2026-10-23 : un compte démo MetaTrader 5 (par exemple Tickmill, qui ne
   donne pas de FIX en démo : FIX réservé aux comptes d'au moins 500 000, « We do not offer a
   demo version », FAQ Tickmill consultée le 2026-10-23). `scripts/export_mt5_ticks.py`
   exporte les ticks XAU/USD du terminal (Windows, compte démo exigé, lecture seule) et
   `scripts/run_xau_ecn.py --mt5 DIR` les rejoue avec le spread réel du courtier. Les ticks
   MT5 n'ont pas de tailles : l'OFI ne voit que les mouvements de prix. Cette voie a été suivie
   (H-MM_XAU_TICKMILL, §6) et rejette la tenue de marché sur MT5 de détail. Aller plus loin
   demande un ECN avec file d'attente et transactions (FIX) : un compte d'au moins 500 000 chez
   Tickmill, ou un courtier cTrader qui donne le FIX dès la démo.
2. Crypto : un serveur AWS ap-northeast-1 (Tokyo) pour enregistrer en continu les carnets MEXC
   Spot et Futures pendant des semaines (6 h ne suffisent pas pour une validation positive) et
   pour mesurer la vraie latence d'ordre.

## Commandes

```bash
poetry run python -I scripts/record_mexc_spot.py --hours 6 --session 20261023
<venv hftbacktest>/bin/python -I research/hft/convert_mexc_spot.py --session 20261023
poetry run python -I scripts/reserve_mm_as_ofi.py --hypothesis H-MM_SPOT_MEXC --assets 2 \
  --inputs data/external/mexc_spot/20261023/frames.bin data/external/mexc_spot/20261023/snapshots.jsonl
<venv hftbacktest>/bin/python -I research/hft/run_mm_as_ofi.py --spot 20261023
<venv hftbacktest>/bin/python -I research/hft/run_mm_as_ofi.py          # futures
poetry run python -I scripts/run_xau_ecn.py --hours 6                   # Or, synthétique
python export_mt5_ticks.py --days 30                  # Or, sur le PC Windows du terminal MT5 démo
poetry run python -I scripts/run_xau_ecn.py --mt5 xau_mt5/<courtier>_<serveur>
poetry run python -I scripts/record_mexc_spot.py --hours 6 --session 20261023b &    # MEXC et OKX
poetry run python -I scripts/record_okx_spot.py --hours 6 --session 20261023b       # en même temps
poetry run python -I scripts/convert_okx_lead.py --session 20261023b
<venv hftbacktest>/bin/python -I research/hft/run_mm_as_ofi.py --spot 20261023b --lead
poetry run python -I scripts/import_mt5_export.py data/external/tickmill_mt5/export-mt5-20
poetry run python -I scripts/run_xau_ecn.py --mt5 data/external/xau_mt5/Tickmill-Ltd_export-mt5-20 --latency-ms 0.1  # puis 50
(cd native/dq_core && cargo run --release --example bench)
```
