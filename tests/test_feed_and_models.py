"""Tests voor RSS-parsing en Alert-extractie — volledig zonder netwerk.

feed_sample.xml volgt het standaard RSS 2.0-formaat van alarmeringen.nl
(title/description/link/guid/pubDate), met representatieve P2000-teksten.
"""

from pathlib import Path
from unittest import mock

import pytest
import requests

from rss_feed import REQUEST_TIMEOUT, FeedError, fetch_alerts, parse_feed
from models import extract_locatie

FIXTURE = Path(__file__).parent / "fixtures" / "feed_sample.xml"


@pytest.fixture()
def feed_bytes() -> bytes:
    return FIXTURE.read_bytes()


def test_parse_feed_extracts_alert_fields(feed_bytes):
    alerts = parse_feed(feed_bytes, limit=5, location_name="Katwijk")
    assert len(alerts) == 3

    brand = alerts[0]
    assert brand.titel == "P1 Woningbrand Prins Hendrikkade Katwijk"
    assert brand.prioriteit == "P1"
    assert brand.dienst == "brandweer"
    assert brand.locatie == "Prins Hendrikkade"
    assert brand.plaats == "Katwijk"
    # 10:39 UTC wordt 12:39 Nederlandse zomertijd.
    assert brand.tijd == "2026-07-10T12:39:00+02:00"

    ambu = alerts[1]
    assert ambu.dienst == "ambulance"
    assert ambu.prioriteit == "A1"
    assert ambu.locatie == "Zeeweg"

    politie = alerts[2]
    assert politie.dienst == "politie"
    assert politie.locatie == "Tramstraat"


def test_parse_feed_ids_are_stable_and_unique(feed_bytes):
    first = parse_feed(feed_bytes, limit=5, location_name="Katwijk")
    second = parse_feed(feed_bytes, limit=5, location_name="Katwijk")
    assert [a.id for a in first] == [a.id for a in second]
    assert len({a.id for a in first}) == 3


def test_parse_feed_respects_limit(feed_bytes):
    assert len(parse_feed(feed_bytes, limit=2, location_name="Katwijk")) == 2


def test_empty_feed_is_valid():
    empty = b'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title></channel></rss>'
    assert parse_feed(empty, limit=5, location_name="Katwijk") == []


def test_invalid_feed_raises_feed_error():
    with pytest.raises(FeedError):
        parse_feed(b"dit is geen xml <<<", limit=5, location_name="Katwijk")


def test_fetch_alerts_uses_timeout_and_status_check(feed_bytes):
    response = mock.Mock()
    response.content = feed_bytes
    with mock.patch("rss_feed.requests.get", return_value=response) as get:
        alerts = fetch_alerts(
            "https://example.test/feed.rss", 5, "test-agent/1.0", "Katwijk"
        )

    assert len(alerts) == 3
    response.raise_for_status.assert_called_once()
    _, kwargs = get.call_args
    assert kwargs["timeout"] == REQUEST_TIMEOUT
    assert kwargs["headers"]["User-Agent"] == "test-agent/1.0"


def test_fetch_alerts_propagates_network_errors():
    with mock.patch(
        "rss_feed.requests.get", side_effect=requests.ConnectionError("kapot")
    ):
        with pytest.raises(requests.RequestException):
            fetch_alerts(
                "https://example.test/feed.rss", 5, "test-agent/1.0", "Katwijk"
            )


def test_parse_feed_uses_configured_location(feed_bytes):
    alerts = parse_feed(feed_bytes, limit=5, location_name="Noordwijk")
    assert all(alert.plaats == "Noordwijk" for alert in alerts)


def test_location_extraction_uses_configured_location():
    assert (
        extract_locatie(
            "A1 Duinweg NWRDZH", "Ambulance met spoed naar Duinweg in Noordwijk", "Noordwijk"
        )
        == "Duinweg"
    )


def test_minor_feed_error_still_returns_alerts(feed_bytes):
    # Eén onbekende entity maakt de feed formeel ongeldig (bozo), maar de
    # items zijn leesbaar en mogen niet allemaal verloren gaan.
    broken = feed_bytes.replace(b"Zeeweg in Katwijk katwzh", b"Zeeweg&nbsp;in Katwijk katwzh")
    alerts = parse_feed(broken, limit=5, location_name="Katwijk")
    assert len(alerts) == 3


def test_wrongly_encoded_feed_still_returns_alerts():
    latin1 = (
        '<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel>'
        "<title>x</title><item><title>A1 Caféstraat Katwijk</title>"
        "<guid>1</guid></item></channel></rss>"
    ).encode("latin-1")
    alerts = parse_feed(latin1, limit=5, location_name="Katwijk")
    assert len(alerts) == 1


def _feed_with(n: int) -> bytes:
    items = "".join(
        f"<item><title>P 1 BDH-01 inzet {i} Zeeweg Katwijk</title>"
        f"<guid>{i}</guid><pubDate>Fri, 10 Jul 2026 10:{i:02d}:00 +0000</pubDate></item>"
        for i in range(n)
    )
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>{items}</channel></rss>'.encode()


def test_main_loop_reads_more_entries_than_history_size():
    # Bij een grote inzet komen er binnen één poll meer berichten binnen dan
    # HISTORY_SIZE (5); die moeten allemaal verwerkt worden.
    from rss_feed import MAX_FEED_ENTRIES

    alerts = parse_feed(_feed_with(12), limit=MAX_FEED_ENTRIES, location_name="Katwijk")
    assert len(alerts) == 12


def _response(status, content=b"", headers=None):
    response = mock.Mock()
    response.status_code = status
    response.content = content
    response.headers = headers or {}
    return response


def test_conditional_get_uses_committed_validators_only(feed_bytes):
    from rss_feed import FeedCache

    cache = FeedCache()
    first = _response(200, feed_bytes, {"ETag": '"abc"', "Last-Modified": "Fri, 10 Jul 2026 10:40:00 GMT"})
    with mock.patch("rss_feed.requests.get", return_value=first) as get:
        assert len(fetch_alerts("https://x", 5, "ua", "Katwijk", cache=cache)) == 3
        # Nog niet gecommit (meldingen niet verwerkt): geen conditional headers.
        fetch_alerts("https://x", 5, "ua", "Katwijk", cache=cache)
        assert "If-None-Match" not in get.call_args.kwargs["headers"]

    cache.commit()
    with mock.patch("rss_feed.requests.get", return_value=_response(304)) as get:
        assert fetch_alerts("https://x", 5, "ua", "Katwijk", cache=cache) is None
        headers = get.call_args.kwargs["headers"]
    assert headers["If-None-Match"] == '"abc"'
    assert headers["If-Modified-Since"] == "Fri, 10 Jul 2026 10:40:00 GMT"
