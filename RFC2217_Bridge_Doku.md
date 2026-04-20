# RFC-2217 TCP-to-Serial Bridge

Raspberry Pi Skript das einen USB-RS232-Adapter über das Netzwerk als virtuellen COM-Port bereitstellt – kompatibel mit HW VSP3, pyserial, socat und minicom.

---

## Voraussetzungen

- Raspberry Pi mit Raspberry Pi OS (Bullseye oder neuer)
- Python 3.9+
- USB-RS232-Adapter (FTDI, CH340, PL2303, CP210x, …)
- Netzwerkverbindung

---

## Installation

### 1. pyserial installieren

```bash
pip3 install pyserial --break-system-packages
```

### 2. Skript auf den Pi kopieren

Entweder per `scp` vom PC:

```bash
scp tcp_serial_bridge.py pi@192.168.0.x:/home/pi/
```

Oder direkt auf dem Pi mit einem Editor erstellen/einfügen.

### 3. Berechtigungen für den seriellen Port setzen

Damit das Skript ohne `sudo` auf `/dev/ttyUSB0` oder `/dev/ttyACM0` zugreifen kann:

```bash
sudo usermod -aG dialout $USER
```

Danach **neu einloggen** (oder `newgrp dialout`). Einmalig nötig.

### 4. Adapter erkennen (optional)

Nach dem Einstecken des USB-Adapters prüfen welcher Gerätepfad vergeben wurde:

```bash
# Alle seriellen Ports anzeigen:
ls /dev/ttyUSB* /dev/ttyACM*

# Kernel-Meldungen zum Adapter:
dmesg | tail -10
```

Typische Pfade:

| Chip | Pfad |
|---|---|
| FTDI FT232, CH340, PL2303, CP210x | `/dev/ttyUSB0` |
| Prolific PL2303 (neuere Treiber) | `/dev/ttyACM0` |
| Zweiter Adapter | `/dev/ttyUSB1` |

---

## Skript starten

### Einfachster Start (USB-Adapter automatisch erkennen)

```bash
python3 tcp_serial_bridge.py --auto
```

### Mit festen Parametern

```bash
python3 tcp_serial_bridge.py --serial /dev/ttyACM0 --baud 9600 --port 2217
```

### Alle verfügbaren Optionen

```bash
python3 tcp_serial_bridge.py --help
```

| Option | Standard | Beschreibung |
|---|---|---|
| `--serial` | `/dev/ttyUSB0` | Gerätepfad des USB-RS232-Adapters |
| `--baud` | `9600` | Baudrate (kann vom Client per RFC 2217 geändert werden) |
| `--port` | `2217` | TCP-Port (RFC-2217-Standard) |
| `--host` | `0.0.0.0` | Bind-Adresse (alle Interfaces) |
| `--timeout` | `0` | Verbindungs-Timeout in Sekunden, `0` = kein Timeout |
| `--auto` | – | USB-Adapter automatisch erkennen |
| `--list` | – | Alle erkannten Adapter auflisten und beenden |
| `--debug` | – | Alle Datenpakete im Log anzeigen |

---

## Verbindung herstellen

### HW VSP3 (Windows) – empfohlen

HW Virtual Serial Port ermöglicht es, den seriellen Port des Raspberry Pi als normalen Windows-COM-Port zu nutzen. Jede Anwendung die einen COM-Port ansprechen kann funktioniert damit.

1. HW VSP3 herunterladen und installieren: [hw-group.com](https://www.hw-group.com/software/hw-vsp3-virtual-serial-port)
2. **Virtual Serial Port** Tab öffnen
3. **Port name:** gewünschten COM-Port wählen (z. B. `COM5`)
4. **IP Address:** IP des Raspberry Pi eingeben
5. **Port:** `2217`
6. **RFC 2217** als Modus auswählen
7. **Create COM** klicken

Der virtuelle COM-Port erscheint danach in Windows wie ein echter serieller Port.

### pyserial (Python)

```python
import serial

ser = serial.serial_for_url("rfc2217://192.168.0.x:2217", baudrate=9600)
ser.write(b"Hello\r\n")
print(ser.read(100))
ser.close()
```

### socat (Linux/Mac Terminal)

Interaktive Sitzung:

```bash
socat - rfc2217:192.168.0.x:2217,b9600
```

Daten einmalig senden:

```bash
echo -n "AT" | socat - rfc2217:192.168.0.x:2217,b9600
```

### minicom (Linux)

```bash
minicom -p rfc2217://192.168.0.x:2217
```

---

## Autostart beim Booten (optional)

### Als systemd-Service einrichten

Service-Datei erstellen:

```bash
sudo nano /etc/systemd/system/rfc2217-bridge.service
```

Inhalt:

```ini
[Unit]
Description=RFC-2217 TCP-to-Serial Bridge
After=network.target

[Service]
ExecStart=/usr/bin/python3 /home/timo/tcp_serial_bridge.py --auto
Restart=on-failure
RestartSec=5
User=timo
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
```

Service aktivieren und starten:

```bash
sudo systemctl daemon-reload
sudo systemctl enable rfc2217-bridge
sudo systemctl start rfc2217-bridge
```

Status prüfen:

```bash
sudo systemctl status rfc2217-bridge
journalctl -u rfc2217-bridge -f
```

---

## Wie es funktioniert

```
Windows-Anwendung
      ↕  COM5 (virtuell)
   HW VSP3
      ↕  TCP/IP  RFC-2217-Protokoll  Port 2217
   Raspberry Pi  –  tcp_serial_bridge.py
      ↕  /dev/ttyACM0  (USB-RS232-Adapter)
   RS232-Gerät (Lautsprecher-Controller, …)
```

RFC 2217 ist ein Telnet-Erweiterungsprotokoll (RFC 854 + RFC 2217) das es einem Netzwerk-Client ermöglicht, nicht nur Daten zu übertragen sondern auch serielle Parameter wie Baudrate, Datenbits, Parität, Stoppbits sowie Leitungssignale (RTS, DTR) und Modem-Status (CTS, DSR, DCD, RI) fernzusteuern. Der virtuelle COM-Port auf dem Client verhält sich damit wie ein echter lokaler COM-Port.

---

## Fehlerbehebung

**Adapter wird nicht gefunden**
```bash
dmesg | tail -20          # Kernel-Meldungen prüfen
ls /dev/ttyUSB* /dev/ttyACM*
python3 tcp_serial_bridge.py --list
```

**Permission denied**
```bash
sudo usermod -aG dialout $USER
# Neu einloggen
```

**VSP3 verbindet sich nicht**
- Firewall auf dem Pi prüfen: `sudo ufw allow 2217/tcp`
- Erreichbarkeit testen: `telnet 192.168.0.x 2217` vom PC aus
- Port 2217 muss im Heim-Router nicht weitergeleitet werden (lokales Netz)

**Verbindung bricht ab**
- `--timeout 0` setzen um Timeouts zu deaktivieren
- Mit `--debug` den Datenstrom beobachten

