import logging

import feedparser
import requests

from models import Alert

# (connect, read) timeouts: een traag of half-open antwoord van de feed mag
# de poll-loop nooit langdurig blokkeren.
REQUEST_TIMEOUT = (5, 15)

# Bovengrens op het aantal feed-items per poll. Bewust los van HISTORY_SIZE:
# bij een grote inzet gaan er binnen één poll meer pagerberichten uit dan er
# in de historie passen, en die moeten allemaal verstuurd worden.
MAX_FEED_ENTRIES = 100

logger = logging.getLogger(__name__)


class FeedError(RuntimeError):
    """De feed is opgehaald maar niet als RSS te parsen."""


def parse_feed(content, limit, location_name):
    """Parst RSS-bytes naar Alerts. Netwerkloos, dus goed testbaar."""
    feed = feedparser.parse(content)

    # feedparser zet 'bozo' ook bij kleine fouten (een verkeerd gecodeerde
    # letter, een onbekende entity zoals &nbsp;) terwijl de items gewoon
    # leesbaar zijn. Alleen afkeuren als er niets bruikbaars uit komt, anders
    # blokkeert één kapot bericht alle meldingen.
    if feed.bozo:
        if not feed.entries:
            raise FeedError(f"RSS-feed fout: {feed.bozo_exception}")
        logger.warning("RSS-feed niet helemaal geldig, items wel gelezen: %s", feed.bozo_exception)

    return [Alert.from_entry(entry, location_name) for entry in feed.entries[:limit]]


class FeedCache:
    """ETag/Last-Modified van de laatst volledig verwerkte feed.

    Met deze validators vraagt de bridge alarmeringen.nl om alleen een nieuwe
    feed te sturen als die veranderd is (HTTP 304 anders). De validators van
    een nieuw antwoord worden pas gebruikt na commit(): als de meldingen nog
    niet allemaal verwerkt zijn (bv. MQTT onbereikbaar), moet de volgende
    poll de feed opnieuw krijgen en niet een 304."""

    def __init__(self):
        self.etag = None
        self.last_modified = None
        self._pending = None

    def headers(self) -> dict:
        headers = {}
        if self.etag:
            headers["If-None-Match"] = self.etag
        if self.last_modified:
            headers["If-Modified-Since"] = self.last_modified
        return headers

    def stage(self, response) -> None:
        self._pending = (response.headers.get("ETag"), response.headers.get("Last-Modified"))

    def commit(self) -> None:
        if self._pending is not None:
            self.etag, self.last_modified = self._pending
            self._pending = None


def fetch_alerts(feed_url, limit, user_agent, location_name, cache: FeedCache | None = None):
    """Haalt de feed zelf op (met expliciete timeout, User-Agent en
    statuscontrole) en geeft de inhoud aan feedparser. Netwerkfouten komen
    als requests.RequestException naar boven, parsefouten als FeedError,
    zodat de aanroeper ze gescheiden kan loggen.

    Met een FeedCache wordt een conditional GET gedaan; is de feed niet
    veranderd, dan is het resultaat None."""
    headers = {"User-Agent": user_agent}
    if cache is not None:
        headers.update(cache.headers())

    response = requests.get(feed_url, timeout=REQUEST_TIMEOUT, headers=headers)
    if response.status_code == 304:
        return None
    response.raise_for_status()

    alerts = parse_feed(response.content, limit, location_name)
    if cache is not None:
        cache.stage(response)
    return alerts
