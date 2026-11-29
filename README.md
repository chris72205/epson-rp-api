# epson-rp-api

HTTP JSON API for printing to an **Epson TM-T88VI** receipt printer, with an optional
RabbitMQ intake + status event stream. The printer is reached either over USB (from a
**Raspberry Pi Zero W** plugged into it) or over the network via its Ethernet port, in
which case the service can run on any host on the LAN — see
[Network printing](#network-printing). Print jobs
are queued in memory and printed sequentially by a background worker. No authentication —
intended for a private LAN only.

## Install (on the Pi)

```sh
git clone <this repo> ~/epson-rp-api
cd ~/epson-rp-api
sudo deploy/install.sh
```

The installer sets up apt prerequisites, a venv (piwheels makes ARMv6 installs fast), a udev
rule for non-root USB access, and a systemd service that starts on boot.

If you copy the project over instead of cloning, exclude any local `venv/`
(`rsync -a --exclude venv ...`) — a venv built on another machine won't run on the Pi.
The installer detects and rebuilds a broken venv either way.

For USB, verify the printer is visible first: `lsusb | grep 04b8` (expected: `04b8:0202`).

Deploying updates: `git pull && sudo systemctl restart epson-rp-api`
(re-run `install.sh` only when `requirements.txt` changed). Logs: `journalctl -u epson-rp-api -f`.

## API

All POST endpoints return `202 {"id": "...", "status": "queued", "status_url": "/jobs/<id>"}`
immediately, or `503 {"error": "queue full"}`. Poll the job to see the outcome. Validation
failures return `400` with a message pointing at the offending field.

| Endpoint | Description |
|---|---|
| `POST /print` | Print a block document (see below) |
| `POST /print/text` | Convenience plain-text print |
| `POST /print/test` | Print a canned test receipt exercising all features |
| `GET /jobs/<id>` | Job status: `queued` / `printing` / `done` / `failed` (+ `error`) |
| `GET /jobs` | Recent jobs, newest first (last 100) |
| `GET /status` | Printer state (connected/online/paper) + queue depth |
| `GET /health` | Liveness + version |

### POST /print — block documents

The body is `{"blocks": [...]}` — an ordered list of typed blocks, printed top to bottom.
Unknown block types or fields are rejected with a 400.

```sh
curl -X POST http://pi:8080/print -H 'Content-Type: application/json' -d '{
  "blocks": [
    {"type": "text", "content": "ACME STORE", "align": "center", "bold": true, "width": 2, "height": 2},
    {"type": "text", "content": "Item 1 .......... $4.99"},
    {"type": "feed", "lines": 1},
    {"type": "barcode", "data": "ORDER-12345"},
    {"type": "qr", "data": "https://example.com/r/123", "size": 8},
    {"type": "feed", "lines": 2},
    {"type": "cut"}
  ]
}'
```

#### Block reference (defaults shown)

**text**
```json
{"type": "text", "content": "required",
 "bold": false, "underline": 0, "invert": false,
 "align": "left", "font": "a",
 "width": 1, "height": 1,
 "newline": true}
```
`underline`: 0/1/2 · `align`: left/center/right · `font`: a/b · `width`/`height`: 1–8 size
multipliers · `newline: false` prints without a trailing line feed (lets you compose one line
from multiple styled fragments).

**feed** — `{"type": "feed", "lines": 1}` (1–20)

**cut** — `{"type": "cut", "mode": "full"}` (`full` | `partial`)

**barcode**
```json
{"type": "barcode", "data": "required", "symbology": "CODE128",
 "height": 64, "width": 3, "text_position": "below", "align": "center"}
```
`symbology`: CODE39, CODE93, CODE128, EAN13, EAN8, UPC-A, UPC-E, ITF, NW7 ·
`height`: 1–255 dots · `width`: 2–6 · `text_position`: none/above/below/both.
CODE128 data is automatically prefixed with the `{B` code-set selector if you don't provide one.

**qr**
```json
{"type": "qr", "data": "required", "size": 6, "ec": "M", "align": "center"}
```
`size`: 1–16 module size · `ec`: L/M/Q/H error correction. Rendered natively by the printer.

**image**
```json
{"type": "image", "data": "<base64 PNG/JPEG/GIF>", "align": "center",
 "width": null, "dither": true}
```
`width`: target width in dots (null = shrink to fit the 512-dot paper width, never upscaled) ·
`dither: true` uses Floyd–Steinberg; `false` uses a 50% threshold (better for line art/logos).
Transparency is flattened onto white. Request body limit is 8 MB.

```sh
curl -X POST http://pi:8080/print -H 'Content-Type: application/json' \
  -d "{\"blocks\": [{\"type\": \"image\", \"data\": \"$(base64 -w0 logo.png)\"}, {\"type\": \"cut\"}]}"
```

**drawer** — `{"type": "drawer", "pin": 2}` (2 or 5) — fires the cash-drawer kick pulse.

**beep** — `{"type": "beep", "times": 1, "duration": 3}` (each 1–9). Requires the printer's
optional internal buzzer to be present/enabled.

### POST /print/text

```sh
curl -X POST http://pi:8080/print/text -H 'Content-Type: application/json' \
  -d '{"text": "Hello from the Pi\nSecond line", "align": "left", "bold": false, "feed": 2, "cut": true}'
```

### GET /status

```json
{"printer": {"connected": true, "busy": false, "online": true, "paper": "ok"},
 "queue": {"depth": 0, "current_job": null}}
```
`paper`: `ok` / `near_end` / `out` · `busy: true` means a job is mid-print (state query skipped).

## RabbitMQ (optional)

Set `RABBITMQ_URL` to also consume print jobs from RabbitMQ and publish status events. When unset,
the service is HTTP-only and pika is never imported. Include a heartbeat in the URL, e.g.
`amqp://user:pass@host:5672/%2f?heartbeat=30`.

### Job intake — `print-jobs` (direct exchange)

The service declares a durable direct exchange `print-jobs` and a durable queue
(`RABBITMQ_JOB_QUEUE`) bound with routing key `print`. Publish jobs as JSON:

```json
{"version": 1, "source": "pos", "job_id": "order-1234", "blocks": [{"type": "text", "content": "hi"}, {"type": "cut"}]}
```

- `version` — required, must be `1`.
- `source` — required, must match `^[a-z0-9][a-z0-9_-]{0,31}$`; identifies the publishing
  system and appears in status routing keys.
- `job_id` — optional correlation id (`[A-Za-z0-9_-]{1,64}`), generated when omitted.
  Publishing has no response, so supply one if you want to match status events to jobs.
  A `job_id` the service already knows is treated as a duplicate delivery and dropped.
- `blocks` — same format and validation as `POST /print`.

Messages are acked once validated and enqueued — the AMQP equivalent of the HTTP 202, so
a service restart can drop an acked-but-unprinted job (same retryable contract as the
HTTP API). Malformed messages are rejected without requeue. When the local queue is full,
the message is returned to RabbitMQ for redelivery.

### Status events — `print-status` (topic exchange)

Every job (HTTP or RabbitMQ) emits lifecycle events; printer state transitions are
detected by a check after each job plus a periodic poll (`RABBITMQ_POLL_INTERVAL`).
Messages are JSON with `version`, `event`, `ts`, and ids.

| Routing key | When |
|---|---|
| `job.<source>.success` / `job.<source>.failed` | job reached a terminal state (`job_id`, `error` in payload) |
| `printer.<name>.online` / `printer.<name>.offline` | availability changed (`<name>` = `PRINTER_NAME`) |
| `printer.<name>.paper_ok` / `.paper_low` / `.out_of_paper` | paper state changed |

Example bindings: a POS listens on `job.pos.*`; a dashboard takes `job.*.failed` plus
`printer.#`. The current state is published once at startup as a baseline. After a
connection drop an event can occasionally be delivered twice — treat events idempotently.

## Configuration

Environment variables (for the service, set them in `/etc/default/epson-rp-api`):

| Variable | Default | |
|---|---|---|
| `PRINTER_USB_VENDOR` / `PRINTER_USB_PRODUCT` | `0x04b8` / `0x0202` | Check with `lsusb` |
| `PRINTER_PROFILE` | `TM-T88V` | escpos capability profile (no VI entry; V is command-compatible) |
| `PAPER_WIDTH_DOTS` | `512` | 80 mm paper at 180 dpi |
| `USB_TIMEOUT_MS` | `5000` | |
| `PRINTER_HOST` | unset | Printer IP or hostname; set it to print over the network instead of USB |
| `PRINTER_PORT` | `9100` | Raw ESC/POS TCP port on the printer |
| `PRINTER_NETWORK_TIMEOUT` | `10` | Socket timeout in seconds (connect, send, and status reads) |
| `HOST` / `PORT` | `0.0.0.0` / `8080` | |
| `QUEUE_MAX` / `HISTORY_MAX` | `50` / `100` | |
| `LOG_LEVEL` | `INFO` | |
| `PRINTER_FAKE` | unset | `1` = no printer; jobs go to an in-memory dummy (for development) |
| `RABBITMQ_URL` | unset | AMQP URL; unset disables RabbitMQ entirely |
| `RABBITMQ_JOB_QUEUE` | `print-jobs` | Durable queue consumed for print jobs |
| `RABBITMQ_POLL_INTERVAL` | `30` | Printer state poll interval (seconds) |
| `PRINTER_NAME` | `receipt` | `<name>` segment of `printer.<name>.*` routing keys |

## Network printing

The TM-T88VI accepts the same raw ESC/POS stream on TCP port 9100 of its Ethernet
interface, so no computer needs to be cabled to it. Set `PRINTER_HOST` to the printer's
address and the service uses the network; leave it unset and it uses USB.

```sh
# /etc/default/epson-rp-api
PRINTER_HOST=192.168.1.50
```

- Give the printer a fixed address (a DHCP reservation or a static IP) so `PRINTER_HOST`
  stays valid. The printer can print a status sheet showing its current network settings.
- The printer serves one raw TCP connection at a time. The service connects per job and
  per status query and disconnects afterward, but another client holding port 9100 open
  will block it.
- Status reporting (`/status`, paper and cover events) works the same as over USB.
- The udev rule and `plugdev` group that `install.sh` sets up are only needed for USB;
  they are harmless when printing over the network.

## Docker

For network printing, the service can run as a container on any Docker host that can reach
the printer. Each release publishes a multi-arch image (`linux/amd64`, `linux/arm64`) to
`ghcr.io/chris72205/epson-rp-api`, tagged with the version and `latest`.

```sh
docker run -d --name epson-rp-api --restart unless-stopped \
  -p 8080:8080 -e PRINTER_HOST=192.168.1.50 \
  ghcr.io/chris72205/epson-rp-api:latest
```

Or with Compose — a commented example lives at
[`deploy/docker-compose.example.yml`](deploy/docker-compose.example.yml):

```yaml
services:
  epson-rp-api:
    image: ghcr.io/chris72205/epson-rp-api:latest
    restart: unless-stopped
    ports:
      - "8080:8080"
    environment:
      PRINTER_HOST: 192.168.1.50
      # RABBITMQ_URL: amqp://user:pass@rabbitmq:5672/
```

All variables from [Configuration](#configuration) apply. The image has no USB support —
USB deployments keep using `deploy/install.sh` on the Pi. The container's health check only
confirms the HTTP service answers; printer state is in the `GET /status` body.

To build locally: `docker build -t epson-rp-api .`

## Development

```sh
python3 -m venv venv && venv/bin/pip install -r requirements-dev.txt
venv/bin/python -m pytest tests/
PRINTER_FAKE=1 venv/bin/python -m printapi   # run locally without a printer
```

Job queue and history are in-memory: a restart drops queued jobs and history. Clients should
treat a lost job as retryable.

## On-device verification checklist

1. USB: `lsusb | grep 04b8` shows `04b8:0202`. Network: `nc -vz <printer-ip> 9100` connects.
2. `curl -X POST http://localhost:8080/print/test` — full test receipt prints, then cuts.
3. `curl http://localhost:8080/status` — try with cover open, paper out, and unplugged (USB
   or Ethernet cable); the `printer` object should reflect each state.
4. Unplug and replug the printer, then print again — the per-job connection recovers
   without a service restart.
5. Fire several jobs quickly and watch `GET /jobs` progress through the statuses.
6. With RabbitMQ configured: publish a job message to the `print-jobs` exchange and watch
   it print; bind a test queue to `print-status` with `job.#` and `printer.#` and check
   that job events arrive, then open the cover / pull paper and watch the printer events.

## Troubleshooting

- **`USBNotFoundError` / job error "printer not connected"** — check the cable and `lsusb`;
  confirm the udev rule is installed (`ls /etc/udev/rules.d/99-epson-tm.rules`) and that you
  replugged after installing it.
- **Network printer: job error "printer not connected"** — the TCP connect to
  `PRINTER_HOST:PRINTER_PORT` failed. Check the address with `nc -vz <printer-ip> 9100`,
  confirm the printer kept its IP, and make sure no other client is holding the port open.
- **Permission denied opening USB** — the service user must be in the `plugdev` group
  (`groups pi`), and the udev rule must match your `lsusb` IDs.
- **Kernel `usblp` driver claims the printer** (`/dev/usb/lp0` exists and prints fail) —
  python-escpos normally detaches it automatically; if not:
  `echo "blacklist usblp" | sudo tee /etc/modprobe.d/blacklist-usblp.conf` and reboot.
- **Beep block does nothing** — the TM-T88VI's buzzer is an option; enable it in the printer's
  memory switches or via the printer utility.
