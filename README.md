# Ottawa Live Buses

Unofficial student project, not affiliated with OC Transpo or the City of Ottawa.

Where Ottawa's buses are right now, built on real transit data that this project collects itself: vehicle positions, trip updates and the published schedule.

> **The old data was simulated.** Earlier versions of this project showed numbers made up with random values. That data, and the dashboard and API that used it, have been removed. Everything here now uses real data. Where there isn't enough of it yet, the app says "Not enough data yet".

## How it fits together

```mermaid
flowchart LR
    T["OC Transpo<br>live feeds"] -->|"secret key, once a minute"| C
    subgraph server ["Small server (no public access)"]
        C["Collector"] --> F[("Raw files")]
        F -->|"read only"| P["Publisher"]
    end
    F -->|"hourly"| B[("Backblaze<br>backup")]
    P -->|"small summary, once a minute"| W["Cloudflare"]
    W --> V["Visitors' browsers"]
    M["OpenFreeMap<br>street map"] --> V
```

**Why the app is separate from the collector**

- **A missed minute is gone for good.** A web page can be fixed and reloaded, but nobody can go back and collect yesterday's bus positions. So the collector does one job, and nothing else can interrupt it.
- **The app can fail safely.** The publisher only reads finished files. It runs as a different user that cannot change the data, with strict limits on memory and processor use. If it crashes, collection carries on.
- **Visitors never reach the server.** The server only sends data out. Its firewall stays closed, and a busy day for the website adds no work for the collector.
- **The key stays private.** Only the collector has the OC Transpo key. The publisher, Cloudflare and visitors' browsers never see it.

## The app

- Live map with every reported vehicle, refreshed about once a minute
- Filter by route, or tap a bus for its route, destination and when it was last seen
- Upcoming arrivals at a stop, labelled "predicted" because they are estimates from the feed
- A warning when data is more than 4 minutes old. After 10 minutes, old positions are hidden instead of left frozen on the map
- Clear messages if the server stops, the feed stops, the free hosting limit is reached or the visitor is offline

The page is in `web/public`, the Cloudflare code in `web/src`, and the server program that feeds it in `publisher`.

## What the collector does

- Fetches vehicle positions and trip updates once every 60 seconds (configurable)
- Saves every response unchanged and compressed
- Downloads the schedule each night between midnight and 2 am Ottawa time, and keeps each version that changed
- Logs every attempt: time, status, size, feed timestamp, duplicate or not, and any error
- Waits longer after errors and rate limits, and restarts by itself after a crash or reboot
- Backs up to Backblaze B2 every hour, and removes local files older than 14 days only after their backup checksum matches
- Stops signalling an alert service when either feed stalls, so an email goes out

Raw data and keys are never committed to git.

## Where the data goes

```
data/
  raw/vehicle_positions/2026-12-30/20261230T184500.123Z_feed-1798656290.pb.gz
  raw/trip_updates/2026-12-30/...
  raw/static_schedule/2026-12-30/20261230T051000.000Z_<content id>.zip
  errors/...       responses that were not valid data
  attempts.db      SQLite log with one row per attempt
```

Folder dates and the first time in each file name are UTC. The number after `feed-` is the feed's own timestamp, in Unix seconds. On a server the data is in `/var/lib/ottawa-transit` instead of `data/`.

To read a saved file (needs `pip install gtfs-realtime-bindings`):

```python
import gzip
from google.transit import gtfs_realtime_pb2

feed = gtfs_realtime_pb2.FeedMessage()
feed.ParseFromString(gzip.open("path/to/file.pb.gz").read())
print(len(feed.entity), "records")
```

## Try it on your computer

You need Python 3.11 or newer and an OC Transpo developer key.

1. Install the test tools. On Windows this also adds time zone data that the collector needs.
   ```bash
   python -m pip install -r requirements-dev.txt
   ```
2. Copy `.env.example` to `.env` and put your key after `OC_TRANSPO_KEY=`.
3. Fetch each live feed once:
   ```bash
   python -m collector once
   ```

Run the tests. They use fake responses, so they need no key:

```bash
python -m pytest
```

The backup tests are skipped if [rclone](https://rclone.org) is not installed.

## Run it on a server

For Ubuntu 24.04. Log in with an SSH key as a normal user who can use `sudo`, not as root.

1. Download the project:
   ```bash
   sudo git clone -b real-data https://github.com/Oyinjola/Ottawa-transit /opt/ottawa-transit
   ```
2. Allow SSH keys only and block all other incoming traffic. Keep the window open until a second login works.
   ```bash
   sudo /opt/ottawa-transit/deploy/secure.sh
   ```
3. Create a private Backblaze B2 bucket, and an application key limited to it with read and write access.
4. Create two [Healthchecks.io](https://healthchecks.io) checks: one for collection (period 5 minutes, grace 25 minutes) and one for backups (period 1 hour, grace 5 hours).
5. Run the installer. The first time, it creates the settings file and lists what is missing.
   ```bash
   sudo /opt/ottawa-transit/deploy/install.sh
   ```
6. Fill in the settings, then run the installer again:
   ```bash
   sudo nano /opt/ottawa-transit/.env
   ```

## Everyday commands on the server

| Command | What it does |
|---|---|
| `transit status` | Last success, missing snapshots, duplicates, backups and disk used |
| `transit once` | Fetch each live feed once |
| `transit schedule` | Download the schedule now |
| `transit backup` | Back up now |
| `sudo journalctl -u ottawa-transit -n 50` | Show the latest log lines |
| `sudo systemctl restart ottawa-transit` | Restart, for example after changing `.env` |

To update to the latest code:

```bash
sudo git -C /opt/ottawa-transit pull
```

```bash
sudo /opt/ottawa-transit/deploy/install.sh
```

## Put the app online

The app runs on Cloudflare's free plan. It needs no payment card, and when a free daily limit is reached Cloudflare refuses requests instead of charging. The page then says so until the limit resets at midnight UTC.

1. In Cloudflare, create a Worker from this repository, with `web` as the root directory. It deploys with `npx wrangler deploy`.
2. On the server, run the app installer. The first time, it creates `/etc/ottawa-transit-app.env` with a random upload token.
   ```bash
   sudo /opt/ottawa-transit/deploy/app/install.sh
   ```
3. Add that token to the Worker as a secret named `UPLOAD_TOKEN`, and put the website's address after `APP_URL=` in the same file.
4. Run the installer again. It never restarts the collector.

To try it on your own computer with Node.js, put `UPLOAD_TOKEN=` and any 32 or more letters and digits in `web/.dev.vars`, then:

```bash
cd web && npm install && npm run dev
```

Page tests: `cd web && npm test`

## Storage

The first snapshots from the server took about 96 KB per minute for both feeds, or roughly 4.2 GB per 30 days. That is an early estimate from a holiday-week afternoon. `transit status` shows a current one.

## Credits

- Contains information licensed under the [Open Government Licence – City of Ottawa](https://open.ottawa.ca/pages/open-data-licence).
- Street map by [OpenFreeMap](https://openfreemap.org), © [OpenMapTiles](https://www.openmaptiles.org/), data from [OpenStreetMap](https://www.openstreetmap.org/copyright).
- Drawn with [MapLibre GL JS](https://maplibre.org) (BSD licence). Typeface: Overpass (SIL Open Font Licence). Both licences are in `web/public/vendor`.
