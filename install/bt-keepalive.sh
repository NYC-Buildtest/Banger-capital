#!/usr/bin/env bash
# Keep the Bluetooth speaker connected.
#
# Portable speakers sleep, wander out of range, and get grabbed by phones. When
# that happens the ALSA device disappears and shairport-sync fails to open its
# output. This reconnects, and restarts the player only when a reconnection
# actually happened.
set -uo pipefail

MAC="${1:?usage: bangersync-bt-keepalive AA:BB:CC:DD:EE:FF}"
INTERVAL="${2:-15}"

connected() {
  bluetoothctl info "$MAC" 2>/dev/null | grep -q "Connected: yes"
}

while true; do
  if ! connected; then
    logger -t bangersync-bt "$MAC disconnected; reconnecting"
    if bluetoothctl connect "$MAC" >/dev/null 2>&1 && sleep 2 && connected; then
      logger -t bangersync-bt "$MAC reconnected; restarting shairport-sync"
      systemctl restart shairport-sync || true
    fi
  fi
  sleep "$INTERVAL"
done
