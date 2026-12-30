# Ottawa Transit Data

Unofficial student project, not affiliated with OC Transpo or the City of Ottawa.

This project collects real, raw transit data for Ottawa: vehicle positions, trip updates and the published schedule.

> **The old data was simulated.** Everything in `output/`, and the dashboard and API that use it, was made up by `pipeline.py` with random numbers. It does not describe real OC Transpo service. The collector below gathers real data to replace it. The dashboard and API have not been switched over yet.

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

## Storage

The first snapshots from the server took about 96 KB per minute for both feeds, or roughly 4.2 GB per 30 days. That is an early estimate from a holiday-week afternoon. `transit status` shows a current one.

## The old simulated demo

`pipeline.py` generates the simulated data, `app.py` serves it as an API, and `index.html` displays it. They are kept only until real data replaces them.
