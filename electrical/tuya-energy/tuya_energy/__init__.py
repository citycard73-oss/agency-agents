"""Data collection and control for Tuya Wi-Fi energy meters / voltage relays."""

from .alerts import Alert, AlertEngine, TelegramNotifier
from .client import TuyaApiError, TuyaClient
from .collector import EnergyCollector
from .config import Config, ConfigError
from .dashboard import render as render_dashboard
from .local import LocalClient, LocalDeviceBook, LocalError
from .meters import MeterReading, normalize
from .panel import Limits, Panel, PanelEntry
from .storage import Storage

__all__ = [
    "Alert",
    "AlertEngine",
    "Config",
    "ConfigError",
    "EnergyCollector",
    "Limits",
    "LocalClient",
    "LocalDeviceBook",
    "LocalError",
    "MeterReading",
    "Panel",
    "PanelEntry",
    "Storage",
    "TelegramNotifier",
    "TuyaApiError",
    "TuyaClient",
    "normalize",
    "render_dashboard",
]
__version__ = "0.1.0"
