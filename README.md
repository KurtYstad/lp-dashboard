# LP Yield Dashboard

Das LP Yield Dashboard wertet Erträge aus Liquiditätspositionen aus und stellt
ihren Verlauf, aktuelle Positionen und Portfolio-Kennzahlen in einer
Weboberfläche dar. Ergänzende Notify-Skripte überwachen Gebühren und Rewards
verschiedener Liquidity-Pool-Protokolle und senden regelmäßige Berichte per
Telegram.

Die Anwendung liest Positions- und Ertragsdaten aus MariaDB und fragt für
aktuelle Positionsdetails zusätzlich Blockchain- und Kursdaten ab. Sie dient
der Beobachtung und Auswertung; die Skripte senden keine Transaktionen zum
Ändern oder Schließen von Positionen.

## Screenshots

Die Bilder liegen im Repository und werden auf GitHub direkt im README
angezeigt, sobald sie mit veröffentlicht werden.

### Dashboard und Ertragsübersicht

![Dashboard mit Filtern, Ertragsdiagramm und Portfolio-Übersicht](lp-dashboard-overview.png)

### Live-Details einer Position

![Positionsdetails mit Kursrange, Tokenbeständen, Fees und Kursverlauf](lp-dashboard-position-detail.png)

### Telegram-Benachrichtigung

![Telegram-Bericht zu einer Liquiditätsposition](lp-dashboard-notify.jpeg)

## Installation

Die interaktive Installation ist für Linux mit systemd vorgesehen. Starte sie
als normaler Benutzer aus dem Projektverzeichnis:

```sh
./install.sh
```

Alle nötigen Systemvoraussetzungen, Datenbank-, RPC- und Telegram-Zugänge
stehen in [SYSTEMVORAUSSETZUNGEN.md](SYSTEMVORAUSSETZUNGEN.md).

Das Script fragt zu Beginn, ob es zusätzlich die regelmäßigen Monitoring- und
Positionsimport-Timer installieren soll. Der Dashboard-Webdienst wird in jedem
Fall als systemd-Dienst eingerichtet und gestartet. Er ist nach der Installation
auf dem Server unter `http://127.0.0.1:8000` erreichbar. Der Dienst bindet
ausschließlich an localhost; für den Zugriff von anderen Rechnern kann ein
abgesicherter Reverse Proxy wie die unten beschriebene Apache-Konfiguration
verwendet werden.

Das Script prüft beziehungsweise installiert
MariaDB, legt standardmäßig die Datenbank `lpdashboard` an und importiert
`backup.sql` mit den benötigten Tabellenstrukturen. Der Dump enthält keine
Positions-, Ertrags- oder sonstigen Tabellendaten. Wenn die gewählte Datenbank
bereits existiert, wird vor dem Restore gefragt, da gleichnamige Tabellen
ersetzt werden und vorhandene Daten darin verloren gehen.

Anschließend richtet das Script eine virtuelle Python-Umgebung ein und
installiert die benötigten Python-Pakete. Zugangsdaten können während der
Eingabe ausgelassen werden; fehlende Werte werden am Ende mit dem Pfad der
jeweiligen Konfigurationsdatei aufgeführt. Die privaten Dateien werden aus den
Beispielen erstellt:
`.env` und `telegram.conf` im Projekt-Root sowie `.env` und `telegram.conf` in
den jeweiligen Notify-Verzeichnissen. Standardmäßig wird der bei der
Installation angegebene Telegram-Bot samt Ziel an alle Notify-Instanzen
übernommen. Für jedes Protokoll und jede Blockchain kann ein separates
Telegram-Ziel verwendet werden: Passe dafür `chat_id` in der jeweiligen
`notify/.../telegram.conf` an, zum Beispiel in
`notify/uniswap/arbitrum/telegram.conf`. Die Root-Telegram-Konfiguration wird
weiterhin für Positionsimport-Meldungen verwendet.

Die Monitoring- und Positionsimport-Timer werden nur auf Wunsch aktiviert und
wenn die erforderlichen Zugangsdaten vollständig sind. CoinTracking-Zugangsdaten
und die Aerodrome-Staker-Adresse sind optional. Der Webdienst wird unabhängig
davon installiert und beim Systemstart automatisch gestartet. Details zu
systemd-Status und Protokollen stehen in [systemd/README.md](systemd/README.md).

## Apache Reverse Proxy

Im Projekt-Root liegt mit [apache-lp-dashboard.conf](apache-lp-dashboard.conf)
eine Beispielkonfiguration für Apache auf Debian/Ubuntu. Sie leitet HTTP auf
HTTPS um, proxyt HTTPS-Anfragen an den lokal gebundenen Dashboard-Dienst und
schützt ihn mit HTTP Basic Authentication.

Vor der Aktivierung:

1. Richte einen DNS-Namen ein, der auf den Server zeigt, und stelle ein gültiges
   TLS-Zertifikat bereit. Ersetze in der Konfiguration `lp.example.com` und
   die Zertifikatspfade durch deine Werte. Das Beispiel erwartet ein
   Let's Encrypt-Zertifikat sowie
   `/etc/letsencrypt/options-ssl-apache.conf`. Auf Debian/Ubuntu kannst du
   Certbot samt Apache-Plugin installieren und das Zertifikat ausstellen
   lassen:

   ```sh
   sudo apt install certbot python3-certbot-apache
   sudo certbot --apache -d lp.example.com
   ```

   Certbot richtet dabei auch eine Apache-Site ein. Wenn du stattdessen die
   mitgelieferte `apache-lp-dashboard.conf` verwendest, achte darauf, dass
   keine zweite aktive HTTPS-Site denselben `ServerName` beansprucht. Fehlt
   `options-ssl-apache.conf`, prüfe die Certbot-Apache-Installation; die
   `Include`-Zeile muss auf eine vorhandene TLS-Konfigurationsdatei zeigen.
2. Aktiviere die benötigten Apache-Module und erstelle eine Passwortdatei:

   ```sh
   sudo a2enmod ssl rewrite proxy proxy_http headers
   sudo htpasswd -c /etc/apache2/.lp-dashboard.htpasswd dashboarduser
   ```

   `htpasswd -c` erstellt die Datei neu. Für weitere Benutzer verwende
   denselben Befehl ohne `-c`, damit bestehende Einträge erhalten bleiben.
3. Kopiere die Beispielkonfiguration in die Apache-Site-Konfiguration,
   ersetze die Platzhalter und aktiviere die Site:

   ```sh
   sudo install -m 0644 apache-lp-dashboard.conf /etc/apache2/sites-available/lp-dashboard.conf
   sudo a2ensite lp-dashboard
   sudo apache2ctl configtest
   sudo systemctl reload apache2
   ```

   Die TLS-Dateien müssen bereits vorhanden und für Apache lesbar sein, bevor
   `configtest` erfolgreich sein kann. Verwende ein starkes Passwort und
   veröffentliche den Dashboard-Port `8000` nicht direkt im Netzwerk.

## Apache-VHost für Webhooks

Die Beispielkonfiguration [apache-webhooks.conf](apache-webhooks.conf) richtet
einen eigenen HTTPS-VHost für Webhook-Empfang ein. Er leitet sämtliche Pfade
an einen lokalen Webhook-Empfänger unter `127.0.0.1:8001` weiter. Ein solcher
Empfänger ist in diesem Schritt noch nicht enthalten; der VHost stellt später
beispielsweise die URL `https://hooks.example.com/alchemy/arbitrum` für
Alchemys Webhook bereit. Weitere Anwendungen können eigene Pfade verwenden und
vom Empfänger anhand des Pfads unterschieden werden. Alternativ lassen sich
später spezifische `ProxyPass`-Regeln für zusätzliche lokale Dienste vor der
allgemeinen Weiterleitung ergänzen.

Der VHost verwendet absichtlich keine HTTP-Basic-Authentifizierung, da
Webhook-Anbieter diese üblicherweise nicht mitsenden. Der jeweilige Empfänger
muss eingehende Webhooks mit dem vom Anbieter vorgesehenen Verfahren prüfen.
Der lokale Empfänger sollte nur an `127.0.0.1` gebunden und sein Port nicht
direkt aus dem Internet erreichbar sein.

### Installation und Aktivierung

1. Richte einen DNS-Namen wie `hooks.example.com` ein, der auf den Server zeigt.
   Installiere Certbot samt Apache-Plugin und stelle ein Zertifikat aus:

   ```sh
   sudo apt install certbot python3-certbot-apache
   sudo certbot certonly --apache -d hooks.example.com
   ```

   Wenn du einen anderen Hostnamen oder Zertifikatpfad verwendest, passe die
   entsprechenden Werte in `apache-webhooks.conf` an. Das Beispiel erwartet
   außerdem `/etc/letsencrypt/options-ssl-apache.conf`.
2. Aktiviere die benötigten Apache-Module:

   ```sh
   sudo a2enmod ssl rewrite proxy proxy_http headers
   ```
3. Installiere die Site-Konfiguration und passe sie an:

   ```sh
   sudo install -m 0644 apache-webhooks.conf /etc/apache2/sites-available/webhooks.conf
   sudoedit /etc/apache2/sites-available/webhooks.conf
   ```

   Ersetze `hooks.example.com` und gegebenenfalls die Zertifikatpfade. Ändere
   `127.0.0.1:8001`, falls der lokale Webhook-Empfänger auf einem anderen Port
   lauscht. Achte darauf, dass keine andere aktive Site denselben
   `ServerName` beansprucht.
4. Aktiviere die Site, prüfe die Apache-Konfiguration und lade Apache neu:

   ```sh
   sudo a2ensite webhooks
   sudo apache2ctl configtest
   sudo systemctl reload apache2
   ```

   `configtest` muss `Syntax OK` melden. Sobald der Webhook-Empfänger
   eingerichtet ist, kannst du dessen öffentliche HTTPS-URL beim Anbieter
   hinterlegen. Gib nur die benötigten Ports `80` und `443` von außen frei;
   Port `8001` bleibt lokal.

## Dashboard

Über **Neue Position** oben rechts lassen sich Positionen für die unterstützten
Notify-Skripte hinzufügen. Nach Protokoll- und ID-Auswahl (bei Uniswap optional
mit `v3` oder `v4`) ergänzt das Dashboard die jeweilige `positions`-Datei und
führt das zugehörige Notify-Skript für diese Position aus. Der neue Snapshot
wird vor Abschluss in der Datenbank verifiziert.

### Erträge filtern und auswerten

Die Ertragshistorie wird aus den in der Datenbank erfassten Fee-Einträgen
geladen. Die Filter und Ansichten umfassen:

- **Blockchain**, **Token** und **Position-ID**
- **Offene Positionen** als Positionsfilter
- den **Datumsbereich** mit Start- und Enddatum
- Gruppierung nach **Tag**, **Woche**, **Monat** oder **Jahr**
- Anzeige der Gegenwerte in **USD** oder **EUR**
- die Ansichten **Je Position** und **Summen je Token-Symbol**

Das gestapelte Balkendiagramm zeigt den Gegenwert der Erträge nach Token und
Zeitraum. Die Tabelle darunter zeigt Ertragsmenge und Gegenwert sowie
Blockchain, Position und Zeitraum. Spalten lassen sich sortieren; die Anzahl
der sichtbaren Einträge ist einstellbar und die Tabelle ist paginiert.

In der Ansicht **Summen je Token-Symbol** wird die Tabelle über Blockchains
und Positionen hinweg aggregiert. Blockchain- und Positionsfilter werden dort
nicht auf die Tabelle angewendet; der Ertragsverlauf im Diagramm berücksichtigt
diese Filter weiterhin.

Wenn für einen Token kein Kurs verfügbar ist, bleiben seine Ertragsmengen
sichtbar. Der Gegenwert wird dann als nicht verfügbar markiert. Optional lassen
sich gezielt nur Einträge ohne ermittelbaren Kurs anzeigen. Fehlende Beträge
und Kursfehler werden ebenfalls kenntlich gemacht.

### Offene Positionen und Live-Details

Positionsdaten werden mit den jüngsten Snapshots der jeweiligen
Protokolltabellen verknüpft. Eine Position gilt für die Dashboard-Übersichten
als aktuell, wenn in der letzten Stunde ein Snapshot eingegangen ist. Über die
Position-ID lässt sich eine Position direkt filtern; das Protokollkürzel in der
Tabelle öffnet die zugehörigen Details.

Die Live-Details fragen beim Öffnen aktuelle On-Chain-Daten ab und zeigen,
soweit verfügbar:

- Protokoll, Blockchain, Snapshot-Zeitpunkt und einen Link zum Blockchain-
  Explorer
- den aktuellen Kurs im Verhältnis zur Positions-Range sowie, ob der Kurs
  innerhalb oder außerhalb der Range liegt
- eine umkehrbare Kursdarstellung für das Token-Paar
- Tokenmengen, aktuelle Gegenwerte und Veränderungen gegenüber den
  ursprünglichen Mengen und dem ursprünglichen Positionswert
- beanspruchbare Fees und Rewards mit Einzel- und Gesamtwert
- den Kursverlauf der letzten 24 Stunden und die stündlichen Erträge je Token
- Performance-Kennzahlen für Fees und Rewards, LP-Token-Wert, Gesamtrendite
  und Impermanent Loss

Die Live-Kursdaten werden höchstens fünf Minuten zwischengespeichert. Für
geschlossene, nicht unterstützte oder nicht vollständig bewertbare Positionen
zeigt das Dashboard einen entsprechenden Hinweis, statt einen vollständigen
Wert vorzutäuschen.

### Weitere Portfolio-Übersichten

Die folgenden Bereiche werden erst geladen, wenn sie aufgeklappt werden:

- **Portfolio-Gesamtwert:** aktueller Wert der offenen LP-Positionen plus
  CoinTracking-Bestände. LP-Token-Bestände aus CoinTracking werden dabei
  ausgeschlossen. Der Gesamtwert wird nur als vollständig ausgewiesen, wenn
  alle offenen LP-Positionen bewertet werden konnten.
- **Wertentwicklung aller Positionen:** aktueller LP-Token-Wert im Vergleich
  zum ursprünglichen Investitionswert, gesammelte Fees und kombinierte
  Veränderung. Die Liste lässt sich nach aktiven Positionen, Protokoll und
  Blockchain filtern und numerisch sortieren.
- **Token-Anteile:** aktuelle Tokenbestände in offenen Positionen,
  zusammengefasst nach Token-Symbol und mit Werten je Blockchain.

CoinTracking-Bestände werden über die CoinTracking-API geladen und für eine
Stunde zwischengespeichert. Token-Icons werden bei Bedarf lokal zwischengespeichert;
wenn kein Icon verfügbar ist, wird ein Symbol-Fallback angezeigt.

## Positionsimport und historische Einstandsdaten

`positions.py` ergänzt die Datenbank um historische Einstandsdaten zu
Liquiditätspositionen. Dazu ermittelt der Importer die ursprünglichen
Tokenmengen und den Einstandskurs anhand der On-Chain-Mint- beziehungsweise
Deposit-Daten sowie historischer Token- und Wechselkurse.

Unterstützt werden die konfigurierten Quelltabellen für:

- Uniswap auf Ethereum, Arbitrum, Polygon, Base, Optimism und Robinhood Chain
- PancakeSwap auf BNB Chain
- Aerodrome auf Base
- Orca und Raydium auf Solana

Bereits vollständig importierte Positionen werden übersprungen. Unvollständige
oder fehlgeschlagene Importe bleiben zur erneuten Verarbeitung gespeichert.
Nach erfolgreichem Import oder Aktualisieren sowie bei Importfehlern kann eine
Telegram-Nachricht gesendet werden.

## Notify-Skripte

Die protokollspezifischen Skripte lesen Positions-IDs beziehungsweise
Positionsadressen aus ihrer jeweiligen Konfiguration, erfassen regelmäßig
Snapshots und berechnen nicht beanspruchte Fees. Die Positionsberichte nennen
typischerweise Fees der letzten Stunde, Erträge der letzten 24 Stunden und
den aktuellen Gesamtwert nicht beanspruchter Fees. Dazu können ein
Kursdiagramm mit Range und ein Diagramm der Erträge der letzten 24 Stunden
gesendet werden.

| Skript | Netzwerk / Protokoll | Berichtsinhalte |
| --- | --- | --- |
| `notify/uniswap/uniswap.py` | Uniswap auf Ethereum, Arbitrum, Polygon, Base und Robinhood Chain | Positionskurs, Range, Fees und Verlauf |
| `notify/aero/aero.py` | Aerodrome Slipstream auf Base | Fees und Rewards, Positionskurs, Range und Verlauf |
| `notify/pancakeswap/cake.py` | PancakeSwap auf BNB Chain | Positionskurs, Range, Fees und Verlauf |
| `notify/orca/orca.py` | Orca Whirlpools auf Solana | Positionskurs, Range, Fees und Verlauf |
| `notify/raydium/raydium.py` | Raydium CLMM auf Solana | Positionskurs, Range, Fees und Verlauf |

Das zentrale Uniswap-Skript wird vom Dashboard und von allen fünf zugehörigen
systemd-Diensten verwendet. Es liest weiterhin die jeweilige Chain-Konfiguration
aus `notify/uniswap/<chain>/`; die alten Chain-spezifischen Skripte bleiben
vorerst als nicht mehr automatisch aufgerufene Legacy-Dateien erhalten. Im
Prüfmodus schreibt das zentrale Skript weder Snapshots noch Telegram-Nachrichten.

Bei Uniswap muss die Chain angegeben werden. Eine einzelne Position kann
zusätzlich über ihre ID und optional die Protokollversion `v3` oder `v4`
ausgewählt werden:

```bash
python notify/uniswap/uniswap.py --chain ethereum 12345 v3
python notify/uniswap/uniswap.py --chain ethereum 12345
python notify/uniswap/uniswap.py --chain ethereum
python notify/orca/orca.py <positionsadresse>
```

Das zentrale Uniswap-Skript verlangt die Chain explizit. `--check` liest alle
Positionen aus der jeweiligen Chain-Konfiguration, ermittelt oder prüft die
Protokollversion und testet RPC- sowie Datenbankzugriff, ohne Daten zu ändern
oder Notifies zu senden:

```bash
python notify/uniswap/uniswap.py --chain arbitrum --check
python notify/uniswap/uniswap.py --chain ethereum --check 1378243 v3
python notify/uniswap/uniswap.py --chain arbitrum --check 133308 v4
```

Ohne `--check` führt das zentrale Skript den normalen Snapshot- und
Notify-Ablauf aus. Die systemd-Services verwenden für jede Chain dasselbe
Skript und übergeben die jeweilige Chain mit `--chain`.

Ohne Positions-ID werden die Positionen aus der `positions`-Datei der
angegebenen Chain verarbeitet. Bei einer ID ohne angegebene Version übernimmt
Uniswap die Version aus `positions`, falls dort eindeutig hinterlegt; andernfalls
wird die Version automatisch ermittelt. Die Version kann nur zusammen mit einer
ID angegeben werden. Auch das Dashboard verwendet diesen zentralen Aufruf, wenn
eine Uniswap-Position hinzugefügt oder erneut abgefragt wird.
Nach erfolgreicher Abfrage und Speicherung wird eine Position mit Liquidität
`0` automatisch aus der jeweiligen Datei `positions` entfernt.

### Zusammenfassende Ertragsberichte

Die Skripte unter `notify/uniswap/total/` erstellen netzwerkübergreifende
Berichte auf Basis der gespeicherten Erträge:

- **Stündlich:** summiert die am aktuellen Kalendertag erfassten Erträge nach
  Token, bewertet sie in USD und sendet Einzelwerte und Gesamtsumme.
- **Täglich:** fasst den vorherigen Kalendertag zusammen. Die Telegram-Nachricht
  enthält eine stündliche Ertragsübersicht sowie eine Aufteilung nach Token.
- **Monatlich:** fasst den vorherigen Kalendermonat zusammen und ergänzt die
  Tokenwerte um Tagesverläufe und eine Token-Aufteilung.

Die Einzelpositions- und Gesamtberichte werden über `telegram-send` an die
konfigurierte Telegram-Zieladresse gesendet. Die mitgelieferten systemd-Timer
sehen stündliche Positions- und Gesamtberichte, einen täglichen Bericht um
Mitternacht, einen Monatsbericht am ersten Tag des Monats sowie einen
Positionsimport alle fünf Minuten vor. Die tatsächliche Ausführung hängt davon
ab, welche Timer oder sonstige Zeitplanung auf dem jeweiligen System aktiviert
ist.

### Echtzeit-Benachrichtigungen für Pool-Trades

`monitor/webhook.py` verarbeitet Alchemy-Custom-Webhooks für die Pools in
`monitor/pools` und sendet bei einem Swap eine Telegram-Nachricht mit beiden
Tokenmengen und dem USD-Gegenwert. Es fragt keine Blöcke periodisch ab. Für die
Token-Metadaten führt es bei Bedarf RPC-Aufrufe aus. Die Konfiguration
verwendet dieselbe `telegram-send`-Datei unter `monitor/telegram.conf`.

Ein Eintrag pro Zeile hat das Format
`uniswap:blockchain:version:pool-adresse`, zum Beispiel:

```text
uniswap:ethereum:v3:0x...
uniswap:ethereum:v4:0x...
```

V2, V3 und V4 werden unterstützt. Bei V4 ist der letzte Wert die Pool-ID
(32 Bytes); das Script löst die Tokenadressen über DexScreener auf. Weitere
Protokolle können über eigene Handler ergänzt werden. Der Query-Generator
unterstützt derzeit nur V3-Pools.

### Alchemy-Webhook-Empfänger

Der Empfänger nimmt Alchemy-Custom-Webhooks unter `/alchemy/<chain>` entgegen.
Der Apache-VHost leitet diese URL an `127.0.0.1:8001` weiter. Er prüft den
`X-Alchemy-Signature`-Header mit den konfigurierten Webhook-Signierschlüsseln,
ordnet Logs den Pools aus `monitor/pools` zu und verwendet die vorhandenen
Uniswap-Handler für Trade-Decodierung und Telegram-Benachrichtigungen.

Trage die Signing Keys aller aktiven Alchemy-Webhooks kommasepariert in die
Projektdatei `.env` ein. Die Vorlage [.env.example](.env.example) enthält
einen Platzhalter; `install.sh` fragt die Keys optional ab. Für einen Webhook
reicht ein Key. Die Signatur wird wie in Alchemys
[Webhook-Dokumentation](https://www.alchemy.com/docs/reference/notify-api-quickstart)
beschrieben geprüft:

```text
ALCHEMY_WEBHOOK_SIGNING_KEYS=signierschluessel_1,signierschluessel_2
```

Die GraphQL-Query für eine Chain kannst du aus `monitor/pools` generieren:

```sh
.venv/bin/python monitor/generate_alchemy_query.py arbitrum
```

Kopiere die Ausgabe in Alchemys Custom-Webhook-Konfiguration. Der Generator
nimmt alle Uniswap-V3-Pools der gewählten Chain auf und bricht mit einer
Fehlermeldung ab, falls dort andere Protokolle oder Versionen eingetragen sind.
Nach Änderungen an `monitor/pools` musst du die Query neu generieren und bei
Alchemy aktualisieren; die Query wird nicht automatisch übertragen.

Bewahre den Schlüssel vertraulich auf und committe die `.env` nicht. Installiere
und starte den Empfänger anschließend:

```sh
sudo ./install-systemd.sh --webhook-receiver
```

Falls der alte Polling-Dienst noch aus einer früheren Installation aktiv ist,
entferne ihn einmalig wie in
[systemd/README.md](systemd/README.md#remove-legacy-polling-unit) beschrieben.

Der Empfänger lauscht nur auf `127.0.0.1:8001`; Apache stellt die öffentliche
HTTPS-URL `https://hooks.example.com/alchemy/arbitrum` bereit. Er führt keine
Polling-Abfragen aus. Die Pool-Metadaten werden beim ersten Webhook mit Logs
für eine Chain per RPC geladen und für die Laufzeit des Dienstes im Speicher
gehalten.
Verarbeitete Logs werden unter
`~/.local/state/lp-dashboard/webhook.sqlite3` gespeichert, damit Alchemy-
Wiederholungen keine doppelten Benachrichtigungen auslösen. Status und Logs:

```sh
sudo systemctl status lp-dashboard-webhook.service
sudo journalctl -u lp-dashboard-webhook.service --since today
```

## Kursdaten und Datenhinweise

Für EVM-Netzwerke werden, soweit verfügbar, Chainlink-Preisfeeds verwendet;
für weitere Token und als Fallback kommt DexScreener zum Einsatz. Auf Solana
werden Pyth, Jupiter und DexScreener als Preisquellen beziehungsweise
Fallbacks verwendet. EUR-Umrechnungen basieren auf dem EUR/USD-Kurs.

Kursanbieter, RPC-Endpunkte oder die Datenbank können zeitweise nicht
verfügbar sein. In diesen Fällen werden betroffene Gegenwerte als nicht
verfügbar markiert und Hinweise auf unvollständige Summen angezeigt. Werte
sind Auswertungen der verfügbaren Snapshots und Kursdaten, keine Garantie für
einen tatsächlich erzielbaren Verkaufswert.
