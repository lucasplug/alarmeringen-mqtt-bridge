"""Tests voor inzet-groepering en het notificatiefilter (puur, zonder MQTT)."""

from inzet import build_inzet, matches_filter, merge_inzet, public_inzet


def _payload(i, locatie="Cantineweg", dienst="brandweer", prio="P1", afstand=1.9):
    return {
        "id": f"id{i}",
        "titel": f"bericht {i}",
        "tijd": f"2026-10-26T12:0{i}:00+01:00",
        "locatie": locatie,
        "plaats": "Katwijk",
        "dienst": dienst,
        "prioriteit": prio,
        "lat": 52.18,
        "lon": 4.41,
        "afstand_km": afstand,
    }


def test_messages_on_same_location_form_one_inzet():
    first, update = build_inzet([], _payload(1, prio="P2"), now=1000, window=900)
    assert update is False and first["aantal"] == 1
    inzetten = merge_inzet([], first, 1000, 900)

    second, update = build_inzet(inzetten, _payload(2, dienst="ambulance", prio="A1"), now=1100, window=900)

    assert update is True
    assert second["id"] == first["id"]
    assert second["aantal"] == 2
    assert second["diensten"] == ["brandweer", "ambulance"]
    # Urgentste prioriteit wint.
    assert second["prioriteit"] == "A1"
    assert second["meldingen"] == ["bericht 1", "bericht 2"]


def test_location_match_ignores_case_and_whitespace():
    first, _ = build_inzet([], _payload(1, locatie="Cantineweg"), 1000, 900)
    inzetten = merge_inzet([], first, 1000, 900)
    _, update = build_inzet(inzetten, _payload(2, locatie="  cantineweg "), 1060, 900)
    assert update is True


def test_new_inzet_after_window_or_other_location():
    first, _ = build_inzet([], _payload(1), 1000, 900)
    inzetten = merge_inzet([], first, 1000, 900)

    _, later = build_inzet(inzetten, _payload(2), 1000 + 901, 900)
    _, elsewhere = build_inzet(inzetten, _payload(3, locatie="Zeeweg"), 1100, 900)

    assert later is False
    assert elsewhere is False


def test_messages_without_location_are_never_grouped():
    first, _ = build_inzet([], _payload(1, locatie=""), 1000, 900)
    inzetten = merge_inzet([], first, 1000, 900)
    _, update = build_inzet(inzetten, _payload(2, locatie=""), 1010, 900)
    assert update is False


def test_merge_drops_expired_inzetten_and_public_hides_internals():
    old, _ = build_inzet([], _payload(1, locatie="Zeeweg"), 0, 900)
    new, _ = build_inzet([], _payload(2), 2000, 900)
    inzetten = merge_inzet([old], new, 2000, 900)
    assert [i["id"] for i in inzetten] == ["id2"]
    assert "key" not in public_inzet(new) and "bijgewerkt_ts" not in public_inzet(new)


def test_filter_off_when_not_configured():
    assert matches_filter(_payload(1), None, ()) is False


def test_filter_on_distance():
    assert matches_filter(_payload(1, afstand=1.9), 2.0, ()) is True
    assert matches_filter(_payload(1, afstand=2.5), 2.0, ()) is False
    # Onbekende afstand komt niet door een afstandsfilter.
    assert matches_filter(_payload(1, afstand=None), 2.0, ()) is False


def test_filter_on_priority_and_combined():
    assert matches_filter(_payload(1, prio="a1"), None, ("A1", "P1")) is True
    assert matches_filter(_payload(1, prio="B2"), None, ("A1", "P1")) is False
    # Beide gezet: beide moeten kloppen.
    assert matches_filter(_payload(1, prio="P1", afstand=5), 2.0, ("P1",)) is False
    assert matches_filter(_payload(1, prio="P1", afstand=1), 2.0, ("P1",)) is True
