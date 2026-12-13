import json
import logging
import paho.mqtt.client as mqtt


class MqttPublisher:
    def __init__(
        self,
        host,
        port,
        user,
        password,
        topic_base,
        status_topic=None,
        on_connected=None,
    ):
        self.topic_base = topic_base.rstrip("/")
        self.status_topic = status_topic
        # Wordt na iedere (her)verbinding aangeroepen, bv. om HA Discovery
        # opnieuw te publiceren (HA kan intussen herstart zijn).
        self.on_connected = on_connected
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)

        if user:
            self.client.username_pw_set(user, password)

        # Last Will: valt de bridge weg zonder netjes af te sluiten (crash,
        # netwerk), dan zet de broker het status-topic zelf op 'offline'.
        if status_topic:
            self.client.will_set(status_topic, "offline", qos=1, retain=True)

        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect

        # Automatisch herverbinden met backoff (1s -> 120s) als de
        # verbinding wegvalt.
        self.client.reconnect_delay_set(min_delay=1, max_delay=120)

        # connect_async (i.p.v. connect) zorgt dat de container niet
        # meteen crasht als de MQTT-broker bij het opstarten nog niet
        # bereikbaar is. Paho blijft dan op de achtergrond retryen
        # zodra loop_start() draait.
        self.client.connect_async(host, port, keepalive=60)
        self.client.loop_start()

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            logging.info("Verbonden met MQTT broker")
            # Vanuit de paho-callback niet wachten op bevestiging (dat zou de
            # netwerkloop blokkeren); QoS 1 zorgt voor aflevering.
            if self.status_topic:
                client.publish(self.status_topic, "online", qos=1, retain=True)
            if self.on_connected:
                try:
                    self.on_connected(self)
                except Exception:
                    logging.exception("Fout bij publiceren na verbinden")
        else:
            logging.warning("MQTT verbinding mislukt: %s", reason_code)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        logging.warning("MQTT verbinding verbroken: %s", reason_code)

    def publish_json(self, subtopic, payload, retain=False, qos=1) -> bool:
        """Publiceert onder topic_base; zie publish_topic."""
        return self.publish_topic(f"{self.topic_base}/{subtopic}", payload, retain, qos)

    def publish_nowait(self, topic, payload, retain=False, qos=1) -> None:
        """Publiceren zonder op bevestiging te wachten (voor gebruik in
        paho-callbacks, zoals HA Discovery na het verbinden)."""
        message = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        self.client.publish(topic, message, qos=qos, retain=retain)

    def scoped(self, topic_base) -> "ScopedPublisher":
        """Publisher voor één plaats met een eigen topic_base."""
        return ScopedPublisher(self, topic_base)

    def publish_topic(self, topic, payload, retain=False, qos=1) -> bool:
        """Publiceert en geeft True terug zodra de broker de publicatie heeft
        bevestigd. QoS 1 zorgt dat berichten die tijdens een korte
        verbindingsstoring gepubliceerd worden, door paho worden gequeued en
        bij reconnect alsnog worden afgeleverd."""

        # Zonder verbinding niet publiceren: paho zou het bericht in zijn
        # eigen wachtrij zetten en bij reconnect alsnog versturen, terwijl de
        # volgende poll het opnieuw probeert. Dat gaf een groeiende wachtrij
        # en dubbele berichten na een langere storing.
        if not self.client.is_connected():
            logging.warning("Niet verbonden met MQTT; %s niet gepubliceerd", topic)
            return False

        message = json.dumps(payload, ensure_ascii=False)
        result = self.client.publish(topic, message, qos=qos, retain=retain)

        # Timeout voorkomt dat de poll-loop oneindig blijft hangen als de
        # broker langdurig onbereikbaar is. wait_for_publish gooit een
        # exception als de verbinding net tussendoor wegviel.
        try:
            result.wait_for_publish(timeout=10)
        except (RuntimeError, ValueError) as exc:
            logging.warning("Publiceren naar %s mislukt: %s", topic, exc)
            return False

        if result.is_published():
            logging.info("Gepubliceerd naar %s", topic)
            return True

        logging.warning("Publiceren naar %s (nog) niet bevestigd", topic)
        return False

    def close(self) -> None:
        """Netjes afsluiten: 'offline' melden, verbinding verbreken en
        netwerkloop stoppen. Bij een nette disconnect stuurt de broker de
        Last Will niet, dus 'offline' moet hier zelf gepubliceerd worden."""
        if self.status_topic and self.client.is_connected():
            try:
                self.client.publish(self.status_topic, "offline", qos=1, retain=True).wait_for_publish(
                    timeout=5
                )
            except (RuntimeError, ValueError) as exc:
                logging.warning("Kon offline-status niet publiceren: %s", exc)
        self.client.disconnect()
        self.client.loop_stop()


class ScopedPublisher:
    """Zelfde verbinding, ander topic_base (meerdere plaatsen)."""

    def __init__(self, publisher: MqttPublisher, topic_base: str):
        self.publisher = publisher
        self.topic_base = topic_base.rstrip("/")

    def publish_json(self, subtopic, payload, retain=False, qos=1) -> bool:
        return self.publisher.publish_topic(f"{self.topic_base}/{subtopic}", payload, retain, qos)
