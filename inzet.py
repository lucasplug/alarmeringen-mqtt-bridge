"""Groepeert pagerberichten voor hetzelfde incident tot één inzet.

Bij één incident gaan vaak meerdere pagerberichten uit (brandweer,
ambulance, OvD), elk als eigen melding in de feed. Berichten met dezelfde
herkende locatie binnen een tijdvenster horen bij dezelfde inzet; zo kan
Home Assistant één notificatie sturen in plaats van drie.

Alle functies zijn puur: ze geven een nieuwe inzet terug zonder de state aan
te passen, zodat de state pas wordt bijgewerkt als MQTT de publicatie heeft
bevestigd.
"""

import re

# Hoe lager de index, hoe urgenter. Gebruikt om de prioriteit van een inzet
# te bepalen als de berichten verschillende prioriteiten hebben.
PRIORITY_ORDER = ("P1", "A1", "P2", "A2", "B1", "B2")


def location_key(payload: dict) -> str:
    """Sleutel om berichten aan elkaar te koppelen; leeg = niet koppelbaar."""
    locatie = re.sub(r"\s+", " ", payload.get("locatie") or "").strip().lower()
    if not locatie:
        return ""
    plaats = (payload.get("plaats") or "").strip().lower()
    return f"{locatie}|{plaats}"


def _most_urgent(priorities) -> str:
    known = [p for p in priorities if p in PRIORITY_ORDER]
    if known:
        return min(known, key=PRIORITY_ORDER.index)
    return next((p for p in priorities if p), "")


def build_inzet(inzetten: list[dict], payload: dict, now: float, window: int) -> tuple[dict, bool]:
    """Geeft (inzet, is_update) terug voor een nieuw bericht.

    is_update is True als het bericht bij een lopende inzet hoort (zelfde
    locatie, laatste bericht minder dan `window` seconden geleden)."""
    key = location_key(payload)
    existing = None
    if key:
        existing = next(
            (
                i
                for i in inzetten
                if i.get("key") == key and now - i.get("bijgewerkt_ts", 0) < window
            ),
            None,
        )

    if existing is None:
        inzet = {
            "id": payload["id"],
            "key": key,
            "locatie": payload.get("locatie", ""),
            "plaats": payload.get("plaats", ""),
            "start": payload.get("tijd", ""),
            "bijgewerkt": payload.get("tijd", ""),
            "bijgewerkt_ts": now,
            "diensten": [payload["dienst"]] if payload.get("dienst") else [],
            "prioriteit": payload.get("prioriteit", ""),
            "meldingen": [payload.get("titel", "")],
            "aantal": 1,
            "lat": payload.get("lat"),
            "lon": payload.get("lon"),
            "afstand_km": payload.get("afstand_km"),
            "update": False,
        }
        return inzet, False

    diensten = list(existing.get("diensten", []))
    if payload.get("dienst") and payload["dienst"] not in diensten:
        diensten.append(payload["dienst"])

    inzet = dict(existing)
    inzet.update(
        {
            "bijgewerkt": payload.get("tijd", "") or existing.get("bijgewerkt", ""),
            "bijgewerkt_ts": now,
            "diensten": diensten,
            "prioriteit": _most_urgent([existing.get("prioriteit", ""), payload.get("prioriteit", "")]),
            "meldingen": existing.get("meldingen", []) + [payload.get("titel", "")],
            "aantal": existing.get("aantal", 1) + 1,
            "update": True,
        }
    )
    # Coördinaten van het eerste bericht met een bekende locatie aanhouden.
    if inzet.get("lat") is None and payload.get("lat") is not None:
        inzet.update(lat=payload["lat"], lon=payload["lon"], afstand_km=payload.get("afstand_km"))
    return inzet, True


def merge_inzet(inzetten: list[dict], inzet: dict, now: float, window: int) -> list[dict]:
    """Nieuwe lijst lopende inzetten: deze inzet bijgewerkt, verlopen eruit."""
    kept = [
        i
        for i in inzetten
        if i.get("id") != inzet["id"] and now - i.get("bijgewerkt_ts", 0) < window
    ]
    return [inzet] + kept


def public_inzet(inzet: dict) -> dict:
    """De inzet zoals die naar MQTT gaat (zonder interne velden)."""
    return {k: v for k, v in inzet.items() if k not in ("key", "bijgewerkt_ts")}


def matches_filter(payload: dict, max_km: float | None, priorities: tuple[str, ...]) -> bool:
    """Of een melding door het notificatiefilter komt.

    Een ingestelde afstand vereist een bekende afstand; meldingen zonder
    herkende locatie komen er dan niet door. Zijn beide criteria gezet, dan
    moeten ze allebei kloppen."""
    if max_km is None and not priorities:
        return False
    if max_km is not None:
        afstand = payload.get("afstand_km")
        if afstand is None or afstand > max_km:
            return False
    if priorities and (payload.get("prioriteit") or "").upper() not in priorities:
        return False
    return True
