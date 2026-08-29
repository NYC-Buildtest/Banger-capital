#!/usr/bin/env bash
#
# Build a Raspberry Pi into an AirPlay 2 receiver that feeds a Bluetooth or
# analogue speaker, so that speaker can join an AirPlay 2 group with a Sonos.
#
#   sudo ./install/install.sh --name "Hyperboom" --mode bluetooth --mac AA:BB:CC:DD:EE:FF
#   sudo ./install/install.sh --name "JBL"       --mode analog
#
# Debian-family systems (Raspberry Pi OS Bookworm and later). Idempotent: safe
# to re-run to change the name, mode, or target speaker.

set -euo pipefail

NAME="Bridge"
MODE="bluetooth"
MAC=""
ALSA_DEVICE=""
SRC_DIR="/usr/local/src/bangersync"
CONFIG="/etc/shairport-sync.conf"
SKIP_BUILD=0

usage() { sed -n '2,12p' "$0" | sed 's/^# \?//'; exit "${1:-0}"; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --name)    NAME="$2"; shift 2 ;;
    --mode)    MODE="$2"; shift 2 ;;
    --mac)     MAC="$2"; shift 2 ;;
    --device)  ALSA_DEVICE="$2"; shift 2 ;;
    --skip-build) SKIP_BUILD=1; shift ;;
    -h|--help) usage 0 ;;
    *) echo "unknown option: $1" >&2; usage 1 ;;
  esac
done

[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }

case "$MODE" in
  bluetooth)
    [[ -n "$MAC" ]] || { echo "--mode bluetooth needs --mac AA:BB:CC:DD:EE:FF" >&2; exit 1; }
    ALSA_DEVICE="${ALSA_DEVICE:-bluealsa:DEV=${MAC},PROFILE=a2dp}" ;;
  analog)
    ALSA_DEVICE="${ALSA_DEVICE:-default}" ;;
  *) echo "--mode must be 'bluetooth' or 'analog'" >&2; exit 1 ;;
esac

log() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

# --- dependencies ----------------------------------------------------------

log "Installing build and runtime dependencies"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y --no-install-recommends \
  build-essential git autoconf automake libtool pkg-config xxd \
  libpopt-dev libconfig-dev libasound2-dev libssl-dev libsoxr-dev \
  libplist-dev libsodium-dev libgcrypt-dev uuid-dev \
  libavutil-dev libavcodec-dev libavformat-dev \
  avahi-daemon libavahi-client-dev \
  python3 python3-venv python3-numpy

if [[ "$MODE" == "bluetooth" ]]; then
  apt-get install -y --no-install-recommends bluez bluez-alsa-utils
fi

# --- nqptp -----------------------------------------------------------------
#
# AirPlay 2 keeps receivers in step using PTP. nqptp is the clock daemon that
# does that; shairport-sync will not run AirPlay 2 without it. It must be the
# only thing on the machine bound to UDP 319/320.

build_repo() {
  local repo="$1" dir="$2"; shift 2
  mkdir -p "$SRC_DIR"
  if [[ -d "$SRC_DIR/$dir/.git" ]]; then
    git -C "$SRC_DIR/$dir" fetch --quiet --depth 1 origin
    git -C "$SRC_DIR/$dir" reset --quiet --hard origin/HEAD || true
  else
    git clone --quiet --depth 1 "$repo" "$SRC_DIR/$dir"
  fi
  ( cd "$SRC_DIR/$dir"
    autoreconf -fi >/dev/null
    ./configure "$@"
    make -j"$(nproc)"
    make install )
}

if [[ $SKIP_BUILD -eq 0 ]]; then
  log "Building nqptp (AirPlay 2 clock daemon)"
  build_repo https://github.com/mikebrady/nqptp.git nqptp --with-systemd-startup

  log "Building shairport-sync with AirPlay 2"
  build_repo https://github.com/mikebrady/shairport-sync.git shairport-sync \
    --sysconfdir=/etc --with-alsa --with-soxr --with-avahi --with-ssl=openssl \
    --with-systemd --with-airplay-2 --with-metadata
else
  log "Skipping builds (--skip-build)"
fi

ldconfig

# --- configuration ---------------------------------------------------------

log "Writing $CONFIG"
if [[ -f "$CONFIG" ]] && ! grep -q "managed by bangersync" "$CONFIG"; then
  cp -a "$CONFIG" "${CONFIG}.pre-bangersync"
  echo "    kept your previous config at ${CONFIG}.pre-bangersync"
fi

template="$(dirname "$0")/shairport-sync.conf.template"
sed -e "s|@NAME@|${NAME}|g" -e "s|@ALSA_DEVICE@|${ALSA_DEVICE}|g" "$template" > "$CONFIG"

# --- bluetooth -------------------------------------------------------------

if [[ "$MODE" == "bluetooth" ]]; then
  log "Configuring Bluetooth output to $MAC"
  # bluez-alsa ships in sink mode; the Pi needs to be an A2DP *source*.
  mkdir -p /etc/systemd/system/bluealsa.service.d
  cat > /etc/systemd/system/bluealsa.service.d/10-bangersync.conf <<'EOF'
# managed by bangersync
[Service]
ExecStart=
ExecStart=/usr/bin/bluealsad -p a2dp-source
EOF
  # Older packages name the binary bluealsa rather than bluealsad.
  if ! command -v bluealsad >/dev/null 2>&1 && command -v bluealsa >/dev/null 2>&1; then
    sed -i 's|/usr/bin/bluealsad|/usr/bin/bluealsa|' \
      /etc/systemd/system/bluealsa.service.d/10-bangersync.conf
  fi

  install -m 0755 "$(dirname "$0")/bt-keepalive.sh" /usr/local/bin/bangersync-bt-keepalive
  sed -e "s|@MAC@|${MAC}|g" "$(dirname "$0")/bangersync-bt.service" \
    > /etc/systemd/system/bangersync-bt.service

  systemctl daemon-reload
  systemctl enable --now bluetooth bluealsa 2>/dev/null || systemctl enable --now bluetooth bluealsad
  systemctl enable --now bangersync-bt

  echo
  echo "    If $MAC is not paired yet, put the speaker in pairing mode and run:"
  echo "      sudo bluetoothctl"
  echo "      power on; agent on; scan on"
  echo "      pair $MAC; trust $MAC; connect $MAC"
fi

# --- services --------------------------------------------------------------

log "Enabling services"
systemctl daemon-reload
systemctl enable --now avahi-daemon nqptp
systemctl restart shairport-sync 2>/dev/null || systemctl enable --now shairport-sync

log "Done"
cat <<EOF

  "$NAME" should now appear as an AirPlay speaker.

  Next:
    1. On your iPhone or Mac, open AirPlay output and tick BOTH your Sonos
       and "$NAME". Play something.
    2. It will sound like a slap echo. That is expected -- AirPlay does not
       know about the delay added after this bridge hands audio to the
       speaker. Fix it with:

         bangersync calibrate

  Check the install any time with:  bangersync doctor
EOF
