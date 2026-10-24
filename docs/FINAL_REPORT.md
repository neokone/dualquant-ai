# Rapport final de développement (spec §22, livrable 38) — 2026-10-24

## 1. Réponse courte

- Le logiciel est construit de bout en bout : recherche, backtest, paper/shadow, plateforme
  multi-abonnés et service d'exécution, chacun testé (§4). État par livrable :
  `docs/FEATURE_MATRIX.md`.
- **Aucune stratégie n'a passé les portes de la spécification.** 23 hypothèses pré-enregistrées :
  19 rejetées, 2 non validées, 2 servent de références (§3). Le LIVE en argent réel est donc
  **bloqué par construction** (`live/modes.py`, `platform/access.py`) ; seuls les modes simulés et
  la démo (TESTNET) sont utilisables.
- Restent à fournir par le propriétaire : les secrets de démo (OKX, MT5), le pays de la société
  (choix du prestataire de paiement), les prix et paliers des plans (§6).

## 2. Commandes de contrôle (lancées sur la branche finale)

| Commande | Résultat |
|---|---|
| `poetry run ruff check .` | aucune erreur |
| `poetry run ruff format --check .` | aucun fichier à reformater |
| `poetry run mypy src` | aucune erreur |
| `poetry run pytest -o addopts="" -q` | 439 tests verts, aucun échec |
| `poetry run python -I scripts/run_unusual_volume.py` | H-UNUSUAL_VOLUME rejetée (`docs/research/UNUSUAL_VOLUME_MEXC.md`) |
| `poetry run python -I scripts/load_test_platform.py` | profils de capacité P0-P6 (`docs/research/CAPACITY.md`) |
| workflow `mt5_demo_probe.yml` (run 40065840578) | arrêt propre « secrets manquants », aucun ordre |

## 3. Résultats de recherche (données réelles, coûts inclus, hypothèses engagées avant calcul)

| Famille | Données | Verdict | Document |
|---|---|---|---|
| Tendance EMA, retour à la moyenne, cassure | BTC_USDT 5 min MEXC, un an | REJECTED (cassure : NOT_VALIDATED, trop peu de transactions) | `PHASE5_BASELINES_MEXC_BTC_USDT_MIN5.md` |
| Walk-forward et filtres de régime (règles, HMM) | idem | REJECTED, composants DISABLED | `PHASE6_WALKFORWARD_MEXC_BTC_USDT_MIN5.md` |
| Momentum 1 h et 4 sem., intraday, heure du jour, retour court terme | BTC et ETH 1 h, 2020-2025 | REJECTED (meilleur Sharpe 1,07, DSR 0,0) | `RND_HOURLY_MEXC.md` |
| Momentum 4 sem. multi-actifs | 7 perpétuels MEXC | REJECTED (Sharpe 1,43, DSR 0,527) | `TSMOM_XASSET_MEXC.md` |
| Momentum cross-sectionnel hebdomadaire | 9 perpétuels MEXC 2020-2025 | REJECTED (Sharpe 1,33, DSR 0,418 après 152 essais) | `XSMOM_WEEKLY_MEXC.md` |
| Chocs de volume (mouvements inhabituels) | 9 perpétuels MEXC 2020-2025 | REJECTED (DSR 0,001, sous le placebo) | `UNUSUAL_VOLUME_MEXC.md` |
| OFI preneur, arbitrage inter-venues | ticks MEXC, OKX, Bitget | REJECTED | `HFT_STRATEGY_RND.md` |
| Market making AS/GLFT (MEXC Futures, MEXC Spot, OKX lead-lag) | carnets enregistrés | REJECTED (sélection adverse, même à maker 0 %) | `HFT_STRATEGY_RND.md`, `MM_AS_OFI_XAU_ECN.md` |
| Market making or | 2,48 M ticks XAUUSD Tickmill | REJECTED (−4,99 USD, perd même sans frais) | `MM_AS_OFI_XAU_ECN.md` |
| Portage du funding spot/perpétuel | 9 cryptos MEXC 2025-2026 | NOT_VALIDATED (+2 %/an, sous la référence 4 %, liquidation à 2x) | `FUNDING_CARRY_MEXC.md` |

Chaque hypothèse porte son verdict et son résumé dans `research/hypotheses/*.yaml`. Le nombre
cumulé d'essais est compté dans les DSR (154 pour la dernière étude).

## 4. Ce qui est construit et testé

| Zone | Contenu | Preuve |
|---|---|---|
| Recherche | registre chaîné, réservation des essais, workflow borné et reprenable (§18), validation DSR/PBO/bootstrap/placebo, régimes causaux | `tests/unit/test_workflow.py`, `test_walkforward_research.py`, `test_statistics_validation.py` |
| Backtest | deux moteurs Nautilus isolés, coûts à 3 scénarios, marge, rapprochement du grand livre | `tests/isolation/`, `tests/integration/` |
| Paper/shadow | même moteur que le backtest (parité exacte), flux public MEXC, journal chaîné, kill switch | `tests/integration/test_paper.py` |
| Plateforme | tenants, rôles, 2FA, catalogue versionné, webhooks signés et idempotents, coffre AES-256-GCM, connexions API, trois capitaux, dashboard, alertes, performances | `test_platform.py`, `test_dashboard.py` |
| Charge | limites par session, tenant et IP, admission bornée (503), disjoncteur de venue, contrôleur de comptes | `test_resilience.py`, `docs/research/CAPACITY.md` |
| Exploitation | sauvegarde cohérente, vérification de restauration, rotation de KEK, vérification d'audit | `test_platform_admin.py`, `docs/OPERATIONS.md` |
| LIVE | 10 modes audités, routeur idempotent avec rapprochement, adaptateur OKX (démo), REDUCE_ONLY | `test_live_service.py` |

## 5. Échecs, limites et risques connus

- **Pas d'edge démontré** : toutes les stratégies testées perdent ou ne battent pas leur référence
  après coûts et correction du multiple testing. Un passage en argent réel ne serait pas justifié.
- **Biais de survie** : les univers crypto ont été choisis en 2026 (actifs encore listés) ; ce biais
  favorise les stratégies, il ne peut pas expliquer leurs rejets.
- **Données manquantes** : pas d'historique pluriannuel de transactions agressives, de carnet ni
  d'open interest ; les tests qui en dépendent sont marqués incomplets.
- **Or** : passerelle FIX simulée seulement ; aucun transport réel ; sonde MT5 démo en attente des
  secrets.
- **Plateforme** : serveur unique, un processus Python (≈ 480 requêtes de dashboard par seconde
  mesurées) ; coffre et serveur web dans le même processus (séparation logique) ; KEK locale en
  attendant un KMS ; aucune interface de paiement réelle tant que le prestataire n'est pas choisi.
- **Revue humaine** : la pile de PR #1 à #25 n'est pas encore fusionnée dans `main` (#22 l'est).

## 6. Étapes restantes

1. Le propriétaire ajoute les secrets de démo : `OKX_DEMO_API_KEY`, `OKX_DEMO_SECRET`,
   `OKX_DEMO_PASSPHRASE` (aller-retour d'ordre en démo, `scripts/okx_demo_round_trip.py`) et
   `MT5_DEMO_LOGIN`, `MT5_DEMO_PASSWORD`, `MT5_DEMO_SERVER` (sonde `mt5_demo_probe.yml`).
2. Le propriétaire choisit le pays de la société : Stripe ou Paystack selon
   `docs/research/PAYMENT_PROVIDERS.md`, puis fixe prix et paliers dans `config/platform/plans.yaml`.
3. Paper/shadow prolongé et démo de toute future hypothèse avant tout argent réel ; une hypothèse
   doit d'abord passer développement, holdout et DSR.
4. Production : KMS pour la KEK, worker LIVE dans un processus séparé, proxy TLS et sauvegardes
   vérifiées selon `docs/OPERATIONS.md`.
