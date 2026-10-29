#!/bin/bash
# DualQuant on an always-on Linux VM (Oracle A1.Flex, Ubuntu 22.04/24.04, ARM or x86).
# Runs what GitHub Actions can no longer run (minutes exhausted):
#   * dq-record-okx / dq-record-mexc : public order-book recorders, restarted forever;
#   * dq-xsmom-okx-demo.timer        : the OKX DEMO weekly rebalance (Monday 00:07 UTC),
#     H-XSMOM_WEEKLY_OKX_DEMO, demo money only.
#
#   git clone -b claude/hft-l2-recording https://github.com/neokone/dualquant-ai.git
#   sudo bash dualquant-ai/deploy/oracle/install_vm.sh
#
# The OKX demo keys go in /etc/dualquant/okx_demo.env (root:dq, 640), typed on the VM by the
# operator, never in the repository or a chat. Without them the timer refuses to trade and says so.
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run as root (sudo)"; exit 1; }
SRC="$(cd "$(dirname "$0")/../.." && pwd)"
DIR=/opt/dualquant
USER_NAME=dq

apt-get update -qq
apt-get install -y --no-install-recommends git curl ca-certificates build-essential xz-utils >/dev/null
if ! command -v uv >/dev/null 2>&1; then
    curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export PATH="$HOME/.local/bin:$PATH"
UV="$(command -v uv)"

id -u "$USER_NAME" >/dev/null 2>&1 || useradd -r -s /bin/bash -d "$DIR" -m -U "$USER_NAME"
mkdir -p "$DIR" /etc/dualquant
rsync -a --delete --exclude data/ --exclude .venv/ "$SRC/" "$DIR/app/" 2>/dev/null \
    || { rm -rf "$DIR/app"; cp -r "$SRC" "$DIR/app"; }
mkdir -p "$DIR/app/data" "$DIR/app/reports"

export UV_PYTHON_INSTALL_DIR="$DIR/.python"
"$UV" python install 3.13
"$UV" venv --python 3.13 "$DIR/venv"
"$UV" pip install --python "$DIR/venv/bin/python" "poetry>=2.2,<3"
(cd "$DIR/app" && POETRY_VIRTUALENVS_CREATE=false VIRTUAL_ENV="$DIR/venv" \
    "$DIR/venv/bin/poetry" install --no-interaction)  # dev group too: the timer runs pytest
chown -R "$USER_NAME:$USER_NAME" "$DIR"

if [[ ! -f /etc/dualquant/okx_demo.env ]]; then
    printf 'OKX_DEMO_API_KEY=\nOKX_DEMO_SECRET=\nOKX_DEMO_PASSPHRASE=\n' > /etc/dualquant/okx_demo.env
fi
chown root:"$USER_NAME" /etc/dualquant/okx_demo.env
chmod 640 /etc/dualquant/okx_demo.env

PY="$DIR/venv/bin/python"
for venue in okx mexc; do
    if [[ $venue == okx ]]; then SYMS=BTC-USDT,ETH-USDT,SOL-USDT,XRP-USDT,DOGE-USDT
    else SYMS=BTCUSDT,ETHUSDT,SOLUSDT,XRPUSDT,DOGEUSDT; fi
    cat > /etc/systemd/system/dq-record-$venue.service <<EOF
[Unit]
Description=DualQuant $venue spot order-book recorder (public data)
After=network-online.target
Wants=network-online.target

[Service]
User=$USER_NAME
WorkingDirectory=$DIR/app
Environment=PYTHONPATH=$DIR/app/src
ExecStart=/bin/sh -c 'exec $PY scripts/record_${venue}_spot.py --hours 24 --session \$(date -u +%%Y%%m%%dT%%H%%M%%SZ)-vm --symbols $SYMS'
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
done

cat > /etc/systemd/system/dq-xsmom-okx-demo.service <<EOF
[Unit]
Description=DualQuant H-XSMOM_WEEKLY OKX DEMO rebalance (demo money only)
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=$USER_NAME
WorkingDirectory=$DIR/app
Environment=PYTHONPATH=$DIR/app/src
EnvironmentFile=/etc/dualquant/okx_demo.env
ExecStart=/bin/sh -c '[ -n "\$OKX_DEMO_API_KEY" ] && [ -n "\$OKX_DEMO_SECRET" ] && [ -n "\$OKX_DEMO_PASSPHRASE" ] || { echo "OKX demo keys missing in /etc/dualquant/okx_demo.env"; exit 1; }; $PY -m pytest -q -p no:cacheprovider > reports/pytest.txt 2>&1 && exec $PY scripts/xsmom_okx_demo_week.py --evidence reports/pytest.txt --operator roi --join'
EOF

cat > /etc/systemd/system/dq-xsmom-okx-demo.timer <<EOF
[Unit]
Description=Weekly OKX DEMO rebalance, Monday 00:07 UTC

[Timer]
OnCalendar=Mon *-*-* 00:07:00 UTC
Persistent=true

[Install]
WantedBy=timers.target
EOF

systemctl daemon-reload
systemctl enable --now dq-record-okx.service dq-record-mexc.service dq-xsmom-okx-demo.timer
echo
echo "Recorders running:  systemctl status dq-record-okx dq-record-mexc"
echo "OKX demo keys:      sudo nano /etc/dualquant/okx_demo.env"
echo "Join the week now:  sudo systemctl start dq-xsmom-okx-demo.service"
echo "Logs:               journalctl -u dq-xsmom-okx-demo -n 50"
