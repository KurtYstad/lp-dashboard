#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
SYSTEMD_SOURCE_DIR="$PROJECT_DIR/systemd"
UNIT_DIR="/etc/systemd/system"
SERVICE_USER="${LP_DASHBOARD_USER:-${SUDO_USER:-}}"
INSTALL_MODE="all"

if (( $# > 1 )); then
    echo "Usage: $0 [--dashboard-only|--webhook-receiver|--uniswap-only]" >&2
    exit 2
fi

case "${1:-}" in
    "")
        ;;
    --dashboard-only)
        INSTALL_MODE="dashboard-only"
        ;;
    --webhook-receiver)
        INSTALL_MODE="webhook-receiver"
        ;;
    --uniswap-only)
        INSTALL_MODE="uniswap-only"
        ;;
    *)
        echo "Usage: $0 [--dashboard-only|--webhook-receiver|--uniswap-only]" >&2
        exit 2
        ;;
esac

if [[ "$(uname -s)" != "Linux" ]]; then
    echo "This installer requires Linux with systemd." >&2
    exit 1
fi

if (( EUID != 0 )); then
    echo "Run this installer with sudo." >&2
    exit 1
fi

if [[ -z "$SERVICE_USER" ]]; then
    echo "Set LP_DASHBOARD_USER or run via sudo from the service user's account." >&2
    exit 1
fi

if [[ ! "$SERVICE_USER" =~ ^[a-zA-Z_][a-zA-Z0-9_-]*$ ]] || ! id "$SERVICE_USER" >/dev/null 2>&1; then
    echo "Invalid or unknown service user: $SERVICE_USER" >&2
    exit 1
fi

if [[ ! "$PROJECT_DIR" =~ ^/[A-Za-z0-9._/-]+$ ]]; then
    echo "Project path must be absolute and contain only letters, digits, /, ., _ or -: $PROJECT_DIR" >&2
    exit 1
fi

if [[ ! -x "$PROJECT_DIR/.venv/bin/python" ]]; then
    echo "Python environment not found under $PROJECT_DIR/.venv/bin." >&2
    exit 1
fi
if [[ "$INSTALL_MODE" != "uniswap-only" && ! -x "$PROJECT_DIR/.venv/bin/uvicorn" ]]; then
    echo "Uvicorn not found under $PROJECT_DIR/.venv/bin." >&2
    exit 1
fi

if ! command -v systemctl >/dev/null 2>&1; then
    echo "systemctl was not found." >&2
    exit 1
fi

has_webhook_signing_key() {
    local env_file="$1"
    [[ -s "$env_file" ]] || return 1
    "$PROJECT_DIR/.venv/bin/python" - "$env_file" <<'PY'
import sys
from pathlib import Path

for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    key, separator, value = line.partition("=")
    if key.strip() in {
        "ALCHEMY_WEBHOOK_SIGNING_KEYS",
        "ALCHEMY_WEBHOOK_SIGNING_KEY",
    } and separator:
        for signing_key in value.strip().strip("'\"").split(","):
            signing_key = signing_key.strip()
            if signing_key and not signing_key.startswith("replace_with_"):
                raise SystemExit(0)
raise SystemExit(1)
PY
}

NOTIFY_UNITS=(
    lp-dashboard-notify-uniswap-arbitrum
    lp-dashboard-notify-uniswap-ethereum
    lp-dashboard-notify-uniswap-polygon
    lp-dashboard-notify-uniswap-base
    lp-dashboard-notify-orca
    lp-dashboard-notify-raydium
    lp-dashboard-notify-pancakeswap
    lp-dashboard-notify-uniswap-robinhood
    lp-dashboard-notify-aero
    lp-dashboard-notify-uniswap-total-hourly
    lp-dashboard-notify-uniswap-total-daily
    lp-dashboard-notify-uniswap-total-monthly
)

UNISWAP_UNITS=(
    lp-dashboard-notify-uniswap-arbitrum
    lp-dashboard-notify-uniswap-ethereum
    lp-dashboard-notify-uniswap-polygon
    lp-dashboard-notify-uniswap-base
    lp-dashboard-notify-uniswap-robinhood
)

NOTIFY_SCRIPTS=(
    notify/uniswap/uniswap.py
    notify/orca/orca.py
    notify/raydium/raydium.py
    notify/pancakeswap/cake.py
    notify/aero/aero.py
    notify/uniswap/total/total.py
    notify/uniswap/total/daily.py
    notify/uniswap/total/monthly.py
)

UNISWAP_CHAINS=(arbitrum ethereum polygon base robinhood)

NOTIFY_POSITION_DIRS=(
    notify/uniswap/arbitrum
    notify/uniswap/ethereum
    notify/uniswap/polygon
    notify/uniswap/base
    notify/uniswap/robinhood
    notify/orca
    notify/raydium
    notify/pancakeswap
    notify/aero
    notify/uniswap/total
)

if [[ "$INSTALL_MODE" == "webhook-receiver" ]]; then
    for path in \
        "$PROJECT_DIR/monitor/webhook.py" \
        "$PROJECT_DIR/monitor/pools" \
        "$PROJECT_DIR/monitor/telegram.conf" \
        "$SYSTEMD_SOURCE_DIR/lp-dashboard-webhook.service"
    do
        if [[ ! -s "$path" ]]; then
            echo "Required webhook-receiver file is missing or empty: $path" >&2
            exit 1
        fi
    done
    if ! has_webhook_signing_key "$PROJECT_DIR/.env" &&
        ! has_webhook_signing_key "$PROJECT_DIR/monitor/.env"
    then
        echo "Configure Alchemy webhook signing keys in .env first." >&2
        exit 1
    fi
elif [[ "$INSTALL_MODE" != "uniswap-only" &&
    ! -f "$SYSTEMD_SOURCE_DIR/lp-dashboard-web.service" ]]; then
    echo "Unit file not found: $SYSTEMD_SOURCE_DIR/lp-dashboard-web.service" >&2
    exit 1
fi

if [[ "$INSTALL_MODE" == "uniswap-only" ]]; then
    if [[ ! -f "$PROJECT_DIR/notify/uniswap/uniswap.py" ]]; then
        echo "Central Uniswap script not found: $PROJECT_DIR/notify/uniswap/uniswap.py" >&2
        exit 1
    fi

    for chain in "${UNISWAP_CHAINS[@]}"; do
        chain_directory="$PROJECT_DIR/notify/uniswap/$chain"
        for config in .env telegram.conf; do
            if [[ ! -f "$chain_directory/$config" ]]; then
                echo "Uniswap $chain configuration not found: $chain_directory/$config" >&2
                exit 1
            fi
        done
    done

    for unit in "${UNISWAP_UNITS[@]}"; do
        if [[ ! -f "$SYSTEMD_SOURCE_DIR/$unit.service" ]]; then
            echo "Unit file not found: $SYSTEMD_SOURCE_DIR/$unit.service" >&2
            exit 1
        fi
    done
fi

if [[ "$INSTALL_MODE" == "all" ]]; then
    for script in "${NOTIFY_SCRIPTS[@]}"; do
        if [[ ! -f "$PROJECT_DIR/$script" ]]; then
            echo "Notify script not found: $PROJECT_DIR/$script" >&2
            exit 1
        fi
    done

    for chain in "${UNISWAP_CHAINS[@]}"; do
        chain_directory="$PROJECT_DIR/notify/uniswap/$chain"
        for config in .env telegram.conf; do
            if [[ ! -f "$chain_directory/$config" ]]; then
                echo "Uniswap $chain configuration not found: $chain_directory/$config" >&2
                exit 1
            fi
        done
    done

    for unit in "${NOTIFY_UNITS[@]}"; do
        for extension in service timer; do
            if [[ ! -f "$SYSTEMD_SOURCE_DIR/$unit.$extension" ]]; then
                echo "Unit file not found: $SYSTEMD_SOURCE_DIR/$unit.$extension" >&2
                exit 1
            fi
        done
    done

    for unit in \
        lp-dashboard-positions.service \
        lp-dashboard-positions.timer \
        lp-dashboard-backup.service \
        lp-dashboard-backup.timer
    do
        if [[ ! -f "$SYSTEMD_SOURCE_DIR/$unit" ]]; then
            echo "Unit file not found: $SYSTEMD_SOURCE_DIR/$unit" >&2
            exit 1
        fi
    done

    if [[ ! -x "$PROJECT_DIR/backup/backup.sh" ]]; then
        echo "Backup script not found or not executable: $PROJECT_DIR/backup/backup.sh" >&2
        exit 1
    fi
fi

TEMP_UNIT=""
cleanup_temp_unit() {
    if [[ -n "$TEMP_UNIT" && -f "$TEMP_UNIT" ]]; then
        rm -- "$TEMP_UNIT"
    fi
}
trap cleanup_temp_unit EXIT

install_unit() {
    local unit="$1"
    local source="$SYSTEMD_SOURCE_DIR/$unit"
    local destination="$UNIT_DIR/$unit"

    if [[ "$unit" == *.service ]]; then
        TEMP_UNIT="$(mktemp "$UNIT_DIR/.lp-dashboard-unit.XXXXXX")"
        sed \
            -e "s|@PROJECT_DIR@|$PROJECT_DIR|g" \
            -e "s|@SERVICE_USER@|$SERVICE_USER|g" \
            "$source" > "$TEMP_UNIT"
        install -o root -g root -m 0644 "$TEMP_UNIT" "$destination"
        rm -- "$TEMP_UNIT"
        TEMP_UNIT=""
    else
        install -o root -g root -m 0644 "$source" "$destination"
    fi
}

if [[ "$INSTALL_MODE" == "uniswap-only" ]]; then
    for unit in "${UNISWAP_UNITS[@]}"; do
        install_unit "$unit.service"
    done
    systemctl daemon-reload
    echo "Updated the five Uniswap service units; existing timers were left unchanged."
    exit 0
fi

if [[ "$INSTALL_MODE" == "webhook-receiver" ]]; then
    install_unit lp-dashboard-webhook.service
    systemctl daemon-reload
    systemctl enable --now lp-dashboard-webhook.service
    echo "Installed and enabled the Alchemy webhook receiver for $SERVICE_USER."
    exit 0
fi

install_unit lp-dashboard-web.service
systemctl daemon-reload
systemctl enable --now lp-dashboard-web.service

if [[ "$INSTALL_MODE" == "dashboard-only" ]]; then
    echo "Installed and enabled the LP Dashboard web service for $SERVICE_USER."
    exit 0
fi

SERVICE_GROUP="$(id -gn "$SERVICE_USER")"
for directory in "${NOTIFY_POSITION_DIRS[@]}"; do
    position_file="$PROJECT_DIR/$directory/positions"
    if [[ ! -e "$position_file" && ! -L "$position_file" ]]; then
        install -o "$SERVICE_USER" -g "$SERVICE_GROUP" -m 0600 \
            /dev/null "$position_file"
    fi
done

for unit in "${NOTIFY_UNITS[@]}"; do
    install_unit "$unit.service"
    install_unit "$unit.timer"
done

install_unit lp-dashboard-positions.service
install_unit lp-dashboard-positions.timer
install_unit lp-dashboard-backup.service
install_unit lp-dashboard-backup.timer

systemctl daemon-reload
for unit in "${NOTIFY_UNITS[@]}"; do
    systemctl enable --now "$unit.timer"
done

systemctl enable --now lp-dashboard-positions.timer
systemctl enable --now lp-dashboard-backup.timer

echo "Installed and enabled ${#NOTIFY_UNITS[@]} notify timers and the positions and database backup timers for $SERVICE_USER."
