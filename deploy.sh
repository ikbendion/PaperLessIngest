#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_NAME="paperlessingest"
ENV_FILE="/etc/paperlessingest.env"
VENV_DIR="${SCRIPT_DIR}/.venv"
UNIT_FILE="/etc/systemd/system/${SERVICE_NAME}.service"
RUN_USER="${USER}"

# ── Prompt helpers ────────────────────────────────────────────────────────────
ask() {
    local prompt="$1" default="$2" var_name="$3" value
    read -rp "${prompt} [${default}]: " value
    printf -v "$var_name" '%s' "${value:-$default}"
}

ask_secret() {
    local prompt="$1" var_name="$2" value
    read -rsp "${prompt}: " value
    echo
    printf -v "$var_name" '%s' "$value"
}

ask_required() {
    local prompt="$1" var_name="$2" value=""
    while [[ -z "$value" ]]; do
        read -rp "${prompt}: " value
        [[ -z "$value" ]] && echo "  This field is required."
    done
    printf -v "$var_name" '%s' "$value"
}

# ── Gather config ─────────────────────────────────────────────────────────────
echo
echo "=== PaperLessIngest deployment ==="
echo

echo "── Paperless-ngx ──"
ask          "Paperless URL"       "http://localhost:8000"                   PAPERLESS_URL
ask_required "Paperless API key"                                             PAPERLESS_API_KEY
ask          "Consume directory"   "/home/${RUN_USER}/paperless-ngx/consume" CONSUME_DIR
ask          "Import timeout (s)"  "120"                                     IMPORT_TIMEOUT

echo
echo "── MQTT broker ──"
ask "MQTT host"     "localhost" MQTT_HOST
ask "MQTT port"     "1883"      MQTT_PORT
ask "MQTT username" ""          MQTT_USERNAME
if [[ -n "$MQTT_USERNAME" ]]; then
    ask_secret "MQTT password" MQTT_PASSWORD
else
    MQTT_PASSWORD=""
fi

# ── Write environment file ────────────────────────────────────────────────────
echo
echo "Writing ${ENV_FILE} ..."
sudo tee "$ENV_FILE" > /dev/null <<EOF
PAPERLESS_URL=${PAPERLESS_URL}
PAPERLESS_API_KEY=${PAPERLESS_API_KEY}
CONSUME_DIR=${CONSUME_DIR}
IMPORT_TIMEOUT=${IMPORT_TIMEOUT}
MQTT_HOST=${MQTT_HOST}
MQTT_PORT=${MQTT_PORT}
MQTT_USERNAME=${MQTT_USERNAME}
MQTT_PASSWORD=${MQTT_PASSWORD}
EOF
sudo chmod 600 "$ENV_FILE"
echo "  Written and locked to root:root 600."

# ── Set up Python venv ────────────────────────────────────────────────────────
echo
echo "Creating virtual environment in ${VENV_DIR} ..."
python3 -m venv "$VENV_DIR"
"$VENV_DIR/bin/pip" install --quiet --upgrade pip
"$VENV_DIR/bin/pip" install --quiet -r "$SCRIPT_DIR/requirements.txt"
echo "  Dependencies installed."

# ── Write systemd unit ────────────────────────────────────────────────────────
echo
echo "Writing ${UNIT_FILE} ..."
sudo tee "$UNIT_FILE" > /dev/null <<EOF
[Unit]
Description=PaperLessIngest — MQTT scanner bridge for paperless-ngx
After=network.target mosquitto.service

[Service]
Type=simple
User=${RUN_USER}
WorkingDirectory=${SCRIPT_DIR}
EnvironmentFile=${ENV_FILE}
ExecStart=${VENV_DIR}/bin/python ${SCRIPT_DIR}/main.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

# ── Enable and start ──────────────────────────────────────────────────────────
sudo systemctl daemon-reload
sudo systemctl enable --now "$SERVICE_NAME"

echo
echo "Done. Service status:"
systemctl status "$SERVICE_NAME" --no-pager
echo
echo "Useful commands:"
echo "  journalctl -u ${SERVICE_NAME} -f    # follow logs"
echo "  sudo systemctl restart ${SERVICE_NAME}  # restart after config changes"
