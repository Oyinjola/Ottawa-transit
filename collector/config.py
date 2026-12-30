"""Settings, read from environment variables or a .env file."""
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

PROJECT_DIR = Path(__file__).resolve().parent.parent
BASE = "https://nextrip-public-api.azure-api.net/octranspo"

VEHICLE_POSITIONS = "vehicle_positions"
TRIP_UPDATES = "trip_updates"
STATIC_SCHEDULE = "static_schedule"

DEFAULTS = {
    "VEHICLE_POSITIONS_URL": f"{BASE}/gtfs-rt-vp/beta/v1/VehiclePositions",
    "TRIP_UPDATES_URL": f"{BASE}/gtfs-rt-tp/beta/v1/TripUpdates",
    "STATIC_SCHEDULE_URL": (
        "https://oct-gtfs-emasagcnfmcgeham.z01.azurefd.net/public-access/GTFSExport.zip"
    ),
    "FETCH_INTERVAL_SECONDS": "60",
    "REQUEST_TIMEOUT_SECONDS": "30",
    "DATA_DIR": "data",
    "KEEP_LOCAL_DAYS": "14",
    "B2_BUCKET": "",
    "COLLECTION_PING_URL": "",
    "BACKUP_PING_URL": "",
}
SECRETS = ("OC_TRANSPO_KEY", "B2_KEY_ID", "B2_APPLICATION_KEY")
MIN_INTERVAL = 15
MIN_KEEP_DAYS = 14  # local files are never removed sooner than this


class ConfigError(Exception):
    """A setting is missing or wrong. Messages never include the key."""


@dataclass(frozen=True)
class Settings:
    key: str = field(repr=False)  # repr=False keeps it out of printed settings
    live_urls: dict
    static_url: str
    interval: int
    timeout: int
    data_dir: Path
    keep_days: int = MIN_KEEP_DAYS
    b2_bucket: str = ""
    b2_key_id: str = field(default="", repr=False)
    b2_key: str = field(default="", repr=False)
    collection_ping_url: str = field(default="", repr=False)
    backup_ping_url: str = field(default="", repr=False)

    @property
    def secrets(self):
        """Everything that must never appear in a log. Ping addresses count too."""
        return [self.key, self.b2_key, self.b2_key_id, self.collection_ping_url,
                self.backup_ping_url]

    @property
    def backup_ready(self):
        return bool(self.b2_bucket and self.b2_key_id and self.b2_key)


def read_env_file(path):
    """Parse simple NAME=value lines. Blank lines and # comments are skipped."""
    values = {}
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return values
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"Cannot read {path}: {type(exc).__name__}") from None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name, value = name.strip().removeprefix("export ").strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        else:
            value = re.split(r"(?:^|\s)#", value, maxsplit=1)[0].strip()
        values[name] = value
    return values


def _whole_number(values, name, minimum):
    try:
        number = int(values[name])
    except ValueError:
        raise ConfigError(f"{name} must be a whole number") from None
    if number < minimum:
        raise ConfigError(f"{name} must be at least {minimum}")
    return number


def _check_url(name, url):
    """The key goes out with live requests, so insist on https (except local tests)."""
    parts = urlsplit(url)
    local = parts.hostname in ("127.0.0.1", "localhost")
    if not parts.hostname or not (parts.scheme == "https" or (parts.scheme == "http" and local)):
        raise ConfigError(f"{name} must be an https:// address")
    return url


def load_settings(env_file=None, environ=None, need_key=True):
    environ = os.environ if environ is None else environ
    env_file = env_file or environ.get("COLLECTOR_ENV_FILE") or PROJECT_DIR / ".env"
    values = {**DEFAULTS, **read_env_file(env_file)}
    for name in [*DEFAULTS, *SECRETS]:
        if environ.get(name):
            values[name] = environ[name]

    key, b2_key_id, b2_key = (values.get(name, "") for name in SECRETS)
    if need_key and not key:
        raise ConfigError(f"OC_TRANSPO_KEY is empty. Add it to {env_file}")
    # Letters, digits and simple punctuation only. A stray space or line break would
    # otherwise surface later in an error message that quotes the key.
    for name, secret in zip(SECRETS, (key, b2_key_id, b2_key)):
        if secret and not re.fullmatch(r"[A-Za-z0-9._~+/=-]{8,}", secret):
            raise ConfigError(f"{name} looks wrong (too short, or has spaces or odd characters)")
    bucket = values["B2_BUCKET"]
    if bucket and not re.fullmatch(r"[A-Za-z0-9-]{6,63}", bucket):
        raise ConfigError("B2_BUCKET must be just the bucket name (letters, digits and dashes)")

    data_dir = Path(values["DATA_DIR"]).expanduser()
    if not data_dir.is_absolute():
        data_dir = PROJECT_DIR / data_dir
    return Settings(
        key=key,
        live_urls={
            VEHICLE_POSITIONS: _check_url("VEHICLE_POSITIONS_URL", values["VEHICLE_POSITIONS_URL"]),
            TRIP_UPDATES: _check_url("TRIP_UPDATES_URL", values["TRIP_UPDATES_URL"]),
        },
        static_url=_check_url("STATIC_SCHEDULE_URL", values["STATIC_SCHEDULE_URL"]),
        interval=_whole_number(values, "FETCH_INTERVAL_SECONDS", MIN_INTERVAL),
        timeout=_whole_number(values, "REQUEST_TIMEOUT_SECONDS", 1),
        data_dir=data_dir,
        keep_days=_whole_number(values, "KEEP_LOCAL_DAYS", MIN_KEEP_DAYS),
        b2_bucket=bucket,
        b2_key_id=b2_key_id,
        b2_key=b2_key,
        **{name.lower(): _check_url(name, values[name]) if values[name] else ""
           for name in ("COLLECTION_PING_URL", "BACKUP_PING_URL")},
    )
