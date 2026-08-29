# Architecture

## Why a bridge is the only option

Multi-room sync needs a shared clock. Three ecosystems are in play and each
keeps its clock to itself:

- **Sonos** uses SonosNet, entirely proprietary. Third-party speakers cannot
  join a Sonos group under any circumstance.
- **UE PartyUp** and **JBL PartyBoost** are Bluetooth-layer schemes that only
  pair speakers of the same brand and generation.
- **AirPlay 2** is the only one of the three that anyone else can implement, and
  Sonos already implements it.

So the group has to be an AirPlay 2 group, the Sonos joins it natively, and
anything else needs to become an AirPlay 2 receiver.

```
   ┌────────────────┐
   │ iPhone / Mac   │   sender: holds the timeline, distributes the PTP clock
   └───────┬────────┘
           │ AirPlay 2 (RTP over Wi-Fi, PTP timing)
     ┌─────┴──────┐
     │            │
┌────▼─────┐  ┌───▼──────────────────────┐
│ Sonos One│  │ bridge: shairport-sync   │
│  native  │  │ + nqptp on a Pi          │
└──────────┘  └───┬──────────────────────┘
                  │  ← the part AirPlay cannot see
             ┌────▼─────────────┐
             │ A2DP or USB DAC  │  100-250 ms  /  5-30 ms
             └────┬─────────────┘
                  │
             ┌────▼─────────┐
             │ UE Hyperboom │
             └──────────────┘
```

`nqptp` is not optional. AirPlay 2 aligns receivers using PTP, and
shairport-sync delegates that to nqptp, which must own UDP 319/320 alone.

## Where the delay comes from

AirPlay 2 guarantees that every *receiver* renders the same sample at the same
wall-clock instant. The Sonos is a receiver, and so is the bridge — so AirPlay's
job ends at the bridge's output. The Bluetooth stack after it (encode, transmit,
jitter buffer, decode, the speaker's own DSP) is downstream of the protocol and
completely invisible to it. That budget is 100–250 ms depending on codec and
adapter; a USB DAC into a 3.5 mm jack is 5–30 ms instead.

The correction is a constant, because the delay is a constant: a fixed buffer
depth, not a drift. shairport-sync exposes it as
`audio_backend_latency_offset_in_seconds`, and a negative value renders that
much earlier. Everything in this repo exists to find the right number.

Drift is handled separately and already works: shairport-sync continuously
resamples against the AirPlay clock, so once the fixed offset is right the two
speakers stay locked for as long as the stream runs.

## Measuring the delay

Both speakers are fed the same signal, so a microphone between them records

```
    m(t) = h_sonos(t) + h_bridge(t - D)
```

where `h_x` are room impulse responses and `D` is what we want.

### Magnitude

1. **Test signal.** Eight 40 ms logarithmic sweeps (200 Hz → 8 kHz) spaced
   1.2 s apart, with raised-cosine fades. Sweeps beat clicks for noise immunity;
   the fades matter because an abrupt edge is a broadband click that correlates
   with everything. The spacing must stay well clear of the largest delay being
   searched, or the train's own periodicity becomes a candidate peak.

2. **Matched filter.** Correlating the recording against the known sweep
   collapses each sweep into a sharp impulse, turning the recording into a train
   of room impulse responses.

3. **Energy envelope.** Squaring the matched-filter output discards its
   oscillatory sidelobes. Without this step a perfectly aligned pair reports a
   confident 5 ms delay that is pure artefact — the sidelobe structure of the
   sweep, not sound.

4. **Autocorrelation.** Every impulse from one speaker pairs with the
   corresponding impulse from the other, so the autocorrelation peaks at `|D|`.
   Parabolic interpolation around the peak gives sub-sample precision.

### Why the search starts at 30 ms

30 ms is the precedence (Haas) fusion window: two arrivals closer together than
that are heard as one sound rather than as an echo. Two independent things fall
out of using it as the lag floor:

- **Nothing below it is worth correcting.** A 20 ms residual is inaudible as an
  echo, so reporting it would be false precision.
- **Room reflections all live below it.** Early reflections in a normal room
  arrive 5–25 ms after the direct sound. They appear in the autocorrelation just
  as strongly as the cross-term we want — and when one speaker is quieter than
  the other, *more* strongly. Starting the search above them removes an entire
  class of false lock for free.

A test in `tests/test_latency.py` pins this: a bridge speaker at a quarter of the
Sonos's level still locks correctly, which it does not if the search starts at a
few milliseconds.

### Sign

Autocorrelation is symmetric, so step 4 gives `|D|` and no direction. From a
single microphone this is genuinely unrecoverable — "the bridge is 180 ms late"
and "the bridge is 180 ms early" produce identical recordings.

A second measurement breaks it. Add a known probe offset `p` to the bridge,
which delays it further, and measure again. The two hypotheses predict different
magnitudes:

| hypothesis | second measurement |
| --- | --- |
| `D = +m` (bridge late) | `m + p` |
| `D = -m` (bridge early) | `\|p - m\|` |

Whichever prediction lands closer to the observation wins.

Choosing `p = 1.5m` separates the predictions maximally: `2.5m` against `0.5m`,
a five-fold gap that survives a noisy second measurement. `p` is clamped to
20–250 ms to stay measurable and sane, and because the clamp can break the 1.5
ratio the code compares against *both* predictions rather than simply asking
"did the gap grow?" — that shortcut inverts the sign whenever the clamp binds.

One consequence worth knowing: the probe pushes the speakers further apart, so
the second pass has to search past the default 500 ms ceiling.
`probe_search_ceiling()` widens it, and it is the first thing to check if a
calibration ever reports a confident but wrong direction.

### Applying it

The measurement is taken with whatever offset is already in force, so the
correction subtracts from it rather than replacing it:

```
    new_offset = current_offset - D
```

That is why re-running `calibrate` converges instead of oscillating, and why a
second run after changing codecs refines the existing number.

## Testing without hardware

`tests/test_latency.py` synthesises the microphone recording: two sources, a
known delay, three early reflections, configurable level mismatch and noise.
Every property that matters is pinned against ground truth — magnitude accuracy
from 35 ms to 480 ms, immunity to reflections, both directions of sign
resolution, the clamped-probe edge case, and the refusal to report a delay when
only one speaker is audible.

The one thing that cannot be tested this way is the acoustics of your actual
room, which is what `bangersync calibrate` is for.
