# DualQuant : fichiers de Roi du 02/11/2026, ce qui a été testé et le résultat

Moteurs visés : BTC seul et or (XAUUSD). Données réelles :
- **Or :** MT5 Dukascopy M1, 2020-01 à 2026-08.
- **BTC :** Binance 1 m, 2023-01 à 2026-09.

Tous les coûts sont inclus. Les règles ont été écrites avant tout calcul (`docs/research/PREREG_ARCHI_FICHIERS_ROI.md`).

## Ce que chaque fichier est devenu

| Fichier | Contenu | Traitement |
|---|---|---|
| Note « Scalping HFT Gold Architecture » | OBI, micro-prix, VPIN, OFI, arbitrage de latence CME→spot, Avellaneda-Stoikov, stat-arb | OBI, micro-prix, OFI, VPIN et A-S déjà testés (30/10, carnet Bybit XAUUSDT) : rejetés. L'arbitrage de latence demande le flux CME GC (Databento) : non testable sans ce compte. |
| PDF « RTH VWAP, ORB+GEX+LVN… » | Architecture : régime ADF/OU → VWAP RTH → ORB ou retour à la moyenne → stop ATR | Codée et testée (partie 1) : **rejetée**. |
| PDF « Analyse vidéo market makers » + vidéo partie 35 | PnL d'un teneur de marché ; volatilité réalisée contre implicite | Codé et testé (H-VRP_REGIME, avec GVZ et DVOL réels) : **rejeté**. |
| Vidéo partie 38 | Smile de volatilité, Black-Scholes, bissection | Cours d'options. Aucune règle de trading au comptant n'en sort. |
| Scan du 31/10, p. 1-25 | Retour à la moyenne (z-score), demi-vie OU, ADF, corrélation, stat-arb, volatilité réalisée, momentum | ADF, OU et z-score sont dans la partie 1. Le stat-arb or/argent demande l'historique XAG M1 (export MT5 sur ton PC). |
| Scan p. 26-44 | Niveaux 369 (T4F) | Numérologie, sans base mesurable : non codé. |
| EA DualQuant_Nuclear_HFT_XAUUSD.mq5 | RSI(7) + EMA 200 + OBI, panier de 8 ordres | Rejoué fidèlement : **perd**. Ses défauts sont listés plus bas. |

## Résultats (net par trade, après coûts)

| Test | Or ($/oz) | BTC ($/BTC, taker 0,10 %) | BTC (maker 0,04 %) | Années positives | Placebo inversé |
|---|---|---|---|---|---|
| EA de Roi, M1, tel qu'écrit | −0,45 (t −13) | −52 (MT5) | — | or 0/7 | perd autant |
| EA corrigé (croisement sur barres closes), M1 | −0,48 (t −32) | −36 (MT5) | coût 15 $ : −5,7 | 0/7 et 0/4 | perd autant |
| Partie 1 : régime ADF/OU + VWAP RTH + ORB + retour à la moyenne | −0,85 (brut −0,25) | −72,5 (brut −5) | −32 | 0/7 et 0/4 | perd autant |
| H-VRP_REGIME : réalisée > implicite → momentum, sinon retour au VWAP | −0,60 (brut ≈ 0) | −64 (brut +4,7) | −23 | 0/7 et 0/4 | perd autant |

Lecture :
- Aucune règle n'a d'espérance positive après coûts, ni sur la période de développement ni sur celle de test.
- Le sens inversé et le sens tiré au hasard perdent autant que la règle : les signaux ne prédisent pas la direction.
- Le meilleur brut est le momentum du BTC quand la volatilité réalisée dépasse l'implicite, environ +9 $ par trade. C'est trop peu face à 30 $ de coût en maker et 75 $ en taker.

## Défauts de l'EA (si tu le gardes)

1. **Croisement du RSI :** il compare la barre close (`rsi[1]`) à la barre qui vient de s'ouvrir (`rsi[0]`). Avec ouverture = clôture précédente, le RSI ne change pas, donc le croisement n'arrive que sur un gap (5 644 trades au lieu de 29 870 en M1). Il faut comparer `rsi[2]` à `rsi[1]`.
2. **OBI :** sur MT5 or, le carnet n'a pas de vraies tailles (Dukascopy : taille constante), donc l'OBI ne mesure rien. Si `MarketBookGet` échoue, le filtre laisse passer (`return true`).
3. **Panier de 8 ordres identiques :** c'est une seule position 8 fois plus grosse, avec 8 commissions.
4. **Aucun stop côté serveur** (`Buy(lot, _Symbol, 0, 0, 0)`) : si le terminal ou le VPS se coupe, la position n'a plus de protection.
5. **Coupe-circuit :** la perte est mesurée par rapport au solde, pas au plus haut de l'equity. De plus, il est oublié au redémarrage (variable en mémoire).
6. **Objectif et stop du panier :** ils sont recalculés avec la taille de lot du moment, pas celle de l'ouverture. Ils dérivent donc avec l'equity.
7. **`m_position.Commission()` :** il est déprécié en MQL5 et vaut 0 chez la plupart des courtiers. Le PnL ignore donc la commission.
8. **`InpMaxSpreadPoints = 250` :** sur un or à 3 décimales, cela fait 0,25 $, alors que l'écart médian Dukascopy 2025-26 est de 0,44 $. Le garde bloque donc presque tout.

## Ce qui reste vraiment non testé, et ce qu'il faut pour le tester

- **Arbitrage de latence CME GC → spot :** le flux CME GC tick par tick (Databento, 125 $ de crédit offert à l'inscription). Seul Roi peut ouvrir ce compte.
- **Stat-arb or/argent (scan p. 9-14) :** l'export XAGUSD M1 depuis MT5 sur le PC de Roi (même script que l'or).
- **GEX :** l'historique daté des options CME OG. Il n'existe pas en accès gratuit.
