# Olivias Reading Journal

Persönliches Reading Journal mit Buchsuche, Metadatenimport, Merkliste,
Lesefortschritt und Jahresstatistik. Das freigegebene Regal enthält
abgeschlossene Bücher und zeigt für Gäste nur Titel, Autor, Cover und
Klappentext. Olivias Reading Journal startet mit einer eigenen, leeren Bibliothek.

## 1. Lokal unter Windows ausprobieren

Python 3.11 oder neuer installieren und `Start-Olivias-Reading-Journal.cmd` im entpackten
Projektordner doppelklicken. Anschließend http://127.0.0.1:5001 öffnen.
Der lokale Start bindet den Server an die Loopback-Adresse. Die Daten liegen in `instance/rosenlog.sqlite3`.

Die Buchsuche fragt Google Books ab und kann auf Open Library ausweichen.
Bei Bedarf kann ein Google-Books-API-Schlüssel in der lokalen `.env`
oder später als Umgebungsvariable auf Render hinterlegt werden.

## 2. GitHub und Neon vorbereiten

- Ein eigenes GitHub-Repository für Olivias Reading Journal anlegen.
  Die entpackten Projektdateien so hochladen, dass `render.yaml` und
  `app.py` direkt im Hauptverzeichnis des Repositorys liegen. Eine lokale
  `.env` und der Ordner `instance` bleiben auf deinem Rechner.
- In Neon eine separate PostgreSQL-Datenbank für Olivia anlegen und die
  Verbindungszeichenfolge mit SSL kopieren. Sie gehört ausschließlich als
  `DATABASE_URL` zu Render. Die eigene Datenbank hält Olivias Bücher
  getrennt von deinen KaliLog-Daten.

## 3. Auf Render bereitstellen

In Render **New → Blueprint** wählen und das neue GitHub-Repository verbinden.
Render liest die mitgelieferte `render.yaml` und fragt beim Anlegen nach
`DATABASE_URL`. Render erzeugt den Sitzungsschlüssel automatisch.
Beim Start legt die App die Datenbanktabellen an. Optional unter
**Environment** einen `GOOGLE_BOOKS_API_KEY` hinterlegen.

Die zugewiesene Render-Adresse öffnet das Journal direkt. Wer die URL
aufruft, kann Einträge und Notizen sehen, bearbeiten oder löschen.
Ein privates GitHub-Repository schützt den Quellcode. Die Render-URL
bleibt öffentlich.

Unter **Mein Bücherregal → Regal teilen** gibt es zusätzlich einen
Link zur Regalansicht für Gäste. Er zeigt die gelesenen Bücher mit
Titel, Autor, Cover und Klappentext. Beim Zurücksetzen wird der alte
Regallink ungültig.

## Layout prüfen

Für ein 11-Zoll-iPad sind Nebeneinander-Layouts und vier Bücher pro Regalreihe
im schmaleren Format vorgesehen. Bei einem typischen 11-Zoll-iPad passen
im Hochformat vier und im Querformat bis zu fünf Bücher auf eine Reihe.
Am Handy reduziert sich die Anzahl erneut. Das Buchfenster kann intern
scrollen und lässt sich mit dem Schließen-Button oder Escape schließen.

## Metadaten und deutsche Klappentexte

Die Suche kombiniert Google Books, Open Library und Shelf. Treffer werden
nach ISBN oder nach normalisiertem Titel und Autor gruppiert. Die vollständigste
Variante dient als Grundlage. Seitenzahlen fremder Ausgaben werden nicht
übernommen. Deutsche Klappentexte werden bevorzugt. Fremdsprachige Texte werden
beim Import über MyMemory übersetzt. Optional kannst du `DEEPL_API_KEY` in
`.env` oder auf Render setzen und stattdessen DeepL verwenden. Beide Dienste
unterliegen ihren jeweiligen Kontingenten. Nur der Klappentext wird übertragen.

Bei vorhandenen Büchern kannst du unter **Bearbeiten → Metadaten und deutschen
Klappentext abrufen** fehlende Angaben ergänzen und die Übersetzung erneut
versuchen. Wenn kein Katalog Cover oder Beschreibung liefert, kannst du beide
Angaben im Formular ergänzen. Auch die Blattbewertung und den Favoritenmarker
änderst du dort.

Für ein lokales Update die Programmdateien im bestehenden Projektordner
ersetzen und `instance/rosenlog.sqlite3` behalten. Das Startskript richtet
die zusätzliche Favoritentabelle automatisch ein.
