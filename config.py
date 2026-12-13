import logging
import os
import re
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

# Ondergrens voor het pollinterval, om alarmeringen.nl niet te hameren.
MIN_INTERVAL = 10


class ConfigError(ValueError):
    """Ongeldige configuratie; de container hoort hierop te stoppen."""


def env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).lower() in ("true", "1", "yes", "on")


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, str(default)).strip()
    try:
        return int(raw)
    except ValueError:
        raise ConfigError(f"{name}={raw!r} is geen geldig getal")


def slugify(value: str) -> str:
    """Maakt een naam geschikt voor MQTT-topics, bestandsnamen en HA-ID's."""
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_") or "p2000"


def _env_float(name: str) -> float | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    try:
        return float(raw.replace(",", "."))
    except ValueError:
        raise ConfigError(f"{name}={raw!r} is geen geldig getal")


def _env_list(name: str) -> tuple[str, ...]:
    return tuple(
        part.strip().upper() for part in os.getenv(name, "").split(",") if part.strip()
    )


@dataclass(frozen=True)
class Source:
    """Eén plaats/feed met eigen topics en eigen state."""

    name: str
    feed_url: str
    topic_base: str
    state_file: str

    @property
    def slug(self) -> str:
        return slugify(self.topic_base)


@dataclass(frozen=True)
class Config:
    feed_url: str
    location_name: str
    country_name: str
    mqtt_host: str
    mqtt_port: int
    mqtt_user: str
    mqtt_password: str
    mqtt_topic_base: str
    interval: int
    history_size: int
    geocoding_enabled: bool
    home_lat: float | None
    home_lon: float | None
    geocoder_user_agent: str
    state_file: str
    max_seen_ids: int
    heartbeat_file: str
    repeat_window: int = 0
    # Extra topic 'melding/gefilterd' voor meldingen dichtbij en/of met een
    # bepaalde prioriteit. Beide leeg = filter uit.
    notify_max_km: float | None = None
    notify_priorities: tuple[str, ...] = ()
    # Berichten op dezelfde locatie binnen dit venster vormen één inzet.
    inzet_window: int = 0
    ha_discovery: bool = False
    ha_discovery_prefix: str = "homeassistant"
    status_topic: str = ""
    sources: tuple[Source, ...] = field(default_factory=tuple)

    @property
    def filter_enabled(self) -> bool:
        return self.notify_max_km is not None or bool(self.notify_priorities)

    def all_sources(self) -> tuple[Source, ...]:
        if self.sources:
            return self.sources
        return (Source(self.location_name, self.feed_url, self.mqtt_topic_base, self.state_file),)


def parse_feeds(raw: str, topic_base: str, state_file: str) -> tuple[Source, ...]:
    """FEEDS="Katwijk|https://...katwijk.rss;Noordwijk|https://...|p2000/noordwijk"

    Per plaats: naam|feed-url, optioneel |topic. Zonder topic wordt het
    <MQTT_TOPIC_BASE>/<naam>. De eerste plaats houdt STATE_FILE, de andere
    krijgen een eigen state-bestand ernaast."""
    sources: list[Source] = []
    state_dir = os.path.dirname(state_file)
    for index, item in enumerate(part.strip() for part in raw.split(";") if part.strip()):
        parts = [p.strip() for p in item.split("|")]
        if len(parts) not in (2, 3) or not parts[0] or not parts[1]:
            raise ConfigError(f"FEEDS-item {item!r} moet 'naam|feed-url' of 'naam|feed-url|topic' zijn")
        name, url = parts[0], parts[1]
        topic = (parts[2] if len(parts) == 3 and parts[2] else f"{topic_base}/{slugify(name)}").rstrip("/")
        path = state_file if index == 0 else os.path.join(state_dir, f"state-{slugify(name)}.json")
        sources.append(Source(name, url, topic, path))
    if len({s.topic_base for s in sources}) != len(sources):
        raise ConfigError("FEEDS: iedere plaats moet een eigen topic hebben")
    return tuple(sources)


def load_config() -> Config:
    """Leest en valideert alle configuratie uit environment variables.

    Ongeldige verplichte waarden geven een ConfigError (container stopt met
    een duidelijke fout); herstelbare waarden worden geclampt met een warning.
    """
    topic_base = os.getenv("MQTT_TOPIC_BASE", "p2000").strip().rstrip("/") or "p2000"
    state_file = os.getenv("STATE_FILE", "/app/data/state.json")

    feeds_raw = os.getenv("FEEDS", "").strip()
    sources = parse_feeds(feeds_raw, topic_base, state_file) if feeds_raw else ()

    if sources:
        feed_url, location_name = sources[0].feed_url, sources[0].name
    else:
        feed_url = os.getenv("FEED_URL", "").strip()
        if not feed_url:
            raise ConfigError("FEED_URL (of FEEDS) ontbreekt")

        location_name = os.getenv("LOCATION_NAME", "").strip()
        if not location_name:
            raise ConfigError("LOCATION_NAME ontbreekt")

    country_name = os.getenv("COUNTRY_NAME", "Nederland").strip()
    if not country_name:
        raise ConfigError("COUNTRY_NAME mag niet leeg zijn")

    mqtt_port = _env_int("MQTT_PORT", 1883)
    if not 1 <= mqtt_port <= 65535:
        raise ConfigError(f"MQTT_PORT={mqtt_port} valt buiten 1-65535")

    interval = _env_int("INTERVAL", 60)
    if interval <= 0:
        raise ConfigError(f"INTERVAL={interval} moet positief zijn")
    if interval < MIN_INTERVAL:
        logger.warning("INTERVAL=%d is erg kort; geclampt naar %d", interval, MIN_INTERVAL)
        interval = MIN_INTERVAL

    history_size = _env_int("HISTORY_SIZE", 5)
    if history_size < 1:
        raise ConfigError(f"HISTORY_SIZE={history_size} moet minimaal 1 zijn")

    max_seen_ids = _env_int("MAX_SEEN_IDS", 1000)
    if max_seen_ids < history_size:
        logger.warning(
            "MAX_SEEN_IDS=%d is kleiner dan HISTORY_SIZE=%d; verhoogd naar %d",
            max_seen_ids,
            history_size,
            history_size,
        )
        max_seen_ids = history_size

    repeat_window_minutes = _env_int("REPEAT_WINDOW_MINUTES", 30)
    if repeat_window_minutes < 0:
        raise ConfigError(
            f"REPEAT_WINDOW_MINUTES={repeat_window_minutes} mag niet negatief zijn"
        )

    notify_max_km = _env_float("NOTIFY_MAX_KM")
    if notify_max_km is not None and notify_max_km <= 0:
        raise ConfigError(f"NOTIFY_MAX_KM={notify_max_km} moet positief zijn")
    notify_priorities = _env_list("NOTIFY_PRIORITIES")

    inzet_window_minutes = _env_int("INZET_WINDOW_MINUTES", 15)
    if inzet_window_minutes < 0:
        raise ConfigError(
            f"INZET_WINDOW_MINUTES={inzet_window_minutes} mag niet negatief zijn"
        )

    # Geocoding: alleen aan als de thuiscoördinaten er allebei zijn en geldig
    # zijn. Dit wordt éénmalig bij het opstarten gecontroleerd, zodat de
    # poll-loop niet iedere minuut dezelfde warning logt.
    geocoding_enabled = env_bool("GEOCODING_ENABLED", True)
    home_lat: float | None = None
    home_lon: float | None = None
    if geocoding_enabled:
        raw_lat = os.getenv("HOME_LAT", "").strip()
        raw_lon = os.getenv("HOME_LON", "").strip()
        try:
            if raw_lat and raw_lon:
                home_lat = float(raw_lat)
                home_lon = float(raw_lon)
            else:
                raise ValueError("HOME_LAT/HOME_LON ontbreken")
        except ValueError as exc:
            logger.warning("Geocoding uitgeschakeld: %s", exc)
            geocoding_enabled = False

    if notify_max_km is not None and not geocoding_enabled:
        logger.warning(
            "NOTIFY_MAX_KM is gezet maar geocoding staat uit: zonder afstand "
            "komt er niets op melding/gefilterd"
        )

    return Config(
        feed_url=feed_url,
        location_name=location_name,
        country_name=country_name,
        mqtt_host=os.getenv("MQTT_HOST", "localhost"),
        mqtt_port=mqtt_port,
        mqtt_user=os.getenv("MQTT_USER", ""),
        mqtt_password=os.getenv("MQTT_PASSWORD", ""),
        mqtt_topic_base=topic_base,
        interval=interval,
        history_size=history_size,
        geocoding_enabled=geocoding_enabled,
        home_lat=home_lat,
        home_lon=home_lon,
        geocoder_user_agent=os.getenv(
            "GEOCODER_USER_AGENT", "alarmeringen-mqtt-bridge/1.0"
        ),
        state_file=state_file,
        max_seen_ids=max_seen_ids,
        heartbeat_file=os.getenv("HEARTBEAT_FILE", "/app/data/heartbeat"),
        repeat_window=repeat_window_minutes * 60,
        notify_max_km=notify_max_km,
        notify_priorities=notify_priorities,
        inzet_window=inzet_window_minutes * 60,
        ha_discovery=env_bool("HA_DISCOVERY", True),
        ha_discovery_prefix=os.getenv("HA_DISCOVERY_PREFIX", "homeassistant").strip().rstrip("/")
        or "homeassistant",
        status_topic=os.getenv("MQTT_STATUS_TOPIC", "").strip() or f"{topic_base}/status",
        sources=sources,
    )
