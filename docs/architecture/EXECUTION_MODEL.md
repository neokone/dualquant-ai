# Modèle d'exécution des moteurs A et B (Phase 4)

Implémentation : `src/dualquant/engines/runner.py`, `src/dualquant/simulation/`, `src/dualquant/instruments/`. Tests : `tests/integration/test_engine_runs.py`, `tests/isolation/test_engine_runs_isolation.py`, `tests/unit/test_instruments.py`, `tests/unit/test_simulation_parts.py`.

## Chaîne d'une exécution

1. Validation : moteur ↔ instrument, champs de spec requis non `UNKNOWN`, fréquence de barres entière en minutes, stratégie protégée par la porte de marge.
2. Instrument Nautilus construit depuis la spec versionnée (`config/instruments/*.yaml`) ; frais multipliés selon le scénario.
3. Barres OHLCV converties en **5 cotations bid/ask par barre** : ouverture juste après la latence d'ordre (latence + 1 ms), premier et second extrêmes puis clôture à 1/4, 2/4 et 3/4 de la barre, et une marque de clôture à l'heure exacte de clôture qui répète la clôture. Le spread de la spec (× scénario) est toujours payé. Nautilus traite les données avant les minuteries à horodatage égal et compte une cotation horodatée à la clôture dans la barre qui se clôture : la décision tombe donc à la clôture, et un ordre au marché envoyé à ce moment est exécuté à l'**ouverture de la barre suivante**, que ce soit en backtest ou en paper. Jusqu'à la version de résultats 1, la cotation d'ouverture était horodatée au début de la barre : la décision voyait déjà l'ouverture suivante, et les ordres au marché étaient exécutés au premier extrême intrabarre, un quart de barre plus tard (biais dont le signe dépend du sens de la barre). `dualquant.RESULTS_VERSION` entre dans chaque identifiant de run.
4. Une instance `BacktestEngine` neuve par exécution : `TraderId`, venue, compte MARGIN, cache et module de portage propres. Rien n'est partagé entre A et B.
5. Exécution avec latence (`LatencyModel`) et glissement d'un tick probabiliste (`FillModel`, seed dérivée et enregistrée).
6. Rapport : PnL de trading, spread estimé, PnL brut au mid estimé, commissions, portage (funding/swaps), PnL net, empreinte des fills, refus de la porte, drapeaux de validation.

## Choix conservateurs déclarés

| Sujet | Règle | Drapeau de rapport |
|---|---|---|
| Ordre intrabar inconnu | barre baissière O→H→L→C, haussière O→L→H→C | `INTRABAR_PATH_ASSUMED` |
| Spread | jamais nul, au moins 1 tick | — |
| Glissement | inclus dans le prix exécuté, non séparable | `SLIPPAGE_INCLUDED_IN_TRADING_PNL` |
| Valeurs de spec non vérifiées | listées une par une | `SPEC_ASSUMPTION:<champ>` |
| Données synthétiques | aucune affirmation de marché | `SYNTHETIC_DATA` |

## Constats sur Nautilus Trader 1.231 (vérifiés par test)

1. **Levier implicite x10** : sans `default_leverage`, Nautilus divise `margin_init` par 10. Le runner force `default_leverage=1`, car la marge de la spec encode déjà le levier de la venue.
2. **Marge non bloquante** : un ordre au marché est rempli même si la marge initiale dépasse le solde libre (le montant bloqué est simplement plafonné). D'où `MarginGateMixin` : toute stratégie DualQuant soumet ses ordres à cette porte, qui refuse en fail-closed (`GATE_MARGIN_INSUFFICIENT`, `GATE_ERROR:*`). Un ordre qui réduit l'exposition reste autorisé.
3. **Funding et swaps non comptabilisés par le moteur** : `CarryCostModule` débite/crédite le compte à chaque échéance (8 h pour le perpétuel, quotidien à 21 h UTC triplé le mercredi pour l'Or), taux positif payé par le côté détenteur. Avec une série de funding observée (`EngineRunSpec.funding`), les longs paient le taux observé et les shorts le reçoivent à chaque règlement ; un règlement absent arrête le run (`FUNDING_MISSING`).
4. **Positions NETTING** : Nautilus réutilise l'identifiant de position. Les cycles précédents sont dans `cache.position_snapshots()` et sont inclus dans les frais, l'exposition et le rapprochement du ledger (corrigé en Phase 7).

## Constat de faisabilité (spec §1, §6)

Avec les specs supposées, **20 USD ne permettent pas d'ouvrir le lot minimal XAUUSD** (0,01 lot = 1 oz ≈ 2 000 USD de notionnel, 5 % de marge ≈ 100 USD) : test `test_gold_with_20_usd_cannot_open_minimum_lot`. Le moteur A peut ouvrir 1 contrat (0,0001 BTC ≈ 6 USD de notionnel). Ce constat devra être confirmé avec les spécifications réelles du courtier retenu.

## Limites restantes

- Pas de liquidation simulée explicite ni de prix de mark/index distinct : à implémenter avant toute validation à levier élevé.
- Le moteur de risque DualQuant (`RiskEngine`) n'est pas encore branché dans la porte : il le sera avec l'interface de stratégie (Phase 5).
- Sessions et jours fériés de l'Or non modélisés ; swaps de l'Or constants supposés. Le funding du moteur A est observé sur données réelles et constant sur données synthétiques.
