# Troubleshooting

Start with `bangersync doctor` — it checks the pieces most likely to be missing.

## The bridge does not appear in the AirPlay list

**Check the services.**

```bash
systemctl status shairport-sync nqptp avahi-daemon
journalctl -u shairport-sync -n 50 --no-pager
```

**Confirm AirPlay 2 is actually compiled in.** The Debian package usually is not
built with it:

```bash
shairport-sync -V     # the version string must contain 'airplay-2'
```

If it does not, re-run `install/install.sh`, which builds from source.

**nqptp must be running and must own UDP 319/320 alone.** shairport-sync will
not offer AirPlay 2 without it, and another PTP daemon on the machine will take
the ports from under it:

```bash
systemctl status nqptp
sudo ss -ulnp | grep -E ':(319|320)'
```

**Same subnet, and mDNS reaching across it.** AirPlay discovery is mDNS. Guest
networks, client isolation, and split 2.4/5 GHz SSIDs on some routers all break
it. Put the phone, the Sonos, and the bridge on one network before debugging
anything else.

## Audio drops out or stutters

**Wi-Fi and Bluetooth are fighting.** On a Pi Zero 2 W they share one antenna,
and this is by far the most common cause. Plug in Ethernet, or move to a Pi with
a better radio.

**The speaker went to sleep.** Portable speakers power down on idle.
`disable_standby_mode = "always"` in the config keeps the stream open, and the
keepalive service reconnects:

```bash
journalctl -t bangersync-bt -n 30 --no-pager
```

**Another device grabbed the speaker.** Bluetooth speakers accept one connection
at a time; a phone that auto-connects will steal it. Forget the speaker on that
phone.

**The buffer is too tight.** Raise `resync_threshold_in_seconds` in
`/etc/shairport-sync.conf` — 0.050 is a reasonable starting point, and marginal
Wi-Fi may want more.

## Calibration says "no delay found"

The message is deliberately careful, because from a single microphone two very
different situations look identical: the speakers are already in sync, **or only
one of them was actually audible**. The tool cannot distinguish them and will not
pretend to.

Confirm by ear that both speakers were playing during the recording. If they
were, you are done. If they were not, the usual reasons are:

- only one speaker was ticked in the AirPlay picker;
- the microphone sat much closer to one speaker — put it roughly midway;
- one speaker was far quieter than the other — match levels by ear first;
- the room was too loud, or the recording clipped (the tool warns about both).

## Calibration picks the wrong direction

The direction comes from the two-pass probe. If it comes out backwards:

**Re-run it.** A noisy second pass is the usual cause, and the tool warns when
the two hypotheses fit almost equally well ("direction is uncertain").

**Skip the probe if you can hear which one lags:**

```bash
bangersync calibrate --assume late     # the bridge speaker trails the Sonos
bangersync calibrate --assume early
```

**Check nothing moved between passes.** The microphone and both speakers must
stay put; the probe pass compares against the first measurement.

## It still echoes after calibrating

**Run it again.** Corrections accumulate onto the offset already in force, so a
second pass refines the first. Two runs usually converge.

**Check the offset actually landed:**

```bash
bangersync offset
systemctl status shairport-sync   # must have restarted since the write
```

**Bluetooth codec changed.** SBC and AAC have materially different latencies, and
the negotiated codec can change between connections. Re-calibrate, or pin the
codec if your stack allows it.

**You are below 30 ms.** The tool will not chase a residual smaller than the
fusion window, because two arrivals that close are heard as one sound. If it
still sounds wrong at that point, the problem is not timing — check that both
speakers are playing the same content at sane levels.

## Correcting by hand

If you know the number, skip the microphone entirely:

```bash
bangersync offset --set -185      # negative plays earlier; ms
```

Rough starting points: Bluetooth SBC ≈ −200 ms, Bluetooth AAC ≈ −150 ms, USB DAC
into aux ≈ −20 ms. These are starting points, not answers — the real value varies
by adapter and speaker, which is the whole reason for measuring.

## Starting over

```bash
sudo cp /etc/shairport-sync.conf.bangersync.bak /etc/shairport-sync.conf
sudo systemctl restart shairport-sync
```

`install.sh` also keeps any pre-existing config at
`/etc/shairport-sync.conf.pre-bangersync`.
