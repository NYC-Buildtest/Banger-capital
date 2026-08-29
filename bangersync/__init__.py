"""bangersync -- sync a Bluetooth or analogue speaker with a Sonos over AirPlay 2."""

__version__ = "0.1.0"

from . import audio, config, latency

__all__ = ["audio", "config", "latency", "__version__"]
