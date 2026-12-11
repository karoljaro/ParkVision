# ADR 017 — Atomowa tożsamość publikacji Engine v0.3.3

Status: wdrożone i niezależnie zaakceptowane dla Engine v0.3.3 po zamknięciu PI-01 (10 grudnia 2026). Autoryzacja użytkownika: 10 grudnia 2026. Package 1 M0–M1 pozostaje zaakceptowanym fundamentem; M2/M3 nie rozpoczęto. Ten ADR zastępuje propozycję rozszerzenia źródła z ADR015, bez zmiany jego zasad idempotencji, fences i ważności.

## Decyzja

`parkvision_multi_camera` i `parkvision_live_occupancy` zapisują source `schema_version=2`. Kind pozostaje ten sam. Snapshot zawiera:

```json
{
  "schema_version": 2,
  "kind": "parkvision_multi_camera",
  "run_id": "0123456789abcdef0123456789abcdef",
  "publication": {
    "run_id": "0123456789abcdef0123456789abcdef",
    "event_index": "42"
  }
}
```

To przykład samej koperty, bez wymaganego payloadu danego kind. `publication.run_id` musi być równy istniejącemu `snapshot.run_id`; `journal.snapshot` jest tym samym pełnym obiektem. Journal ma `schema_version=2` i identyczny `event_index` jako string. Tożsamość jest parą `(run_id, event_index)`, nadawaną przez runtime **przed serializacją**. run_id to 32 małe cyfry hex UUID, nie zegar. Index ma zakres 0–18446744073709551615, kanoniczny zapis ASCII bez znaku i zer wiodących. Python używa int, C# ulong, JavaScript string/BigInt. Przepełnienie kończy publikację przed zapisem. Nie konwertować przez float/Number. Pozostałe numery obserwacji, bundle i rewizji mają swoje dotychczasowe kontrakty.

Schemat koperty: [source v2](../../../contracts/engine-source/v2/publication.schema.json). JSON Schema sprawdza kształt i zakres, a walidator sprawdza także równość pól run/index i całych obiektów. Nadal wymagana jest walidacja payloadu odpowiednia dla kind, pinów i kwalifikacji. Tożsamość nie jest podpisem/autoryzacją i nie dowodzi świeżości.

## Zapis, błędy i restart

Zachowano jednego writera z flock oraz kolejność: serializacja, zapis i fsync pliku tymczasowego, append/fsync rekordu journal, replace snapshotu, fsync katalogu. Nie ma drugiego pliku commit ani sidecara. Przed append snapshot i journal pozostają poprzednie; po append przed replace nowy rekord jest wyłącznie write-ahead; po replace snapshot niesie dokładnie nową tożsamość. Błąd fsync katalogu po replace daje niepewny wynik wywołania, lecz czytelnik widzi kompletny stary albo nowy snapshot z własną tożsamością. Test procesu nie udaje testu utraty zasilania nośnika; trwałość rename zależy od fsync/systemu plików.

Nowy run zaczyna od index=0. Writer sprawdza ciągłość v2 i zgodność identyfikatorów; nie przyjmuje ponownego użycia run_id obecnego w historii lub aktualnym snapshocie. Przy pierwszej publikacji skanuje istniejącą historię raz (koszt liniowy, operacyjna rotacja pozostaje konieczna). Błąd operacji plikowej lub guardu blokuje dalsze publikacje tego writera: uruchomić nowy proces/runtime z nowym run_id. Nie wolno ponowić tego samego indexu ze zmienionym stanem terminalnym. Poprzedni snapshot nie zyskuje nowego TTL. Runtime nie odtwarza stanów registry/temporal z dysku. Przerwaną końcówkę journal naprawia dotychczasowy mechanizm pod blokadą; osierocony plik tymczasowy nie jest źródłem danych.

Korekta PI-01 po niezależnym review: przed pierwszym zapisem runtime walidator sprawdza każdy pełny rekord historii i istniejący bieżący snapshot, bez wstępnego pomijania nieznanego/brakującego `kind`. Pusty lub wadliwy obiekt oznacza odmowę przed append/replace, także przy kolejnych próbach. Rozpoznany historyczny v1 pozostaje dopuszczalny bez nadawania mu identity. Błąd skanu nie zatwierdza częściowego cache widzianych run ani nie usuwa wadliwych pełnych rekordów.

## Odczyt i kompatybilność

Nowy czytelnik wybiera rekord po **jawnej parze**, następnie sprawdza wersje, wewnętrzny run_id, równość indexów i całego `journal.snapshot` z odczytanym snapshotem. Journal może legalnie wyprzedzać snapshot; ostatni rekord nie dowodzi ostatniego replace. Hash chroni bajty, nie zastępuje tożsamości. Nie używać mtime, inode, timestampu ani największego pasującego indexu do jej odtwarzania.

V1 pozostaje historycznym formatem odczytowym. Nie ma w nim atomowej tożsamości; walidator zwraca brak tożsamości, a CLI audytu v2 odmawia certyfikacji. Nie backfillować publication na podstawie zgadywania. Nowe fixture v2 pochodzą z rzeczywistego przebiegu kandydata na Collingwood/ClearPix, mają osobny PROVENANCE i oryginalną tożsamość nadaną przez runtime. Nie są przepisanym dowodem v1. Dotychczasowe fixture v1 i przykłady bridge v1 pozostają niezmienione. Bridge version i source schema są niezależne; stary przykład envelope nie jest gotowym wejściem nowego ingestu.

Dashboard aktualizuje tylko reader pojedynczej kamery i historię; jego publiczna projekcja API nadal ma własną wersję 1, index v2 pozostaje stringiem. Dashboard wcześniej i obecnie odrzuca multi-camera kind. Osobny odtwarzacz `parkvision_recorded_demonstration`/`demonstration.json` pozostaje v1: nie jest źródłem runtime availability ani journal.snapshot. Registry, konfiguracja, mapa, manifest runtime, obserwacja i replay mają własne wersje v1. Routing waliduje opublikowaną kopertę, nadal przyjmuje wewnętrzny widok registry bez publication.

## Bramka Package 2

Przyszły Agent musi przekazać identyczną parę w envelope, zachować dokładne bajty snapshotu i identyczne bajty retry do trwałego ACK. Sam append nie jest zakończonym replace; transport nie może odnawiać as_of, valid_until, watermarków ani obserwacji. Źródło v1 nie uzyskuje domniemanej tożsamości. Walidator plikowy jest narzędziem audytu, nie Agentem, checkpointem ani ingestem.

Pozostają decyzje przyszłego Package 2: preferowane gRPC/Protobuf i bidirectional streaming publikacji oraz trwałych ACK po commit, publiczne REST+SSE, krótka historia szczegółowa, trwałe agregaty i cleanup dopiero po zweryfikowanym przetworzeniu. Agregację godzinową, dzienną i inkrementalną porównać pomiarami. Przed nowymi writerami i wykorzystaniem historii uwzględnić N01–N03. Zgodność generatorów/transportu, lease/fencing, reconnect, retencja i Analytics wymagają osobnej implementacji i testów M2/M3.

## Macierz rzeczywistych producentów i konsumentów

| Komponent | Historyczny source v1 | Source v2 w v0.3.3 |
| --- | --- | --- |
| MultiCameraRuntime / run_live | Odczyt historyczny; nowe runtime nie emitują v1 | Emitują i nadają run/index przed LiveOutput |
| LiveOutput | Zachowuje stare linie; odmawia nowych publikacji runtime v1 | Waliduje spójną parę i ciągłość, write-ahead + replace |
| Dashboard Python (pojedyncza kamera) | Czyta bez domniemanej identity | Czyta, sprawdza identity i oddaje index jako string |
| Dashboard JS | Konsumuje projekcję API v1 | Projekcja nadal v1; nie przelicza indexu przez Number |
| Dashboard multi-camera | Nieobsługiwany kind | Nadal nieobsługiwany kind; brak rozszerzenia zakresu UI |
| Routing Python | Dotychczasowy snapshot/read model | Waliduje opublikowaną kopertę; reguły wyboru bez zmian |
| RuntimeSource C# | Validate dopuszcza; Identity zwraca null | Validate/ValidateJournal sprawdzają run/index; ulong bez utraty precyzji |
| Narzędzie validate_publication | Odmowa certyfikacji identity v1 | Wybiera jawną parę i sprawdza kompletny obiekt, bez testu świeżości |
| Preflight pilot.py | Historyczny zapis próbny v1 | Nadaje identity index=0, sprawdza realny zapis i dashboard v2 |
| Narzędzie validate_engine_fixtures | Mapy i dawne fixture pozostają oryginalne | Osobny nowy fixture pary z rzeczywistego runtime |
| Bridge schema/design/generowane TS | Historyczny przykład opaque Base64, zachowany | Transport version niezależny; decimal-string index już obsługiwany, nowy source wymaga walidacji v2 i zgodności envelope w M2 |
| DemonstrationOutput / recorded demo reader | Oddzielny format v1, bez journal.snapshot | Nie zmieniono; nie jest źródłem dostępności M2 |
| Obserwacja/replay, konfiguracja, mapa, manifest, registry | Własne kontrakty v1 | Nie zmieniono; to nie schema publikacji |
| Dawny dashboard i RuntimeSource z baseline | Czytają swój v1 | Odrzucają schema=2; wymagają aktualizacji konsumenta |
| Dawny routing z baseline | Używa podzbioru dostępności | Mógł ignorować wersję; nie jest walidatorem nowej tożsamości |

Backend M0–M1 używa RuntimeSource w testach kontraktowych, nie w działającym ingest. Publiczne DTO/OpenAPI, importer katalogu, model i migracje pozostają bez zmian. Badawcze wrappery LiveOutput/run_live wskazują na moduły pakietu; ich fixture/testy dostosowano tylko tam, gdzie odtwarzały stary zapis lub ponownie używały historycznego run_id.

M2.0: [ADR018](018-grpc-integration.md) opisuje odizolowany PoC i projekt transportu; nie zmienia source v2 ani kolejności writera. Szczegółowe ograniczenia dowodowe pominiętych snapshotów są w [kontraktach](../KONTRAKTY.md#ograniczenia-dowodowe-journalu).
