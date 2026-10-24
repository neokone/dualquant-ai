# Sources

Seules les sources réellement consultées sont listées comme « consultée ». Les autres sont des pistes à vérifier.

| Source | Type | Version | Consultée le | Usage | Impact |
|---|---|---|---|---|---|
| Index PyPI (`pip index versions`) | registre officiel | — | 2026-10-16 | dernières versions des candidats | versions figées en §1 de la note |
| Métadonnées installées (`pip show -v`, `importlib.metadata`) | paquet officiel | voir note | 2026-10-16 | licences et dépendances | contrainte pandas<3 |
| `arcticdb-6.28.0.dist-info/licenses/LICENSE.txt` | licence officielle | 6.28.0 | 2026-10-16 | conditions BSL 1.1 | point juridique §3 |

## À consulter (non encore lues dans ce projet)

- Documentation officielle Nautilus Trader : https://nautilustrader.io/docs/
- Documentation officielle ArcticDB : https://docs.arcticdb.io/
- Documentation officielle DuckDB : https://duckdb.org/docs/
- Publications originales sur la validation anti-surajustement (références exactes à établir).

## R&D stratégies (consultées le 2026-10-22, résumés publiés ; détail dans `docs/research/RND_HOURLY.md`)

| Source | Type | Usage |
|---|---|---|
| Moskowitz, Ooi, Pedersen (2012), *JFE* 104, DOI 10.1016/j.jfineco.2011.11.003 | article à comité | H-TSMOM |
| Kim, Tse, Wald, « Time Series Momentum and Volatility Scaling » (résumé via https://quantpedia.com/deconstructing-the-time-series-momentum-strategy/) | document de travail | limite de H-TSMOM |
| Liu, Tsyvinski (2021), *RFS* 34(6), DOI 10.1093/rfs/hhaa113 ; NBER w24877 | article à comité | H-TSMOM |
| Shen, Urquhart, Wang (2022), *Financial Review* 57(2), DOI 10.1111/fire.12290 | article à comité | H-INTRADAY_MOM |
| De Nicola (2021), *Ledger* 6, https://ledger.pitt.edu/ojs/ledger/article/view/213 | article à comité | H-ST_REVERSAL |
| Corbet, Katsiampa (2018), https://shura.shu.ac.uk/23470/ | article | H-ST_REVERSAL (variante long seul) |
| Quantpedia, https://quantpedia.com/are-there-seasonal-intraday-or-overnight-anomalies-in-bitcoin/ | praticien | H-TIME_OF_DAY |
| Baur, Cahill, Godfrey, Liu, https://research-repository.uwa.edu.au/en/publications/bitcoin-time-of-day-day-of-week-and-month-of-year-effects-in-retu/ | document de travail | contre-preuve de H-TIME_OF_DAY |
| Schmeling, Schrimpf, Todorov, BIS WP 1087, https://www.bis.org/publ/work1087.htm | banque centrale | portage spot / perpétuel testé sur MEXC (H-FUNDING_CARRY, non validé) |
| He, Manela, Ross, von Wachter, arXiv 2212.06888 | prépublication | arbitrage de funding testé sur MEXC (H-FUNDING_CARRY, non validé) |
| arXiv 2510.14435, « Cryptocurrency as an Investable Asset Class: Coming of Age » | prépublication, source secondaire | baisse du Sharpe du portage, à vérifier |
| Hummingbot, https://docs.hummingbot.org/strategies/spot-perpetual-arbitrage | open source | architecture d'un futur moteur à deux jambes |
| Moreira, Muir (2017), *JF* 72(4) ; NBER w22208 | article à comité | piste : pondération par la volatilité |
| Interactive Brokers, https://www.interactivebrokers.com/campus/trading-lessons/trading-spot-gold-and-silver-using-ibkrs-tws/ | courtier, officiel | minimum 1 once sur XAUUSD spot |
| Tickstory, https://tickstory.com/dukascopy-historical-data-available-date-ranges | outil tiers | profondeur XAUUSD Dukascopy, conditions à vérifier |
| MEXC Futures API publique (`contract/detail`, `kline`, `funding_rate/history`) | officiel | données et frais au 2026-10-22 |

L'API publique Binance refuse les requêtes depuis l'emplacement de ce conteneur (conditions
d'éligibilité de Binance) : elle n'est pas utilisée, et aucun contournement n'est tenté.

## R&D HFT (consultées le 2026-10-22 ; DOI vérifiés sur Crossref ; détail dans `docs/research/HFT_STRATEGY_RND.md`)

| Source | Type | Usage |
|---|---|---|
| Cont, Kukanov, Stoikov, « The Price Impact of Order Book Events », *J. Financial Econometrics* 12(1), DOI 10.1093/jjfinec/nbt003 | article à comité | H-OFI_TAKER |
| Stoikov, « The micro-price », *Quantitative Finance* 18(12), DOI 10.1080/14697688.2018.1489139 | article à comité | micro-price |
| Avellaneda, Stoikov (2008), *Quantitative Finance* 8(3), DOI 10.1080/14697680701381228 | article à comité | H-MM_GLFT |
| Guéant, Lehalle, Fernandez-Tapia, *Mathematics and Financial Economics* 7(4), DOI 10.1007/s11579-012-0087-0 | article à comité | H-MM_GLFT |
| Makarov, Schoar (2020), *J. Financial Economics* 135(2), DOI 10.1016/j.jfineco.2019.07.001 | article à comité | H-XVENUE_ARB |
| Budish, Cramton, Shim (2015), *QJE* 130(4), DOI 10.1093/qje/qjv027 | article à comité | H-XVENUE_ARB (course à la latence) |
| hftbacktest 2.4.4 (MIT), tutoriel GLFT, https://hftbacktest.readthedocs.io/ | code open source | backtest maker avec file d'attente ; remise −0,005 % supposée par le tutoriel |
| Hummingbot `hummingbot/strategy/avellaneda_market_making/` (master, raw.githubusercontent.com) et https://hummingbot.org/strategies/v1-strategies/avellaneda-market-making/ | code open source | paramètres γ, α, κ, cible d'inventaire |
| Nautilus Trader 1.231.0, `nautilus_trader/examples/strategies/` (`orderbook_imbalance.py`, `market_maker.py`, `volatility_market_maker.py`, `grid_market_maker.py`) | code open source (paquet installé) | implémentations de référence |
| Tardis.dev, https://docs.tardis.dev/historical-data-details/ (mexc-futures, okex-swap, bitget-futures) | fournisseur de données | jours gratuits, emplacement des serveurs (AWS ap-northeast-1) |

## Market making et moteur Or (consultées le 2026-10-23 ; détail dans `docs/research/MM_AS_OFI_XAU_ECN.md`)

| Source | Type | Usage |
|---|---|---|
| Cont, Kukanov, Stoikov (2014), DOI 10.1093/jjfinec/nbt003 | article à comité | OFI de protection des cotations (H-MM_AS_OFI, H-MM_SPOT_MEXC) |
| Guéant, Lehalle, Fernandez-Tapia (2013), DOI 10.1007/s11579-012-0087-0 | article à comité | forme fermée GLFT |
| Lee, Ready (1991), « Inferring Trade Direction from Intraday Data », *J. Finance* 46(2), DOI 10.1111/j.1540-6261.1991.tb02683.x | article à comité | sens des transactions MEXC Spot (règle des cotations et du tick) |
| MEXC Spot API v3, `/api/v3/exchangeInfo` et `/api/v3/depth` | officiel | frais maker 0 % / taker 0,05 %, tick 0,01, instantanés du carnet |
| MEXC, https://github.com/mexcdevelop/websocket-proto (Apache 2.0) | officiel, code | schémas protobuf du WebSocket spot (diffs agrégés, transactions) |
| Dukascopy, conditions d'utilisation (sections 2 à 4) | officiel | interdiction des robots et de la constitution de bases : aucune donnée téléchargée |
| Coreware llfix, édition open source (MIT) | code open source | moteur FIX C++ envisagé, non intégré |
| OnixS FIX Engine | commercial | non retenu (licence) |
