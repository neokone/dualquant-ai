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
| Schmeling, Schrimpf, Todorov, BIS WP 1087, https://www.bis.org/publ/work1087.htm | banque centrale | portage, non testé (deux jambes) |
| He, Manela, Ross, von Wachter, arXiv 2212.06888 | prépublication | arbitrage de funding, non testé |
| arXiv 2510.14435, « Cryptocurrency as an Investable Asset Class: Coming of Age » | prépublication, source secondaire | baisse du Sharpe du portage, à vérifier |
| Hummingbot, https://docs.hummingbot.org/strategies/spot-perpetual-arbitrage | open source | architecture d'un futur moteur à deux jambes |
| Moreira, Muir (2017), *JF* 72(4) ; NBER w22208 | article à comité | piste : pondération par la volatilité |
| Interactive Brokers, https://www.interactivebrokers.com/campus/trading-lessons/trading-spot-gold-and-silver-using-ibkrs-tws/ | courtier, officiel | minimum 1 once sur XAUUSD spot |
| Tickstory, https://tickstory.com/dukascopy-historical-data-available-date-ranges | outil tiers | profondeur XAUUSD Dukascopy, conditions à vérifier |
| MEXC Futures API publique (`contract/detail`, `kline`, `funding_rate/history`) | officiel | données et frais au 2026-10-22 |

L'API publique Binance refuse les requêtes depuis l'emplacement de ce conteneur (conditions
d'éligibilité de Binance) : elle n'est pas utilisée, et aucun contournement n'est tenté.
