"""Tests voor configuratievalidatie bij het opstarten."""

import pytest

from config import MIN_INTERVAL, ConfigError, load_config


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in (
        "MQTT_PORT",
        "INTERVAL",
        "HISTORY_SIZE",
        "MAX_SEEN_IDS",
        "GEOCODING_ENABLED",
        "HOME_LAT",
        "HOME_LON",
        "LOCATION_NAME",
        "COUNTRY_NAME",
        "FEED_URL",
        "REPEAT_WINDOW_MINUTES",
        "FEEDS",
        "NOTIFY_MAX_KM",
        "NOTIFY_PRIORITIES",
        "INZET_WINDOW_MINUTES",
        "HA_DISCOVERY",
        "MQTT_STATUS_TOPIC",
        "MQTT_TOPIC_BASE",
        "STATE_FILE",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LOCATION_NAME", "Katwijk")
    monkeypatch.setenv("FEED_URL", "https://example.test/katwijk.rss")


def test_defaults_are_valid():
    cfg = load_config()
    assert cfg.location_name == "Katwijk"
    assert cfg.country_name == "Nederland"
    assert cfg.mqtt_port == 1883
    assert cfg.interval == 60
    assert cfg.history_size == 5
    assert cfg.repeat_window == 30 * 60


def test_location_name_is_required(monkeypatch):
    monkeypatch.delenv("LOCATION_NAME")
    with pytest.raises(ConfigError, match="LOCATION_NAME"):
        load_config()


def test_feed_url_is_required(monkeypatch):
    monkeypatch.delenv("FEED_URL")
    with pytest.raises(ConfigError, match="FEED_URL"):
        load_config()


def test_country_name_may_be_overridden(monkeypatch):
    monkeypatch.setenv("COUNTRY_NAME", "België")
    assert load_config().country_name == "België"


def test_invalid_mqtt_port_raises(monkeypatch):
    monkeypatch.setenv("MQTT_PORT", "70000")
    with pytest.raises(ConfigError, match="MQTT_PORT"):
        load_config()


def test_non_numeric_value_raises(monkeypatch):
    monkeypatch.setenv("INTERVAL", "vaak")
    with pytest.raises(ConfigError, match="INTERVAL"):
        load_config()


def test_zero_interval_raises(monkeypatch):
    monkeypatch.setenv("INTERVAL", "0")
    with pytest.raises(ConfigError, match="INTERVAL"):
        load_config()


def test_short_interval_is_clamped(monkeypatch):
    monkeypatch.setenv("INTERVAL", "2")
    assert load_config().interval == MIN_INTERVAL


def test_history_size_minimum(monkeypatch):
    monkeypatch.setenv("HISTORY_SIZE", "0")
    with pytest.raises(ConfigError, match="HISTORY_SIZE"):
        load_config()


def test_max_seen_ids_bumped_to_history_size(monkeypatch):
    monkeypatch.setenv("HISTORY_SIZE", "8")
    monkeypatch.setenv("MAX_SEEN_IDS", "3")
    assert load_config().max_seen_ids == 8


def test_geocoding_disabled_without_home_coordinates(monkeypatch):
    monkeypatch.setenv("GEOCODING_ENABLED", "true")
    cfg = load_config()
    assert cfg.geocoding_enabled is False


def test_geocoding_disabled_with_invalid_coordinates(monkeypatch):
    monkeypatch.setenv("GEOCODING_ENABLED", "true")
    monkeypatch.setenv("HOME_LAT", "tweeenvijftig")
    monkeypatch.setenv("HOME_LON", "4.4")
    cfg = load_config()
    assert cfg.geocoding_enabled is False


def test_geocoding_enabled_with_valid_coordinates(monkeypatch):
    monkeypatch.setenv("GEOCODING_ENABLED", "true")
    monkeypatch.setenv("HOME_LAT", "52.2")
    monkeypatch.setenv("HOME_LON", "4.4")
    cfg = load_config()
    assert cfg.geocoding_enabled is True
    assert cfg.home_lat == 52.2
    assert cfg.home_lon == 4.4


def test_repeat_window_zero_disables(monkeypatch):
    monkeypatch.setenv("REPEAT_WINDOW_MINUTES", "0")
    assert load_config().repeat_window == 0


def test_negative_repeat_window_rejected(monkeypatch):
    monkeypatch.setenv("REPEAT_WINDOW_MINUTES", "-5")
    with pytest.raises(ConfigError, match="REPEAT_WINDOW_MINUTES"):
        load_config()


def test_new_feature_defaults():
    cfg = load_config()
    assert cfg.filter_enabled is False
    assert cfg.inzet_window == 15 * 60
    assert cfg.ha_discovery is True
    assert cfg.status_topic == "p2000/status"
    [source] = cfg.all_sources()
    assert (source.name, source.topic_base) == ("Katwijk", "p2000")


def test_notify_filter_parsing(monkeypatch):
    monkeypatch.setenv("NOTIFY_MAX_KM", "2,5")
    monkeypatch.setenv("NOTIFY_PRIORITIES", "p1, a1")
    cfg = load_config()
    assert cfg.notify_max_km == 2.5
    assert cfg.notify_priorities == ("P1", "A1")
    assert cfg.filter_enabled


def test_invalid_notify_max_km(monkeypatch):
    monkeypatch.setenv("NOTIFY_MAX_KM", "-1")
    with pytest.raises(ConfigError, match="NOTIFY_MAX_KM"):
        load_config()


def test_feeds_with_multiple_places(monkeypatch):
    monkeypatch.delenv("FEED_URL")
    monkeypatch.delenv("LOCATION_NAME")
    monkeypatch.setenv("STATE_FILE", "/app/data/state.json")
    monkeypatch.setenv(
        "FEEDS",
        "Katwijk|https://alarmeringen.nl/feeds/city/katwijk.rss|p2000;"
        "Noordwijk|https://alarmeringen.nl/feeds/city/noordwijk.rss",
    )
    cfg = load_config()
    katwijk, noordwijk = cfg.all_sources()
    assert (katwijk.topic_base, katwijk.state_file) == ("p2000", "/app/data/state.json")
    assert noordwijk.topic_base == "p2000/noordwijk"
    assert noordwijk.state_file == "/app/data/state-noordwijk.json"
    assert cfg.location_name == "Katwijk"


def test_feeds_invalid_item(monkeypatch):
    monkeypatch.setenv("FEEDS", "alleen-een-naam")
    with pytest.raises(ConfigError, match="FEEDS"):
        load_config()


def test_feeds_duplicate_topic(monkeypatch):
    monkeypatch.setenv("FEEDS", "A|https://a|p2000;B|https://b|p2000")
    with pytest.raises(ConfigError, match="eigen topic"):
        load_config()
