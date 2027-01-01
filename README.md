# ERPNext Versand Integration

[![Spendier mir einen Kaffee](https://img.shields.io/badge/☕_Spendier_mir_einen_Kaffee-PayPal-0070ba?style=for-the-badge&logo=paypal&logoColor=white)](https://paypal.me/DrdotHouse)

*[English version](README.en.md)*

Frappe-/ERPNext-App zur Erzeugung von **Versandetiketten direkt über die Carrier-APIs** –
ohne Drittanbieter-Middleware.

| Carrier | API | Stand |
| --- | --- | --- |
| **DHL** | Parcel DE Shipping v2 (REST, OAuth2/Basic) + Retoure (services.dhlRetoure) + Paket DE Abholen v3 (Abholauftrag) | ✅ Etikett erstellen + stornieren live verifiziert; Retoure + Abholauftrag implementiert, noch nicht live getestet |
| **DPD** | DE WebConnect (SOAP: LoginService V2.0 + ShipmentService V4.5, via `zeep`) | Login + Sendung erstellen live verifiziert; Abholtag-Steuerung (shippingDate) implementiert |
| **Deutsche Post** | Internetmarke – neue REST-API „Post DE Internetmarke" (DHL Developer Portal, kein Partnervertrag mehr) | ✅ Marken-Erstellung (Vorschau/Produktiv) live verifiziert; Portokasse-Aufladung + optionale DATEV-Journalbuchungen implementiert, noch nicht live getestet |

Geschrieben und getestet für **Frappe / ERPNext v16** (v15-Kompatibilität nicht
geprüft). Python-Abhängigkeit: `zeep` (SOAP, für DPD).

> **Repo** heißt `ERPNext_Versand_Integration`, die **Frappe-App** heißt
> `versand_integration` (Python-Modulname). Frappe Cloud / `bench` lesen den
> App-Namen aus `pyproject.toml` – der Repo-Name muss nicht übereinstimmen.

---

## Status: Testphase (Stand 21.09.2026)

Alle drei Carrier hängen in der aktuellen Testinstanz des Maintainers an
Test-/Sandbox-Zugängen (DHL Parcel DE Shipping Sandbox, DPD WebConnect Stage,
eine Deutsche-Post-Portokasse der „Entwickler"-Klasse mit fiktivem Guthaben) –
es sind nirgends echte Kundendaten oder echtes Geld im Spiel, Live-Tests gegen
alle drei APIs sind also gefahrlos möglich. Getestet wurde bisher per API mit
freistehenden, danach wieder gelöschten Test-Versandsendungen (kein
Kunde/Lieferschein nötig, keine Spuren im System). **Das sind die Testzugänge
des Maintainers zum Entwickeln/Testen dieser App** – jeder andere Nutzer trägt
in den jeweiligen Settings seine eigenen, echten Zugangsdaten ein (Sandbox oder
Produktiv, siehe „Konfiguration" unten).

✅ **Live gegen Sandbox/Testzugänge verifiziert**
- **DHL**: „Verbindung testen" (OAuth2), **Etikett erstellen** (echte Sendungsnummer,
  gültiges PDF-Label per API heruntergeladen und geprüft) und **Stornieren**
  (`DELETE /orders`, „1 von 1 Sendung erfolgreich storniert.") – alles Ende-zu-Ende erfolgreich
- **DPD**: SOAP-Login (`LoginService.getAuth`, `zeep`-Header-Matching funktioniert) und
  **`storeOrders`** liefern eine echte Sendungsnummer + Tracking-Link. Das Label-PDF fehlte
  in zwei aufeinanderfolgenden Läufen – zwei Ursachen gefunden und gefixt
  (`splitByParcel`, dann `output` ist eine Liste statt eines Einzelobjekts; Commits
  `b38fc55`/`b8aed2e`)
- `bench migrate`-Grundlagen: Custom Fields, Abrechnungsnummern-Tabelle, DocTypes korrekt angelegt
- **Deutsche Post / Internetmarke**: Auth (`POST /user`) und Marken-Erstellung
  (Vorschau + Produktiv, `POST /app/shoppingcart/pdf`) live verifiziert
- **Sicherheitsreview** (Rechteprüfungen, Race-Condition-Schutz bei `create_label()`,
  HTML-Escaping von Carrier-Antworten, SSRF-Schutz) umgesetzt und deployed – der dabei
  zunächst übersehene Absturz bei neuen/ungespeicherten Versandsendungen wurde gefunden
  und gefixt (Commit `6e0d9c8`), Fix vom User am Produktivsystem bestätigt
- **Manuelle Versandsendung**: Empfänger aus dem Kundenstamm (Kunde → Adresse) statt
  Handeingabe übernehmbar

🔧 **Zweite Review-Runde** (statisch geprüft, noch nicht durchgeklickt): Limit +
Carrier-Prüfung für die Wochenbuchung, Sperre gegen doppelte Sendungen je Lieferschein,
Schreibrechtsprüfung für die Settings-Aktionen, Base64-Etiketten raus aus dem
API-Protokoll, Storno-Status wird jetzt wirklich gespeichert (`db_set`),
umgebungs-/zugangsdatenabhängiger DHL-Token-Cache mit 401-Retry, WSDL-Cache für DPD,
deutlich mehr Unit-Tests und eine CI (Ruff + JSON-Prüfung). Details siehe
[„Sicherheit"](#sicherheit) und [„Qualitätssicherung"](#qualitätssicherung).

⚠️ **Noch nicht live getestet** (Code deployt/validiert, aber noch nicht durchgeklickt)
- DPD-Abholtag-Steuerung + „Für die ganze Woche buchen"
- DHL-Retoure (`services.dhlRetoure`, Rücksendeetikett)
- DHL Abholauftrag (Paket DE Abholen v3) – „Beliebige Adresse" und „Vereinbarter Abholort"
- Deutsche Post: Portokasse-Aufladung, DATEV-Journalbuchungen, Saldo-Abgleich, Anfangsguthaben buchen
- Mehrmarken-Auflösung (`Versandabsender`) mit mehr als einer Marke, automatischer Briefkopf
- Sendungsverfolgung: Hintergrund-Job, Statusabgleich, Benachrichtigungen, Arbeitsfläche

Noch gar nicht begonnen: **Drucker-pro-Dokumenttyp-Auswahl** (z. B. eigener Drucker für
Versandetiketten vs. Zollinhaltserklärung) inkl. eines lokalen Druck-Agenten/-Servers –
Konzept besprochen, Umsetzung wartet auf die Entscheidung, welches Gerät den Agenten hostet.

Siehe [„Testvorgehen"](#testvorgehen) unten für die geplante Reihenfolge.

---

## Was die App macht

| Objekt | Zweck |
| --- | --- |
| **DHL / DPD / Deutsche Post Settings** (je Single) | Zugangsdaten, Fallback-Absender, Voreinstellungen, „Verbindung testen" |
| **Versand Integration Settings** (Single) | Sendungsverfolgung: Job an/aus, Intervall, Abbruch nach Tagen, Benachrichtigung |
| **Versandabsender** | Marken-/Absenderprofil: Adresse, Retoure, Briefkopf, DHL-Abrechnungsnummern je Produkt |
| **Versandsendung** (submittable) | Sendung zu einem Lieferschein: Carrier, Absender, Empfänger, Maße, Services, Mehrcolli, Etikett-PDF, Sendungsnummer, **Tracking-Status + Verlauf**, API-Protokoll |
| **Versandsendung Paket** (Child) | Einzelne Colli bei Mehrpaketsendungen (DHL/DPD) |
| **DHL Abholauftrag** (+ Child *DHL Abholauftrag Sendung*) | Abholung bei DHL beauftragen/stornieren/Status abfragen – unabhängig von einzelnen Versandsendungen |
| **DHL Abholort** | Stammdaten „vereinbarter Abholort" (Sync via `GET /locations`) |
| Button **„Versandetikett erstellen"** im *Lieferschein* | Carrier wählen → Versandsendung anlegen, API rufen, PDF anhängen & öffnen |
| Custom Fields am *Lieferschein* | `Versandsendung`, `Sendungsnummer`, `Sendungsverfolgung` |

Ablauf: **Lieferschein buchen → „Versandetikett erstellen" → Carrier + Absender wählen** →
PDF öffnet sich, Sendungsnummer & Tracking-Link stehen am Lieferschein und an der
Versandsendung.

**Manuelle Versandsendung ohne Lieferschein:** `Kunde` ist nur wählbar, wenn kein
Lieferschein verknüpft ist (sonst kommt der Kunde von dort). Nach der Kundenwahl
wird – falls am Kunden ein `customer_primary_address` hinterlegt ist – automatisch
dessen `Kundenadresse` vorbelegt; das Feld selbst zeigt nur Adressen des gewählten
Kunden zur Auswahl (Standard-Frappe-Adresssuche). Beim Auswählen einer Adresse
werden die Empfänger-Felder (Name, Straße, PLZ, Ort, Land, E-Mail, Telefon) damit
überschrieben – spart bei wiederkehrenden Kunden das manuelle Abtippen.

Storno der Versandsendung:
* DHL – Sendung wird per `DELETE /orders` gelöscht.
* DPD – nicht nötig (nicht manifestierte Sendungen einfach nicht abschließen).
* Deutsche Post – Retoure (Erstattung) wird automatisch per `POST /app/retoure` beantragt,
  sofern im Produktiv-Modus eine echte Marke gekauft wurde.

---

## Sendungsverfolgung

Nach dem Etikett läuft der Status automatisch nach:

* **Versandsendung → Abschnitt „Sendungsverfolgung"**: Status
  (Angekündigt · Abgeholt · In Transport · In Zustellung · **Zugestellt** ·
  Zustellproblem · Retoure), Carrier-Statustext, „Zugestellt am" und ein
  Ereignis-Verlauf. Button **„Tracking aktualisieren"** für sofort.
* **Lieferschein**: Status + „Zugestellt am" gespiegelt, als Spalte/Filter in der Liste.
* **Hintergrund-Job** (`hourly_long`) aktualisiert alle offenen, gebuchten Sendungen;
  stoppt nach Zustellung/Retoure bzw. nach *X* Tagen (Standard 21).
* **Alte Sendungsnummern**: Carrier (DHL z. B. nach ~4 Wochen) liefern für abgelaufene
  Sendungsnummern irgendwann nur noch „Unbekannt"/404. Ein solches Ergebnis
  überschreibt **nie** einen bereits bekannten Status – sonst würden alte, längst
  zugestellte Sendungen wieder auf „offen" zurückfallen. Stattdessen wird der letzte
  bekannte Status eingefroren, `Carrier liefert keine Trackingdaten mehr` gesetzt und
  die automatische Verfolgung für diese Sendung beendet.
* **Arbeitsfläche „Versand"** mit Kennzahlen *Sendungen unterwegs* /
  *Zustellprobleme* und Schnellzugriffen.
* **Benachrichtigung** bei *Zustellproblem*/*Retoure* an alle Nutzer einer Rolle
  (Standard *Stock Manager*), optional zusätzlich per E-Mail.

Konfiguration: **Versand Integration Settings**. Quellen: DHL = „Parcel DE
Tracking"-API (nur API-Key), DPD = öffentlicher tracking.dpd.de-Endpunkt
(best effort). Deutsche Post: manche Produkte (Briefe/Warensendungen mit
„Basistracking") liefern eine Track-ID (`Voucher.trackId` aus der
Checkout-Antwort), die wir bereits in `tracking_number` übernehmen – eine
**automatische Statusabfrage dafür gibt es aber noch nicht** (keine
verifizierte API-Referenz für diese IDs). Der Hintergrund-Job fragt ohnehin
nur `carrier in [DHL, DPD]` ab; zusätzlich wird bei Deutsche-Post-Sendungen
„Automatisch weiter verfolgen" direkt beim Erstellen deaktiviert (statt es
für immer aktiv, aber wirkungslos stehen zu lassen) – über
`BaseCarrier.supports_tracking` (`False` bei `DeutschePostCarrier`). Ist eine
Track-ID vorhanden, steht das im Statustext, Status lässt sich vorerst nur
manuell bei der Post-/DHL-Sendungsverfolgung prüfen.

---

## Abholung (DPD/DHL) & DHL-Retoure

### DPD – Abholtag steuern

DPD hat keine eigene Abhol-API – der Abholtag wird direkt im `ShipmentService`-Aufruf
über `<shippingDate>` gesetzt (`carriers/dpd/pickup.py:resolve_shipping_date`). An der
Versandsendung (Carrier DPD) steht dazu das Feld **„Abholtag"**:

* *(leer)* – kein `shippingDate` gesetzt, DPD nimmt den nächsten Werktag.
* **Morgen** / **Übermorgen** – auf Sonntag automatisch auf Montag verschoben.
* **Wunschtag** – konkretes Datum im Feld „Abholtag (Datum)".

Button **„Für die ganze Woche buchen"** (nur DPD, gespeicherter Entwurf) erzeugt über
`versand_integration.api.create_week_shipments` fünf Kopien der aktuellen Versandsendung,
je eine pro Werktag der laufenden/nächsten Woche (`Wunschtag` + berechnetes Datum), und
bucht optional direkt das Etikett für jede. Schlägt ein einzelner Tag fehl, wird das
protokolliert, die übrigen Tage laufen trotzdem durch.

Der Endpunkt ist auf **maximal 10 Tage pro Aufruf** begrenzt und lehnt Sendungen ab,
deren Carrier nicht DPD ist (`api.MAX_WEEK_SHIPMENTS`) – jeder Tag löst einen echten,
kostenpflichtigen Versandauftrag aus, und whitelisted Endpunkte sind auch ohne den
Button direkt aufrufbar.

### DHL – Retoure

Checkbox **„DHL-Retoure"** an der Versandsendung (nur DHL) fügt dem `/orders`-Aufruf den
Service `dhlRetoure` hinzu; DHL liefert dann neben dem normalen Label ein zweites
Retourenlabel zurück, das an `return_label_file` abgelegt wird (Button „Retourenlabel
öffnen"). Die Abrechnungsnummer fürs Retourenverfahren (Verfahren 08) kommt – wie bei
den anderen DHL-Produkten – über die Absender-Auflösungskette: `Versandabsender`-Override
→ `DHL Settings.billing_number_return` als Fallback.

### DHL – Abholauftrag

Eigenständiges DocType **DHL Abholauftrag** (Paket DE Abholen v3, gleicher OAuth2-Client
wie die Shipping-API) für die Beauftragung einer Abholung, unabhängig von einzelnen
Versandsendungen:

* **Abholart „Beliebige Adresse"** – Adresse frei eintragen (oder aus dem
  `Versandabsender` übernehmen); DHL kann dafür laut Spezifikation auch dann Kosten
  berechnen, wenn die Abholung nicht klappt.
* **Abholart „Vereinbarter Abholort"** – Auswahl aus **DHL Abholort** (Stammdaten via
  `GET /locations`, Button „Abholorte aktualisieren" in den **DHL Settings**).
* Sendungen (Child-Tabelle) mit optionaler Größe (S/M/L) und Kundenreferenz je Colli.
* Buttons **„Abholung beauftragen"** (`POST /orders`), **„Status abfragen"**
  (`GET /orders`), **„Stornieren"** (`DELETE /orders`) – API-Antworten landen im
  Abschnitt „API-Protokoll" (nur Administrator/Stock Manager sichtbar, wie beim
  API-Protokoll der Versandsendung).

Noch nicht live getestet (Feature ist neu bei DHL im Developer-Portal freigeschaltet
worden) – kann aber gefahrlos gegen die DHL-Sandbox durchgespielt werden, da dort
keine echten Daten/Kosten anfallen.

---

## Mehrere Marken / Absender (`Versandabsender`)

Eine ERPNext-Company, mehrere Marken (z. B. *FranceTec*, *Schmelzkammer*,
*kfz-isolierung.de*)? Pro Marke ein **Versandabsender**-Datensatz:

* Absender- und Retourenadresse, E-Mail/Telefon
* **Briefkopf** (Letter Head) → landet automatisch auf Auftrag/Lieferschein/Rechnung,
  solange dort noch keiner gesetzt ist (unterschiedliche Logos je Marke)
* DHL/DPD-Overrides **nur falls nötig** – siehe Abrechnungsnummern unten

### DHL-Abrechnungsnummern

Gleiche EKP, je Produkt eine eigene 14-stellige Nummer (Stelle 11–12 = Produktnummer):
in den **DHL Settings → „Abrechnungsnummern je Produkt"** einmal global eintragen.
Nur wenn eine Marke einen komplett eigenen DHL-Vertrag hat, im jeweiligen
Versandabsender die abweichenden Nummern als **Override** setzen. Reihenfolge:
Versandabsender-Override → DHL-Settings-Tabelle → einfaches Fallback-Feld → (Sandbox) Testnummer.

**Zuordnung** je Lieferschein (Feld *Versandabsender / Marke*):
Kunde → Auftrag → Lieferschein (wird durchgereicht), sonst der als *Standard*
markierte Versandabsender, sonst die Absenderfelder im Carrier-Settings-Doctype.
Beim „Versandetikett erstellen" lässt sich der Absender im Dialog noch überschreiben.

Logo-Wechsel auf Dokumenten = **Letter Head** je Marke anlegen und im Versandabsender
verknüpfen. Kein Company-Wechsel nötig.

---

## Streckengeschäft (Lieferant verschickt)

Für Ware, die ein Lieferant direkt an den Kunden schickt. Einstellungen unter **Versand Integration Settings → Streckengeschäft**: E-Mail des Lieferanten, Absender und Carrier für das eigene Etikett, Druckformat des Lieferscheins.

Am gebuchten Lieferschein: **Versand → An Lieferant zum Versand senden**. Die E-Mail an den Lieferanten enthält den Lieferschein als PDF. Mit dem Häkchen **Eigenes Versandetikett** wird vorher eine Versandsendung mit dem eingestellten Carrier und Absender erstellt und das Etikett mitgeschickt. Bei Lieferung ins Ausland ist das Häkchen vorbelegt, weil der eigene Tarif dort meist günstiger ist. Der Versand wird als Kommentar am Lieferschein vermerkt.

Ist der Shop-Auftrag noch nicht bezahlt (`shopware_payment_status` ≠ `Paid`), bricht das Senden ab, außer das Häkchen **Auch senden, wenn … noch nicht bezahlt** ist gesetzt.

**Automatisch weiterleiten:** Mit **Bezahlte Shop-Aufträge automatisch weiterleiten** und einem **Lieferanten** bucht ein Job alle 15 Minuten den Lieferschein und schickt die E-Mail. Voraussetzung: Shop-Auftrag bezahlt, Lieferung nach Deutschland, kein Kundenkommentar, nur Ware dieses Lieferanten. Alles andere meldet der Job einmal (Glocke und Kommentar am Auftrag) und lässt es liegen. Standard: aus.

**Dropshipper auf Knopfdruck** (Tabelle in den Settings, je Lieferant E-Mail, Etikett-Vorschlag, Telegram-Chat):

1. Am Auftrag **Dropshipper verschickt**: bucht einen Lieferschein nur mit den Artikeln dieses Lieferanten aus dem Dropshipping-Lager. Der Rest bleibt offen.
2. Am Lieferschein **Versandetikett erstellen**: Carrier und Produkt sind vorbelegt, gedruckt wird nicht.
3. **An … senden**: Lieferschein und Etikett per E-Mail, mit Chat-ID und Bot-Token zusätzlich als zwei PDF-Dateien an Telegram.

Die Artikel brauchen »Negativen Bestand zulassen«, weil das Dropshipping-Lager keinen Bestand führt.

**Lieferantenseite** `/lieferant` (mit Anmeldung): Bestand und EK der eigenen Artikel, fehlendes Gewicht und fehlende Maße nachtragen (gilt sofort, vorhandene Werte bleiben), neuen EK oder neuen Artikel mit Fotos einreichen, Lieferschein und Etikett der eigenen Sendungen laden, Monatsübersicht der verkauften Artikel zum EK drucken und die Abrechnung hochladen, fehlende Funktion melden. Zugang: Website-Benutzer anlegen und am Lieferanten unter *Portal Users* eintragen. Einreichungen landen als **Lieferantenmeldung** und gelten erst nach **Übernehmen**. Für ein eigenes Druckprogramm gibt es mit dem API-Schlüssel dieses Benutzers `GET /api/method/versand_integration.lieferant.get_shipments` und `…lieferant.download?delivery_note=…&was=lieferschein|etikett`.

Über den Link in der Mail trägt der Lieferant die Sendungsnummer ein und lädt dort auch seine Rechnung hoch (PDF oder XML, hängt am Lieferschein).

Hat der Kunde der Weitergabe von E-Mail und Telefon widersprochen (`ecommerce_carrier_data_optout` am Lieferschein, gesetzt von ecommerce_integrations), lässt die Versandsendung beides weg.

## Installation

### Frappe Cloud (Private App)

Siehe [DEPLOYMENT.md](DEPLOYMENT.md).

### Self-hosted Bench

```bash
cd ~/frappe-bench
bench get-app versand_integration https://github.com/DrdotHouse2106/ERPNext-Versand.git
bench --site <site> install-app versand_integration
bench --site <site> migrate
bench build --app versand_integration
```

---

## Konfiguration

1. **Desk → „DHL Settings"** öffnen.
2. `Umgebung` = *Sandbox* zum Testen.
3. `Authentifizierung`:
   * **OAuth2** (empfohlen, wie die offizielle DHL-Onboarding-Collection) –
     *API Key* + *API Secret* + GKP-Login. Token wird gecacht.
     Sandbox-Login, wenn leer: `user-valid` / `SandboxPasswort2023!`.
   * **Basic** – *API Key* (als Header) + GKP-Login.
     Sandbox-Login, wenn leer: `sandy_sandbox` / `pass`.
4. `API Key` / `API Secret` aus dem [DHL Developer Portal](https://developer.dhl.com/).
5. **Absender / Retourenadresse** als Fallback ausfüllen – oder besser gleich
   **`Versandabsender`**-Datensätze anlegen (siehe oben) und die Abrechnungsnummern
   dort je Produkt pflegen.
6. In der Sandbox werden je Produkt die offiziellen Test-Abrechnungsnummern
   verwendet, wenn keine hinterlegt ist.
7. **„Verbindung testen"** klicken → macht einen `validate=true`-Aufruf.
8. Für **DHL Abholauftrag** (Pickup-API) muss im DHL Developer Portal zusätzlich
   zur Shipping-API einmalig die API **„Paket DE Abholen"** zur App hinzugefügt
   werden – sonst antwortet `POST /orders` der Pickup-API mit einem
   Berechtigungsfehler, obwohl dieselben API Key/Secret wie beim Versand
   funktionieren.

### Testzugangsdaten schnell laden (nur self-hosted)

Format siehe [dhl_credentials.example.json](dhl_credentials.example.json). Lege eine
lokale, **nicht** versionierte `.secrets/dhl_credentials.json` an (alles unter
`.secrets/` ist gitignored) und lade sie:

```bash
./scripts/load_test_credentials.sh <site-name>
# bzw.
bench --site <site> execute versand_integration.utils.credentials.load_from_file
```

---

## Testvorgehen

Reihenfolge für den ersten echten Testlauf – jeder Schritt baut auf dem vorherigen auf,
bei einem Fehler dort weitermachen, wo er auftrat:

1. **Deploy** (Frappe Cloud oder self-hosted) + `bench migrate`. Prüfen: Desk-Suche
   findet `DHL Settings`, `DPD Settings`, `Deutsche Post Settings`,
   `Versand Integration Settings`, `Versandabsender`, `Versandsendung`; Arbeitsfläche
   „Versand" erscheint in der Seitenleiste.
2. **DHL Settings** ausfüllen (Sandbox) → **„Verbindung testen"**. Das ist der erste
   echte API-Aufruf – zeigt sofort, ob Auth/Abrechnungsnummer/Absenderadresse stimmen.
3. **DPD Settings** ausfüllen (Sandbox-Login liegt bereit) → **„Verbindung testen"**.
   Größtes Risiko im Projekt (SOAP/`zeep`) – wenn das durchläuft, ist der Rest meist Formsache.
4. Einen **Versandabsender** anlegen (Testadresse + DHL-Sandbox-Abrechnungsnummer).
5. Einen **Lieferschein** buchen → **Versand → Versandetikett erstellen** → **DHL** wählen.
   PDF sollte sich öffnen, Status auf „Etikett erstellt" stehen.
6. Dieselbe Sendung/einen zweiten Lieferschein mit **DPD** wiederholen.
7. Auf der Versandsendung **„Tracking aktualisieren"** klicken. Sandbox-Sendungsnummern
   liefern meist „Unbekannt" – das ist ok, es geht darum, dass der Aufruf **fehlerfrei**
   durchläuft.
8. Eine Versandsendung **stornieren** → prüfen, dass sie beim Carrier storniert wird
   und der Lieferschein-Verweis sich löscht.
9. Zweiten `Versandabsender` mit anderer Adresse/anderem Letter Head anlegen, einem
   Test-Kunden zuweisen, Lieferschein daraus buchen → prüfen, dass der richtige Absender
   und Briefkopf gezogen werden.
10. Job manuell antriggern statt eine Stunde zu warten:
    `bench --site <site> execute versand_integration.tracking.poll_open_shipments`
11. **Deutsche Post**: erst „Verbindung testen" (Token-Austausch + Portokasse-Guthaben),
    dann in den Settings „Katalog aktualisieren" (befüllt Produkte/Seitenformate/
    Motive, siehe unten), dann eine Versandsendung im Modus **Vorschau** anlegen
    (kostenlos) und erst danach, mit automatisch/bewusst gesetztem
    Frankierbetrag, im Modus **Produktiv** (siehe oben).
12. **Neue Features (alle gefahrlos gegen Sandbox/Testzugänge, noch nicht durchgeklickt):**
    DPD-Versandsendung mit Abholtag „Morgen"/„Wunschtag" erstellen und prüfen, dass
    `shippingDate` beim Carrier ankommt; „Für die ganze Woche buchen" testen (5 Kopien
    erwartet); an einer DHL-Versandsendung „DHL-Retoure" ankreuzen und prüfen, dass ein
    zweites Label unter „Retourenlabel öffnen" landet; einen **DHL Abholauftrag** anlegen
    (beide Abholarten) und „Abholung beauftragen" → „Status abfragen" → „Stornieren"
    durchspielen; in **Deutsche Post Settings** „Portokasse aufladen" und (bei aktivierten
    Journalbuchungen) „Saldo abgleichen" testen.

**Wenn etwas fehlschlägt:** Fehlermeldung/Traceback (Desk → *Error Log*, oder die
Meldung aus dem `frappe.throw`) hierher kopieren – das genügt meist, um den Fehler
gezielt zu beheben. Ich habe hier keinen Zugriff auf eure ERPNext-Instanz, kann die
Aufrufe also nicht selbst auslösen.

---

## DHL-Sandbox – wichtige Werte

| | Wert |
| --- | --- |
| Basis-URL | `https://api-sandbox.dhl.com/parcel/de/shipping/v2` |
| Token-URL (OAuth2) | `https://api-sandbox.dhl.com/parcel/de/account/auth/ropc/v1/token` |
| OAuth2-Testlogin | `user-valid` / `SandboxPasswort2023!` (+ dein API Key/Secret als client_id/secret) |
| Basic-Auth-Testlogin | `sandy_sandbox` / `pass` (+ API Key als `dhl-api-key`-Header) |
| Abrechnungsnr. `V01PAK` | `33333333330102` (mit Services), `…0101` (ohne) |
| Profil | `STANDARD_GRUPPENPROFIL` |
| Druckformat | `910-300-700` (A4) |
| Pickup-API Basis-URL (Sandbox) | `https://api-sandbox.dhl.com/parcel/de/transportation/pickup/v3` |
| Pickup-API Basis-URL (Produktiv) | `https://api-eu.dhl.com/parcel/de/transportation/pickup/v3` |

Leere Felder für GKP-Benutzer/Passwort und Abrechnungsnummer werden in der
Sandbox automatisch mit den obigen Testwerten belegt (je nach `auth_method`).
Die Pickup-API (`DHL Abholauftrag`, siehe oben) nutzt denselben OAuth2-Token
wie die Shipping-API – kein separater Login/Key nötig, nur die Basis-URL
unterscheidet sich.

In den Auswahlfeldern stehen lesbare Namen; die App übersetzt sie in die
DHL-Codes: DHL Paket (national) = `V01PAK`, DHL Paket International = `V53WPAK`,
DHL Europaket = `V54EPAK`, DHL Kleinpaket = `V62KP`, Warenpost = `V62WP`,
Warenpost International = `V66WPI`. Jedes Produkt braucht eine dazu passende
Abrechnungsnummer (Stelle 11–12 = Produktnummer).

**Zusatzleistungen (VAS):** je Sendung ankreuzbar – u. a. **Premium**
(bevorzugte Behandlung) und **GoGreen Plus** (klimafreundlich, nur wenn explizit
gesetzt). Einzige Automatik: DHL Settings → „Premium bei Sendungen in EU-Länder"
setzt bei internationalen Produkten automatisch Premium, **wenn das Empfängerland
in der EU liegt** – außerhalb der EU nicht (dort ist ggf. Economy günstiger).

> Herstellerdoku (DHL-OpenAPI-Spec, DPD-WSDL/PDFs, Internetmarke-WSDL) wird lokal
> unter `Info DHL Paket/`, `Info DPD/`, `Infos Porto/` gehalten – gitignored.

---

## DPD (Stage)

| | Wert |
| --- | --- |
| Login-WSDL | `https://public-ws-stage.dpd.com/services/LoginService/V2_0/?wsdl` |
| Shipment-WSDL | `https://public-ws-stage.dpd.com/services/ShipmentService/V4_5/?wsdl` |
| Testzugang | DELIS-ID `sandboxdpd`; das Passwort steht **nicht** im Repo – es kommt von DPD und gehört in `.secrets/dpd_credentials.json` (siehe „Testzugangsdaten schnell laden") bzw. direkt in die DPD Settings |
| `sendingDepot` | kommt aus `getAuth` (nicht selbst setzen) |
| Gewicht | Gramm auf 10 g gerundet (`300` = 3 kg) – die App rechnet aus kg um |

Produkte: `CL` (Classic), `E12/E18/E830` (Express), `IE2` (Int. Express),
`PSD`/`CL2SHOP`/`SHOP2SHOP` (Shop), `MAIL`.

## Deutsche Post / Internetmarke — REST

Läuft **nicht mehr** über die alte SOAP-Schnittstelle (OneClickForApp/1C4A) mit
separatem Partnervertrag. Stattdessen: **dieselbe DHL-Developer-Portal-App** wie
für DHL Parcel Shipping/Tracking – dort einfach zusätzlich die API
**„Post DE Internetmarke"** hinzufügen. Kein Partnervertrag nötig. Implementiert
gegen die offizielle OpenAPI-Spec ("Deutsche Post INTERNETMARKE API", Division
Post & Parcel Germany, v1.30).

**Auth** (`POST {Basis-URL}/user`, `application/x-www-form-urlencoded`,
Basis-URL `https://api-eu.dhl.com/post/de/shipping/im/v1` = Produktions-Server):

```
grant_type=client_credentials
client_id=<Client ID / Consumer Key der Developer-Portal-App>
client_secret=<Client Secret / Consumer Secret der Developer-Portal-App>
username=<Portokasse-E-Mail>
password=<Portokasse-Passwort>   # max. 22 Zeichen
```

→ Bearer-Token, weitere Aufrufe mit `Authorization: Bearer <token>`. Client
ID/Secret sind i. d. R. dieselben Werte wie `DHL Settings → API Key/Secret`
(eine gemeinsame Developer-Portal-App für alle DHL-/Post-APIs). **Live
bestätigt** (Bearer-Token via „Verbindung testen" erhalten).

**Stolperstein beim ersten Tokenabruf:** HTTP 401 kann mehrere Ursachen haben –
App in der Portokasse noch nicht freigegeben (auf portokasse.deutschepost.de →
*Meine Daten → Geschäftsanwendungen* die Anfrage einmalig freigeben), falsche
Client ID/Secret, oder fehlendes `client_secret` im Request. Die Fehlermeldung
zeigt den Rohtext der DHL-Antwort mit an.

**Marken-Erstellung** (`POST /app/shoppingcart/pdf`, `mapper.py` baut die
Bodies aus Versandsendung + Settings + Versandabsender):

| Settings-Modus | Query-Param | Body-Typ | Kosten |
| --- | --- | --- | --- |
| Vorschau (kostenlos) | `?validate=true` | `AppShoppingCartPreviewPDFRequest` (nur Produktcode/Layout/Seitenformat, keine Adressen) | keine |
| Produktiv | `?directCheckout=true` | `AppShoppingCartPDFRequest` (eine `AppShoppingCartPDFPosition`, bei Layout `ADDRESS_ZONE` inkl. Absender-/Empfängeradresse) | Portokasse wird um `total` (Cent) belastet |

**Katalog statt roher IDs:** Ein Button „Katalog aktualisieren" in den
Deutsche Post Settings ruft `GET /app/catalog` einmal ab (`catalog_sync.py`)
und spiegelt das Ergebnis in drei eigene Doctypes, jeweils mit **Deaktiviert**-
Schalter zum Kuratieren – Versandsendung/Settings verlinken nur noch darauf,
nie mehr rohe Codes/IDs von Hand:

| Doctype | Quelle | Inhalt |
| --- | --- | --- |
| `Deutsche Post Produkt` | `contractProducts.products` | tatsächlich über dein Konto bestellbare Produkte (Code + zuletzt bekannter Preis). Die API liefert keinen Namen dazu – Vorbelegung aus `constants.COMMON_PRODUCTS`, frei umbenennbar. Nur was hier aktiv ist, steht an der Versandsendung zur Auswahl. **Live beobachtet:** manche Konten (z. B. frische/Eval-Portokassen) liefern hier gar keine `contractProducts` – dann wird stattdessen mit allen 49 Produkten der offiziellen Preisliste (PPL, Stand 2026-05-13, vom User bereitgestellt) vorbefüllt, **inklusive echter Preise** (`constants.COMMON_PRODUCTS`: Code -> Name + Cent). Zwei Kilotarif-International-Produkte, die laut PPL einen gesonderten Vertrag brauchen, sind bewusst ausgelassen. |
| `Deutsche Post Seitenformat` | `pageFormats` | Druck-/Etikettenformate. Beim ersten Import werden `REGULARPAGE`/`ENVELOPE` (A4/Umschlag) automatisch deaktiviert, `LABELPRINTER`/`LABELPAGE` (Etikettenformate wie bei DHL/DPD, z. B. DIN A6) bleiben aktiv. |
| `Deutsche Post Motiv` | `publicGallery.items[].images[]` | die **Motiv-ID** – das rein dekorative Bild neben der Frankierung (Jahreszeiten-/Anlass-/Firmenmotive o. Ä.), hat keinen Einfluss auf Preis oder Produkt, komplett optional. Die OpenAPI-Spec nennt das Feld fälschlich `publicCatalog` – live verifiziert heißt der Schlüssel `publicGallery` (Doku-Fehler bei DHL, `catalog_sync.py` akzeptiert beide Namen). |

`Versandsendung.dp_product_code`/`dp_page_format_id` und die Settings-
Fallbacks `default_product_code`/`default_page_format_id`/`image_id`/
`preview_image_id` sind Link-Felder auf diese drei Doctypes (gefiltert auf
nicht-deaktivierte Einträge). Wiederholtes „Katalog aktualisieren" holt
aktuelle Preise/Formate nach, ohne eigene Umbenennungen oder den
Deaktiviert-Schalter zu überschreiben.

**Frankierbetrag (`total`):** Wird automatisch ermittelt – Priorität:
1. `Versandsendung.dp_franking_cent` (expliziter Override), 2. Live-Preis aus
`GET /app/catalog` (`contractProducts`) für den gewählten Produktcode,
3. `Deutsche Post Settings.default_franking_cent` als Fallback. **Kein
geratener Wert**: liefert keine der drei Quellen einen Betrag, wirft
`create_label` einen klaren Fehler statt eine falsche Belastung zu riskieren.

Die Antwort (`link` zur PDF-Marke, `shoppingCart` mit `shopOrderId`/
`voucherId`) wird als PDF heruntergeladen und an die Versandsendung
angehängt; `shopOrderId`/`voucherId` bleiben im Feld `api_response` erhalten.

**Storno/Retoure:** Beim Abbrechen einer submitted Versandsendung
(`on_cancel`) wird – falls `api_response` eine `shopOrderId` + Voucher
enthält (Produktiv-Modus) – automatisch `POST /app/retoure` aufgerufen, um
die Erstattung der nicht genutzten Marke zu beantragen. Im Vorschau-Modus
gibt's nichts zu erstatten (keine echte Marke gekauft), das wird erkannt
und übersprungen.

✅ Marken-Erstellung live bestätigt (Vorschau + Produktiv). Adressen:
`postalCode` muss exakt 5-stellig sein (nur deutsche PLZ, wirft sonst einen
klaren Fehler statt einen ungültigen Request zu schicken).

### Portokasse aufladen

Button **„Portokasse aufladen"** in den Settings (`PUT /app/wallet?amount=
<eurocent>`) – belastet **echtes Geld** über das in der Portokasse
hinterlegte Zahlungsmittel (i. d. R. SEPA-Lastschrift, wird nicht hier,
sondern in der Portokasse selbst festgelegt). Betrag wird im Dialog in Euro
eingegeben, in Cent umgerechnet und vor dem Absenden per `frappe.confirm`
noch einmal bestätigt. Antwort: `shopOrderId` + neues `walletBalance`.

### Automatische Journalbuchungen (DATEV)

Optional (`Journalbuchungen automatisch anlegen`, Checkbox in den Settings,
Standard aus): bei jedem erfolgreichen **Produktiv**-Markenkauf und jeder
Portokasse-Aufladung wird eine gebuchte ERPNext-`Journal Entry` angelegt –
kein eigenes DATEV-Format, die bereits installierte DATEV-Exportapp
(`erpnext_datev`) kann normale Journalbuchungen regulär exportieren.

| Vorgang | Soll | Haben |
| --- | --- | --- |
| Markenkauf | Standardgegenkonto Porto | Buchungskonto (Portokasse) |
| Aufladung | Buchungskonto (Portokasse) | Standardaufladekonto |
| Anfangsguthaben (einmalig) | Buchungskonto (Portokasse) | Standardaufladekonto |

Konfiguriert über `Deutsche Post Settings`: `Company`, `Buchungskonto`
(bildet den Portokasse-Saldo ab), `Standardgegenkonto Porto`,
`Standardaufladekonto` – alle als `Account`-Link-Felder. **Wichtig:** setzt
voraus, dass die Portokasse **ausschließlich über diese App** genutzt wird;
manuelle Aufladungen/Käufe direkt in der Portokasse-Weboberfläche werden
nicht erkannt und verfälschen den Buchungskonto-Saldo. Schlägt eine
Journalbuchung fehl (fehlende Konfiguration o. Ä.), wird die eigentliche
Transaktion (Markenkauf/Aufladung) **trotzdem nicht rückgängig gemacht** –
das Geld ist zu dem Zeitpunkt bereits geflossen, es gibt nur eine Warnung
(Desk-Meldung + Error Log) statt eines harten Fehlers.

**Anfangsguthaben:** Wer die Portokasse schon vor der Aktivierung der
Journalbuchungen genutzt hat, trägt den vorhandenen Betrag unter
„Anfangsguthaben Portokasse (Cent)" ein und klickt „Anfangsbestand buchen"
(nur einmal möglich, danach `datev_opening_balance_booked` gesetzt) – sonst
zeigt „Saldo abgleichen" dauerhaft eine Differenz in Höhe dieses
Altguthabens.

Button **„Saldo abgleichen"** (nur sichtbar wenn aktiviert) vergleicht das
echte Live-Guthaben aus der API mit dem Saldo des Buchungskontos in ERPNext
(`erpnext.accounts.utils.get_balance_on`) und zeigt die Differenz an – so
lässt sich erkennen, ob die "ausschließlich über die App"-Voraussetzung
verletzt wurde oder eine Buchung fehlgeschlagen ist.

Referenzmaterial (Spec-YAML, alte SOAP-Doku) liegt lokal in `Infos Porto/`
(gitignored).

---

## Architektur

```
versand_integration/
├── carriers/
│   ├── base.py          # BaseCarrier, LabelResult, LabelPackage (normalisiert)
│   ├── registry.py      # Carrier-Name -> Klasse
│   ├── exceptions.py    # CarrierError / CarrierConfigError / CarrierAPIError
│   ├── dhl/             # Parcel DE Shipping v2 (REST): constants, client, mapper, carrier
│   │                    # + pickup_mapper.py (Paket DE Abholen v3 Payload-Bau)
│   ├── dpd/             # DE WebConnect (SOAP via zeep): constants, client, mapper, carrier
│   │                    # + pickup.py (Abholtag-Auflösung: Morgen/Übermorgen/Wunschtag/Werktage)
│   └── deutsche_post/   # Internetmarke REST (Developer Portal): constants, client, mapper, carrier – Auth + Marken-Erstellung
│   │                    # + accounting.py (DATEV-Journalbuchungen Kauf/Aufladung/Anfangsguthaben)
│   └── */tracking.py    # Sendungsverfolgung je Carrier -> TrackingResult
├── absender.py          # Versandabsender/Marke -> ResolvedAbsender (Adresse, DHL-Abr.-Nr., Retourenadresse)
├── tracking.py          # scheduler_events.hourly_long: poll_open_shipments()
├── api.py               # whitelisted: create_shipment_from_delivery_note(carrier, versandabsender),
│                         # create_week_shipments(source, count) – DPD-Wochenbuchung, max. 10 Tage
├── setup/install.py     # Custom Fields (Versandabsender, Tracking-Status), Settings-Singletons
├── setup/letter_head.py # Briefkopf aus Versandabsender auf SO/DN/SI
├── utils/credentials.py # .secrets/*.json -> Settings (nur self-hosted, zum Testen)
└── versand_integration/…            # Settings (DHL/DPD/DP + Versand Integration Settings),
                                     # Versandabsender, Versandsendung(+Paket, +Tracking Event),
                                     # DHL Abholauftrag(+Sendung)/DHL Abholort,
                                     # Workspace „Versand" + Number Cards

.github/workflows/ci.yml             # Ruff + Syntax + DocType-JSON-Prüfung (ohne Bench)
```

Ein neuer Carrier = neuer Ordner `carriers/<name>/` mit einer `BaseCarrier`-Klasse,
die `LabelResult` zurückgibt, plus Eintrag in `registry.py` und ein Settings-Doctype.

---

## Sicherheit

* Zugangsdaten liegen als `Password`-Felder verschlüsselt in der DB.
* `.secrets/` ist per `.gitignore` ausgeschlossen – **niemals** echte Keys committen.
* Alle API-Aufrufe laufen server-seitig; die whitelisted-Methoden prüfen
  Lese-/Schreibrechte auf `Delivery Note`/`Versandsendung`, bevor ein
  Carrier-Auftrag (Etikettenkauf) ausgelöst wird. Auch die Settings-Aktionen
  („Verbindung testen", „Katalog aktualisieren", „Abholorte laden",
  „Saldo abgleichen") verlangen **Schreibrecht** auf den jeweiligen Settings –
  sie lösen echte API-Aufrufe mit den hinterlegten Zugangsdaten aus bzw. legen
  Stammdaten an, ein Leserecht (das eine whitelisted Dokumentmethode von sich
  aus mitbringt) reicht dafür nicht.
* `create_label()` sperrt die Sendungszeile (`for_update`) und prüft den
  Status frisch aus der DB, um doppelte Carrier-Aufträge durch parallele
  Aufrufe (Doppelklick, zwei Tabs) zu verhindern. Derselbe Schutz greift eine
  Ebene höher: `create_shipment_from_delivery_note()` sperrt zuerst den
  Lieferschein und sucht **danach** nach einer vorhandenen Versandsendung –
  sonst legen zwei parallele Klicks zwei Sendungen an und kaufen zwei Etiketten.
* `create_week_shipments()` ist auf 10 Tage je Aufruf begrenzt und nur für
  DPD-Sendungen zulässig – jeder Tag ist ein echter, kostenpflichtiger Auftrag.
* Text aus Carrier-Antworten (Fehlermeldungen, Tracking-Status, Sendungsnummern)
  wird vor der Anzeige in Dialogen/Benachrichtigungen escaped
  (`frappe.utils.escape_html`), serverseitig wie im Client-Script.
* Die frei editierbare `api_base_url` (Deutsche Post Settings) ist auf
  `https://*.dhl.com` beschränkt, damit Client Secret/Portokasse-Passwort
  nicht versehentlich an einen fremden Host geschickt werden; Marken-PDF-
  Downloads sind auf `https://*.deutschepost.de` mit Größenlimit begrenzt.
  Sendungsnummern werden URL-kodiert, bevor sie in einen Tracking-Pfad gehen.
* Der DHL-OAuth-Token-Cache hängt an Umgebung **und** Zugangsdaten (gehashter
  Schlüssel). Ein Wechsel Sandbox ↔ Produktion oder eine Key-Rotation wirkt
  damit sofort, statt bis zu einer Stunde lang ein altes Token weiterzuschicken;
  auf ein HTTP 401 hin wird das Token einmal verworfen und neu geholt.
* `Versandsendung.api_request`/`api_response` (enthalten Empfängeradressen
  im Klartext) sind `permlevel: 1` – nur System-/Stock Manager sehen sie.
  Die Base64-Etiketten aus der DHL-Antwort werden vor dem Speichern entfernt
  (sie hängen bereits als privates `File` am Dokument), und beide Felder sind
  auf 100 000 Zeichen begrenzt.
* Ein **deaktivierter** `Versandabsender` wird auch dann abgelehnt, wenn er
  direkt an der Sendung hinterlegt ist (z. B. vom Kunden geerbt) – sonst würde
  still mit einer stillgelegten Marke etikettiert.
* **Rollenmodell (bewusst so belassen, bitte selbst bewerten):** die Rolle
  `Stock User` darf Versandsendungen anlegen, buchen und Etiketten
  erstellen – im Produktiv-Modus von Deutsche Post also auch echte
  Portokasse-Beträge auslösen. Wer das enger fassen will, entzieht der
  Rolle in den DocType-Berechtigungen von `Versandsendung` `create`/
  `write`/`submit` und vergibt stattdessen eine eigene Rolle (z. B.
  „Versand Manager").

## Qualitätssicherung

Ohne Bench (reine Code-Prüfung, läuft auch in der CI –
`.github/workflows/ci.yml` bei jedem Push/PR auf `main`):

```bash
ruff check versand_integration          # Konfiguration in pyproject.toml
python -m compileall -q versand_integration
```

Dazu prüft die CI jedes DocType-JSON auf Gültigkeit und darauf, dass
`field_order` und `fields` deckungsgleich sind – der häufigste Fehler beim
Bearbeiten der JSONs von Hand, der sonst erst bei `bench migrate` auffällt.

Die Unit-Tests brauchen eine Frappe-Site und laufen deshalb auf der Bench:

```bash
bench --site <site> run-tests --app versand_integration
bench --site <site> run-tests --app versand_integration \
  --module versand_integration.versand_integration.doctype.versandsendung.test_versandsendung
```

Abgedeckt sind die Teile, die man ohne Carrier-Zugang prüfen kann: Straßen-/
Länder-/Produkt-Auflösung, Gewichtslogik, der gebaute DHL-Payload (inkl.
Mehrcolli, unvollständiger Absender, Retoure ohne Abrechnungsnummer), die
Tracking-Statuslogik (darunter die Regel, dass „Unbekannt" einen bekannten
Status nie überschreibt) und die DPD-Abholtag-Berechnung. Ein Test vergleicht
außerdem die `tracking_status`-Auswahlwerte im DocType mit den Konstanten in
`carriers/base.py` – laufen die auseinander, scheitert sonst erst zur Laufzeit
ein `save()`.

## Unterstützung

Wenn dir dieses Plugin Arbeit erspart: Ich freue mich über eine freiwillige
Spende via [PayPal.me/DrdotHouse](https://paypal.me/DrdotHouse) – keine
Verpflichtung, kein Support-Anspruch, einfach eine nette Geste.

### Für Unternehmen: Unterstützung für die Weiterentwicklung

Ihr setzt das Projekt im Betrieb ein und möchtet die Weiterentwicklung unterstützen? Gern auch
**mit Rechnung** – einmalig oder **monatlich**. Auf Wunsch nenne ich euch hier unter
„Unterstützer“ mit Firmenname und Link.

Bitte beachtet: Ich bin kein Profi-Entwickler, das Projekt ist mein Hobby. Eine Unterstützung
ist deshalb kein Supportvertrag – Support, Reaktionszeiten oder Gewährleistung kann ich nicht
anbieten. Wünsche und Verbesserungsvorschläge nehme ich aber gerne mit auf.

Kontakt: [info@francetec.de](mailto:info@francetec.de)

#### Unterstützer

*Noch keine – über euren Namen hier würde ich mich freuen.*

## Lizenz

MIT
