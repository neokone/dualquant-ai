Bancs du 02/11/2026 sur les fichiers de Roi. Lancer depuis ce dossier, avec `data/` contenant :
- `xau_m1/` : release `xau-m1` (export MT5 Dukascopy) ;
- `btc/` : archives mensuelles `data.binance.vision` BTCUSDT 1m ;
- `gvz.csv` : FRED GVZCLS ;
- `dvol.json` : Deribit `get_volatility_index_data` BTC, résolution 3600.

`python ea_replay.py XAU|BTC` (EA de Roi), `python archi_roi.py XAU|BTC` (partie 1), `python vrp_regime.py XAU|BTC` (addendum).
Note : le rejeu de l'EA a d'abord surévalué la sortie suiveuse (max au lieu de min à l'ouverture sous le verrou) ; le placebo inversé l'a révélé, corrigé avant les chiffres rapportés.
