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
