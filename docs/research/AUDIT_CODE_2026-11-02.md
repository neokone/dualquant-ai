# Audit du code DualQuant, pièce par pièce, moteurs BTC et or (2026-11-02)

Méthode : pour chaque pièce, (1) ce que le code fait réellement, ligne par ligne ; (2) la
définition d'origine (article ou code de référence) et la façon dont les praticiens l'utilisent ;
(3) l'écart ; (4) la correction ou le test. Base : branche `claude/tokyo-bootstrap` (la plus
complète, 210 fichiers Python, ~17 000 lignes dans `src/`). Périmètre : uniquement l'or (XAUUSD)
et le BTC.

## 1. Indicateurs (`src/dualquant/features/indicators.py`)

| Pièce | Code | Référence | Écart | Décision |
|---|---|---|---|---|
| EMA (l. 18) | α = 2/(n+1), amorcée sur la 1re valeur | TA-Lib `EMA` (amorce = SMA des n premières), MT5 `iMA MODE_EMA` | seules les n premières barres diffèrent | garder ; écart limité au préchauffage |
| ATR (l. 38) | vrai range, lissage de Wilder 1/n | Wilder (1978), TA-Lib `ATR` ; MT5 `iATR` = moyenne simple | l'EA de Roi (MT5) et Python ne donnent pas le même ATR | garder Wilder (standard) ; tout portage MT5 doit appeler un ATR Wilder, pas `iATR` |
| Canal (l. 70) | plus haut/bas des n barres **précédentes** | Donchian / Turtle : barre courante exclue | aucun | garder |
| Z-score (l. 90) | (x − moyenne)/écart-type, ddof = 1 | usage standard | aucun | garder |

## 2. Microstructure (`src/dualquant/research/microstructure.py`)

| Pièce | Code | Référence | Écart | Décision |
|---|---|---|---|---|
| OFI (l. 61) | e = 1{Pb≥Pb⁻}qb − 1{Pb≤Pb⁻}qb⁻ − 1{Pa≤Pa⁻}qa + 1{Pa≥Pa⁻}qa⁻ | Cont, Kukanov, Stoikov (2014), éq. 2 | aucun | garder |
| `micro_price` (l. 72) | (bid·Qa + ask·Qb)/(Qa+Qb) | c'est le **mid pondéré**, pas le micro-prix de Stoikov (2018) | nom trompeur | voir §4 : nouveau module Stoikov + test réel |
| VPIN (l. 82) | seaux de volume, déséquilibre acheteur/vendeur par côté agresseur | Easley, López de Prado, O'Hara (2012) utilisent le *bulk volume classification* | variante côté agresseur (plus précise quand le côté est publié) | garder, documenté |
| `taker_backtest` (l. 181) | exécute au meilleur prix sans limite de taille | un backtest de praticien plafonne à la taille affichée et ajoute la latence | optimiste | à corriger avant toute mesure taker de taille > 1re limite |

## 3. Teneur de marché GLFT (`src/dualquant/strategies/glft_quoter.py`, `research/hft/mm_as_ofi.py`)

Référence : Guéant, Lehalle, Fernandez-Tapia (2013) ; implémentation publique de hftbacktest
(tutoriel « GLFT market making model and grid trading »).

| Ligne | Code | Référence | Écart | Décision |
|---|---|---|---|---|
| c1, c2 | c1 = ln(1+γ/k)/γ, c2 = √(γ/(2Ak)·(1+γ/k)^(k/γ+1)) | identique au tutoriel | aucun | garder |
| demi-écart | c1 + c2·σ/2 | identique | aucun | garder |
| décalage d'inventaire | c2·σ·q | tutoriel : c2·σ·**adj2**·q, adj2 = 0,05 | décalage 20× plus fort que le réglage publié | ajout de `skew_adj` (1,0 par défaut = comportement actuel, 0,05 = tutoriel) |
| A, k | estimés une fois sur les jours de développement puis figés (`mm_as_ofi.py` l. 109-156) | tutoriel : régression sur 10 min glissantes, recalée toutes les 5 s | le quoter ne suit pas le régime de flux | ajout de `RollingIntensity` + `recalibrate=True` (10 min, 5 s, ≥ 50 trades) |
| OFI dans la réservation | `ofi_weight · prévision` | extension DualQuant, pas dans GLFT | acceptable si mesuré | inchangé |
| remplissage or | règle « croisement = exécution » | sonde MT5 Dukascopy 2026-10-29 : 8 croisements = 8 exécutions | confirmé pour 0,01 lot ; la file d'attente n'est pas modélisée | noté ; sans importance à 0,01 lot |
| ristourne maker | aucune | le gain du tutoriel hftbacktest vient de la ristourne Binance (−0,005 %) | DualQuant n'a aucune ristourne (Dukascopy 0,20 $/oz/côté, OKX/MEXC maker ≥ 0) | c'est la cause principale des pertes MM mesurées le 2026-10-29 |

Avec `skew_adj = 1` et `recalibrate = False`, les cotations sont numériquement identiques à
l'ancien code (test `tests/unit/test_audit_2026_11_02.py`).

## 4. Micro-prix de Stoikov : codé, puis testé sur les vrais carnets BTC

Nouveau module `src/dualquant/research/microprice_stoikov.py`, fidèle au code de référence
github.com/sstoikov/microprice : états (déséquilibre × écart), matrices Q, T, R1, symétrisation,
G1 = (I−Q)⁻¹R1K, B = (I−Q)⁻¹T, itération G_{i+1} = G1 + B·G_i.

Pré-enregistré (`PREREG_MICROPRIX_STOIKOV_BTC.md`), puis lancé sur Tokyo, 31 oct. 03:56-06:47 UTC,
pas de 100 ms, 60 % estimation / 40 % test :

| Lieu | mouvements de mid ≤ 1 tick | gain d'erreur vs mid, 1 s : Stoikov / mid pondéré | gain 30 s | coût taker |
|---|---|---|---|---|
| OKX BTC-USDT | 4,8 % | 0,07 % / **0,33 %** | 0,01 % / 0,04 % | 77 USDT |
| Binance BTCUSDT | 9,2 % | 0,03 % / **0,05 %** | 0,01 % / 0,01 % | 77 USDT |

Le placebo (déséquilibre permuté) ne prédit rien, comme attendu.

Verdict : **REFUTED pour le BTC**. Le modèle de Stoikov est fait pour les actifs « gros tick »
(écart presque toujours 1 tick, mid qui bouge d'un demi-tick ou d'un tick). Le BTC est un
actif « petit tick » : plus de 90 % des mouvements dépassent 1 tick et sont écartés par
construction. Le mid pondéré déjà codé est meilleur ici. Le module garde donc
`kept_move_share`, et refuse de s'appliquer si aucun mouvement n'entre dans K. Pour l'or,
le flux Dukascopy n'a pas de tailles (taille constante 1), donc aucun micro-prix n'est calculable.

Ordre de grandeur décisif : l'ajustement moyen vaut 0,006 USDT (OKX), contre 77 USDT de coût taker.
Le déséquilibre du carnet ne sert qu'à placer des ordres passifs, jamais à déclencher un ordre
taker sur le BTC.

## 5. Pièces des fichiers de Roi (PR #26, `research/fichiers_roi/`)

Elles ont été codées selon leur usage publié et testées avec placebos :
- l'EA MQL5 tel qu'écrit ;
- régime ADF/OU ;
- VWAP de séance ;
- ORB 5 min (Zarattini et al.), séance COMEX 08:20 ;
- VRP RV21 vs GVZ/DVOL ;
- sweep + MSS + FVG (T4F).

Toutes sont **REJECTED** après coûts, et le placebo inversé perd autant. Le détail est dans
`FICHIERS_ROI_2026-11-02.md`. Trois pièces ne sont pas testées faute de données :
- LVN, qui exige le volume CME ;
- GEX, qui exige l'historique des options ;
- l'avance CME → spot, qui exige Databento.

## 6. Ce qui n'est pas encore audité ligne par ligne

Ces paquets ont été lus en partie seulement (lignes) :
- `platform` (3 709) ;
- `live` (1 714) ;
- `data` (1 620 ; `top_of_book` a été lu et utilisé ici) ;
- `paper` (1 401) ;
- `fix` (1 195) ;
- `risk` (1 166) ;
- `simulation`, `engines`, `statistics`, `regimes` (~1 950 au total).

Ils portent la plomberie : ordres, risque, stockage, interface. Ils ne portent pas la source du
gain. Ordre proposé : `risk` → `paper`/`simulation` (modèle d'exécution) → `live`/`fix`.

## 7. Résumé des corrections de cette branche

1. `research/microprice_stoikov.py` : vrai micro-prix de Stoikov, avec garde « gros tick ».
2. `strategies/glft_quoter.py` :
   - `skew_adj` (réglage publié 0,05) ;
   - recalage glissant de A et k (`RollingIntensity`) ;
   - comportement par défaut inchangé.
3. Tests : `tests/unit/test_audit_2026_11_02.py` (6 tests).
4. Banc reproductible : `research/audit/microprix_stoikov_btc.py`, avec les résultats JSON à côté.
