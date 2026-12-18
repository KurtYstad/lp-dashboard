# systemd-Dienste des LP-Dashboards

Für eine vollständige interaktive Installation einschließlich
MariaDB-Wiederherstellung, Python-Umgebung, Zugangsdaten und Timer-Einrichtung
verwende das [`install.sh`](../install.sh) im Projektverzeichnis. Dieses
Dokument beschreibt den systemd-spezifischen Installer und das Verhalten der
Dienste. Der Installer aktiviert immer den Dashboard-Webdienst. Bei einer
vollständigen Installation werden außerdem die Timer für die regelmäßige
Überwachung, den Positionsimport und die Datenbanksicherung aktiviert.

Der Dashboard-Dienst startet Uvicorn unter `127.0.0.1:8000` und startet es bei
einem Abbruch erneut. Er ist lokal auf dem Server erreichbar und wird nicht
direkt im Netzwerk bereitgestellt. Für den Fernzugriff enthält
[`apache-lp-dashboard.conf`](../apache-lp-dashboard.conf) eine beispielhafte
Apache-Reverse-Proxy-Konfiguration mit HTTPS und HTTP-Basisauthentifizierung;
die Einrichtung ist in der [README im Projektverzeichnis](../README.md#apache-reverse-proxy)
beschrieben. Der Positionstimer führt `positions.py` alle fünf Minuten aus.
Abgeschlossene Positionen werden übersprungen; ausstehende oder unvollständige
Positionen werden bei späteren Durchläufen erneut verarbeitet. Jeder Durchlauf
prüft alle konfigurierten Quelltabellen.

## Voraussetzungen

- Das Projekt ist auf Linux mit systemd installiert. Der Installer verwendet
  das Verzeichnis des ausgecheckten Projekts als Projektverzeichnis. Sein
  absoluter Pfad darf nur Buchstaben, Ziffern, `/`, `.`, `_` und `-` enthalten.
- Der Dienstbenutzer besitzt das Projekt und die Konfigurationsdateien oder
  kann sie zumindest lesen.
- In der virtuellen Umgebung unter `<project-dir>/.venv` sind die
  Anwendungsabhängigkeiten einschließlich der ausführbaren Datei `uvicorn`
  installiert.
- Die `.env`-Dateien im Projektverzeichnis und in den Verzeichnissen der
  einzelnen Skripte enthalten Datenbankzugangsdaten sowie die erforderliche
  RPC-/API-Konfiguration. Bewahre sie geschützt auf; Zugangsdaten werden
  absichtlich nicht in die systemd-Units übernommen.
- `backup/.env` enthält die Datenbank- und FTP-Einstellungen für die tägliche
  Sicherung. Der Sicherungsdienst benötigt `mariadb-dump` und `curl`; lokale
  SQL-Dateien werden mit geschützten Berechtigungen in `backup/` abgelegt.
- Für die Portfolio-Gesamtübersicht auf Abruf benötigt das Dashboard außerdem
  die CoinTracking-API-Zugangsdaten `ct_key` und `ct_secret` in `.env`.
  Kontostände werden nur beim Öffnen der Übersicht abgerufen und eine Stunde
  zwischengespeichert.
- Trust-Wallet-Logos werden nur für Coins im Portfolio zwischengespeichert,
  statt das gesamte Asset-Repository zu kopieren. Ethereum-Symbole haben
  Vorrang.
- Jede `telegram.conf` verwendet das INI-Format von `telegram-send` mit einem
  Abschnitt `[telegram]`. Bewahre diese Dateien geschützt auf; Dateien mit
  vertraulicher Konfiguration sind von Git ausgeschlossen.
- Die fünf Uniswap-Dienste verwenden gemeinsam `notify/uniswap/uniswap.py`
  und übergeben die Blockchain mit `--chain`. Ihre `.env`-, `positions`- und
  `telegram.conf`-Dateien verbleiben in den jeweiligen Verzeichnissen unter
  `notify/uniswap/<chain>/`.
- In der Dienstumgebung muss das Paket `telegram-send` installiert sein:

  ```sh
  PROJECT_DIR="$(pwd -P)"
  "$PROJECT_DIR/.venv/bin/python" -m pip install telegram-send
  ```

- Der Importer sendet eine Telegram-Nachricht nach einem neuen erfolgreichen
  Import, nach der erfolgreichen Aktualisierung eines bereits vorhandenen
  unvollständigen Datensatzes und bei jedem fehlgeschlagenen Import.
  Zustellfehler von Telegram werden protokolliert und machen
  Datenbankänderungen nicht rückgängig.

## systemd-Dienste und Timer installieren

Das `install-systemd.sh` im Projektverzeichnis rendert die Unit-Vorlagen mit
dem aktuellen Projektpfad und Dienstbenutzer, installiert und startet
`lp-dashboard-web.service`, installiert die Benachrichtigungs-, Positions- und
Datenbanksicherungsdienste samt Timern und aktiviert die Timer. Führe das
Skript im ausgecheckten Projektverzeichnis aus:

```sh
sudo ./install-systemd.sh
```

Bei einer vollständigen Installation werden fehlende `positions`-Dateien vor
dem Start der Timer leer angelegt, darunter auch eine in jedem
Uniswap-Blockchain-Verzeichnis. Vorhandene Dateien bleiben unverändert.
Ergänze Positions-IDs in diesen Dateien oder verwalte sie über das Dashboard.

Um nur den Dashboard-Dienst ohne Überwachungs- und Positionsimport-Timer zu
installieren, verwende:

```sh
sudo ./install-systemd.sh --dashboard-only
```

Um nach einer Änderung des gemeinsamen Script-Pfads nur die fünf
Uniswap-Service-Units zu aktualisieren, verwende:

```sh
sudo ./install-systemd.sh --uniswap-only
```

Damit werden die installierten Dienstdefinitionen aktualisiert und systemd
wird neu geladen. Dienste werden nicht neu gestartet und Timer weder geändert
noch aktiviert. Bereits aktive Timer rufen die aktualisierten Units beim
nächsten geplanten Lauf auf.

<a id="remove-legacy-polling-unit"></a>
### Veraltete Polling-Unit entfernen

In älteren Versionen konnte `lp-dashboard-pool-monitor.service` installiert
werden. Dieser Dienst fragte Blöcke über RPC ab; einen separaten
Pool-Monitor-Timer gab es nicht. Falls der Dienst noch installiert ist,
entferne ihn einmalig:

```sh
sudo systemctl disable --now lp-dashboard-pool-monitor.service
sudo rm -f /etc/systemd/system/lp-dashboard-pool-monitor.service
sudo systemctl daemon-reload
```

Die Positions-, Benachrichtigungs- und Sicherungstimer sind davon unabhängig
und bleiben installiert.

### Alchemy-Webhook-Empfänger

Der Alchemy-Webhook-Empfänger kann separat installiert werden. Trage vor dem
Start alle Signierschlüssel der aktiven Webhooks kommasepariert als
`ALCHEMY_WEBHOOK_SIGNING_KEYS` in die `.env` im Projektverzeichnis ein.
Installer und Empfänger akzeptieren außerdem den früher verwendeten einzelnen
Schlüssel `ALCHEMY_WEBHOOK_SIGNING_KEY` in `.env` oder `monitor/.env`:

```sh
sudo ./install-systemd.sh --webhook-receiver
```

Der Empfänger lauscht auf `127.0.0.1:8001`; Apache kann die öffentliche
Webhook-URL an diesen lokalen Dienst weiterleiten.

Wenn du als `root` arbeitest und `SUDO_USER` nicht gesetzt ist, gib das
Projektkonto an:

```sh
LP_DASHBOARD_USER=mein_linux_benutzer ./install-systemd.sh --webhook-receiver
```

Wenn du das Skript aus einer Root-Shell ohne `SUDO_USER` startest, musst du
das Konto ebenfalls ausdrücklich angeben:

```sh
LP_DASHBOARD_USER=mein_linux_benutzer ./install-systemd.sh
```

Ersetze `mein_linux_benutzer` durch das Konto, dem das Projekt gehört oder das
darauf lesend zugreifen kann.

Alle Installationsvarianten benötigen `.venv/bin/python`; Dashboard- und
vollständige Installationen benötigen zusätzlich `.venv/bin/uvicorn`.
Richte die `.env`-Dateien der Skripte, `backup/.env`, `telegram.conf` und
`positions` ein, bevor die Timer laufen. Die Dienstausgaben werden im
Journald statt in cron-ähnlichen Protokolldateien gespeichert. Bei Verwendung
des vollständigen Installers werden die Positions- und
Datenbanksicherungsdienste samt Timern gemeinsam mit den
Benachrichtigungstimern installiert und aktiviert.

Optional kannst du die Datenbank- und API-Konfiguration prüfen, ohne
Positionsdatensätze zu schreiben:

```sh
PROJECT_DIR="$(pwd -P)"
"$PROJECT_DIR/.venv/bin/python" "$PROJECT_DIR/positions.py" --dry-run --limit 1
```

Prüfe die Telegram-Zustellung separat:

```sh
PROJECT_DIR="$(pwd -P)"
cd "$PROJECT_DIR"
"$PROJECT_DIR/.venv/bin/python" -c 'from positions import _send_telegram_notification; _send_telegram_notification("LP-Dashboard: Telegram-Test für Positionsimport")'
```

Um einen Positionsimport sofort auszuführen:

```sh
sudo systemctl start lp-dashboard-positions.service
```

Nachdem die Benachrichtigungstimer funktionieren, entferne die entsprechenden
Einträge aus der Crontab des Benutzers, damit die Aufgaben nicht doppelt
ausgeführt werden.

## Status und Protokolle prüfen

```sh
systemctl status lp-dashboard-web.service
sudo journalctl -u lp-dashboard-web.service --since today
systemctl status lp-dashboard-positions.timer
systemctl list-timers lp-dashboard-positions.timer
sudo journalctl -u lp-dashboard-positions.service --since today
systemctl status lp-dashboard-backup.timer
systemctl list-timers lp-dashboard-backup.timer
sudo journalctl -u lp-dashboard-backup.service --since today
systemctl list-timers 'lp-dashboard-notify-*'
sudo journalctl -u lp-dashboard-notify-uniswap-arbitrum.service --since today
```

Der Dienst wird mit einem Fehlerstatus beendet, wenn eine Position in einem
Durchlauf nicht importiert werden konnte. Diese Datensätze bleiben
unvollständig und werden beim nächsten Timerlauf erneut verarbeitet. Der Timer
setzt seine regelmäßigen Läufe fort.

Um die regelmäßigen Prüfungen zu deaktivieren:

```sh
sudo systemctl disable --now lp-dashboard-positions.timer
```

Um die tägliche Datenbanksicherung zu deaktivieren:

```sh
sudo systemctl disable --now lp-dashboard-backup.timer
```

Um den Dashboard-Dienst zu stoppen:

```sh
sudo systemctl disable --now lp-dashboard-web.service
```
