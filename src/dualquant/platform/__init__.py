"""Multi-subscriber platform (spec §17.1-17.4, phase 9): identity, tenants, plans, billing, secrets.

Commercial state lives here and never inside a strategy engine. The execution side reads it only
through :class:`dualquant.platform.access.LiveAccess`, which turns a tenant's subscription, plan,
capital and API connection into one :class:`dualquant.live.router.AccountAuthorization`.
"""
