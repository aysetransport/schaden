"""Selbsttest mit simulierter Fahrerkarte: python test_fahrerkarte.py"""
import datetime, os, tempfile
import fahrerkarte as fk


def ident():
    t = lambda d: int(datetime.datetime(*d, tzinfo=datetime.timezone.utc).timestamp()).to_bytes(4, 'big')
    name = lambda s: bytes([1]) + s.encode('latin-1').ljust(35, b' ')
    return (bytes([0x0D]) + b'DF00000123456700' + name('KBA Flensburg') + t((2022, 1, 5)) + t((2022, 1, 5))
            + t((2027, 1, 4)) + name('Yılmaz'.replace('ı', 'i')) + name('Ayşe'.replace('ş', 's')) + bytes.fromhex('19850317') + b'de')


class Karte:
    def __init__(self, ohne_sig=(), gen2=False, schreibschutz=False):
        self.mf = {0x0002: b'\x01' * 25, 0x0005: b'\x02' * 8}
        self.tacho = {fid: bytes([fid & 0xFF]) * n for fid, n in
                      [(0x0501, 10), (0xC100, 194), (0xC108, 194), (0x050E, 4), (0x0521, 53), (0x0502, 864),
                       (0x0503, 576), (0x0504, 13780), (0x0505, 6202), (0x0506, 1121), (0x0507, 19), (0x0508, 46), (0x0522, 280)]}
        self.tacho[0x0520] = ident()
        self.tacho[0x050E] = (1_700_000_000).to_bytes(4, 'big')
        self.g2 = {0x050E: bytes(4)} if gen2 else None
        self.df, self.ef, self.hash, self.ohne_sig, self.befehle, self.schreibschutz = self.mf, None, None, ohne_sig, 0, schreibschutz

    def __call__(self, c):
        self.befehle += 1
        ins = c[1]
        if ins == 0xA4 and c[2] == 0x04:
            df = {fk.AID_TACHO: self.tacho, fk.AID_TACHO_G2: self.g2}.get(bytes(c[5:5 + c[4]]))
            ok = df is not None
            if ok: self.df, self.ef = df, None
            return ([], 0x90, 0x00) if ok else ([], 0x6A, 0x82)
        if ins == 0xA4:
            fid = c[5] << 8 | c[6]
            if fid not in self.df: return [], 0x6A, 0x82
            self.ef = fid; return [], 0x90, 0x00
        if ins == 0xB0:
            d, off, le = self.df[self.ef], c[2] << 8 | c[3], c[4] or 256
            if off >= len(d): return [], 0x6B, 0x00
            return list(d[off:off + le]), 0x90, 0x00
        if ins == 0xD6:
            if self.schreibschutz or self.ef != 0x050E: return [], 0x69, 0x82
            self.df[self.ef] = bytes(c[5:5 + c[4]]); return [], 0x90, 0x00
        if ins == 0x2A and c[2] == 0x90:
            self.hash = self.ef; return [], 0x90, 0x00
        if ins == 0x2A and c[2] == 0x9E:
            if self.hash in self.ohne_sig: return [], 0x69, 0x85
            return [0xAB] * 128, 0x90, 0x00
        return [], 0x6D, 0x00


k = Karte(ohne_sig={0x050E})
ddd, dateien, ohne = fk.download(k)
for fid, d in {**k.mf, **k.tacho}.items():
    assert dateien[fid] == d, f'{fid:04X} falsch gelesen'
assert ohne == ['050E']

# .ddd zurücklesen: Blöcke FID/Typ/Länge/Daten, signierte Dateien direkt gefolgt von 128-Byte-Signatur
i, bloecke = 0, []
while i < len(ddd):
    fid, typ, n = ddd[i] << 8 | ddd[i + 1], ddd[i + 2], ddd[i + 3] << 8 | ddd[i + 4]
    bloecke.append((fid, typ, n)); i += 5 + n
assert i == len(ddd)
erwartet = []
for fid, sig in fk.MF_DATEIEN + fk.TACHO_DATEIEN:
    erwartet.append((fid, 0, len(dateien[fid])))
    if sig and fid != 0x050E: erwartet.append((fid, 1, 128))
assert bloecke == erwartet, bloecke

f = fk.fahrerdaten(dateien)
assert f == {'kartennummer': 'DF00000123456700', 'ausstellungsland': 13, 'behoerde': 'KBA Flensburg', 'ausgestellt': '2022-01-05',
             'gueltigAb': '2022-01-05', 'ablauf': '2027-01-04', 'nachname': 'Yilmaz', 'vorname': 'Ayse',
             'geburtsdatum': '1985-03-17', 'letzterDownload': '2023-11-14'}, f
assert fk.dateiname(f, datetime.datetime(2026, 12, 2, 9, 5)) == 'C_20261202_0905_A_Yilmaz_DF00000123456700.DDD'

try:
    fk.download(lambda c: ([], 0x6A, 0x82)); raise AssertionError('falsche Karte nicht erkannt')
except fk.KartenFehler:
    pass
# Download-Vermerk: .ddd enthält den alten Stand, die Karte danach den neuen – erst nach dem Speichern
jetzt = datetime.datetime(2026, 12, 2, 9, 5, tzinfo=datetime.timezone.utc)
neu = int(jetzt.timestamp()).to_bytes(4, 'big')
for gen2 in (False, True):
    k, ziel = Karte(gen2=gen2), tempfile.mkdtemp()
    alt = k.tacho[0x050E]
    ddd, f = fk.auslesen(k, ziel, jetzt)
    assert fk.block(0x050E, 0, alt) in ddd, '.ddd muss den Stand VOR dem Auslesen enthalten'
    assert k.tacho[0x050E] == neu and f['downloadVermerkt'] and 'warnung' not in f
    assert not gen2 or k.g2[0x050E] == neu, 'Gen-2-Teil nicht vermerkt'
    assert os.listdir(ziel) == [os.path.basename(f['datei'])]

# Speichern scheitert -> Karte bleibt unverändert
k = Karte(); alt = k.tacho[0x050E]
try:
    fk.auslesen(k, os.path.join(tempfile.mkdtemp(), 'gibt-es-nicht'), jetzt); raise AssertionError('Speicherfehler verschluckt')
except OSError:
    pass
assert k.tacho[0x050E] == alt, 'Karte trotz Speicherfehler verändert'

# Karte lehnt das Schreiben ab -> gespeichert, aber deutliche Warnung
k = Karte(schreibschutz=True)
_, f = fk.auslesen(k, tempfile.mkdtemp(), jetzt)
assert not f['downloadVermerkt'] and 'letzter Download' in f['warnung']
print('OK')
