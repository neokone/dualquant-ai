#!/usr/bin/env bash
# Install the public-data order-book recorders on the Tokyo server as systemd services.
# Run as root from the directory holding the copied recorder scripts. Each service records
# 6 h sessions back to back (a new session directory per start) and restarts after a failure.
# Public market data only: no key, no order.
set -euo pipefail

DEST=/opt/dq
mkdir -p "$DEST/scripts" "$DEST/data"
install -m 0644 record_okx_spot.py record_mexc_spot.py record_bitget_xau.py record_binance_spot.py "$DEST/scripts/"
id -u dq >/dev/null 2>&1 || useradd --system --home "$DEST" --shell /usr/sbin/nologin dq

apt-get update -q
apt-get install -y -q python3-venv chrony
systemctl enable --now chrony
[ -x "$DEST/venv/bin/python" ] || python3 -m venv "$DEST/venv"
"$DEST/venv/bin/pip" install -q "websockets>=15,<17"

# The recorders write under <root>/data/external/<venue>/<session>: root is /opt/dq.
chown -R dq:dq "$DEST"

# BTC and ETH plus four less liquid coins, where MEXC may follow the lead venues with more delay
declare -A SYMBOLS=(
  [okx_spot]="BTC-USDT,ETH-USDT,SOL-USDT,XRP-USDT,DOGE-USDT,SUI-USDT,BTC-USDC,ETH-USDC"
  [mexc_spot]="BTCUSDT,ETHUSDT,SOLUSDT,XRPUSDT,DOGEUSDT,SUIUSDT,BTCUSDC,ETHUSDC"
  [binance_spot]="btcusdt,ethusdt,solusdt,xrpusdt,dogeusdt,suiusdt,btcusdc,ethusdc"
  [bitget_xau]="XAUUSDT"
)
changed=()
for v in okx_spot mexc_spot bitget_xau binance_spot; do
  unit="/etc/systemd/system/dq-record-$v.service"
  old=$(cat "$unit" 2>/dev/null || true)
  cat > "$unit" <<UNIT
[Unit]
Description=DualQuant public order-book recorder ($v)
After=network-online.target
Wants=network-online.target

[Service]
User=dq
WorkingDirectory=$DEST
ExecStart=$DEST/venv/bin/python $DEST/scripts/record_$v.py --hours 6 --symbols ${SYMBOLS[$v]}
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
  [ "$old" = "$(cat "$unit")" ] || changed+=("dq-record-$v")
done
systemctl daemon-reload
systemctl enable --now dq-record-okx_spot dq-record-mexc_spot dq-record-bitget_xau dq-record-binance_spot
# a running service keeps its old command line until restarted (a new session directory starts)
[ ${#changed[@]} -eq 0 ] || systemctl restart "${changed[@]}"
sleep 60
systemctl --no-pager --lines=0 status dq-record-okx_spot dq-record-mexc_spot dq-record-bitget_xau dq-record-binance_spot || true
du -sh "$DEST"/data/external/* 2>/dev/null || true
