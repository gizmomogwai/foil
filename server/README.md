# foil-server

A small Bottle-based Python server that stores Foil `.gpx.gz` recordings, accepts Foil error reports, and renders the same Bokeh HTML pages as `scripts/plot_gpx.py`.

## Features

- **Upload** `.gpx.gz` recordings via browser or `curl`/watchOS
- **Upload** timestamp-leading `*-error.txt` error reports through a dedicated endpoint (legacy `Foil-error-*.txt` names remain accepted)
- **Browse** all uploaded recordings
- **Browse** uploaded error reports from the main page
- **Delete** recordings and error reports from the main page
- **Clear** per-track cached HTML from the track detail view without dropping the shared lake-name cache
- **Resolve** and cache nearby lake/locality labels from the average track center on recording detail pages
- **Visualise** each recording with a tabular overview, an interactive run table that focuses the charts on the selected segment while highlighting it on the map, an OpenStreetMap track overlay, a GPS-derived speed comparison line, and per-chart toggles with optional detail plots
- **Download** raw files
- **Serve JSON** from `/api/data/<name>` using the Python GPX parser

Generated visualisations are cached as `.html` sidecars next to the uploaded recording and are regenerated automatically when the source GPX or plotting code changes.

Location lookups are cached in a shared `location-cache.json` file in the uploads directory. Cached lake/locality matches are reused for nearby track centers within 2 km so public geocoding services are not hit on every page load.

## Local setup

```bash
cd server
make setup
. .venv/bin/activate
```

`make setup` recreates `.venv` from scratch and installs the server's development dependencies.

## Run locally

```bash
cd server
make run
```

The server binds to `0.0.0.0`, so other devices on your LAN can reach it via your computer's IP address, for example `http://192.168.1.23:8080`.

Override the defaults with `make run PORT=9090 UPLOADS_DIR=/data/foil`.

## Tests

```bash
cd server
make test
```

## Linting and formatting

```bash
cd server
make ruff
make black-check
make black
```

`make lint` runs `ruff` plus `black --check` for the server codebase.

The Make targets automatically prefer `.venv/bin/python` when it exists. `make run` and `make test` also set the package root on `PYTHONPATH`, so you can run the server and test suite from inside `server/` without re-activating the virtual environment.

## Uploading a file from curl

```bash
curl -X POST http://foil.local:8080/upload \
  -F "file=@Foil-20260503-162047.gpx.gz"
```

## Uploading an error report from curl

```bash
curl -X POST http://foil.local:8080/upload/error-report \
  -F "file=@2026-05-06T08:21:35-error.txt"
```

## Installing on Raspberry Pi

```bash
# 1. Copy full repo checkout so `git describe` can resolve Foil app version
rsync -av --exclude '.derived-data' ./ pi@foil.local:/tmp/foil/

# 2. Create user and directories
ssh pi@foil.local
sudo useradd -r -s /bin/false foil
sudo mkdir -p /opt/foil/uploads
sudo cp -R /tmp/foil/. /opt/foil/
sudo python3 -m venv /opt/foil/server/.venv
sudo /opt/foil/server/.venv/bin/pip install -r /opt/foil/server/requirements.txt
sudo chown -R foil:foil /opt/foil

# 3. Install and start the systemd service
sudo cp /opt/foil/server/foil-server.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable foil-server
sudo systemctl start foil-server

# 4. Check status
sudo systemctl status foil-server
```

The server listens on port **8080**, stores recordings under `/opt/foil/uploads`, stores error reports under `/opt/foil/uploads/error-reports`, and expects `/opt/foil` to remain a git checkout so page footers can show `git describe --dirty --always --long`.

## Configuration

| Flag | Default | Description |
|------|---------|-------------|
| `--port` | `8080` | TCP port |
| `--uploads-dir` | `./uploads` | Directory for stored files |

### Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `FOIL_LOCATION_LOOKUP_ENABLED` | `1` | Set to `0`/`false` to disable internet lake lookups |
| `FOIL_OVERPASS_URL` | `https://overpass-api.de/api/interpreter` | Overpass endpoint used to find nearby named lakes/water bodies |
| `FOIL_NOMINATIM_URL` | `https://nominatim.openstreetmap.org/reverse` | Nominatim reverse-geocoding fallback endpoint |
| `FOIL_GEOCODING_USER_AGENT` | `FoilServer/1.0 (+https://github.com/gizmomogwai/foil)` | Identifying User-Agent sent to public geocoding services |

### Free geocoding choices

The default implementation uses **public OSM endpoints with caching**:

1. **Overpass** first, to find a nearby named lake/water feature around the averaged track center.
2. **Nominatim** second, as a fallback locality label when no suitable lake name is found.

Other no-per-request-cost options:

- Point `FOIL_OVERPASS_URL` / `FOIL_NOMINATIM_URL` at your own self-hosted services
- Use a self-hosted OSM stack such as Photon or Pelias behind a compatible reverse-geocoding layer
- Use GeoNames as a separate free provider if you prefer its API/account model

When using the public OSM services, keep request volume low, keep caching enabled, and send an identifying User-Agent.

```bash
PYTHONPATH=/opt/foil /opt/foil/server/.venv/bin/python -m server.main --port 9090 --uploads-dir /data/foil
```
