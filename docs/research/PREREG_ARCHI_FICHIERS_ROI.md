# Pré-enregistrement H-ARCHI_FICHIERS_ROI (02/11/2026, 08:50 UTC, avant tout calcul)

Source : fichiers déposés par Roi le 02/11 (note « Scalping HFT Gold Architecture », analyse
« RTH VWAP, ORB+GEX+LVN… », analyse vidéo market makers, scan du 31/10 pages 1-25 : retour à la
moyenne, demi-vie OU, ADF, arbitrage statistique, volatilité réalisée). L'architecture testée est
celle que l'analyse PDF recommande : filtre de régime -> contexte VWAP RTH -> signal -> stop ATR.

## Règles (aucun réglage après calcul)
- Barres M5 agrégées sur bornes alignées depuis M1. Séance RTH New York 09:30-16:00 heure locale
  (zoneinfo America/New_York, heure d'été réelle). Décision sur barre close, entrée à l'ouverture suivante.
- VWAP RTH ancré à 09:30 NY : prix typique (H+L+C)/3 pondéré par le volume (or : volume en ticks MT5,
  proxy déclaré ; BTC : volume réel Binance).
- Régime (scan p. 9 et 13) : régression glissante sur 60 barres M5 de dS_t = a + b S_{t-1}, S = prix - VWAP.
  RANGE si t(b) < -2,86 (ADF 5 %, sans retards) et demi-vie ln2/-b <= 12 barres ; sinon TENDANCE.
- RANGE -> retour à la moyenne (scan p. 5) : z = S / écart-type(S, 60 barres). |z| >= 2 -> position vers
  le VWAP. Sortie quand z repasse 0, stop à 1,5 ATR(14, M5) de l'entrée, ou 60 min, ou 16:00 NY.
- TENDANCE -> ORB 15 min : plage 09:30-09:45 NY. Clôture M5 au-delà de la plage, du même côté que le
  VWAP -> entrée dans ce sens. Stop au bord opposé de la plage (ou 1,5 ATR si plus proche), cible 2 R,
  sortie 16:00 NY. Un ORB par jour.
- Une position à la fois. Stop prioritaire sur la cible dans la même barre ; saut au-delà du stop = sortie à l'ouverture.

## Exclus, déclarés (pas réfutés ici)
- GEX : il faut l'historique des options CME OG, absent. LVN/absorption/OBI/micro-prix : il faut un vrai
  carnet ou un vrai volume ; OBI/micro-prix/OFI déjà testés sur le carnet Bybit XAUUSDT (REJECTED 30/10).
  Arbitrage de latence CME->spot : il faut le flux GC (Databento). Niveaux 369 : numérologie, non testés.

## Données et coûts
- Or : MT5 Dukascopy XAUUSD M1 2020-01 -> 2026-08 ; coût = écart de la barre + 0,40 $/oz de commission.
  Développement 2020-2023, test 2024-2026.
- BTC : Binance BTCUSDT 1 m 2023-01 -> 2026-09 ; coûts : MT5 Dukascopy 59 $/BTC, Binance perp taker 0,10 %
  aller-retour, maker 0,04 %. Développement 2023-2024, test 2025-2026.
- Placebos : même machinerie, sens inversé ; et sens tiré au hasard (graine 20261102).

## Décision écrite d'avance
ACCEPTÉ pour la démo seulement si, au coût réaliste du moteur (or : Dukascopy ; BTC : 0,10 %) :
espérance nette > 0 en développement ET en test, t > 2 sur l'ensemble, au moins 70 % des années
positives, et la règle bat le placebo inversé. Sinon REJETÉ, sans réglage après coup.

## Résultat partie 1 (calculé 08:39 UTC) : REJETÉ — voir RESULTATS plus bas.

# Addendum H-VRP_REGIME (02/11/2026, 08:45 UTC, avant calcul)

Source : vidéo « Market Makers » (dΠ ≈ ½ΓS²(σ²_impl − σ²_réelle)dt) et l'analyse PDF : « si la
volatilité réalisée dépasse l'implicite, mode cassure/momentum (la re-couverture gamma des teneurs de
marché alimente la tendance) ; si le marché est calme, mode range ».
- Implicite : or = GVZ (CBOE, FRED GVZCLS), clôture du jour US précédent ; BTC = DVOL Deribit, clôture
  de l'heure précédente.
- Réalisée : sqrt(somme des 12 derniers r² M5 × barres par an / 12) ; barres par an : or 252×276, BTC 365×288.
- Séance RTH NY, mêmes exécution et coûts que la partie 1.
- RV > IV : momentum 1 h, sens = signe(c_t − c_{t−12}), sortie après 12 barres ou stop 1,5 ATR(14).
- RV <= IV : retour au VWAP RTH si |z| >= 2, z = (prix − VWAP) / écart-type sur 24 barres ; sortie au
  VWAP, stop 1,5 ATR, 60 min ou 16:00 NY.
- Même décision écrite d'avance que la partie 1.

## Résultat addendum H-VRP_REGIME (08:44 UTC) : REJETÉ.

# Addendum 2 — H-ARCHI_V2_USAGE_STANDARD (02/11/2026, 08:58 UTC, avant calcul)

Pourquoi : la v1 n'a pas placé les éléments comme les praticiens. Trois écarts, relevés sur la façon
d'utiliser l'outil et non sur le PnL (exception : la part RANGE de 3 % est un diagnostic du filtre) :
1. L'or se traite sur la séance COMEX, pas sur l'ouverture des actions. Séance régulière (« pit ») de
   l'or COMEX : 08:20-13:30 heure de New York. L'ORB de Crabel (1990, *Day Trading with Short Term
   Price Patterns and Opening Range Breakout*) et celui de Zarattini-Barbon-Aziz (2023, SSRN 4416622)
   s'ancrent sur l'ouverture de la séance du marché traité.
2. Le type de journée (tendance ou range) se décide AVANT l'ouverture, sur la séance précédente
   (classification des journées de Crabel) ; un filtre glissant de 60 barres dans la séance ne répond
   qu'après 5 h.
3. La prime de variance se mesure à horizons égaux : implicite à 30 jours contre réalisée sur environ
   un mois (Bollerslev, Tauchen et Zhou 2009, RFS 22(11), « Expected Stock Returns and Variance Risk
   Premia » : réalisée = somme des carrés des rendements intrajournaliers sur le mois).

Règles :
- Séances : or 08:20-13:30 NY (COMEX) ; BTC 09:30-16:00 NY (pas de séance officielle ; l'ouverture
  américaine concentre le volume). VWAP ancré à l'ouverture de la séance.
- Réalisée RV21 = sqrt(252/21 × somme des r² M5 sur les 21 dernières séances complètes) (or) ;
  BTC : sqrt(365/21 × somme sur 21 jours UTC complets). Implicite : GVZ clôture de la veille ; DVOL
  dernière valeur connue avant l'ouverture.
- ADF de la veille : régression ΔS = a + b S_{t−1} sur les clôtures M5 de la séance précédente, S = prix − VWAP.
- Journée RANGE si t(b) < −2,86 ET RV21 < IV ; sinon TENDANCE.
- TENDANCE : ORB 5 min de Zarattini : sens de la 1ère barre M5 de la séance (clôture vs ouverture),
  entrée à l'ouverture de la barre suivante, stop à l'extrême opposé de cette 1ère barre, cible 10 R,
  sortie en fin de séance. Un trade par jour.
- RANGE : retour au VWAP, |z| >= 2 avec z = (prix − VWAP)/écart-type 24 barres, sortie au VWAP, stop
  1,5 ATR(14), 60 min ou fin de séance.
- Coûts, placebos, coupures dev/test et décision : identiques à la partie 1. Rien d'autre ne sera essayé.

## Résultat addendum 2 (09:05 UTC) : REJETÉ.

# Addendum 3 — H-T4F_SWEEP_MSS_FVG (02/11/2026, 09:10 UTC, avant calcul)

Source : scan du 31/10, pages 26-44 (méthode T4F, partie exécution) : swing protégé M15, balayage de
liquidité, changement de structure, première FVG, entrée au milieu de la FVG. Les niveaux « 369 »
(racine numérique du prix) ne sont pas codés ; la liquidité est le swing M15, comme en ICT standard.
- Or M1 2020-2026 seulement (la méthode est écrite pour XAUUSD). Fenêtre 07:00-20:00 UTC.
- Swing M15 : fractal 2 barres de chaque côté, connu 2 barres M15 après.
- Balayage haut : une barre M1 dépasse le dernier swing haut M15 connu puis clôture dessous. (Bas : symétrique.)
- Changement de structure : dans les 30 barres M1 suivantes, une clôture sous le plus bas des 10 barres
  M1 qui précèdent le balayage.
- FVG : première FVG baissière (haut[k] < bas[k−2]) entre le balayage et le changement de structure.
  Ordre limite au milieu de la FVG, valable 30 barres après le changement de structure.
- Stop au-dessus de l'extrême du balayage ; cible 2 R ; sortie au temps 120 min. Un trade à la fois.
- Coût : écart de la barre d'entrée + 0,40 $/oz. Placebos inversé et hasard. Même décision écrite d'avance.
