# Fournisseur de paiement : comparaison et décision (spec §17.2, livrables 23-24)

Vérifié le 2026-10-24. Les sources sont les pages officielles citées ; rien n'a été souscrit ni payé.

## Ce que le code exige d'un fournisseur

- Une confirmation de paiement côté serveur (webhook), jamais un simple retour de navigateur.
- Un webhook signé avec un secret de l'endpoint, horodaté si possible, à traiter de façon idempotente.
- La tokenisation de la carte ou du mobile money chez le fournisseur : DualQuant ne stocke aucune
  donnée de carte (test `test_no_card_data_is_ever_stored`).
- Des identifiants de facture et d'abonnement pour le rapprochement.

Le module `src/dualquant/platform/billing.py` est indépendant du fournisseur : chaque adaptateur
vérifie la signature, puis traduit l'événement en `PaymentEvent` (`LINK`, `PAYMENT_CONFIRMED`,
`PAYMENT_FAILED`, `REFUNDED`, `DISPUTE_*`, `CANCEL_AT_PERIOD_END`, `PROVIDER_ENDED`). Le premier
adaptateur suit le format Stripe : en-tête `Stripe-Signature: t=…,v1=…`, HMAC-SHA256 sur
`"<t>.<corps>"`, tolérance de 300 s, plusieurs secrets acceptés pendant une rotation.

## Disponibilité constatée

| Fournisseur | Où une entreprise peut ouvrir un compte | Abonnements récurrents | Webhooks |
|---|---|---|---|
| Stripe | 51 pays listés sur [stripe.com/global](https://stripe.com/global), dont la France, l'UE, la Suisse, le Royaume-Uni, les États-Unis et le Canada. Pour la Côte d'Ivoire, le Ghana, le Kenya, le Nigeria et l'Afrique du Sud, la page renvoie vers Paystack (« Extended network »). Le Sénégal, le Cameroun et le Maroc ne sont pas listés. | Oui (Billing) | Signés HMAC-SHA256, horodatés |
| Paystack (groupe Stripe) | Les 5 pays africains ci-dessus | Oui (plans) | Signés HMAC-SHA512 (`x-paystack-signature`), selon sa documentation ; adaptateur non écrit |
| CinetPay | Afrique francophone de l'Ouest et du Centre, mobile money et cartes | Aucune page sur le paiement récurrent trouvée dans sa documentation | Jeton HMAC-SHA256 dans l'en-tête `X-TOKEN`, calculé sur des champs du corps dans un ordre fixe ([docs.cinetpay.com](https://docs.cinetpay.com/api/1.0-en/checkout/hmac)) |

## Décision

- **Par défaut : Stripe**, si la société qui vend l'abonnement est immatriculée dans un pays où
  l'inscription Stripe est directe (UE, Royaume-Uni, Suisse, États-Unis, Canada…). L'adaptateur est
  écrit et testé (webhook falsifié, rejoué, périmé, montant ou devise faux, ordre inversé).
- **Société en Côte d'Ivoire, au Ghana, au Kenya, au Nigeria ou en Afrique du Sud :** Paystack. Il faut
  écrire son adaptateur, derrière la même interface.
- **Abonnés payant en mobile money en Afrique francophone :** CinetPay peut servir de second canal,
  mais seulement pour des paiements ponctuels (renouvellement manuel) tant que son paiement récurrent
  n'est pas documenté.

**Statut : bloqué.** Le choix dépend du pays d'immatriculation de la société et des pays des abonnés,
qui ne sont pas encore fixés. Aucun prix n'est validé non plus (`config/platform/plans.yaml` : aucun
plan n'est vendable). Une fois ces deux points décidés, il reste à créer le compte du fournisseur, à
enregistrer l'endpoint webhook et à garder son secret dans le coffre ou dans le gestionnaire de
secrets du serveur, jamais dans Git.
