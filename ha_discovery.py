"""Home Assistant MQTT Discovery: sensoren verschijnen vanzelf in HA.

Per plaats één apparaat ("P2000 <plaats>") met sensoren voor de laatste
melding. Alle sensoren gebruiken het status-topic als availability, zodat ze
'niet beschikbaar' worden zodra de bridge offline is.
"""

from config import Source

# (object_id, naam, value_template, extra config)
_SENSORS = (
    ("laatste_melding", "Laatste melding", "{{ value_json.titel }}", {"icon": "mdi:alarm-light"}),
    ("dienst", "Dienst", "{{ value_json.dienst }}", {"icon": "mdi:ambulance"}),
    ("prioriteit", "Prioriteit", "{{ value_json.prioriteit }}", {"icon": "mdi:alert"}),
    ("locatie", "Locatie", "{{ value_json.locatie }}", {"icon": "mdi:map-marker"}),
    (
        "afstand",
        "Afstand",
        "{{ value_json.afstand_km if value_json.afstand_km is not none else 'unknown' }}",
        {"unit_of_measurement": "km", "icon": "mdi:map-marker-distance"},
    ),
    (
        "tijd",
        "Tijd",
        "{{ value_json.tijd if value_json.tijd else 'unknown' }}",
        {"device_class": "timestamp"},
    ),
)


def discovery_messages(source: Source, prefix: str, status_topic: str) -> list[tuple[str, dict]]:
    """(topic, config) per sensor voor deze plaats; publiceren met retain."""
    device = {
        "identifiers": [f"alarmeringen_mqtt_bridge_{source.slug}"],
        "name": f"P2000 {source.name}",
        "manufacturer": "alarmeringen-mqtt-bridge",
        "model": "P2000 via alarmeringen.nl",
    }
    messages = []
    for object_id, name, template, extra in _SENSORS:
        unique_id = f"p2000_{source.slug}_{object_id}"
        config = {
            "name": name,
            "unique_id": unique_id,
            "object_id": unique_id,
            "state_topic": f"{source.topic_base}/laatste",
            "value_template": template,
            "availability_topic": status_topic,
            "payload_available": "online",
            "payload_not_available": "offline",
            "device": device,
            **extra,
        }
        if object_id == "laatste_melding":
            # Alle velden (omschrijving, link, coördinaten) als attributen.
            config["json_attributes_topic"] = f"{source.topic_base}/laatste"
        messages.append((f"{prefix}/sensor/{unique_id}/config", config))
    return messages
