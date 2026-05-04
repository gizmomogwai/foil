# foil-server

A static Rust binary that serves Foil `.gpx.gz` recordings over HTTP.

## Features

- **Upload** `.gpx.gz` files via browser or `curl`/watchOS
- **Browse** all uploaded recordings
- **Visualise** each recording interactively (speed, altitude, heart rate, accelerometer)
- **Download** raw files

## Building for Raspberry Pi

### Prerequisites (macOS build machine)

```bash
# musl cross-compiler
brew install FiloSottile/musl-cross/musl-cross

# Rust musl targets
rustup target add aarch64-unknown-linux-musl   # Pi 4/5 (64-bit OS)
rustup target add armv7-unknown-linux-musleabihf  # Pi 3 / 32-bit OS (optional)
```

### Build

```bash
# Pi 4/5 (64-bit OS)
make build-pi          # produces ./foil-server-aarch64

# Pi 3 / 32-bit OS
make build-pi32        # produces ./foil-server-armv7
```

The output binary is fully statically linked (musl libc) — no runtime dependencies on the Pi.

## Installing on Raspberry Pi

```bash
# 1. Copy binary
scp foil-server-aarch64 pi@foil.local:/tmp/foil-server

# 2. Create user and directories
ssh pi@foil.local
sudo useradd -r -s /bin/false foil
sudo mkdir -p /opt/foil/uploads
sudo mv /tmp/foil-server /opt/foil/foil-server
sudo chown -R foil:foil /opt/foil
sudo chmod +x /opt/foil/foil-server

# 3. Install and start the systemd service
sudo cp foil-server.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable foil-server
sudo systemctl start foil-server

# 4. Check status
sudo systemctl status foil-server
```

The server listens on port **8080** and stores files under `/opt/foil/uploads`.

## Uploading a file from curl

```bash
curl -X POST http://foil.local:8080/upload \
  -F "file=@Foil-20260503-162047.gpx.gz"
```

## Watching a recording

Open `http://foil.local:8080` in a browser and click any file name.

## Configuration

| Flag | Default | Description |
|------|---------|-------------|
| `--port` | `8080` | TCP port |
| `--uploads-dir` | `./uploads` | Directory for stored files |

```bash
/opt/foil/foil-server --port 9090 --uploads-dir /data/foil
```
