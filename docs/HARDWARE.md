# Hardware options

## Buy vs. build

| | Cost | Effort | Cable to the speaker? | Latency |
| --- | --- | --- | --- | --- |
| **WiiM Mini / Pro** | ~$60–150 | none | yes, 3.5 mm or optical | 5–30 ms |
| **Apple TV** (if you own one) | — | none | yes, needs HDMI audio extraction | 5–30 ms |
| **This repo, analogue out** | ~$20 Pi + $10 DAC | an evening | yes, 3.5 mm | 5–30 ms |
| **This repo, Bluetooth out** | ~$20 Pi | an evening | **no** | 100–250 ms |

The honest recommendation: if the Hyperboom lives in one place and a cable can
reach it, buy a WiiM Mini and stop reading. It is an AirPlay 2 receiver with a
line output, it appears next to your Sonos in the AirPlay picker, and there is
nothing to maintain.

Build this instead when:

- you want the speaker **wireless** — the Hyperboom's input flap breaks its IPX4
  seal, and a portable speaker on a cable is not portable;
- you want to bridge **several** speakers (the JBL too) and buying a streamer
  each stops being cheap;
- you already have a Pi, and would rather spend an evening than $60.

The Bluetooth path is the only one that gets you a genuinely cable-free
Hyperboom in an AirPlay group. It costs you ~200 ms of extra latency across the
*whole* group, because AirPlay waits for its slowest member.

## What you need to build it

**Raspberry Pi 2 or better.** AirPlay 2 needs more CPU than AirPlay 1;
shairport-sync's own floor is a Pi 2. A **Pi Zero 2 W** is the sweet spot for a
Bluetooth bridge — cheap, small, built-in Wi-Fi and Bluetooth. A **Pi 3/4/5** is
better if you want the more robust Wi-Fi radio, and note that on a Zero 2 W the
Wi-Fi and Bluetooth share one antenna, which is the single biggest cause of
dropouts.

**Raspberry Pi OS Bookworm or later**, 64-bit. The installer builds
shairport-sync and nqptp from source because the Debian packages are generally
too old to have AirPlay 2 compiled in.

**Wired Ethernet, if you can.** AirPlay 2's timing is much happier on Ethernet,
and on a Zero 2 W it frees the shared radio entirely for Bluetooth.

**For analogue mode: a USB DAC.** Do not use the Pi's own 3.5 mm jack — it is
PWM-driven and audibly noisy. Any $10 USB audio dongle is a large improvement.
Pi Zero and Pi 5 have no analogue jack at all, so a DAC is mandatory there.

**For calibration: any microphone.** A $10 USB mic on the Pi, a laptop's built-in
mic, or your phone's voice recorder. The measurement is a timing comparison, not
a frequency measurement, so microphone quality is close to irrelevant.

## Speaker-side notes

**UE Hyperboom.** Bluetooth 5.0 (SBC and AAC), plus a 3.5 mm aux input and an
optical input under the rubber flap on the back. Opening that flap breaks the
IPX4 water resistance, which is a real argument for the Bluetooth path. Aux
input has a lower and more stable latency than Bluetooth if you can live with a
cable. PartyUp only ever links UE speakers, so it is no help here.

**JBL.** Same shape of problem: PartyBoost and Connect+ are JBL-only and do not
even work across generations. Most JBL portables have Bluetooth and many have
aux in — either way, one bridge per speaker. Note that a handful of JBL
*home* models (Authentics, the Link series) already speak AirPlay 2 or
Chromecast natively; check yours before building anything, because those can
join the group directly.

**Sonos One.** Supports AirPlay 2 out of the box on gen 1, gen 2, and One SL —
nothing to configure. No Bluetooth, no line out; it can only ever be a receiver
in this setup, never a source.

## Multiple speakers

Each bridged speaker needs its own AirPlay identity, which means its own
shairport-sync instance and its own audio output device — in practice, its own
Pi. Give each a distinct `--name`, and calibrate each separately: a Bluetooth
Hyperboom and an aux-connected JBL will land on offsets ~150 ms apart, and a
single shared number would be wrong for both.

They then all appear in the AirPlay picker alongside the Sonos, and you tick
whichever rooms you want.
