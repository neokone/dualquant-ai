# Pré-enregistrement H-MICROPRIX_STOIKOV_BTC_OKX (écrit le 2026-11-02 09:08 UTC, avant calcul)

Question : le micro-prix de Stoikov (2018) prédit-il mieux le mid futur de BTC-USDT que le
« micro-prix » pondéré par les tailles actuellement codé (`research.microstructure.micro_price`)
et que le mid ? Et l'écart prédit couvre-t-il un coût ?

- Données : enregistrement Tokyo OKX Spot `bbo-tbt` BTC-USDT, release `tokyo-l2`, fichier
  `okx_spot__20261031T035622Z__v2.tar.xz` (premier fichier BTC disponible, choisi avant calcul).
- Horloge : échantillonnage toutes les 100 ms (dernière cotation connue), tick 0,1 USDT.
- Découpage : 60 % premiers en temps = estimation (g ajusté, n_imb = 10, n_spread = 2,
  K = {−1, −0,5, 0,5, 1} tick, comme le code de référence de Stoikov), 40 % derniers = test.
- Horizons : 1 s, 5 s, 30 s. Critère : erreur quadratique moyenne hors échantillon de
  mid(t+h) − estimateur(t), pour mid, mid pondéré, micro-prix de Stoikov.
- Verdict : VERIFIED (prédiction) seulement si Stoikov bat les deux autres aux trois horizons
  sur la partie test. Utilité commerciale : |g| moyen comparé au coût taker OKX 0,10 % et au
  demi-écart ; si |g| < coût, la pièce sert au placement des ordres passifs (réservation du
  quoter), pas à un signal taker.
- Placebo : g ajusté sur données où l'imbalance est permutée au hasard (graine 20261102) ;
  il ne doit rien prédire.

## Addendum 1 (09:14 UTC, après lecture des données, avant tout résultat de prédiction)

Le fit a refusé n_spread = 2 : sur OKX BTC-USDT l'écart vaut 1 tick dans 99,6 % des cotations
(34 598 / 34 750 sur 2,86 h), l'état « écart 2 ticks » est vide en estimation. On passe à
n_spread = 1 (les pas qui passent par un écart ≥ 2 sont écartés, biais noté). Deuxième lieu
ajouté avec les mêmes règles : Binance Spot `bookTicker` BTCUSDT, fichier
`binance_spot__20261031T035622Z__v2.tar.xz` (même plage horaire).
