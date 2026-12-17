/**
 * Zigarettenautomaten Remscheid – Meldungen von Nutzern (Google Apps Script)
 *
 * Einrichten (einmal):
 * 1. script.google.com → Neues Projekt, diesen Code einfügen, speichern.
 * 2. Oben die Funktion „einrichten“ auswählen und ausführen. Zugriff erlauben.
 *    Im Protokoll steht danach die Adresse der Tabelle „Zigarettenautomaten Meldungen“.
 * 3. Bereitstellen → Neue Bereitstellung → Typ „Web-App“,
 *    „Ausführen als: Ich“, „Zugriff: Jeder“. Die Adresse (…/exec) in zigaretten/config.json eintragen.
 *
 * Prüfen: In der Tabelle steht jede Meldung mit Status NEU.
 * Status auf FREIGEGEBEN setzen, dann erscheint der Automat in der App. ABGELEHNT blendet ihn aus.
 * Lage und Koordinaten darfst du vor der Freigabe korrigieren.
 * Das Foto jeder Meldung liegt im Drive-Ordner „Zigarettenautomaten Fotos“ (nur für dich sichtbar), der Link steht in Spalte „Foto“.
 */

var BLATT = 'Meldungen';
var KOPF = ['Eingang', 'Status', 'Lage', 'Hinweis', 'Breite', 'Länge', 'Karte', 'Kennung', 'Foto'];
var FOTO_ORDNER = 'Zigarettenautomaten Fotos';
var MAX_FOTO_BYTES = 3 * 1024 * 1024;
var MAX_PRO_STUNDE = 40; // alle Nutzer zusammen, gegen Spam
var BOX = { s: 50.32, n: 52.53, w: 5.86, o: 9.46 }; // Rechteck um NRW (schließt kleine Randstücke von NL, BE, NI, HE, RP ein)

function einrichten() {
  var props = PropertiesService.getScriptProperties();
  var id = props.getProperty('TABELLE');
  var ss = id ? SpreadsheetApp.openById(id) : SpreadsheetApp.create('Zigarettenautomaten Meldungen');
  props.setProperty('TABELLE', ss.getId());
  var sh = ss.getSheetByName(BLATT) || ss.getSheets()[0].setName(BLATT);
  if (sh.getLastRow() === 0) {
    sh.appendRow(KOPF);
    sh.setFrozenRows(1);
    sh.getRange('A1:I1').setFontWeight('bold');
  }
  var regel = SpreadsheetApp.newDataValidation().requireValueInList(['NEU', 'FREIGEGEBEN', 'ABGELEHNT'], true).build();
  sh.getRange('B2:B').setDataValidation(regel);
  Logger.log('Tabelle: ' + ss.getUrl());
  return ss.getUrl();
}

function blatt_() {
  var id = PropertiesService.getScriptProperties().getProperty('TABELLE');
  if (!id) throw new Error('Noch nicht eingerichtet: Funktion „einrichten“ ausführen.');
  return SpreadsheetApp.openById(id).getSheetByName(BLATT);
}

function antwort_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

function text_(v, max) {
  return String(v == null ? '' : v).replace(/[\u0000-\u001f]/g, ' ').trim().slice(0, max);
}

// Liste der freigegebenen Automaten
function doGet() {
  try {
    var werte = blatt_().getDataRange().getValues().slice(1);
    var liste = werte.filter(function (z) { return z[1] === 'FREIGEGEBEN'; }).map(function (z) {
      return { a: text_(z[2], 120), h: text_(z[3], 300), lat: Number(z[4]), lon: Number(z[5]), k: text_(z[7], 20) };
    }).filter(function (m) { return isFinite(m.lat) && isFinite(m.lon); });
    return antwort_({ ok: liste });
  } catch (e) {
    return antwort_({ error: String(e.message || e) });
  }
}

function fotoOrdner_() {
  var props = PropertiesService.getScriptProperties(), id = props.getProperty('FOTOS');
  if (id) { try { return DriveApp.getFolderById(id); } catch (e) {} }
  var ordner = DriveApp.createFolder(FOTO_ORDNER);
  props.setProperty('FOTOS', ordner.getId());
  return ordner;
}

// Neue Meldung: {"fn":"melden","args":[{"lat":…,"lon":…,"lage":"…","hinweis":"…","foto":"data:image/jpeg;base64,…"}]}
function doPost(e) {
  var lock = LockService.getScriptLock();
  try {
    lock.waitLock(10000);
    var anfrage = JSON.parse(e.postData.contents);
    if (anfrage.fn !== 'melden') throw new Error('Unbekannter Aufruf.');
    var m = anfrage.args && anfrage.args[0] || {};
    var lat = Number(m.lat), lon = Number(m.lon), lage = text_(m.lage, 120), hinweis = text_(m.hinweis, 300);
    if (!isFinite(lat) || !isFinite(lon) || lat < BOX.s || lat > BOX.n || lon < BOX.w || lon > BOX.o) throw new Error('Der Ort liegt nicht in Nordrhein-Westfalen.');
    if (lage.length < 3) throw new Error('Bitte die Lage angeben, zum Beispiel Straße und Hausnummer.');
    var cache = CacheService.getScriptCache(), stunde = 'Z_' + new Date().toISOString().slice(0, 13);
    var anzahl = Number(cache.get(stunde) || 0);
    if (anzahl >= MAX_PRO_STUNDE) throw new Error('Gerade gehen zu viele Meldungen ein. Bitte später noch einmal versuchen.');
    cache.put(stunde, String(anzahl + 1), 3700);
    var foto = String(m.foto || ''), treffer = foto.match(/^data:image\/(jpeg|png|webp);base64,([A-Za-z0-9+\/=]+)$/);
    if (!treffer) throw new Error('Bitte ein Foto des Automaten mitschicken.');
    var bytes = Utilities.base64Decode(treffer[2]);
    if (bytes.length > MAX_FOTO_BYTES) throw new Error('Das Foto ist zu groß.');
    var kennung = Utilities.getUuid().slice(0, 8);
    var datei = fotoOrdner_().createFile(Utilities.newBlob(bytes, 'image/' + treffer[1], 'meldung-' + kennung + '.' + (treffer[1] === 'jpeg' ? 'jpg' : treffer[1])));
    // Ein führendes = + - @ würde die Tabelle als Formel lesen
    var sicher = function (s) { return /^[=+\-@]/.test(s) ? "'" + s : s; };
    blatt_().appendRow([new Date(), 'NEU', sicher(lage), sicher(hinweis), lat, lon,
      'https://www.openstreetmap.org/?mlat=' + lat + '&mlon=' + lon + '#map=19/' + lat + '/' + lon, kennung, datei.getUrl()]);
    return antwort_({ ok: kennung });
  } catch (err) {
    return antwort_({ error: String(err.message || err) });
  } finally {
    try { lock.releaseLock(); } catch (x) {}
  }
}
