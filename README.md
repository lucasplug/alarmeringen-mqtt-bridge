# 🚨 P2000 MQTT-monitor

Een lichte Docker-container die de RSS-feed van **alarmeringen.nl** uitleest en nieuwe meldingen publiceert naar een MQTT-broker. Ontworpen voor gebruik met Home Assistant, Frigate, Node-RED en andere MQTT-clients.

## Features

- 🚒 Leest de RSS-feed van alarmeringen.nl
- 📡 Publiceert meldingen via MQTT
- 🏠 Integratie met Home Assistant
- 📜 Houdt de laatste 5 meldingen bij
- 📍 Optionele geocoding + afstand tot huis (via Nominatim)
- 💾 Bewaart state op schijf (overleeft een container-herstart)
- 🔄 Polling-interval instelbaar
- 🐳 Docker Compose ondersteuning
- 🔐 MQTT authenticatie
- 🧩 Home Assistant MQTT Discovery: sensoren verschijnen vanzelf
- 🎯 Filter-topic voor meldingen dichtbij en/of met een bepaalde prioriteit
- 🚨 Groepering van pagerberichten per inzet (één notificatie per incident)
- 🟢 Online/offline-status via MQTT Last Will
- 🗺️ Meerdere plaatsen in één container
- 📉 Conditional GET (ETag/Last-Modified): minder verkeer naar alarmeringen.nl

---

## MQTT Topics

| Topic | Retained | Omschrijving |
|--------|:--------:|--------------|
| `p2000/laatste` | ✅ | Laatste melding |
| `p2000/historie` | ✅ | Laatste 5 meldingen |
| `p2000/melding` | ❌ | Alleen nieuwe meldingen |
| `p2000/melding/gefilterd` | ❌ | Nieuwe meldingen die door het filter komen (`NOTIFY_MAX_KM` / `NOTIFY_PRIORITIES`) |
| `p2000/inzet` | ❌ | Inzet: alle berichten op dezelfde locatie binnen `INZET_WINDOW_MINUTES`; `"update": true` als er een bericht bij een lopende inzet komt |
| `p2000/status` | ✅ | `online` / `offline` (Last Will: ook bij een crash) |
| `homeassistant/sensor/.../config` | ✅ | Home Assistant Discovery |

Bij meerdere plaatsen (`FEEDS`) krijgt iedere plaats zijn eigen topics, bv.
`p2000/noordwijk/laatste`. Het status-topic is gedeeld.

---

## Environment variables

| Variabele | Omschrijving | Standaard |
|------------|--------------|-----------|
| `LOCATION_NAME` | Plaats of gebied voor locatieherkenning en geocoding | **verplicht** |
| `COUNTRY_NAME` | Land voor geocoding | `Nederland` |
| `MQTT_HOST` | MQTT Broker | `localhost` |
| `MQTT_PORT` | MQTT Poort | `1883` |
| `MQTT_USER` | MQTT Gebruiker | *(leeg)* |
| `MQTT_PASSWORD` | MQTT Wachtwoord | *(leeg)* |
| `MQTT_TOPIC_BASE` | Basis MQTT-topic | `p2000` |
| `FEED_URL` | RSS-feed voor de gekozen plaats of het gebied | **verplicht** |
| `INTERVAL` | Polling interval (seconden) | `60` |
| `HISTORY_SIZE` | Aantal meldingen in historie | `5` |
| `REPEAT_WINDOW_MINUTES` | Herhaalde pagerberichten met exact dezelfde tekst binnen dit aantal minuten worden niet opnieuw verstuurd (`0` = uit) | `30` |
| `GEOCODING_ENABLED` | Geocoding aan/uit | `true` |
| `HOME_LAT` | Breedtegraad van je huis (voor afstand) | *(leeg)* |
| `HOME_LON` | Lengtegraad van je huis (voor afstand) | *(leeg)* |
| `GEOCODER_USER_AGENT` | User-Agent voor Nominatim-verzoeken | `alarmeringen-mqtt-bridge/1.0` |
| `STATE_FILE` | Pad naar het state-bestand (seen_ids/historie) | `/app/data/state.json` |
| `MAX_SEEN_IDS` | Max. aantal onthouden alert-ID's | `1000` |
| `HEARTBEAT_FILE` | Pad naar het heartbeat-bestand voor de healthcheck | `/app/data/heartbeat` |
| `NOTIFY_MAX_KM` | Alleen meldingen binnen deze afstand (km) op `melding/gefilterd`; vereist geocoding + `HOME_LAT`/`HOME_LON` | *(leeg = geen afstandsfilter)* |
| `NOTIFY_PRIORITIES` | Alleen deze prioriteiten op `melding/gefilterd`, bv. `P1,A1` | *(leeg = geen prioriteitsfilter)* |
| `INZET_WINDOW_MINUTES` | Berichten op dezelfde locatie binnen dit aantal minuten vormen één inzet (`0` = uit) | `15` |
| `HA_DISCOVERY` | Home Assistant MQTT Discovery aan/uit | `true` |
| `HA_DISCOVERY_PREFIX` | Discovery-prefix van Home Assistant | `homeassistant` |
| `MQTT_STATUS_TOPIC` | Topic voor `online`/`offline` | `<MQTT_TOPIC_BASE>/status` |
| `FEEDS` | Meerdere plaatsen: `Naam\|feed-url[\|topic]`, gescheiden door `;`. Vervangt `FEED_URL`/`LOCATION_NAME` | *(leeg)* |
| `LOG_LEVEL` | Logniveau (`DEBUG`, `INFO`, `WARNING`, ...) | `INFO` |

Ongeldige verplichte waarden (bv. een MQTT-poort buiten 1–65535) stoppen de container met een duidelijke foutmelding; herstelbare waarden worden geclampt met een warning in de log.

De applicatie is niet aan Katwijk gebonden. Gebruik voor een andere plaats een
bijpassende combinatie van `LOCATION_NAME`, `FEED_URL` en `MQTT_TOPIC_BASE`.
Bijvoorbeeld voor Noordwijk:

```yaml
LOCATION_NAME: "Noordwijk"
COUNTRY_NAME: "Nederland"
FEED_URL: "https://alarmeringen.nl/feeds/city/noordwijk.rss"
MQTT_TOPIC_BASE: "p2000"
```

---

## Installatie

`docker-compose.yml` is zelfstandig: alle environment variables staan inline en het gebruikt het kant-en-klare image van GHCR — er is geen `.env` nodig.

**Portainer:** ga naar **Stacks → Add stack → Web editor**, plak de inhoud van `docker-compose.yml`, vul je MQTT-gegevens in en deploy.

**Zonder Portainer:**

```bash
docker compose up -d
```

**Updaten:** `docker compose pull && docker compose up -d` (de stack volgt `:latest`).

**Terugrollen:** zet in de compose tijdelijk een specifieke versietag (bv.
`image: ghcr.io/lucasplug/alarmeringen-mqtt-bridge:1.0.0`) of een image-digest
(`docker images --digests`), en draai `docker compose up -d`. Terug naar
nieuwste: tag weer op `:latest` zetten en opnieuw pullen.

**Lokaal ontwikkelen** (bouwt uit de broncode, leest `.env`):

```bash
git clone https://github.com/lucasplug/alarmeringen-mqtt-bridge.git
cd alarmeringen-mqtt-bridge
cat > .env << 'EOF'
MQTT_HOST=mqtt.example.local
LOCATION_NAME=Katwijk
COUNTRY_NAME=Nederland
MQTT_PORT=1883
MQTT_USER=mqtt
MQTT_PASSWORD=vervang_dit
HOME_LAT=52.2
HOME_LON=4.4
EOF
docker compose -f docker-compose.dev.yml up -d --build
```

Beide compose-varianten mounten een named volume op `/app/data`, zodat `state.json`
(en dus je "reeds geziene meldingen") een herstart van de container overleeft.

---

## Betrouwbaarheid

- Meldingen worden met **MQTT QoS 1** gepubliceerd en pas als "gezien" gemarkeerd
  nadat de broker alle drie de publicaties heeft bevestigd. Valt MQTT tijdelijk
  weg, dan wordt de melding bij een volgende poll gewoon opnieuw geprobeerd —
  er gaat geen alarmering permanent verloren.
- P2000 herhaalt pagerberichten vaak na een paar minuten met exact dezelfde
  tekst. Zo'n herhaling binnen `REPEAT_WINDOW_MINUTES` wordt als gezien
  gemarkeerd maar niet opnieuw gepubliceerd, zodat Home Assistant geen dubbele
  notificatie stuurt.
- Bij de **eerste start** (nog geen `state.json`) worden de meldingen die al in
  de feed staan overgenomen in `laatste`/`historie`, maar niet naar `melding`
  gestuurd: dat zijn meestal oude meldingen.
- Zonder MQTT-verbinding wordt er niets in de wachtrij van de MQTT-client
  gezet; de volgende poll probeert het opnieuw. Zo komen er na een storing
  geen opgestapelde dubbele berichten binnen.
- Wordt er geen straat of weg herkend, dan blijven `lat`/`lon`/`afstand_km`
  leeg in plaats van de afstand tot het centrum van de plaats te tonen.
- De hele feed wordt per poll gelezen (niet alleen de laatste `HISTORY_SIZE`
  items), zodat bij een grote inzet met veel pagerberichten tegelijk niets
  wegvalt. Een feed met een kleine fout (bv. één verkeerd gecodeerde letter)
  wordt nog steeds verwerkt zolang de items leesbaar zijn.
- De RSS-feed wordt opgehaald met expliciete timeouts en statuscontrole, zodat
  een hangende verbinding de poll-loop niet blokkeert.
- De container heeft een **healthcheck** op basis van een heartbeat die de
  hoofdloop na iedere iteratie schrijft. Tijdelijke uitval van de feed of MQTT
  houdt de container gewoon healthy (geen restart-loop); alleen een echt
  hangende of gestopte loop wordt unhealthy.
- Bij `SIGTERM` (Portainer-update, herstart) wordt de state weggeschreven en de
  MQTT-verbinding netjes gesloten.

---

## Ontwikkelen & testen

```bash
pip install -r requirements-dev.txt
pytest
```

De tests draaien volledig zonder netwerk (RSS, MQTT en geocoding zijn gemockt)
en dekken o.a. feed-parsing, nieuw-vs-gezien, de publiceer-dan-onthouden-volgorde
bij MQTT-storingen, state-opslag, historie- en seen-ids-begrenzing, de
geocodecache en configuratievalidatie.

---

## Home Assistant

Voeg de MQTT-integratie toe en configureer deze met dezelfde broker. Met
`HA_DISCOVERY=true` (standaard) verschijnt per plaats een apparaat
**P2000 <plaats>** met sensoren voor de laatste melding, dienst, prioriteit,
locatie, afstand en tijd. Ze worden *niet beschikbaar* als de bridge offline is.

Voorbeeld: één notificatie per inzet, alleen voor P1/A1 dichtbij. Gebruik
daarvoor `p2000/inzet` (niet bij updates) of `p2000/melding/gefilterd`:

```yaml
automation:
  - alias: "P2000 inzet dichtbij"
    trigger:
      - platform: mqtt
        topic: p2000/inzet
    condition:
      - "{{ not trigger.payload_json.update }}"
      - "{{ trigger.payload_json.afstand_km is not none and trigger.payload_json.afstand_km < 2 }}"
    action:
      - service: notify.mobile_app_telefoon
        data:
          title: "{{ trigger.payload_json.prioriteit }} {{ trigger.payload_json.locatie }}"
          message: "{{ trigger.payload_json.meldingen | join(', ') }}"
```

Voorbeeldtopics:

```
p2000/laatste
p2000/historie
p2000/melding
```

---

## MQTT Payload

Voorbeeld van een melding:

```json
{
  "id": "6f5f7f0b...",
  "titel": "P1 Woningbrand",
  "omschrijving": "Prins Hendrikkade Katwijk",
  "tijd": "2026-07-09T18:20:00",
  "link": "https://alarmeringen.nl/...",
  "dienst": "brandweer",
  "prioriteit": "P1",
  "locatie": "Prins Hendrikkade",
  "plaats": "Katwijk",
  "lat": 52.2011,
  "lon": 4.3997,
  "afstand_km": 1.4
}
```
