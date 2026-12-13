import logging
import os
import signal
import sys
import threading
import time

import requests

from config import Config, ConfigError, Source, load_config
from geocoding import geocode, haversine_km
from ha_discovery import discovery_messages
from inzet import build_inzet, matches_filter, merge_inzet, public_inzet
from mqtt_client import MqttPublisher
from rss_feed import MAX_FEED_ENTRIES, FeedCache, FeedError, fetch_alerts
from state import AlertState

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s: %(message)s",
)


def enrich_alert(alert, cfg: Config):
    """Verrijkt een melding met geocoding en afstand tot huis. Config-fouten
    (ontbrekende coördinaten) zijn al bij het opstarten afgevangen."""
    if not cfg.geocoding_enabled:
        return alert

    # Zonder herkende straat/weg zou alleen de plaats gegeocodeerd worden;
    # dat geeft de afstand tot het centrum en suggereert een precisie die
    # er niet is. Dan liever geen coördinaten.
    if not getattr(alert, "locatie", ""):
        logging.info("Geen locatie herkend, geocoding overgeslagen: %s", alert.titel)
        return alert

    location_parts = [alert.locatie]

    if getattr(alert, "plaats", ""):
        location_parts.append(alert.plaats)
    else:
        location_parts.append(cfg.location_name)

    location_parts.append(cfg.country_name)

    query = ", ".join(location_parts)

    try:
        geo = geocode(query, cfg.geocoder_user_agent)

        if not geo:
            logging.warning("Geen geocode-resultaat voor: %s", query)
            return alert

        alert.lat = geo["lat"]
        alert.lon = geo["lon"]
        alert.afstand_km = haversine_km(cfg.home_lat, cfg.home_lon, alert.lat, alert.lon)

        logging.info(
            "Geocode OK: %s -> %.5f, %.5f (%s km)",
            query,
            alert.lat,
            alert.lon,
            alert.afstand_km,
        )

    except Exception as exc:
        logging.warning("Geocoding mislukt voor %s: %s", query, exc)

    return alert


def process_alerts(
    alerts, state: AlertState, mqtt, cfg: Config, announce: bool = True, now=None
) -> bool:
    """Publiceert nieuwe meldingen en markeert ze PAS als gezien nadat alle
    drie de MQTT-publicaties door de broker bevestigd zijn. Zo raakt een
    melding niet permanent kwijt als MQTT tijdelijk onbereikbaar is: de
    volgende poll probeert het gewoon opnieuw.

    Met announce=False (eerste start zonder state) worden 'laatste' en
    'historie' wel bijgewerkt, maar gaat er niets naar 'melding': de feed
    bevat dan vooral oude meldingen die geen notificatie meer moeten geven.

    Geeft True terug als er state is gewijzigd (en dus opgeslagen moet worden).
    """
    state_changed = False
    now = time.time() if now is None else now

    for alert in reversed(alerts):
        if state.is_seen(alert.id):
            continue

        if state.is_repeat(alert.titel, now):
            logging.info("Herhaling van eerdere melding overgeslagen: %s", alert.titel)
            state.remember(alert.id)
            state_changed = True
            continue

        alert = enrich_alert(alert, cfg)
        payload = alert.to_dict()

        # Historie eerst lokaal opbouwen; pas definitief maken als de
        # publicaties gelukt zijn.
        candidate_history = ([payload] + state.history)[: cfg.history_size]

        inzet, inzet_update = (None, False)
        if cfg.inzet_window:
            inzet, inzet_update = build_inzet(state.inzetten, payload, now, cfg.inzet_window)

        # Volgorde: eerst de retained topics, dan de notificatie-topics. Alles
        # moet bevestigd zijn voordat de melding als gezien geldt.
        published = (
            mqtt.publish_json("laatste", payload, retain=True)
            and mqtt.publish_json("historie", candidate_history, retain=True)
            and (not announce or mqtt.publish_json("melding", payload, retain=False))
            and (
                not announce
                or not matches_filter(payload, cfg.notify_max_km, cfg.notify_priorities)
                or mqtt.publish_json("melding/gefilterd", payload, retain=False)
            )
            and (
                not announce
                or inzet is None
                or mqtt.publish_json("inzet", public_inzet(inzet), retain=False)
            )
        )

        if not published:
            logging.warning(
                "MQTT-publicatie niet bevestigd; melding '%s' wordt bij de "
                "volgende poll opnieuw geprobeerd",
                alert.titel,
            )
            break

        state.history = candidate_history
        if inzet is not None:
            state.inzetten = merge_inzet(state.inzetten, inzet, now, cfg.inzet_window)
            if inzet_update:
                logging.info("Bericht toegevoegd aan lopende inzet op %s", inzet["locatie"])
        state.remember(alert.id)
        state.remember_title(alert.titel, now)
        state_changed = True

        if announce:
            logging.info("Nieuwe melding gepubliceerd: %s", alert.titel)
        else:
            logging.info("Bestaande melding overgenomen (geen notificatie): %s", alert.titel)

    return state_changed


def touch_heartbeat(path: str) -> None:
    """Schrijft een heartbeat-timestamp na iedere voltooide poll-iteratie.
    De Docker-healthcheck controleert de leeftijd hiervan; zo faalt de check
    alleen als de hoofdloop echt hangt of gestopt is, en niet wanneer de
    feed of MQTT tijdelijk onbereikbaar is (dat zou een restart-loop geven)."""
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(str(time.time()))
    except Exception as exc:
        logging.debug("Kon heartbeat niet schrijven: %s", exc)


class SourceRunner:
    """Feed, state en topics van één plaats."""

    def __init__(self, source: Source, cfg: Config, mqtt: MqttPublisher):
        self.source = source
        self.publisher = mqtt.scoped(source.topic_base)
        self.cache = FeedCache()
        self.state = AlertState(
            max_seen_ids=cfg.max_seen_ids,
            history_size=cfg.history_size,
            repeat_window=cfg.repeat_window,
        )
        # Zonder state (eerste start, volume kwijt) staat de feed vol
        # meldingen die al uren oud kunnen zijn; die niet als nieuwe melding
        # versturen.
        self.first_run = not self.state.load(source.state_file)
        if self.first_run:
            logging.info(
                "Eerste start voor %s: huidige feed wordt overgenomen zonder notificaties",
                source.name,
            )

    def poll(self, cfg: Config) -> None:
        try:
            alerts = fetch_alerts(
                self.source.feed_url,
                MAX_FEED_ENTRIES,
                cfg.geocoder_user_agent,
                self.source.name,
                cache=self.cache,
            )
        except requests.RequestException as exc:
            logging.warning("Feed %s niet bereikbaar: %s", self.source.name, exc)
            return
        except FeedError as exc:
            logging.warning("Feed %s niet te parsen: %s", self.source.name, exc)
            return

        if alerts is None:
            logging.debug("Feed %s ongewijzigd (304)", self.source.name)
            return

        try:
            if process_alerts(
                alerts, self.state, self.publisher, cfg, announce=not self.first_run
            ):
                self.state.save(self.source.state_file)
        except Exception:
            logging.exception("Fout bij verwerken/publiceren voor %s", self.source.name)
            return

        # Pas klaar als alles uit de feed verwerkt is (een MQTT-storing kan
        # een ronde onderbreken); pas dan mag een volgende poll een 304
        # krijgen voor deze feed.
        if all(self.state.is_seen(a.id) for a in alerts):
            self.cache.commit()
            self.first_run = False

    def save(self) -> None:
        self.state.save(self.source.state_file)


def publish_discovery(mqtt: MqttPublisher, cfg: Config) -> None:
    for source in cfg.all_sources():
        for topic, config in discovery_messages(source, cfg.ha_discovery_prefix, cfg.status_topic):
            mqtt.publish_nowait(topic, config, retain=True)
    logging.info("Home Assistant Discovery gepubliceerd")


def main() -> int:
    try:
        cfg = load_config()
    except ConfigError as exc:
        logging.error("Ongeldige configuratie: %s", exc)
        return 1

    sources = cfg.all_sources()
    for source in sources:
        logging.info("P2000-monitor voor %s: %s -> %s", source.name, source.feed_url, source.topic_base)
    logging.info("MQTT broker: %s:%s (status: %s)", cfg.mqtt_host, cfg.mqtt_port, cfg.status_topic)

    mqtt = MqttPublisher(
        host=cfg.mqtt_host,
        port=cfg.mqtt_port,
        user=cfg.mqtt_user,
        password=cfg.mqtt_password,
        topic_base=cfg.mqtt_topic_base,
        status_topic=cfg.status_topic,
        on_connected=(lambda m: publish_discovery(m, cfg)) if cfg.ha_discovery else None,
    )
    runners = [SourceRunner(source, cfg, mqtt) for source in sources]

    # Graceful shutdown: bij SIGTERM/SIGINT (Portainer-update, herstart)
    # de lopende iteratie afmaken, state wegschrijven en MQTT netjes sluiten.
    stop = threading.Event()

    def _handle_signal(signum, frame):
        logging.info("Signaal %s ontvangen, netjes afsluiten...", signum)
        stop.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    while not stop.is_set():
        for runner in runners:
            runner.poll(cfg)

        touch_heartbeat(cfg.heartbeat_file)
        stop.wait(cfg.interval)

    for runner in runners:
        runner.save()
    mqtt.close()
    logging.info("Gestopt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
