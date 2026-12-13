"""Tests voor HA Discovery, het status-topic en de lus over plaatsen."""

from unittest import mock

import main as app_main
import mqtt_client
from config import Source
from ha_discovery import discovery_messages
from tests.test_process import FIXTURE, FakeMqtt, make_config


def test_discovery_messages_per_source():
    source = Source("Katwijk", "https://x", "p2000", "/tmp/s.json")
    messages = dict(discovery_messages(source, "homeassistant", "p2000/status"))

    config = messages["homeassistant/sensor/p2000_p2000_laatste_melding/config"]
    assert config["state_topic"] == "p2000/laatste"
    assert config["json_attributes_topic"] == "p2000/laatste"
    assert config["availability_topic"] == "p2000/status"
    assert config["device"]["name"] == "P2000 Katwijk"
    afstand = messages["homeassistant/sensor/p2000_p2000_afstand/config"]
    assert afstand["unit_of_measurement"] == "km"
    # Unieke ID's per sensor.
    assert len({c["unique_id"] for c in messages.values()}) == len(messages)


def _publisher(**kwargs):
    with mock.patch("mqtt_client.mqtt.Client") as client_cls:
        client = client_cls.return_value
        publisher = mqtt_client.MqttPublisher("broker", 1883, "", "", "p2000", **kwargs)
    return publisher, client


def test_last_will_and_online_status():
    publisher, client = _publisher(status_topic="p2000/status")
    client.will_set.assert_called_once_with("p2000/status", "offline", qos=1, retain=True)

    publisher._on_connect(client, None, None, 0, None)
    client.publish.assert_called_with("p2000/status", "online", qos=1, retain=True)


def test_on_connected_hook_runs_after_connect_only():
    hook = mock.Mock()
    publisher, client = _publisher(on_connected=hook)
    publisher._on_connect(client, None, None, 5, None)
    hook.assert_not_called()
    publisher._on_connect(client, None, None, 0, None)
    hook.assert_called_once_with(publisher)


def test_close_publishes_offline():
    publisher, client = _publisher(status_topic="p2000/status")
    client.is_connected.return_value = True
    publisher.close()
    client.publish.assert_called_with("p2000/status", "offline", qos=1, retain=True)
    client.disconnect.assert_called_once()


def test_scoped_publisher_uses_own_topic_base():
    publisher, client = _publisher()
    client.is_connected.return_value = True
    client.publish.return_value.is_published.return_value = True
    assert publisher.scoped("p2000/noordwijk").publish_json("laatste", {"a": 1}) is True
    assert client.publish.call_args.args[0] == "p2000/noordwijk/laatste"


def test_publish_discovery_for_all_sources():
    mqtt = mock.Mock()
    cfg = make_config(
        sources=(
            Source("Katwijk", "https://a", "p2000", "/tmp/a.json"),
            Source("Noordwijk", "https://b", "p2000/noordwijk", "/tmp/b.json"),
        ),
        status_topic="p2000/status",
    )
    app_main.publish_discovery(mqtt, cfg)
    topics = [c.args[0] for c in mqtt.publish_nowait.call_args_list]
    assert any("p2000_noordwijk" in t for t in topics)
    assert all(c.kwargs["retain"] for c in mqtt.publish_nowait.call_args_list)


class _ScopingMqtt:
    """Geeft per topic_base een FakeMqtt terug, zoals MqttPublisher.scoped."""

    def __init__(self, fail_all=False):
        self.scopes = {}
        self.fail_all = fail_all

    def scoped(self, base):
        return self.scopes.setdefault(base, FakeMqtt(fail_all=self.fail_all))


def _response(status, content=b"", headers=None):
    response = mock.Mock(status_code=status, content=content, headers=headers or {})
    return response


def test_source_runner_retries_feed_after_mqtt_failure(tmp_path):
    source = Source("Katwijk", "https://x", "p2000", str(tmp_path / "state.json"))
    (tmp_path / "state.json").write_text('{"seen_ids": [], "history": []}')
    cfg = make_config()
    mqtt = _ScopingMqtt(fail_all=True)
    runner = app_main.SourceRunner(source, cfg, mqtt)
    feed = _response(200, FIXTURE.read_bytes(), {"ETag": '"v1"'})

    with mock.patch("rss_feed.requests.get", return_value=feed) as get:
        runner.poll(cfg)  # MQTT faalt: niets gezien, validators niet vastgelegd
        mqtt.scopes["p2000"].fail_all = False
        runner.poll(cfg)  # zelfde feed opnieuw, nu wel gepubliceerd
        assert "If-None-Match" not in get.call_args.kwargs["headers"]

    published = [p for p in mqtt.scopes["p2000"].published if p[0] == "melding"]
    assert len(published) == 3
    assert runner.cache.etag == '"v1"'


def test_source_runner_first_run_without_notifications(tmp_path):
    source = Source("Katwijk", "https://x", "p2000", str(tmp_path / "state.json"))
    cfg = make_config()
    mqtt = _ScopingMqtt()
    runner = app_main.SourceRunner(source, cfg, mqtt)
    assert runner.first_run is True

    with mock.patch("rss_feed.requests.get", return_value=_response(200, FIXTURE.read_bytes())):
        runner.poll(cfg)

    assert runner.first_run is False
    assert not [p for p in mqtt.scopes["p2000"].published if p[0] == "melding"]
    assert (tmp_path / "state.json").exists()
