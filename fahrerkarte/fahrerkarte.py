#!/usr/bin/env python3
"""Fahrerkarte (digitaler Tachograph) auslesen – Hilfsprogramm für die Ayşe-CRM.

Windows-PC mit USB-Chipkartenleser:
    pip install pyscard
    python fahrerkarte.py --dienst [Zielordner]   # für die CRM: „💳 Fahrerkarte einlesen → Vom Kartenleser lesen“
    python fahrerkarte.py [Zielordner]            # ohne CRM: liest jede gesteckte Karte

--dienst: lauscht nur lokal (127.0.0.1:47811) und gibt die Karte nur an die CRM (aysetransport.github.io) heraus;
weitere Adressen mit --origin=https://… erlauben. Die .ddd wird zusätzlich im Zielordner archiviert.

Ohne --dienst: wartet auf eine gesteckte Fahrerkarte, schreibt die gesetzliche Download-Datei (.ddd, mit Signaturen der Karte)
in den Zielordner und gibt die Fahrerdaten (Name, Kartennummer, Ablaufdatum, letzter Download) als JSON-Zeile aus.
Nach dem sicheren Speichern wird auf der Karte das Datum „letzter Download“ (EF Card_Download) gesetzt – wie bei
einem Download-Gerät; damit beginnt die 28-Tage-Frist neu. Sonst schreibt das Programm nichts auf die Karte.

shortcut: liest nur den Teil der 1. Generation (den haben auch Karten der 2. Generation); den Gen-2-Teil
(AID FF 53 4D 52 44 54) ergänzen, sobald eine Auswertesoftware ihn verlangt. Den Download-Vermerk setzt es auf
Gen-2-Karten aber in beiden Teilen.
"""
import datetime, json, os, sys

AID_TACHO = bytes.fromhex('FF544143484F')  # „.TACHO“, Anhang 1B
AID_TACHO_G2 = bytes.fromhex('FF534D524454')  # „.SMRDT“, Anhang 1C (Karten der 2. Generation)
# (Datei-ID, signiert) in der Reihenfolge der Download-Datei (Anhang 1B, Anlage 7)
MF_DATEIEN = [(0x0002, False), (0x0005, False)]
TACHO_DATEIEN = [(0x0501, True), (0xC100, False), (0xC108, False), (0x0520, True), (0x050E, True), (0x0521, True),
                 (0x0502, True), (0x0503, True), (0x0504, True), (0x0505, True), (0x0506, True), (0x0507, True),
                 (0x0508, True), (0x0522, True)]


class KartenFehler(Exception):
    pass


def apdu(senden, cmd):
    """senden(list[int]) -> (data, sw1, sw2), wie pyscard connection.transmit."""
    data, sw1, sw2 = senden(list(cmd))
    return bytes(data), (sw1 << 8) | sw2


def waehle(senden, fid=None, aid=None):
    cmd = [0x00, 0xA4, 0x04, 0x0C, len(aid), *aid] if aid else [0x00, 0xA4, 0x02, 0x0C, 2, fid >> 8, fid & 0xFF]
    _, sw = apdu(senden, cmd)
    return sw == 0x9000


def lies_datei(senden):
    """Liest die gewählte Datei bis zum Ende (Kartenleser liefern max. 255 Byte je Befehl)."""
    out = bytearray()
    while True:
        data, sw = apdu(senden, [0x00, 0xB0, len(out) >> 8, len(out) & 0xFF, 0xFF])
        if sw >> 8 == 0x6C:  # falsche Länge – Karte nennt die richtige
            data, sw = apdu(senden, [0x00, 0xB0, len(out) >> 8, len(out) & 0xFF, sw & 0xFF])
        if sw in (0x9000, 0x6282):
            out += data
            if sw == 0x6282 or len(data) < 0xFF:
                return bytes(out)
        elif sw == 0x6B00 and out:  # Offset hinter dem Dateiende
            return bytes(out)
        else:
            raise KartenFehler(f'Lesen fehlgeschlagen (Status {sw:04X})')
        if len(out) > 0x7FFF:
            raise KartenFehler('Datei zu groß')


def signatur(senden):
    """Signatur der zuletzt gehashten Datei (PSO: COMPUTE DIGITAL SIGNATURE), None wenn die Karte ablehnt."""
    data, sw = apdu(senden, [0x00, 0x2A, 0x9E, 0x9A, 0x80])
    return data if sw == 0x9000 else None


def block(fid, typ, data):
    return bytes([fid >> 8, fid & 0xFF, typ, len(data) >> 8, len(data) & 0xFF]) + data


def download(senden):
    """Erzeugt den Inhalt der .ddd-Datei und gibt (ddd_bytes, dateien) zurück; dateien: {fid: data}."""
    ddd, dateien, fehlende_signaturen = bytearray(), {}, []
    for fid, _ in MF_DATEIEN:
        if not waehle(senden, fid=fid):
            raise KartenFehler(f'Datei {fid:04X} nicht gefunden – ist das eine Fahrerkarte?')
        dateien[fid] = lies_datei(senden)
        ddd += block(fid, 0, dateien[fid])
    if not waehle(senden, aid=AID_TACHO):
        raise KartenFehler('Keine Tachographen-Karte')
    for fid, signiert in TACHO_DATEIEN:
        if not waehle(senden, fid=fid):
            raise KartenFehler(f'Datei {fid:04X} nicht gefunden')
        if signiert:
            apdu(senden, [0x80, 0x2A, 0x90, 0x00])  # PERFORM HASH OF FILE
        dateien[fid] = lies_datei(senden)
        ddd += block(fid, 0, dateien[fid])
        if signiert:
            sig = signatur(senden)
            if sig is None:
                fehlende_signaturen.append(f'{fid:04X}')
            else:
                ddd += block(fid, 1, sig)
    return bytes(ddd), dateien, fehlende_signaturen


def _text(b):
    """Name/Text: 1. Byte = Codepage (ISO-8859-n), Rest Text."""
    cp = b[0]
    enc = f'iso8859_{cp}' if 1 <= cp <= 16 and cp != 12 else 'latin-1'
    return b[1:].decode(enc, 'replace').replace('\x00', '').replace('\xff', '').strip()


def _zeit(b):
    s = int.from_bytes(b, 'big')
    return None if s in (0, 0xFFFFFFFF) else datetime.datetime.fromtimestamp(s, datetime.timezone.utc).date().isoformat()


def fahrerdaten(dateien):
    ident, dl = dateien[0x0520], dateien.get(0x050E, b'')
    geb = ident[137:141].hex()
    return {
        'kartennummer': ident[1:17].decode('latin-1').strip(),
        'ausstellungsland': ident[0],
        'behoerde': _text(ident[17:53]),
        'ausgestellt': _zeit(ident[53:57]),
        'gueltigAb': _zeit(ident[57:61]),
        'ablauf': _zeit(ident[61:65]),
        'nachname': _text(ident[65:101]),
        'vorname': _text(ident[101:137]),
        'geburtsdatum': f'{geb[:4]}-{geb[4:6]}-{geb[6:8]}' if geb.isdigit() and geb != '00000000' else None,
        'letzterDownload': _zeit(dl[:4]) if len(dl) >= 4 else None,
    }


def dateiname(f, jetzt):
    """Üblicher Name: C_JJJJMMTT_HHMM_<Initiale>_<Nachname>_<Kartennummer>.DDD"""
    sauber = lambda s: ''.join(c if c.isalnum() else '_' for c in s)
    return f"C_{jetzt:%Y%m%d_%H%M}_{sauber(f['vorname'][:1])}_{sauber(f['nachname'])}_{sauber(f['kartennummer'])}.DDD"


def speichere(ziel, ddd, f):
    pfad = os.path.join(ziel, dateiname(f, datetime.datetime.now()))
    with open(pfad, 'wb') as h:
        h.write(ddd)
    return pfad


def vermerke_download(senden, zeit):
    """Setzt „letzter Download“ (EF Card_Download, 050E) auf zeit – im Gen-1-Teil und, falls vorhanden, im Gen-2-Teil.
    Gibt True zurück, wenn der Gen-1-Teil (den jede Karte hat) geschrieben wurde."""
    wert = int(zeit.timestamp()).to_bytes(4, 'big')
    ok = False
    for aid in (AID_TACHO, AID_TACHO_G2):
        if waehle(senden, aid=aid) and waehle(senden, fid=0x050E):
            _, sw = apdu(senden, [0x00, 0xD6, 0x00, 0x00, 4, *wert])  # UPDATE BINARY
            ok = ok or (aid == AID_TACHO and sw == 0x9000)
    return ok


def auslesen(senden, ziel, jetzt=None):
    """Karte lesen → .ddd im Zielordner speichern → erst danach den Download auf der Karte vermerken.
    Scheitert das Speichern, bleibt die Karte unverändert. Gibt (ddd, fahrerdaten) zurück."""
    jetzt = jetzt or datetime.datetime.now(datetime.timezone.utc)
    ddd, dateien, ohne_sig = download(senden)
    f = fahrerdaten(dateien)
    f['datei'] = speichere(ziel, ddd, f)
    f['downloadVermerkt'] = vermerke_download(senden, jetzt)
    warnungen = (['Ohne Signatur: ' + ', '.join(ohne_sig)] if ohne_sig else []) + \
        ([] if f['downloadVermerkt'] else ['Datum „letzter Download“ konnte nicht auf die Karte geschrieben werden'])
    if warnungen:
        f['warnung'] = '; '.join(warnungen)
    return ddd, f


PORT = 47811
CRM = ('https://aysetransport.github.io',)


def handler(lese, ziel, erlaubt=CRM):
    """HTTP-Handler für die CRM: GET /lesen liefert die .ddd der gesteckten Karte. lese(ziel) -> (ddd, fahrerdaten)."""
    from http.server import BaseHTTPRequestHandler

    class H(BaseHTTPRequestHandler):
        def _kopf(self, code, typ='application/json', extra=()):
            self.send_response(code)
            herkunft = self.headers.get('Origin')
            # Nur die eigene CRM darf die Kartendaten lesen (Personendaten!) – andere Webseiten bekommen keine CORS-Freigabe
            if herkunft in erlaubt:
                self.send_header('Access-Control-Allow-Origin', herkunft)
                self.send_header('Access-Control-Expose-Headers', 'X-Dateiname, X-Warnung, X-Download-Vermerkt')
                self.send_header('Access-Control-Allow-Private-Network', 'true')
                self.send_header('Vary', 'Origin')
            self.send_header('Content-Type', typ)
            self.send_header('Cache-Control', 'no-store')
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()

        def do_OPTIONS(self):
            self._kopf(204)

        def do_GET(self):
            if self.path.split('?')[0] == '/status':
                self._kopf(200); self.wfile.write(b'{"ok":true}'); return
            if self.path.split('?')[0] != '/lesen':
                self._kopf(404); return
            if self.headers.get('Origin') not in erlaubt:  # Karte nur für die CRM auslesen
                self._kopf(403); self.wfile.write(b'{"fehler":"Nicht erlaubt"}'); return
            try:
                ddd, f = lese(ziel)
                self._kopf(200, 'application/octet-stream', [('X-Dateiname', os.path.basename(f['datei'])),
                           ('X-Warnung', f.get('warnung', '')), ('X-Download-Vermerkt', '1' if f['downloadVermerkt'] else '0')])
                self.wfile.write(ddd)
                print(f"✔ {f['vorname']} {f['nachname']} an die CRM übergeben, gespeichert: {f['datei']}", file=sys.stderr)
            except Exception as e:
                self._kopf(409); self.wfile.write(json.dumps({'fehler': str(e)}, ensure_ascii=False).encode())

        def log_message(self, *a):
            pass
    return H


def lese_gesteckte_karte(ziel):
    """Liest die Karte, die gerade in einem der angeschlossenen Leser steckt."""
    from smartcard.System import readers
    from smartcard.Exceptions import NoCardException, CardConnectionException
    leser = readers()
    if not leser:
        raise KartenFehler('Kein Kartenleser gefunden – USB-Kabel prüfen.')
    for r in leser:
        c = r.createConnection()
        try:
            c.connect()
        except (NoCardException, CardConnectionException):
            continue
        try:
            return auslesen(c.transmit, ziel)
        finally:
            c.disconnect()
    raise KartenFehler('Keine Karte gesteckt.')


def dienst(ziel):
    from http.server import ThreadingHTTPServer
    erlaubt = CRM + tuple(a.split('=', 1)[1] for a in sys.argv if a.startswith('--origin='))
    s = ThreadingHTTPServer(('127.0.0.1', PORT), handler(lese_gesteckte_karte, ziel, erlaubt))
    print(f'Fahrerkarten-Dienst läuft (Port {PORT}). In der CRM: 💳 Fahrerkarte einlesen → „Vom Kartenleser lesen“. Beenden mit Strg+C', file=sys.stderr)
    s.serve_forever()


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    ziel = args[0] if args else os.path.join(os.path.expanduser('~'), 'Fahrerkarten')
    os.makedirs(ziel, exist_ok=True)
    if '--dienst' in sys.argv:
        return dienst(ziel)
    from smartcard.CardRequest import CardRequest
    from smartcard.Exceptions import CardConnectionException
    print(f'Bitte Fahrerkarte stecken … (Dateien nach {ziel}, Beenden mit Strg+C)', file=sys.stderr)
    while True:
        karte = CardRequest(timeout=None, newcardonly=True).waitforcard()
        karte.connection.connect()
        try:
            _, f = auslesen(karte.connection.transmit, ziel)
            print(json.dumps(f, ensure_ascii=False), flush=True)
            print(f"✔ {f['vorname']} {f['nachname']} – Karte gültig bis {f['ablauf']} – gespeichert"
                  f"{', Download auf der Karte vermerkt' if f['downloadVermerkt'] else ' – ACHTUNG: Download NICHT auf der Karte vermerkt'}. Karte ziehen.", file=sys.stderr)
        except (KartenFehler, CardConnectionException) as e:
            print(f'✘ {e} – Karte bitte neu stecken.', file=sys.stderr)
        finally:
            try:
                karte.connection.disconnect()
            except Exception:
                pass


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
