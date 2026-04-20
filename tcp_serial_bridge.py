#!/usr/bin/env python3
"""
RFC 2217 TCP-to-Serial Bridge für Raspberry Pi (USB-RS232-Adapter)
====================================================================
Implementiert den RFC-2217-Standard ("Telnet COM Port Control Option").
Ein RFC-2217-fähiger Client kann damit Baudrate, Datenbits, Parität,
Stoppbits sowie Leitungssignale (RTS, DTR, …) remote steuern.

Kompatible Clients:
    pyserial (Python):     serial.serial_for_url("rfc2217://IP:PORT")
    socat:                 socat - rfc2217:IP:PORT,b9600
    minicom:               minicom -p rfc2217://IP:PORT
    HW VSP3 (Windows):     RFC-2217-Port auf IP:PORT eintragen

Typische Gerätepfade für USB-RS232-Adapter:
    /dev/ttyUSB0   – FTDI, Prolific PL2303, CH340/CH341  (häufigste Wahl)
    /dev/ttyUSB1   – zweiter USB-Adapter
    /dev/ttyACM0   – CDC-ACM basierte Adapter

Gerät ermitteln nach dem Einstecken:
    ls /dev/ttyUSB* /dev/ttyACM*
    dmesg | tail -20

Verwendung:
    python3 tcp_serial_bridge.py                          # /dev/ttyUSB0, Port 2217
    python3 tcp_serial_bridge.py --auto                   # USB-Adapter automatisch erkennen
    python3 tcp_serial_bridge.py --list                   # alle Adapter auflisten
    python3 tcp_serial_bridge.py --serial /dev/ttyUSB1 --port 2217 --baud 115200
"""

import glob
import select
import socket
import serial
import serial.rfc2217
import serial.tools.list_ports
import threading
import logging
import argparse
import sys
import time

# ─── Logging ─────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("rfc2217-bridge")
logging.getLogger("serial.rfc2217").setLevel(logging.WARNING)


# ─── Konfiguration ───────────────────────────────────────────────────────────
DEFAULT_TCP_HOST    = "0.0.0.0"
DEFAULT_TCP_PORT    = 2217
DEFAULT_SERIAL_PORT = "/dev/ttyUSB0"
DEFAULT_BAUDRATE    = 9600
DEFAULT_TIMEOUT     = 0               # 0 = kein Timeout



def to_bytes(data) -> bytes:
    """
    Wandelt den Rückgabewert von port_manager.filter() und .escape() sicher
    in bytes um – unabhängig davon ob die jeweilige pyserial-Version
    bytes, bytearray, memoryview oder einen Generator zurückgibt.
    """
    if isinstance(data, bytes):
        return data
    if isinstance(data, bytearray):
        return bytes(data)
    if isinstance(data, memoryview):
        return bytes(data)
    # Generator, list, oder anderes iterable von ints
    buf = bytearray()
    for b in data:
        if isinstance(b, int):
            buf.append(b)
        else:
            buf.extend(b)
    return bytes(buf)

# ─── USB-Adapter Erkennung ────────────────────────────────────────────────────
def find_usb_serial_ports() -> list:
    candidates = []
    for port in serial.tools.list_ports.comports():
        if port.hwid and "USB" in port.hwid.upper():
            candidates.append(port)
    if not candidates:
        for pattern in ("/dev/ttyUSB*", "/dev/ttyACM*"):
            for path in sorted(glob.glob(pattern)):
                class _Port:
                    device      = path
                    description = "(unbekannt)"
                    hwid        = "n/a"
                candidates.append(_Port())
    return candidates


def auto_detect_usb_serial() -> str:
    ports = find_usb_serial_ports()
    if not ports:
        log.error("Kein USB-RS232-Adapter gefunden!")
        log.error("  → Adapter einstecken und erneut versuchen")
        log.error("  → Manuell angeben:         --serial /dev/ttyUSB0")
        log.error("  → Vorhandene Ports prüfen:  ls /dev/ttyUSB* /dev/ttyACM*")
        log.error("  → Kernel-Meldungen prüfen:  dmesg | tail -20")
        sys.exit(1)
    log.info(f"{len(ports)} USB-Seriell-Adapter gefunden:")
    for p in ports:
        log.info(f"    {p.device:20s}  –  {p.description}  [{p.hwid}]")
    chosen = ports[0].device
    log.info(f"Verwende automatisch: {chosen}  (anderer Adapter: --serial /dev/ttyUSB1)")
    return chosen


def list_usb_ports_and_exit():
    ports = find_usb_serial_ports()
    if not ports:
        print("Keine USB-RS232-Adapter gefunden.")
        print("  dmesg | tail -20")
        print("  ls /dev/ttyUSB* /dev/ttyACM*")
    else:
        print(f"Gefundene USB-Seriell-Adapter ({len(ports)}):")
        for p in ports:
            print(f"  {p.device:20s}  {p.description}  [{p.hwid}]")
    sys.exit(0)


# ─── Serielle Schnittstelle öffnen ───────────────────────────────────────────
def open_serial(port: str, baudrate: int, retries: int = 5) -> serial.Serial:
    for attempt in range(1, retries + 1):
        try:
            ser = serial.Serial(
                port=port,
                baudrate=baudrate,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=0,
                rtscts=False,
                dsrdtr=False,
            )
            log.info(f"USB-RS232-Adapter geöffnet: {port} @ {baudrate} Baud (8N1)")
            return ser
        except serial.SerialException as e:
            log.warning(f"Versuch {attempt}/{retries}: Adapter nicht verfügbar – {e}")
            if "Permission" in str(e):
                log.error("Berechtigungsfehler! Lösung:")
                log.error(f"  sudo usermod -aG dialout $USER  (dann neu einloggen)")
                log.error(f"  oder einmalig: sudo chmod a+rw {port}")
                sys.exit(1)
            if attempt < retries:
                log.info("Warte 2 Sekunden …")
                time.sleep(2)
    log.error(f"Konnte {port} nach {retries} Versuchen nicht öffnen.")
    log.error("  → Adapter erkannt?   ls /dev/ttyUSB* /dev/ttyACM*")
    log.error("  → Kernel-Log:        dmesg | tail -20")
    log.error("  → Auto-Erkennung:    --auto")
    sys.exit(1)


# ─── Socket-Wrapper ───────────────────────────────────────────────────────────
class SocketWrapper:
    """
    Gibt socket.socket die write()-Methode, die PortManager benötigt.

    PortManager ruft write() auf um Telnet-Negotiation-Pakete zu senden
    (WILL/DO/SB-Antworten). Der Datenstrom selbst läuft direkt über den
    Socket im select()-Loop.
    """
    def __init__(self, sock: socket.socket):
        self._sock = sock

    def write(self, data: bytes):
        try:
            self._sock.sendall(data)
        except OSError:
            pass

    def fileno(self):  return self._sock.fileno()
    def recv(self, n): return self._sock.recv(n)
    def close(self):   return self._sock.close()


# ─── RFC-2217-Sitzung ────────────────────────────────────────────────────────
def handle_client(conn: socket.socket, addr: tuple, ser: serial.Serial,
                  baudrate: int, timeout: int):
    """
    Verarbeitet eine RFC-2217-Verbindung.

    Datenfluss TCP → Serial:
        conn.recv()
          → port_manager.filter()        ← der korrekte Einstiegspunkt!
              Telnet-Steuersequenzen → intern verarbeitet (Baudrate, RTS, …)
              Nutzdaten              → Rückgabe als bytes
          → ser.write()

    Datenfluss Serial → TCP:
        ser.read()
          → IAC(0xFF)-Bytes verdoppeln   ← Telnet-Escaping
          → conn.sendall()

    pyserial PortManager API (aus Quellcode ermittelt):
        filter(data)     – eingehende Rohdaten verarbeiten, Nutzdaten zurück
        escape(data)     – ausgehende Daten für Telnet escapen (IAC verdoppeln)
        check_modem_lines() – Modem-Status an Client melden
        connection.write()  – wird von PortManager für Negotiation-Pakete genutzt
    """
    peer = f"{addr[0]}:{addr[1]}"

    if timeout > 0:
        conn.settimeout(timeout)

    wrapper = SocketWrapper(conn)

    try:
        port_manager = serial.rfc2217.PortManager(
            ser, wrapper, logger=log.getChild("rfc2217")
        )
    except Exception as e:
        log.error(f"[{peer}] PortManager Fehler: {e}")
        conn.close()
        return

    log.info(f"[{peer}] RFC-2217-Sitzung gestartet (initial {baudrate} Baud 8N1)")

    # ── RFC-2217-Handshake abwarten ───────────────────────────────────────────
    # VSP3 schickt COM-Port-GET-Requests direkt nach dem Verbindungsaufbau.
    # Wir pumpen eingehende Daten durch filter() bis keine neuen Daten mehr
    # kommen (100 ms Stille) – dann ist der Handshake abgeschlossen.
    # check_modem_lines() wird hier NICHT aufgerufen um Log-Flood zu vermeiden.
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        ready, _, _ = select.select([conn], [], [], 0.1)
        if not ready:
            # 100 ms keine Daten → Handshake-Phase beendet
            break
        try:
            hs_data = conn.recv(1024)
        except OSError:
            break
        if not hs_data:
            break
        to_bytes(port_manager.filter(hs_data))

    log.info(f"[{peer}] RFC-2217-Handshake abgeschlossen – COM-Port bereit")

    last_modem_check = 0.0  # Modem-Status max. alle 2 Sekunden melden

    try:
        while True:
            try:
                readable, _, exceptional = select.select(
                    [conn, ser], [], [conn, ser], 1.0
                )
            except (ValueError, OSError):
                break

            if exceptional:
                log.warning(f"[{peer}] Ausnahmezustand – Verbindung wird getrennt.")
                break

            # ── TCP → Serial ──────────────────────────────────────────────
            if conn in readable:
                try:
                    data = conn.recv(1024)
                except (ConnectionResetError, OSError):
                    log.info(f"[{peer}] TCP-Verbindung getrennt.")
                    break
                if not data:
                    log.info(f"[{peer}] Client hat Verbindung geschlossen.")
                    break

                # filter() ist der korrekte Einstiegspunkt für eingehende Daten:
                #   - Telnet-Negotiation (WILL/DO/SB) → intern verarbeitet
                #   - COM-Port-Kommandos (Baudrate, Parität, …) → auf ser angewendet
                #   - Nutzdaten → als bytes zurückgegeben
                # escape() wäre FALSCH hier – das ist für ausgehende Daten.
                payload = to_bytes(port_manager.filter(data))
                if payload:
                    log.debug(f"[{peer}] TCP → Serial ({len(payload)} B): {payload!r}")
                    ser.write(payload)

            # ── Serial → TCP ──────────────────────────────────────────────
            if ser in readable:
                try:
                    data = ser.read(256)
                except serial.SerialException as e:
                    log.error(f"[{peer}] Serieller Lesefehler (Adapter abgezogen?): {e}")
                    break
                if data:
                    log.debug(f"[{peer}] Serial → TCP ({len(data)} B): {data!r}")
                    # IAC-Bytes (0xFF) müssen für Telnet verdoppelt werden.
                    # escape() macht genau das – für ausgehende Daten korrekt.
                    try:
                        conn.sendall(to_bytes(port_manager.escape(data)))
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        log.info(f"[{peer}] TCP-Verbindung beim Senden getrennt.")
                        break

            # Modem-Status (CTS/DSR/DCD/RI) maximal alle 2 Sekunden melden.
            # Häufigere Aufrufe erzeugen bei VSP3 einen NOTIFY_MODEMSTATE-Flood.
            now = time.monotonic()
            if now - last_modem_check >= 2.0:
                port_manager.check_modem_lines()
                last_modem_check = now

    except socket.timeout:
        log.info(f"[{peer}] Verbindungs-Timeout ({timeout} s).")
    finally:
        try:
            conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        conn.close()
        log.info(f"[{peer}] Verbindung geschlossen.\n")


# ─── Hauptschleife ───────────────────────────────────────────────────────────
def run_bridge(args):
    serial_port = auto_detect_usb_serial() if args.auto else args.serial
    log.info(f"USB-RS232-Adapter : {serial_port}")

    ser = open_serial(serial_port, args.baud)

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((args.host, args.port))
    server.listen(1)

    log.info(f"RFC-2217-Server   : {args.host}:{args.port}")
    log.info(f"Standard-Baudrate : {args.baud} Baud (vom Client überschreibbar)")
    log.info("Warte auf Verbindungen … (Ctrl+C zum Beenden)")
    log.info("")
    log.info("Verbindung herstellen:")
    log.info(f"  pyserial : serial.serial_for_url('rfc2217://<IP>:{args.port}')")
    log.info(f"  socat    : socat - rfc2217:<IP>:{args.port},b{args.baud}")
    log.info(f"  minicom  : minicom -p rfc2217://<IP>:{args.port}")

    try:
        while True:
            try:
                conn, addr = server.accept()
            except KeyboardInterrupt:
                break

            log.info(f"Neue Verbindung von {addr[0]}:{addr[1]}")

            t = threading.Thread(
                target=handle_client,
                args=(conn, addr, ser, args.baud, args.timeout),
                daemon=True,
                name=f"rfc2217-{addr[0]}:{addr[1]}",
            )
            t.start()
            try:
                t.join()
            except KeyboardInterrupt:
                break

    finally:
        log.info("Server wird beendet …")
        server.close()
        ser.close()
        log.info("Auf Wiedersehen!")


# ─── Argumente ───────────────────────────────────────────────────────────────
def parse_args():
    p = argparse.ArgumentParser(
        description="RFC-2217 TCP-to-Serial Bridge für Raspberry Pi (USB-RS232-Adapter)",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("--host",    default=DEFAULT_TCP_HOST,
                   help="TCP-Bind-Adresse")
    p.add_argument("--port",    default=DEFAULT_TCP_PORT, type=int,
                   help="TCP-Port (RFC-2217-Standard: 2217)")
    p.add_argument("--serial",  default=DEFAULT_SERIAL_PORT,
                   help="USB-RS232-Adapter Gerätepfad (z. B. /dev/ttyUSB0, /dev/ttyACM0)")
    p.add_argument("--baud",    default=DEFAULT_BAUDRATE,  type=int,
                   help="Standard-Baudrate (Client kann diese per RFC 2217 ändern)")
    p.add_argument("--timeout", default=DEFAULT_TIMEOUT,   type=int,
                   help="TCP-Verbindungs-Timeout in Sekunden (0 = kein Timeout)")
    p.add_argument("--auto",    action="store_true",
                   help="USB-RS232-Adapter automatisch erkennen (ignoriert --serial)")
    p.add_argument("--list",    action="store_true",
                   help="Alle erkannten USB-Seriell-Adapter auflisten und beenden")
    p.add_argument("--debug",   action="store_true",
                   help="Debug-Logging aktivieren (zeigt alle Datenpakete)")
    return p.parse_args()


if __name__ == "__main__":
    args = parse_args()
    if args.debug:
        logging.getLogger().setLevel(logging.DEBUG)
    if args.list:
        list_usb_ports_and_exit()
    run_bridge(args)
