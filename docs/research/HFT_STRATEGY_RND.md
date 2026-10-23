# R&D des stratégies HFT : sources, code, marchés, tests (2026-10-22)

## Réponse courte

- Une stratégie n'est pas « validée » par un article ou par un code open source : ils disent
  **pourquoi** elle pourrait marcher et **comment** les professionnels l'utilisent. Elle n'est
  validée que si elle passe un test pré-enregistré, sur des données qu'on n'a pas regardées,
  avec des coûts et une latence réalistes. C'est ce qui a été fait ici.
- Ce n'est pas MEXC seulement : les tests couvrent **MEXC Futures, OKX et Bitget** (BTC et ETH,
  données tick), plus **OKX de 2020 à 2026** (28 jours, un par trimestre) pour voir le
  comportement selon la période de marché.
- Verdict : les quatre familles testées (OFI preneur, micro-price, market making
  Avellaneda-Stoikov/GLFT, arbitrage inter-venues) sont **rejetées** avec nos coûts et nos
  latences. Aucune n'est activée. Une piste reste ouverte : MEXC suit OKX et Bitget avec
  100 à 300 ms de retard, exploitable seulement depuis un serveur à Tokyo (§5).

## 1. Méthode : ce qui n'est pas laissé au hasard

| Élément | Ce qui a été fait | Où |
|---|---|---|
| Sources académiques | articles à comité de lecture, références avec DOI, lus pour le mécanisme et le régime où il marche | §3 à §6, `docs/research/SOURCES.md` |
| Code open source | lecture du code des implémentations de référence (versions notées) : hftbacktest 2.4.4 (MIT), Nautilus Trader 1.231.0 (`nautilus_trader/examples/strategies/`), Hummingbot (`hummingbot/strategy/avellaneda_market_making/`, branche master lue le 2026-10-22) | §3 à §6 |
| Données | Tardis.dev, jours gratuits (le 1er de chaque mois), enregistrées depuis le WebSocket public des venues ; empreinte SHA-256 de chaque fichier dans `research/data_manifests/` ; les données elles-mêmes ne sont pas redistribuées (licence) | `src/dualquant/data/tardis.py`, `scripts/fetch_tardis.py` |
| Pré-enregistrement | hypothèse écrite avant le test (mécanisme, régime attendu, critères de rejet), essais réservés avant tout résultat : 48 (OFI) + 32 (inter-venues) + 48 (market making) = 128 | `research/hypotheses/H-OFI_TAKER.yaml`, `H-XVENUE_ARB.yaml`, `H-MM_GLFT.yaml`, `research/experiments/microstructure.plans.jsonl` |
| Séparation | réglages choisis sur 2026-07-01 et 2026-08-01, évalués une seule fois sur 2026-09-01 et 2026-10-01 | scripts ci-dessous |
| Exécution réaliste | ordre preneur exécuté au meilleur prix opposé en vigueur **après** la latence, jamais au mid ; market making avec file d'attente probabiliste, sans remplissage partiel, latence d'ordre constante (hftbacktest) | `src/dualquant/research/microstructure.py`, `research/hft/mm_backtest.py` |
| Latences | 400 ms (mesurée d'ici, aller-retour MEXC 370 à 680 ms), 100 ms et 5 ms (serveur dans la même région AWS que la venue) | §2 |
| Frais | taker MEXC 4 pb, OKX 5 pb, Bitget 6 pb ; maker MEXC 1 pb (barème public de base) | `docs/architecture/HFT_ASSESSMENT.md` |

Correction déclarée : une première version de `taker_backtest` sautait les transactions pendant
lesquelles aucune cotation ne changeait. Le défaut a été corrigé et l'étude relancée sous la même
empreinte de plan (correction de code, aucun paramètre changé). Les chiffres ci-dessous sont
ceux de la version corrigée.

## 2. Où sont les venues, et pourquoi la latence décide

D'après la documentation Tardis.dev (consultée le 2026-10-22) : les serveurs de MEXC Futures et
de Bitget Futures sont dans AWS ap-northeast-1 (Tokyo) ; ceux d'OKX y sont depuis le
2026-08-04. L'enregistreur Tardis est dans GCP asia-northeast1 (Tokyo). Aucune de ces venues ne
vend de colocation au sens des bourses (CME, Equinix) : la « colocation » crypto, c'est un
serveur dans la même région AWS. Depuis ce conteneur, l'aller-retour MEXC est de 370 à 680 ms,
soit environ 100 fois celui d'un serveur à Tokyo. Les tests sont donc faits aux deux latences.

Mesures sur 2026-09-01 (`research/experiments/microstructure_results.json`, `venues`) : le spread
vaut un tick partout (BTC 0,013 pb, ETH 0,04 pb) ; la profondeur au meilleur prix sur MEXC BTC
est d'environ 1,1 M USD, contre environ 0,3 M sur OKX et Bitget.

## 3. Déséquilibre du flux d'ordres (OFI) et carnet déséquilibré, en preneur

**Sources.** Cont, Kukanov et Stoikov (2014), *J. Financial Econometrics* 12(1),
DOI 10.1093/jjfinec/nbt003 : la variation du mid sur un court intervalle est presque linéaire
en l'OFI du même intervalle (R² de l'ordre de 65 % sur des actions américaines).
Implémentation de référence : Nautilus Trader `orderbook_imbalance.py` (ordre FOK quand le
rapport petit côté sur grand côté passe sous 0,20, au plus un déclenchement par seconde).

**Mécanisme.** L'OFI mesure l'ordre au marché et les annulations qui consomment un côté du
carnet. Il **explique** le mouvement en cours ; il ne le **prédit** que très peu, parce que
d'autres le voient aussi vite.

**Comment les professionnels l'utilisent.** Comme décalage des cotations d'un teneur de marché
(on recule le côté menacé), pas comme signal pour traverser le spread : le gain prédit est
inférieur aux frais taker. C'est aussi le rôle du terme de prévision dans les tutoriels GLFT de
hftbacktest.

**Notre test.** OFI de Cont recalculé sur chaque mise à jour du meilleur prix, normalisé par la
profondeur moyenne passée (causal). Régressions à 1, 10 et 60 s sur les trois venues ; règle
preneuse (24 réglages par actif : intervalle {1, 5, 30} s × horizon {1, 3} intervalles × seuil
{0, 2, 5, 10} pb) à 100 et 400 ms.

**Résultats.**
- R² contemporain : MEXC 0,23 à 0,61 ; OKX et Bitget 0,45 à 0,61. Le résultat de Cont est
  reproduit sur les cryptos.
- R² prédictif hors échantillon : au plus 0,025 à 1 s, nul à 60 s. Le mouvement suivant à 1 s
  vaut 0,7 pb au 90e centile, contre 8 pb de frais aller-retour sur MEXC.
- Règle preneuse : sans seuil, gain brut de 0,02 à 0,17 pb par transaction ; avec un seuil de
  2 pb ou plus, presque aucune transaction. Réglage choisi BTC : 0 transaction ; ETH : une
  transaction, nette −1,0 pb (100 ms) et −2,2 pb (400 ms) sur les jours de test.

**Selon la période de marché** (OKX BTC-USDT-SWAP, un jour par trimestre, 2020-01 à 2026-10,
`research/experiments/ofi_history_okx.json`) : le R² contemporain à 10 s reste entre 0,13 et
0,71 dans tous les régimes (marché baissier de 2022, haussier de 2021, calme de 2023) ; le R²
prédictif ne dépasse jamais 0,04 ; le spread médian est passé de 0,14 pb (2020) à 0,01 pb
(2025-2026). La part des mouvements à 10 s supérieurs à 8 pb varie de 0,01 % (2023-01) à 10 %
(2022-07) : la volatilité change, la prévisibilité non.

**Verdict H-OFI_TAKER : rejetée** (PnL net ≤ 0 et moins de 100 transactions sur les jours de
test). **Dans DualQuant** : l'OFI reste calculable comme variable d'entrée d'un teneur de
marché (`ofi_events`), jamais comme signal preneur seul.

## 4. Micro-price

**Source.** Stoikov (2018), *Quantitative Finance* 18(12), DOI 10.1080/14697688.2018.1489139 :
un prix pondéré par le déséquilibre du carnet prédit mieux le mid futur que le mid.

**Notre test.** Erreur quadratique du mid et du mid pondéré par les quantités, à 1 et 10 s, sur
MEXC. **Résultat** : amélioration de 0,04 à 0,21 %, négligeable, parce que le spread vaut un
tick : sur un actif à « gros tick », le mid et le micro-price sont presque confondus.

**Dans DualQuant** : sans objet tant que le spread est d'un tick ; à reprendre sur des actifs
moins liquides.

## 5. Arbitrage inter-venues et retard d'une venue (lead-lag)

**Sources.** Makarov et Schoar (2020), *J. Financial Economics* 135(2),
DOI 10.1016/j.jfineco.2019.07.001 : écarts de prix persistants entre plateformes en 2017-2018,
surtout entre pays (contrôle des capitaux). Budish, Cramton et Shim (2015), *QJE* 130(4),
DOI 10.1093/qje/qjv027 : la course à la latence capture les écarts mécaniques entre marchés
liés ; elle est gagnée par le plus rapide, pas par le plus malin.

**Comment les professionnels l'utilisent.** Serveurs dans la région de chaque venue, capital
pré-positionné sur chaque venue (pas de transfert pendant l'arbitrage), frais maker ou remises,
et exécution maker d'un côté quand c'est possible.

**Notre test.** Mids des trois venues sur l'horloge de réception Tardis (un seul observateur à
Tokyo, aucune venue n'a d'avantage d'horloge), pas de 100 ms. Écarts, part du temps au-dessus
des frais aller-retour (18 pb MEXC-OKX, 20 pb MEXC-Bitget), corrélations décalées. Règle
d'avance : quand la venue meneuse bouge de plus d'un seuil, ordre preneur sur MEXC (16 réglages
par actif : meneuse {OKX, Bitget} × seuil {2, 5, 10, 20} pb × horizon {1, 5} s).

**Résultats.**
- Écart médian 0,35 à 2 pb, 99e centile 1,4 à 4,9 pb ; part du temps au-dessus des frais
  environ 0,005 %, contre 0,1 % exigé. L'arbitrage « acheter ici, vendre là » n'existe pas
  avec les frais publics.
- OKX et Bitget **mènent** MEXC de 100 à 300 ms : corrélation 0,26 à 0,38 au décalage +1 ou +2
  (100-200 ms), contre 0,08 à 0,22 sans décalage. Constaté sur les quatre jours.
- Règle d'avance : avec un seuil de 2 pb, des centaines de transactions et un PnL net très
  négatif (frais). Réglages choisis : BTC +8,2 pb à 100 ms mais −4,2 pb à 400 ms (3
  transactions) ; ETH +20,9 pb à 100 ms et +5,5 pb à 400 ms (1 transaction).

**Verdict H-XVENUE_ARB : rejetée** (écarts au-dessus des frais bien moins de 0,1 % du temps ;
PnL net négatif à 400 ms sur BTC). **Piste ouverte** : le retard de MEXC est réel et stable, mais
trois transactions ne prouvent rien. Il faut une latence de l'ordre de 5 ms (serveur à Tokyo)
et des semaines de données continues, pas quatre jours (§8).

## 6. Market making à inventaire contrôlé (Avellaneda-Stoikov, GLFT)

**Sources.** Avellaneda et Stoikov (2008), *Quantitative Finance* 8(3),
DOI 10.1080/14697680701381228 ; Guéant, Lehalle et Fernandez-Tapia (2013), *Mathematics and
Financial Economics* 7(4), DOI 10.1007/s11579-012-0087-0 (arXiv 1105.3115). On cote les deux
côtés autour d'un prix de réservation décalé par l'inventaire ; le demi-spread dépend de
l'aversion au risque, de la volatilité et de l'intensité des ordres au marché.

**Code open source lu.**
- hftbacktest, tutoriel « GLFT Market Making Model and Grid Trading » : prix de réservation
  `mid − skew × position`, cotations bornées par le meilleur prix, rafraîchies toutes les
  100 ms. Le tutoriel précise que **tous ses backtests supposent une remise maker de 0,005 %**,
  la meilleure du programme de fournisseurs de liquidité de Binance Futures, et qu'il ne tient
  pas compte de la position dans la file pour estimer l'intensité.
- Hummingbot `avellaneda_market_making` : paramètre `risk_factor` (γ), estimation automatique
  de l'intensité (α, κ) sur le carnet, cible d'inventaire `inventory_target_base_pct`.
- Nautilus Trader `market_maker.py`, `volatility_market_maker.py` (écart en multiple de l'ATR),
  `grid_market_maker.py` (grille décalée par l'inventaire, ordres post-only).

**Comment les professionnels l'utilisent.** Le gain vient du spread capté moins la sélection
adverse ; il n'existe que si l'on est **en tête de file** (latence de quelques ms ou moins) et
si les frais maker sont nuls ou négatifs (remise de volume). L'OFI et la venue meneuse servent à
reculer ses cotations avant d'être « ramassé ».

**Notre test** (`research/hft/mm_backtest.py`, hftbacktest 2.4.4). MEXC BTC_USDT, carnet L2
complet et transactions Tardis, ordres post-only d'un contrat (0,0001 BTC), rafraîchis toutes
les 100 ms, position limitée à 10 contrats, file d'attente probabiliste (puissance 3), pas de
remplissage partiel, maker 0,01 %. 24 réglages (demi-spread {1, 2, 5, 10, 20, 50} ticks ×
décalage {0 ; 0,5 ; 1 ; 2} tick par contrat) × latences 5 et 400 ms.

**Résultats** (`research/experiments/mm_glft_results.json`).
- Les 48 réglages perdent sur les jours de développement : de −103 à −23 USDT à 5 ms, de −59 à
  −23 USDT à 400 ms (environ 60 USD d'inventaire maximum).
- Réglage choisi aux deux latences : demi-spread 50 ticks, sans décalage. Jours de test :
  **−41,2 USDT à 5 ms** et **−40,2 USDT à 400 ms** (12 000 à 13 500 exécutions par jour).
- Être plus rapide n'aide pas ici : avec un tick de 0,013 pb et 1,1 M USD devant soi dans la
  file, on n'est exécuté que quand le prix traverse sa cotation, c'est-à-dire au mauvais moment.
- La position dépasse parfois la limite de 10 contrats (jusqu'à 14) : des ordres déjà en route
  sont exécutés avant leur annulation. Le contrôle de risque réel compte les ordres ouverts.

- Sensibilité aux frais maker, mêmes réglages, jours de test seulement, aucun nouveau choix
  (`research/hft/mm_fee_sensitivity.py`, `research/experiments/mm_glft_fee_sensitivity.json`) :

  | Frais maker | 5 ms | 400 ms |
  |---|---|---|
  | 0,01 % (barème public MEXC, le test) | −41,2 USDT | −40,2 USDT |
  | 0 % (promotion MEXC observée sur certains contrats) | −21,4 USDT | −19,5 USDT |
  | −0,005 % (meilleure remise Binance, celle des tutoriels hftbacktest) | −11,5 USDT | −9,1 USDT |

  Le test de base est reproduit à l'identique (−41,239221). Même avec une remise, la sélection
  adverse seule fait perdre de l'argent : le verdict ne dépend pas du barème de frais.

**Verdict H-MM_GLFT : rejetée** (PnL net ≤ 0 sur les jours de test à 400 ms et à 5 ms).

## 7. Ce que cela change dans le logiciel

- Aucune de ces stratégies n'entre dans le catalogue tradable (`strategies/catalog.py`) ; les
  hypothèses passent au statut REJECTED avec leurs raisons.
- L'outillage reste et sert aux prochaines hypothèses : client Tardis vérifié par empreinte,
  calcul OFI causal, backtest preneur à la latence, backtest maker avec file d'attente.
- Le chemin rapide déjà construit (contrôle de risque Rust 21 ns, anneau SPSC, passerelle FIX
  simulée) est prêt pour une stratégie dont le gain dépend de la latence, quand il y en aura
  une de validée.

## 8. Limites et prochaines étapes

- Suite (2026-10-23) : market making GLFT + OFI à maker 0 %, garde Tier 1 et moteur Or sous
  FIX, dans `docs/research/MM_AS_OFI_XAU_ECN.md`.

- Quatre jours gratuits par venue, tous un 1er du mois : peu de jours, et un biais possible
  (début de mois, fin de mois des contrats trimestriels). Les verdicts de rejet sont nets (des
  pertes partout), mais une validation positive demandera des semaines de données continues.
- Pas de carnet L2 OKX et Bitget dans cette étude (seulement le meilleur prix).
- Ce qui débloque la suite, et qui demande le compte de Roi : un serveur AWS ap-northeast-1
  (Tokyo), pour mesurer la vraie latence vers MEXC, OKX et Bitget et enregistrer en continu
  leurs carnets ; éventuellement une clé Tardis payante pour l'historique complet. Ensuite :
  tester la règle d'avance OKX/Bitget vers MEXC à 5 ms, et un teneur de marché qui recule ses
  cotations sur le signal de la venue meneuse.

## Commandes

```bash
poetry run python -I scripts/fetch_tardis.py --plan cross_venue   # aussi okx_history, mexc_l2
poetry run python -I scripts/run_microstructure.py
poetry run python -I scripts/run_ofi_history.py
python -m venv /tmp/hbt && /tmp/hbt/bin/pip install -r research/hft/requirements.txt
/tmp/hbt/bin/python -I research/hft/mm_backtest.py
/tmp/hbt/bin/python -I research/hft/mm_fee_sensitivity.py
```
