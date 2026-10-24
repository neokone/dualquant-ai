"""Run the subscriber/admin dashboard and the payment webhook endpoint.

    poetry run python scripts/run_platform.py --data /var/lib/dualquant/platform --keyring /etc/dualquant/keyring.json

Binds 127.0.0.1:8080 by default: put a TLS reverse proxy (nginx, Caddy) in front, which is the only
way the Secure session cookie works. Webhook endpoint secrets come from the environment variable
DQ_STRIPE_WEBHOOK_SECRETS (comma-separated, several during a rotation), never from a file in Git.
First staff account: --bootstrap-admin EMAIL (the password is read from the terminal).
"""

from __future__ import annotations

import argparse
import getpass
import os
import signal
import sys
import threading
from pathlib import Path

from dualquant.platform.connections import okx_probe
from dualquant.platform.dashboard import DashboardApp, serve
from dualquant.platform.identity import Role
from dualquant.platform.service import Platform, tune_allocator
from dualquant.platform.vault import LocalKeyring
from dualquant.platform.workers import AccountChecker


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", type=Path, required=True, help="directory of platform.db and vault/")
    ap.add_argument("--keyring", type=Path, required=True, help="KEK file, outside --data, mode 0600")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--bootstrap-admin", metavar="EMAIL")
    a = ap.parse_args()
    if a.keyring.resolve().is_relative_to(a.data.resolve()):
        print("the keyring must not live inside the data directory")
        return 2
    if a.host not in ("127.0.0.1", "::1", "localhost"):
        print("bind to localhost and expose the dashboard through the TLS reverse proxy")
        return 2
    tune_allocator()
    secrets_ = [s for s in os.environ.get("DQ_STRIPE_WEBHOOK_SECRETS", "").split(",") if s]
    platform = Platform.open(a.data, keyring=LocalKeyring(a.keyring))
    try:
        if a.bootstrap_admin:
            password = getpass.getpass("password for the first TECH_ADMIN: ")
            platform.identity.create_staff(a.bootstrap_admin, password, {Role.TECH_ADMIN}, by="bootstrap")
            print("TECH_ADMIN created; enroll the second factor at the first login")
            return 0
        if not secrets_:
            print(
                "warning: DQ_STRIPE_WEBHOOK_SECRETS is empty, every webhook will be refused", file=sys.stderr
            )
        server = serve(DashboardApp(platform, webhook_secrets=secrets_), a.host, a.port)
        print(f"dashboard on http://{a.host}:{server.server_address[1]} (TLS from the reverse proxy)")
        stop = threading.Event()
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        signal.signal(signal.SIGINT, lambda *_: stop.set())
        checker = AccountChecker(platform.db, platform.connections, okx_probe())
        worker = threading.Thread(target=checker.run_forever, args=(stop,), name="account-checker")
        worker.start()
        stop.wait()
        server.shutdown()
        worker.join()
        return 0
    finally:
        platform.close()


if __name__ == "__main__":
    sys.exit(main())
