#!/usr/bin/env python3
"""
PaperLessIngest — MQTT-driven scanner service with Home Assistant MQTT Discovery.

On startup, registers a Button and Sensor entity under a "Paperless Scanner"
device in Home Assistant via MQTT Discovery. Pressing the button in HA
triggers a scan; status events are published back to the sensor.
"""

import json
import logging
import os
import subprocess
import threading
import time
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
import requests as http

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

# ── Paperless ────────────────────────────────────────────────────────────────
CONSUME_DIR       = os.environ.get("CONSUME_DIR",       os.path.expanduser("~/paperless-ngx/consume"))
PAPERLESS_URL     = os.environ.get("PAPERLESS_URL",     "http://localhost:8000")
PAPERLESS_API_KEY = os.environ.get("PAPERLESS_API_KEY", "")
IMPORT_TIMEOUT    = int(os.environ.get("IMPORT_TIMEOUT", "120"))

# ── MQTT ─────────────────────────────────────────────────────────────────────
MQTT_HOST     = os.environ.get("MQTT_HOST", "localhost")
MQTT_PORT     = int(os.environ.get("MQTT_PORT", "1883"))
MQTT_USERNAME = os.environ.get("MQTT_USERNAME") or None
MQTT_PASSWORD = os.environ.get("MQTT_PASSWORD") or None

COMMAND_TOPIC = "paperless/scan/trigger"
STATUS_TOPIC  = "paperless/ingest/status"

# ── HA MQTT Discovery ────────────────────────────────────────────────────────
HA_DISCOVERY_PREFIX = "homeassistant"

_DEVICE = {
    "identifiers": ["paperless_scanner"],
    "name":        "Paperless Scanner",
    "model":       "PaperLessIngest",
}

BUTTON_DISCOVERY = {
    "name":          "Scan",
    "unique_id":     "paperless_scan_button",
    "command_topic": COMMAND_TOPIC,
    "device":        _DEVICE,
}

SENSOR_DISCOVERY = {
    "name":                  "Scan Status",
    "unique_id":             "paperless_scan_status",
    "state_topic":           STATUS_TOPIC,
    "value_template":        "{{ value_json.event }}",
    "json_attributes_topic": STATUS_TOPIC,
    "device":                _DEVICE,
}

# ── Scan logic ───────────────────────────────────────────────────────────────
_scan_lock = threading.Lock()


def publish_status(client: mqtt.Client, payload: dict):
    client.publish(STATUS_TOPIC, json.dumps(payload), retain=True)


def poll_for_import(client: mqtt.Client, filename: str, scan_started_at: datetime):
    """Poll the paperless API until the document appears, then publish 'imported'."""
    deadline = time.time() + IMPORT_TIMEOUT
    while time.time() < deadline:
        time.sleep(5)
        try:
            resp = http.get(
                f"{PAPERLESS_URL}/api/documents/",
                headers={"Authorization": f"Token {PAPERLESS_API_KEY}"},
                params={"ordering": "-added", "page_size": 5},
                timeout=10,
            )
            resp.raise_for_status()
            for doc in resp.json().get("results", []):
                added = datetime.fromisoformat(doc["added"].replace("Z", "+00:00"))
                if added >= scan_started_at:
                    publish_status(client, {
                        "event":       "imported",
                        "document_id": doc["id"],
                        "title":       doc["title"],
                        "file":        filename,
                        "timestamp":   datetime.now().strftime("%Y%m%d_%H%M%S"),
                    })
                    return
        except Exception as e:
            log.warning("Paperless API poll failed: %s", e)

    publish_status(client, {
        "event":     "import_timeout",
        "file":      filename,
        "timestamp": datetime.now().strftime("%Y%m%d_%H%M%S"),
    })


def run_scan(client: mqtt.Client):
    if not _scan_lock.acquire(blocking=False):
        log.warning("Scan already in progress, ignoring trigger")
        return

    try:
        scan_started_at = datetime.now(timezone.utc)
        timestamp = scan_started_at.strftime("%Y%m%d_%H%M%S")
        filename  = f"scan_{timestamp}.pdf"
        filepath  = os.path.join(CONSUME_DIR, filename)

        publish_status(client, {"event": "scanning", "file": filename, "timestamp": timestamp})

        try:
            cmd = (
                f"scanimage --resolution 300 --mode Color -x 210 -y 297 --format=pnm"
                f" | convert pnm:- {filepath}"
            )
            subprocess.run(cmd, shell=True, check=True)
        except subprocess.CalledProcessError as e:
            publish_status(client, {"event": "scan_error", "message": str(e), "timestamp": timestamp})
            return

        publish_status(client, {"event": "scan_complete", "file": filename, "timestamp": timestamp})
        poll_for_import(client, filename, scan_started_at)

    finally:
        _scan_lock.release()


# ── MQTT callbacks ───────────────────────────────────────────────────────────
def on_connect(client: mqtt.Client, userdata, flags, rc):
    if rc != 0:
        log.error("MQTT connection failed (rc=%d)", rc)
        return

    log.info("MQTT connected")

    client.publish(
        f"{HA_DISCOVERY_PREFIX}/button/paperless_scan/config",
        json.dumps(BUTTON_DISCOVERY),
        retain=True,
    )
    client.publish(
        f"{HA_DISCOVERY_PREFIX}/sensor/paperless_scan_status/config",
        json.dumps(SENSOR_DISCOVERY),
        retain=True,
    )
    log.info("HA discovery payloads published")

    client.subscribe(COMMAND_TOPIC)
    log.info("Subscribed to %s", COMMAND_TOPIC)


def on_message(client: mqtt.Client, userdata, message):
    if message.topic == COMMAND_TOPIC:
        log.info("Scan triggered via MQTT")
        threading.Thread(target=run_scan, args=(client,), daemon=True).start()


# ── Entry point ──────────────────────────────────────────────────────────────
def main():
    client = mqtt.Client()
    if MQTT_USERNAME:
        client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)

    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=30)

    client.connect(MQTT_HOST, MQTT_PORT)
    client.loop_forever()


if __name__ == "__main__":
    main()
