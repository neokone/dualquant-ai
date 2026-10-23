# Portage du funding spot / perpétuel sur MEXC (H-FUNDING_CARRY, 2026-10-23)

Acheter le spot et vendre le perpétuel du même actif, même nominal : la position ne dépend pas
du prix et encaisse le funding quand il est positif. Une seule règle, fixée et réservée avant
tout calcul (`research/hypotheses/H-FUNDING_CARRY.yaml`, plan `1f68e773…c0aa`, 9 essais) :
à chaque règlement, moyenne des 21 derniers taux ; entrée si elle dépasse le coût aller-retour
divisé par 21, sortie si elle passe sous 0.

## Réponse courte

- **Scénario maker** (spot 0 %, perpétuel 0,01 %, 1 pb de glissement par jambe et par côté) :
  portefeuille des 9 cryptos **+2,0 % par an** sur le capital (spot + marge à 2x), Sharpe
  quotidien 5,7, perte maximale 0,14 % du capital, les deux moitiés de la période positives.
  Les critères de rejet pré-enregistrés (rendement ≤ 0, Sharpe < 1) ne sont **pas** atteints.
- **Mais ce n'est pas exploitable tel quel** : le rendement est **inférieur au dépôt USDT à
  4 %** pris comme référence, et sur 6 des 9 actifs le perpétuel a monté de plus de 50 %
  pendant une position : une vente à découvert à 2x sans rééquilibrage aurait été liquidée
  (ETH +105 %, NEAR +235 %, ZEC +256 %). Verdict : **NOT_VALIDATED**.
- **Scénario preneur** (0,05 % / 0,04 %, 2 pb) : le funding moyen (BTC ≈ 0,0035 % par 8 h)
  ne dépasse jamais le seuil de coût : **aucune position**, PnL 0.
- Un rééquilibrage de marge (vendre du spot pour recharger la marge) rendrait la stratégie
  exécutable, mais avec une marge à 1x le rendement tombe mécaniquement vers 1,5 % par an,
  encore plus loin de la référence. Cette piste n'est pas poursuivie.

## Données

- Funding observé MEXC (`data/raw/mexc/*_funding_*`), 2025-04-30 → 2026-10-22, règlements
  toutes les 8 h sur les 9 actifs.
- Clôtures horaires du perpétuel (`*_USDT_Min60_*`, déjà acquises) et du spot, acquises par
  `scripts/acquire_mexc_spot_klines.py` (API publique `/api/v3/klines`, fenêtres de 500 h car
  l'API n'en rend pas plus par appel) : 13 007 barres par actif, 0 heure manquante. Aucune barre
  manquante sur la période testée ; une barre manquante garderait la dernière clôture et serait
  comptée (`missing_bars`).
- Exécution à la clôture de l'heure qui suit le règlement déclencheur : aucune décision n'utilise
  un prix postérieur. Funding encaissé = taux × quantité du perpétuel × prix au règlement.

## Résultats par actif (scénario maker, capital 1,5 USD par actif)

Montants en centièmes d'USD (pour 1 USD de nominal par jambe).

| Actif | Positions | Jours en position | Funding | Écart de base | Frais | Rend./an % | Sharpe | Hausse max du perp % |
|---|---|---|---|---|---|---|---|---|
| BTC | 4 | 407 | 6.44 | +0.05 | 0.24 | 2.9 | 10.5 | +45 |
| ETH | 6 | 372 | 6.16 | -0.01 | 0.38 | 2.6 | 8.0 | +105 |
| SOL | 14 | 273 | 2.81 | +0.42 | 0.84 | 1.1 | 3.2 | +38 |
| XRP | 7 | 231 | 2.76 | +0.17 | 0.41 | 1.2 | 3.3 | +57 |
| DOGE | 9 | 400 | 4.52 | +0.08 | 0.51 | 1.9 | 3.9 | +37 |
| AVAX | 13 | 291 | 4.33 | +0.18 | 0.78 | 1.7 | 2.0 | +94 |
| NEAR | 12 | 417 | 5.81 | +0.46 | 0.75 | 2.5 | 1.7 | +235 |
| AAVE | 11 | 399 | 6.73 | -0.07 | 0.67 | 2.7 | 2.8 | +122 |
| ZEC | 12 | 280 | 3.77 | +0.05 | 0.87 | 1.4 | 0.8 | +256 |

Portefeuille : +0,392 USD sur 13,5 USD en 534 jours, première moitié +0,222, seconde +0,170.

## Contrôles

- Le funding encaissé recoupe la somme brute des taux pendant les positions (BTC 0,0606 pour
  0,0644 encaissé ; l'écart vient du nominal du perpétuel qui suit le prix, ici en hausse).
- L'écart de base reste petit (≤ 0,5 centième par actif) : la couverture spot / perpétuel tient.
- Le Sharpe élevé reflète des PnL quotidiens très réguliers ; il ne mesure pas le risque de
  liquidation, rapporté à part (dernière colonne).

## Reproduire

```
poetry run python -I scripts/acquire_mexc_spot_klines.py
poetry run python -I scripts/run_funding_carry.py
```

Résultats : `research/experiments/funding_carry_results.json` (détail de chaque position).
