# bangersync

Make a UE Hyperboom (or a JBL, or any Bluetooth / aux speaker) play in sync with
a Sonos One, so music follows you between rooms without an echo.

---

## The short answer: no, there is no built-in way

Every option the speakers ship with is walled off inside its own brand:

| What you might try | Why it doesn't work |
| --- | --- |
| Sonos app → add the Hyperboom | Sonos only groups with Sonos. There is no way to add a third-party speaker. |
| UE **PartyUp** | Pairs UE speakers with other UE speakers (Boom, Megaboom, Hyperboom). Nothing else. |
| JBL **PartyBoost** / Connect+ | Same story, JBL only — and it won't even pair across JBL generations. |
| Bluetooth from the Sonos One | The Sonos One has no Bluetooth at all. (The newer Era 100 does, but only as an *input*.) |
| Line out from the Sonos One | It has none. Only a Sonos Port or Amp has analogue out. |

There is exactly one protocol both sides can speak: **AirPlay 2**. The Sonos One
is already an AirPlay 2 receiver. The Hyperboom is not — so we make something
that is, and wire it to the Hyperboom's input.

```
                    ┌──────────────────────► Sonos One  (native AirPlay 2)
  iPhone / Mac ─────┤   AirPlay 2 group
                    └──► bridge ──BT/aux──►  UE Hyperboom
                         (this repo)
```

AirPlay 2 then keeps the two in step — it is designed for exactly this, and it
is what Apple's own multi-room grouping uses.

## Before you build: you might just want to buy

If you would rather not run anything, a **WiiM Mini** (~$60) or any AirPlay 2
streamer with a line output does the same job: sit it next to the Hyperboom,
run a 3.5 mm or optical cable into the speaker's input flap, and it shows up in
the AirPlay list next to your Sonos. That is genuinely the lowest-effort answer,
and there is no shame in taking it.

Build this instead if you want the Hyperboom connected **over Bluetooth with no
cable**, if you want to bridge several speakers, or if you already have a
Raspberry Pi lying around. See [docs/HARDWARE.md](docs/HARDWARE.md) for the
full comparison.

## The part that is actually hard

Standing up an AirPlay 2 receiver is a solved problem —
[shairport-sync](https://github.com/mikebrady/shairport-sync) does it. Do only
that and you will get a **slap echo**: the Hyperboom lands 100–250 ms behind the
Sonos.

The reason is structural. AirPlay 2 synchronises *receivers*, and the bridge is
the receiver. Everything after it — the Bluetooth encode/transmit/buffer/decode
chain, or the DAC and the speaker's own DSP — is invisible to AirPlay, and that
is where the delay lives. No amount of AirPlay configuration fixes it.

The fix is a fixed negative offset that makes the bridge play *early* by exactly
the downstream delay. **Measuring that offset is what this repo is for.** Guessing
it is miserable: 20 ms is audible, and the number differs per speaker, per
Bluetooth adapter, and per codec.

## How the measurement works

Put a microphone between the two speakers and play a train of sine sweeps
through the AirPlay group. Both speakers play the same thing, so the recording
contains the same signal twice, offset by the delay we want.

1. A **matched filter** collapses each sweep into a sharp impulse.
2. Squaring it into an energy envelope kills the sweep's correlation sidelobes,
   which otherwise produce a confident-looking false reading.
3. The **autocorrelation** of that envelope peaks at the delay.
4. Autocorrelation is symmetric, so it only gives the *magnitude* — it cannot
   say which speaker is late. A second pass with a deliberate **probe offset**
   applied to the bridge breaks the tie: if the gap grows the bridge was late,
   if it shrinks the bridge was early. See
   [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the derivation.

The lag search starts at 30 ms, the precedence-effect fusion window. That floor
does double duty: below it two arrivals are heard as one sound so there is
nothing worth correcting, and it sits above the room's early reflections, which
would otherwise outrank the real peak when one speaker is quieter than the other.

## Install

On a Raspberry Pi 2 or better running Raspberry Pi OS Bookworm:

```bash
git clone https://github.com/NYC-Buildtest/Banger-capital.git
cd Banger-capital

# Bluetooth, no cable to the speaker:
sudo ./install/install.sh --name "Hyperboom" --mode bluetooth --mac AA:BB:CC:DD:EE:FF

# Or wired out of a USB DAC into the speaker's 3.5 mm input:
sudo ./install/install.sh --name "Hyperboom" --mode analog

pip install ".[record]"     # 'record' pulls in sounddevice for the microphone
```

Find the speaker's MAC with `bluetoothctl scan on` while it is in pairing mode.

## Calibrate

```bash
bangersync calibrate
```

Put any microphone roughly midway between the two speakers — a USB mic on the Pi,
or a laptop. The tool walks you through two short recordings, works out the
offset, writes it to `/etc/shairport-sync.conf`, and restarts the bridge.

No microphone on the Pi? Record on your phone instead:

```bash
bangersync signal -o test.wav      # AirPlay this to the group, record the room
bangersync analyze pass1.wav --probe-recording pass2.wav --probe 270
```

Other commands:

```bash
bangersync doctor                  # check the install
bangersync offset                  # show the current offset
bangersync offset --set -185       # set it by hand, in ms
bangersync calibrate --dry-run     # measure and report, change nothing
```

Corrections accumulate onto whatever offset is already in force, so re-running
`calibrate` refines rather than restarts. Re-run it after changing Bluetooth
adapters, codecs, or speakers.

## What this does not fix

Worth knowing before you build it:

- **You must start playback from an AirPlay sender** — the iOS Control Center
  output picker, macOS, or iTunes/Music on Windows. The Sonos app cannot drive
  this, and it never will; Sonos does not expose grouping to third parties.
- **Spotify Connect straight to the speakers won't work.** AirPlay from inside
  the Spotify app does, but the audio then routes through your phone.
- **Bluetooth adds a floor of ~150 ms to the whole group**, because AirPlay
  waits for its slowest member. Pause/skip feels slightly less snappy.
- **One bridge per speaker.** To add the JBL as well, run a second bridge; each
  appears as its own AirPlay device and is calibrated separately.
- **Battery speakers sleep.** The keepalive service reconnects them, but a
  speaker that has fully powered off needs a button press.

## Development

```bash
make test     # 73 tests, no hardware needed
make lint     # shellcheck the installer
```

The estimator is tested against synthetic room recordings with known delays —
reflections, noise, level mismatch, and both directions — so the DSP is
verifiable without a Pi, a microphone, or a speaker.

## Layout

| Path | What it is |
| --- | --- |
| `bangersync/latency.py` | The measurement. Sweep generation, matched filter, autocorrelation, sign resolution. |
| `bangersync/config.py` | In-place editing of the shairport-sync offset. |
| `bangersync/audio.py` | WAV I/O and microphone capture. |
| `bangersync/cli.py` | The `bangersync` command. |
| `install/` | Pi provisioning: shairport-sync + nqptp build, Bluetooth, systemd units. |
| `docs/` | Architecture, hardware options, troubleshooting. |

MIT licensed.
