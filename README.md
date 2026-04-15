<p align="center">
  <img src="logo.svg" alt="PaperLessIngest" width="560"/>
</p>

An MQTT-driven bridge between a flatbed scanner and [paperless-ngx](https://docs.paperless-ngx.com/), with native Home Assistant integration via MQTT Discovery.

Press a button in Home Assistant → scanner runs → PDF lands in paperless → HA notifies you when it's indexed.

## How it works

On startup the service registers itself with Home Assistant as a **Paperless Scanner** device containing two entities:

- **Button — Scan:** pressing it publishes to `paperless/scan/trigger`
- **Sensor — Scan Status:** reflects the current state with document metadata as attributes

The service subscribes to the trigger topic, runs `scanimage | convert` to produce a timestamped PDF, drops it into the paperless consume directory, then polls the paperless API until the document appears. Every state change is published back to `paperless/ingest/status`, which the sensor displays in real time.

```
HA Button press
      │
      ▼ MQTT: paperless/scan/trigger
┌─────────────────────┐
│   PaperLessIngest   │──── scanimage | convert ────► consume dir
│                     │                                     │
│  polls /api/docs    │◄──────────── paperless-ngx ─────────┘
└─────────────────────┘
      │
      ▼ MQTT: paperless/ingest/status
  HA Sensor + automations
```

## Prerequisites

**System packages**
```bash
sudo apt install sane-utils imagemagick
```

**Python 3.9+**

**A running MQTT broker** — Mosquitto is typical. If you're on Home Assistant OS, install the Mosquitto add-on and enable "Listen on all interfaces" or create a dedicated user for this service.

**Home Assistant MQTT integration** configured and connected to the same broker (Settings → Devices & Services → Add Integration → MQTT).

## Verifying your scanner is detected

Before deploying, confirm SANE can see your scanner:

```bash
# List all detected scanners
scanimage -L
```

Expected output (example):
```
device `epson2:libusb:001:005' is a Epson Perfection V39 flatbed scanner
```

If nothing is listed:

```bash
# Check USB devices are visible
lsusb

# Check SANE backend logs
SANE_DEBUG_DLL=3 scanimage -L 2>&1 | head -40

# Your user may need to be in the scanner group
sudo usermod -aG scanner $USER   # log out and back in after this
```

Do a test scan to a file before deploying:
```bash
scanimage --resolution 300 --mode Color -x 210 -y 297 --format=pnm | convert pnm:- /tmp/test_scan.pdf
# Inspect the result
xdg-open /tmp/test_scan.pdf
```

If `convert` is blocked by ImageMagick's security policy (common on Ubuntu):
```bash
# Edit /etc/ImageMagick-6/policy.xml and change the PDF rights line:
# <policy domain="coder" rights="none" pattern="PDF" />
# to:
# <policy domain="coder" rights="read|write" pattern="PDF" />
```

## Deployment

```bash
git clone <repo>
cd PaperLessIngest
./deploy.sh
```

The script will prompt for:

| Prompt | Description |
|---|---|
| Paperless URL | Base URL of your paperless-ngx instance |
| Paperless API key | Settings → API Tokens in paperless-ngx |
| Consume directory | Path paperless watches for new files |
| Import timeout | Seconds to wait for paperless to index (default 120) |
| MQTT host | Broker hostname or IP |
| MQTT port | Default 1883 |
| MQTT username / password | Leave blank if your broker has no auth |

What `deploy.sh` does:

1. Writes credentials to `/etc/paperlessingest.env` (root-owned, mode 600)
2. Creates a Python virtualenv at `.venv/` and installs dependencies
3. Writes `/etc/systemd/system/paperlessingest.service`
4. Runs `systemctl enable --now paperlessingest`

### Useful commands after deployment

```bash
# Follow live logs
journalctl -u paperlessingest -f

# Restart after editing /etc/paperlessingest.env
sudo systemctl restart paperlessingest

# Check service status
systemctl status paperlessingest
```

## Home Assistant

Once the service is running, HA discovers the device automatically.

**Find the device:** Settings → Devices & Services → MQTT → Devices → Paperless Scanner

**Add a dashboard button:** Edit any dashboard → Add Card → Button → select `button.scan`

**Notify on import** (example automation):

```yaml
alias: Notify when scan imported
trigger:
  - platform: mqtt
    topic: paperless/ingest/status
    value_template: "{{ value_json.event }}"
    payload: imported
action:
  - action: notify.mobile_app_your_phone
    data:
      title: "Scan imported"
      message: "{{ trigger.payload_json.title }}"
```

**Notify on error:**

```yaml
alias: Notify on scan error
trigger:
  - platform: mqtt
    topic: paperless/ingest/status
    value_template: "{{ value_json.event }}"
    payload: scan_error
action:
  - action: notify.mobile_app_your_phone
    data:
      title: "Scan failed"
      message: "{{ trigger.payload_json.message }}"
```

## MQTT event reference

All events are published to `paperless/ingest/status` as retained JSON.

| `event` | Fields | Meaning |
|---|---|---|
| `scanning` | `file`, `timestamp` | Scan command started |
| `scan_complete` | `file`, `timestamp` | PDF written to consume dir |
| `scan_error` | `file`, `message`, `timestamp` | `scanimage` or `convert` failed |
| `imported` | `file`, `document_id`, `title`, `timestamp` | Paperless finished indexing |
| `import_timeout` | `file`, `timestamp` | Paperless did not index within `IMPORT_TIMEOUT` seconds |

## Scanner parameters

Hardcoded in `main.py` for A4 at 300 DPI colour. Adjust the `cmd` string in `run_scan()` for different paper sizes or resolutions:

```python
cmd = (
    "scanimage --resolution 300 --mode Color -x 210 -y 297 --format=pnm"
    " | convert pnm:- {filepath}"
)
```

Common values for `-x` / `-y` (width × height in mm):

| Size | `-x` | `-y` |
|---|---|---|
| A4 | 210 | 297 |
| A5 | 148 | 210 |
| Letter | 215.9 | 279.4 |
