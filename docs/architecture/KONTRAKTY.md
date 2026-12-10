# ParkVision v0.4 — kontrakty integracyjne i scenariusze

> Aktualizacja Engine v0.3.3: [ADR017](adr/017-publication-identity.md) definiuje source v2 i ma pierwszeństwo w zakresie atomowej tożsamości publikacji.

> Aktualizacja Package 1: [ADR 015](adr/015-contract-hardening.md) ma pierwszeństwo w sprawach cursorów, URL, fencing, rozmiarów, idempotencji i powiązania publikacji. Poniższe analizy technologiczne i historyczne dowody zachowano jako podstawę decyzji. Implementowane M0/M1 opisuje [roadmapa](ROADMAP.md).

Status: projekt do przeglądu, 4 grudnia 2026. Powiązanie: [architektura i ADR](ARCHITEKTURA.md), [projekt OpenAPI 3.1](../../contracts/design/openapi.json). Przykłady są syntetyczne; identyfikatory, współrzędne i czasy nie zatwierdzają rzeczywistego parkingu. Definicje mostu nie zmieniają istniejącego schematu Engine v1.

## 1. Słownik wersji i tożsamości

| Pole | Znaczenie i zakres |
| --- | --- |
| `bridge_version` | Wersja envelope agenta, początkowo 1; niezależna od pakietu Engine |
| `schema_version` w source | Schemat konkretnego źródła: publikacja runtime 2; map/config/observation nadal 1 |
| `map_id + map_revision` | Niezmienna geometria; revision jest dodatnią liczbą, nie numerem próbki |
| `parking_id + slot_id` | Fizyczne miejsce, niezależne od feature ID i kamery |
| `parking_id + camera_id` | Kamera; ta sama nazwa może istnieć w innym parkingu |
| `configuration_revision + sha256` | Konkretna konfiguracja obrazu/ROI kamery |
| `deployment_generation` | Rosnący token fencing backendu na parking; nie wewnętrzna generacja Engine |
| `run_id` | Niezmienna tożsamość uruchomienia runtime; nowy start daje nowy run |
| `session_id` | Opaque pełne ID sesji kamery z Engine, bez parsowania po `/` |
| `event_index` | Kolejność publikacji w dzienniku jednego run; od zera |
| `bundle_sequence` | Kolejność pracy kamery nadana przez koordynator przed dispatch |
| `source_sequence`, `source_pts_seconds` | Tożsamość/czas próbki źródła, nie kursor publicznego API |
| `stream_epoch + sequence` | Porządek publicznych zmian jednego parkingu, niezależny od event_index |

Liczby sekwencji/generation w nowych protokołach są **ciągami cyfr dziesiętnych**, aby nie tracić precyzji JS powyżej 2^53. Porównuje się je jako BigInt/integer, nigdy leksykograficznie. Source v2 zapisuje publication.event_index i journal.event_index jako kanoniczne decimal-string uint64. Historyczny v1 zachowuje liczby JSON; nie dopisuje mu się tożsamości. Pozostałe numery źródłowe zachowują własne kontrakty. ID domenowe pozostają stringami, bez normalizacji Unicode, ucinania i sklejania par do nieodwracalnego klucza. URL koduje poszczególne ID kanonicznym tokenem z ADR 015; wewnętrznie klucz to para/tuple.

Nowy envelope ma ścisły schemat i limit 6 MiB envelope i 4 MiB dekodowanego snapshotu dla jednostki parkingu, 32 kamer i 10 000 slotów w profilu startowym. To limity adaptera, nie zmiana limitu Engine. Wyższy profil wymaga jawnej konfiguracji/testu. Liczby niefinitywne, duplicate JSON keys, powtórzone ID i obce referencje są błędem. Nieznane pola source Engine obsługiwane przez zadeklarowaną parę schematów; nie przepuszczać dowolnych pól do publicznego DTO.

## 2. Istniejące publikacje silnika

MultiCameraRuntime zapisuje `map.json`, `snapshot.json`, `events.jsonl`, diagnostyczny `map-live.svg`, a po zakończeniu `result.json`. `LiveOutput` ma jednego writera z flock. Najpierw fsync rekordu dziennika, potem atomowe zastąpienie snapshotu i synchronizacja katalogu. W razie przerwania dziennik może wyprzedzać snapshot.

Snapshot zawiera `schema_version`, `kind=parkvision_multi_camera`, `run_id`, `mode`, `clock_domain`, `map_id`, `map_revision`, `as_of`, `published_at`, `slots`, `confirmed_free`, `cameras` i opcjonalnie `routing`. Kwalifikowany wiersz ma `state=free|occupied|unknown`, `confirmed_available`, `valid_until`, `authority_camera_id` i opcjonalne `estimate`. Dla zajętego `confirmed_available=false` nie oznacza braku kwalifikacji; kwalifikację wiersza potwierdza jego stan i ważny termin. Qualified row nie ma własnej source sequence ani pełnego stanu temporalnego.

**W v2 snapshot zawiera `publication: {run_id, event_index}`; w historycznym v1 nie ma tej tożsamości. Snapshot nadal nie zawiera `bundle_sequence`.** Dziennik ma `event`, `event_index`, `camera`, pola danego zdarzenia oraz pełne `snapshot`. Observation dodatkowo ma bundle/source sequence i `frame_result` z raw/temporal i pinami. Samo odczytanie snapshotu nie pozwala wymyślić numeru dispatch lub źródłowej obserwacji. Zmiana v0.3.3 nie dodaje source sequence ani dispatch do snapshotu i nie zmienia dowodów kwalifikacji.

Źródła: [publikacja runtime](<../../apps/engine/src/parkvision/occupancy/runtime.py:376>), [zapis atomowy](<../../apps/engine/src/parkvision/capture/occupancy_output.py:113>), [registry](<../../apps/engine/src/parkvision/occupancy/multicamera.py:241>).

### Algorytm odczytu agenta

1. Agent jest właścicielem katalogu startowego konkretnego run; nie akceptuje wskazanego przez użytkownika dowolnego path. Sprawdza piny map/config/graph i żywy proces. Otwiera pliki bez podążania za nieoczekiwanymi symlinkami.
2. Czyta tylko pełne linie JSONL zakończone LF. Niekompletna końcówka czeka na dopisanie. Wadliwa pełna linia, cofnięcie/truncation lub nieoczekiwana podmiana pliku oznacza błąd i wycofanie, nie pomijanie bez śladu.
3. Waliduje ciągły `event_index` w run. Offset bajtowy i tożsamość pliku są checkpointem lokalnym, lecz klucz protokołu to run/index. Przy ponownym skanowaniu nie powiela wpisów. Brakująca historia oznacza audytowy gap i pełną resynchronizację, nigdy „nic się nie zmieniło”.
4. Dla source v2 odczytuje atomowy snapshot i jego jawną parę `(publication.run_id, publication.event_index)`. Sprawdza zgodność z top-level run_id, wybiera dokładnie ten rekord journal, weryfikuje wersje, index i cały obiekt journal.snapshot. Nie przypisuje tożsamości v1 przez dopasowanie treści, czas lub największy index; historyczny v1 nie spełnia nowej bramki. Hash envelope dotyczy dokładnych bajtów snapshotu; formatowanie journal.snapshot może być inne. [ADR017](adr/017-publication-identity.md) opisuje zakres uint64, restart i macierz kompatybilności.
5. Jeśli journal wyprzedza snapshot, oczekuje na dopasowanie, np. do 1 s, i ponawia odczyt; nie publikuje write-ahead jako już widocznego snapshotu. Jeśli writer szybko poszedł dalej, może dopasować nowszą spójną parę, jawnie oznaczając pominięte pośrednie publikacje. Po crashu bez zgodnej pary lub po wygaśnięciu transportu wymaga nowego run. Własny odczyt nie naprawia/nie obcina dziennika Engine.
6. Wysyła pełną publikację. Ponawia identyczne bajty envelope do potwierdzenia. Dopiero ACK z DB zatwierdza checkpoint dostawy. Po długim backlogu preferuje najnowszy spójny pełny stan, bez odtwarzania dawnych free jako bieżących; stare rekordy trafiają co najwyżej do diagnostyki z oryginalnym czasem.

Agent może pominąć pośrednie pełne stany w transporcie bieżącym, ponieważ każdy zastępuje całość. Utrata dokładnej historii jest osobnym faktem `history_gap`, nie ukrytą gwarancją exactly-once. Brak wymaganej pozycji sesji lub konfiguracji blokuje ingest, nie prowadzi do dopasowania po samej nazwie kamery.

## 3. Envelope Engine–Backend v1

`POST /internal/engine/v1/publications`, mTLS, parking przypisany certyfikatowi. Żądanie zawiera dokładny snapshot jako Base64, jego hash oraz tożsamość transportu. Base64 zachowuje bajty; nie służy do ukrycia danych. Nie wysyłamy obrazu.

```json
{
  "bridge_version": 1,
  "agent_id": "gpu-host-01",
  "parking_id": "parking-a",
  "deployment_generation": "7",
  "run_id": "run-a-20261204-01",
  "event_index": "42",
  "event_type": "observation",
  "map_id": "map-a",
  "map_revision": 3,
  "snapshot_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "snapshot_base64": "e30=",
  "source_event": {"camera": null, "bundle_sequence": null, "source_sequence": null},
  "history_gap": false,
  "clock_uncertainty_ms": 100,
  "forwarded_at": "2026-12-04T17:00:00.200Z"
}
```

Powyższy skrócony przykład pokazuje pola: hash `aaaa…` i Base64 `{}` **nie tworzą poprawnej publikacji**. Pełny, spójny syntetyczny przykład jest osadzony w `openapi.json` (`BridgePublication` example). Pole `forwarded_at` jest diagnostyczne, nie czasem nowego dowodu. Źródłowy `published_at` pochodzi z dekodowanych bajtów.

Agent utrzymuje osobne prywatne połączenie z backendem. Nie ma globalnego topicu, do którego dowolny host może publikować dowolny parking. Backend sprawdza:

- certyfikat, agent_id, parking scope, niewygasły lease i aktualną generation;
- zgodność run/map/config pins z observed deployment oraz kamer/sesji ze snapshotem;
- SHA256 po Base64 decode, source schema/kind, pełny zakres slotów i jawny authority;
- rosnący index i brak sprzecznej treści przy tym samym kluczu;
- tryb czasu, czas publikacji i ograniczenia live; wszystkie sloty należą do dopuszczonego parkingu jednostki.

Klucz idempotencji: `(agent_id,parking_id,deployment_generation,run_id,event_index)`. Identyczny klucz i hash całych bajtów envelope → `200 duplicate`, bez odświeżenia receipt/deadline. Inny hash → `409 publication_conflict`. Starszy nieznany index → `409 out_of_order`. Skok index jest dopuszczalny tylko dla pełnego snapshotu z `history_gap=true`; odnotowuje lukę historii, nie zmienia ważności. Kompletna tablica slotów zastępuje poprzednią; brak slotu znanego w mapie jest błędem pełnego snapshotu, a nie dziedziczeniem poprzedniego free.

`source_event` zawiera wyłącznie dostępne metadane dopasowanego rekordu: parę camera, bundle/source sequence; null gdy dane zdarzenie ich nie posiada. Nie przypisujemy heartbeatowi nowej próbki. Backend waliduje tę parę i sesję względem przypiętego manifestu i snapshotu; pełny rekord raw pozostaje lokalnie do diagnostyki.

Transakcja blokuje wiersz aktywnej jednostki parkingu; ponownie sprawdza lease/generation, zapisuje inbox hash/checkpoint, bieżącą projekcję, kompaktowy fakt historii i zdarzenie stream. Po commit zwraca ACK. Nie wykonuje obliczeń Analytics. Wygasła generation nie może zmienić checkpointu ani aktywnego run.

```json
{
  "status": "accepted",
  "event_index": "42",
  "stream_epoch": "epoch-9",
  "stream_sequence": "120",
  "received_at": "2026-12-04T17:00:00.250Z"
}
```

Dziennik raw i obrazy nie są częścią tego endpointu. Diagnostyka używa osobnego ograniczonego DTO/metrów. Throughput w takim DTO ma dokładnie postać:

```json
{
  "throughput_samples_per_second": {
    "parking-a": {"camera-east": 0.99},
    "parking-b": {"camera-east": 1.01}
  }
}
```

## 4. Ważność, czas i zakaz odtwarzania starego free

Exclusive deadline oznacza `now < deadline`; dokładnie w chwili deadline stan jest już nieważny. Engine pozostaje właścicielem warunków confirmed/qualified/view i swoich watermarków. Backend nigdy nie wyprowadza nowego confirmed z raw score, liczby kamer ani confidence.

Dla live proponowane parametry: snapshot freshness 5 s, odnowienie lease co 3 s, lease timeout 15 s, dopuszczalna **łączna** niepewność zegarów host Engine/API ≤250 ms. Czas odbioru klatki RTSP nie jest datą ekspozycji. `offline/controlled_replay` pozostaje na osi replay; `paced/host_utc` nadal jest odtwarzaniem. Nie przeliczamy starego PTS na „teraz” w publicznym live.

Po potwierdzeniu synchronizacji porównujemy UTC i konserwatywnie odejmujemy budżet niepewności U. Dla każdej kwalifikowanej pozycji:

```text
source_deadline = min(slot.valid_until, source.published_at + 5 s)
effective_valid_until = min(source_deadline - U, lease.valid_until)
publishable = source confirms state AND now < effective_valid_until
              AND active generation/run/map AND live source policy
```

Lease odnawiany samym heartbeat **nie zmienia source_deadline**. Nieznana/za duża niepewność, nierealistycznie przyszły `published_at` lub cofnięcie zegara → unknown i alarm. Oprócz UTC procesy używają monotonicznego timera: raz przekroczonego deadline w danej projekcji nie cofa zmiana zegara. Po znaczącej korekcie czasu resetują stan i wymagają nowego run. Klient dostaje czas serwera i pozostałe TTL, używa monotonii; po uśpieniu karty/urządzenia pobiera nowy snapshot, nie odnawia licznika.

Wygaśnięcie slotu w poprawnie działającym źródle obsługuje Engine. Dodatkowe **wygaśnięcie transportu** (snapshot >5 s), lease, konflikt tożsamości lub awaria agenta powoduje fencing run i withdrawal. Początkowo recovery wymaga nowego run/generation dla jednostki parkingu, zaczynającego od unknown. Jest to świadomy konserwatywny koszt: qualified snapshot nie zawiera dowodu sekwencji per slot, więc samo nadejście nowszego heartbeat starego run nie może dowodzić nowej obserwacji. Pozwala uniknąć dopisywania drugiego watermarku temporalnego w backendzie.

Zerwanie SSE pojedynczej przeglądarki nie restartuje silnika. Klient wygasza swoje dane, następnie pobiera aktualny stan od działającego backendu. Nie może przywrócić zapisanej starej odpowiedzi ani przesunąć jej TTL. API przy każdym GET ponownie filtruje terminy, nawet gdy watchdog lub SSE są opóźnione.

`unknown` to brak obecnego kwalifikowanego rozstrzygnięcia; `stale` w API to prezentacyjny stan wygasłego poprzedniego rozstrzygnięcia. Backend nie zmienia Engine enum przez dopisanie stale do source JSON. Publiczna `quality` rozróżnia trust/źródło i ważność, bez sztucznego procentu pewności.

## 5. Sterowanie i aktualizacja mapy

Prywatny agent:

| Endpoint | Znaczenie |
| --- | --- |
| `GET /agent/v1/status` | Proces, run, observed generation, piny i ograniczona diagnostyka |
| `PUT /agent/v1/deployments/{parkingId}` | Reconcile desired generation, action running/stopped i piny artefaktów |
| `POST /agent/v1/routes/internal` | Stateless query istniejącej biblioteki routing, z map/snapshot/closure pins |
| `POST /internal/engine/v1/leases/{parkingId}/renew` | Agent odnawia wyłącznie przydzielony lease aktualnej generation; bez odświeżenia dowodów i bez ponownego nadania wygasłej generation |

PUT jest idempotentny względem generation i `command_id`; inny payload tej samej komendy to konflikt. Stara generation odrzucana. POST nie jest shell API. Agent nie dostaje uprawnień approve, a wejście z `allow_demonstration=true` jest dostępne tylko w osobnym profilu demonstracyjnym.

Przykład polecenia sterującego:

```json
{
  "command_id": "command-701",
  "deployment_generation": "7",
  "desired_state": "running",
  "manifest": {
    "artifact_id": "manifest-parking-a-g7",
    "sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  },
  "map": {"id": "map-a", "revision": 3},
  "expected_previous_generation": "6"
}
```

Artifact ID jest rozwiązywane przez zaufany endpoint, nie dowolny URL. Piny modelu, graph, konfiguracji i integrity znajdują się w niezmiennym manifeście Engine. Sekrety RTSP agent rozwiązuje lokalnie z secret_ref do prywatnego manifestu; nie zapisuje ich w publicznym artefakcie ani logach. Source pins i operator review muszą odpowiadać rzeczywistemu plikowi użytemu przez runner.

Stany operacji: `pending → applying → active|failed`, ewentualnie `superseded` po nowej generation. Timeout odpowiedzi nie dowodzi, że stop/start się nie odbył: backend pyta status komendy, nie wysyła nowego start bez rozpoznania poprzedniego. Żądany stan przechowywany trwale; restart API ponawia reconcile tej samej komendy.

Lease tworzy backend podczas aktywacji; agent nie przydziela go sobie. Renew wymaga agent_id, generation i bieżącego run_id (null tylko przed startem), zwraca wyłącznie termin lease. Backend pobiera observed run ze statusu uwierzytelnionego agenta i wiąże go z generation przed przyjęciem publikacji. Renew starego lub odwołanego run daje409. Uprawnienie certyfikatu agenta pozwala na ingest/renew; prywatne sterowanie i routing agenta przyjmuje osobną tożsamość backendu, nie certyfikat innego agenta.

Mapa publiczna jest projekcją `parkvision_public_spatial_map`, z `source_schema_version=1`, map pin, source/representation hash, frames/areas/slots/features. Nie nazywamy jej oryginalnym SpatialMap v1, ponieważ usunięto prywatne cameras/projections i ograniczono parking scope. Dowolny feature ma jawne `parking_id` w projekcji; source artefakt ustala je przez area. Nagłówki ETag dotyczą reprezentacji i scope. Zmiana projekcji bez zmiany geometrii może mieć nową representation version/hash, ale zachowuje pin źródła.

## 6. Publiczny snapshot dostępności

`GET /api/v1/parkings/{parkingId}/availability` zwraca pełny zestaw miejsc parkingu, map pin, stream cursor i czas serwera. Początkowy status bez źródła to unknown z `quality=unavailable`, HTTP200; awaria całego API/DB to HTTP503. Brak opublikowanego parkingu to 404.

```json
{
  "schema_version": 1,
  "parking_id": "parking-a",
  "map": {"id": "map-a", "revision": 3},
  "stream": {"epoch": "epoch-9", "sequence": "120", "cursor": "opaque-issued-by-server"},
  "server_time": "2026-12-04T17:00:00.250Z",
  "quality": "live_qualified",
  "coverage": {"total_slots": 3, "configured_slots": 2, "fresh_qualified_slots": 1},
  "counts": {"free": 1, "occupied": 0, "unknown": 1, "stale": 1},
  "slots": [
    {
      "parking_id": "parking-a", "slot_id": "s1", "state": "free",
      "qualified": true, "valid_until": "2026-12-04T17:00:04.900Z",
      "remaining_ttl_ms": 4650, "reason": null
    },
    {
      "parking_id": "parking-a", "slot_id": "s2", "state": "stale",
      "qualified": false, "valid_until": null,
      "remaining_ttl_ms": 0, "reason": "source_expired"
    },
    {
      "parking_id": "parking-a", "slot_id": "s3", "state": "unknown",
      "qualified": false, "valid_until": null,
      "remaining_ttl_ms": 0, "reason": "no_coverage"
    }
  ]
}
```

`remaining_ttl_ms` oblicza backend przy serializacji; klient odejmuje czas transmisji konserwatywnie i nie przedłuża go w reconnect. Liczniki są projekcją pełnych wierszy w tej samej chwili, nie dodatkowymi dowodami. Liczba 0 kwalifikowanych free przy częściowym pokryciu nie oznacza „parking pełny”; oznacza brak potwierdzonego wolnego miejsca w obserwowanym zakresie. Główny state free/occupied wymaga qualified i ważnego terminu. W demonstracji `quality=demonstration`; opcjonalne `estimate` przechowuje state/status, `trust_mode=demonstration` i własne terminy. Główny state pozostaje unknown, qualified=false, a estymata nie trafia do licznika kwalifikowanego free/occupied. Profil demonstracyjny używa osobnego hosta/zbioru danych z tym samym formatem API, bez mieszania z publicznym live.

## 7. SSE, replay i synchronizacja mapy

`GET /api/v1/parkings/{parkingId}/availability/stream?after={cursor}`; cursor to nieprzezroczyste kodowanie `(parking,epoch,sequence,projection_version)`. W tekstowych przykładach używamy czytelnego `epoch-9:121`. W produkcyjnym API klient kopiuje cursor, nie składa go samodzielnie. Specyfikacja opisuje zdarzenia, OpenAPI wskazuje `text/event-stream`.

Typy: `snapshot`, `availability_changed`, `map_changed`, `reset`, `heartbeat`. Każde zdarzenie stanu ma parking, epoch, sequence, map pin, server_time i wersję. Delta ma `previous_sequence` i pełne zastąpienia zmienionych wierszy; klient nie dodaje przyrostu `free +1`. W danej mapie usunięcie fizycznego slotu wymaga map_changed, nie cichego delete.

```text
id: epoch-9:121
event: availability_changed
data: {"schema_version":1,"parking_id":"parking-a","stream":{"epoch":"epoch-9","sequence":"121"},"previous_sequence":"120","map":{"id":"map-a","revision":3},"server_time":"2026-12-04T17:00:02.000Z","changes":[{"parking_id":"parking-a","slot_id":"s1","state":"occupied","qualified":true,"valid_until":"2026-12-04T17:00:05.000Z","remaining_ttl_ms":3000,"reason":null}]}

event: heartbeat
data: {"server_time":"2026-12-04T17:00:03.000Z"}

```

Heartbeat nie ma nowego ID stanu i nie przedłuża żadnego slotu. `Last-Event-ID` z EventSource ma pierwszeństwo przed początkowym query `after` przy reconnect; jeśli są z różnych parkingów/epok, serwer daje reset. Brak cursora → serwer wysyła pełny snapshot i kontynuuje od jego seq, atomowo rejestrując subskrypcję. Alternatywa: GET pełnego stanu i connect after cursor z tej odpowiedzi.

Przy retained cursor serwer odtwarza kolejne zdarzenia, potem przechodzi do live bez luki. Cursor poza retencją, inna epoka/projekcja, niewyjaśniona luka albo niezgodność mapy → `event: reset`, reason i URL snapshotu, zamknięcie kanału. Klient zamyka EventSource, czyści pozytywne lokalne stany i pobiera mapę/snapshot; zapobiega automatycznej pętli z tym samym Last-Event-ID.

Klient ignoruje duplikat już zastosowanego seq. Gdy seq nowszy, ale previous nie odpowiada ostatniemu, wstrzymuje delty i pobiera pełny stan. Zdarzenie o obcej mapie nigdy nie koloruje obecnych poligonów. Przy `map_changed` UI wycofuje poprzednią dostępność, pobiera nową immutable mapę, a potem snapshot pasujący do nowej revision. Odpowiedź mapy lub snapshotu niezgodna z oczekiwaną revision daje 409 i powtórzenie synchronizacji.

Retencja replay 15 min i limit bajtów/wierszy może skrócić okno. API zwraca najstarszy dostępny cursor w reset, bez obietnicy odtworzenia całej historii. Stan po stronie klienta jest ważny tylko do min(term deadline, lokalny monotoniczny timer). Po powrocie z background najpierw wygasza stare free i synchronizuje, dopiero potem wznawia nawigację.

## 8. Katalog endpointów

| Metoda i ścieżka | Zastosowanie / uprawnienie |
| --- | --- |
| `GET /api/v1/parkings` | Publiczna lista, q, bbox lub lon/lat/radius_m, cursor, limit≤100 |
| `GET /api/v1/parkings/{parkingId}` | Publiczny opis, pokrycie, wjazdy i mapa; bez kamer |
| `GET /api/v1/parkings/{parkingId}/maps/{mapId}/revisions/{revision}` | Publiczna wersjonowana projekcja; ETag/304 |
| `GET /api/v1/parkings/{parkingId}/availability` | Pełny aktualny stan, opcjonalna oczekiwana map revision |
| `GET /api/v1/parkings/{parkingId}/availability/stream` | SSE/replay/reset |
| `POST /api/v1/routes` | Publiczne zapytanie dojazdu/planowania celu, rate limit, bez historii pozycji |
| `GET /api/v1/operator/parkings/{parkingId}/cameras` | Ograniczony stan kamer, operator z parking scope |
| `GET /api/v1/operator/parkings/{parkingId}` | Prywatny parking i ETag agregatu konfiguracji, również przed publikacją |
| `POST /api/v1/admin/parkings` | Utworzenie parkingu, administrator |
| `PATCH /api/v1/operator/parkings/{parkingId}` | Zmiana katalogu/publikacji, configure; wycofanie publikacji zamyka publiczne SSE |
| `POST /api/v1/operator/parkings/{parkingId}/cameras` | Rejestracja kamery i secret_ref, configure |
| `POST /api/v1/operator/parkings/{parkingId}/drafts` | Import szkicu map/config/graph, configure |
| `GET /api/v1/operator/parkings/{parkingId}/drafts/{draftId}` | Odczyt szkicu i jego ETag |
| `POST /api/v1/operator/parkings/{parkingId}/drafts/{draftId}/approve` | Decyzja dla konkretnego hasha, approve |
| `POST /api/v1/operator/parkings/{parkingId}/deployments` | Aktywacja zatwierdzonego pakietu, operate |
| `GET /api/v1/operator/parkings/{parkingId}/operations/{operationId}` | Stan asynchronicznego wdrożenia |
| `GET /api/v1/operator/parkings/{parkingId}/history` | Historia zmian, czas i cursor, history permission |
| `POST /api/v1/operator/parkings/{parkingId}/commands` | Zamknięte polecenia start/stop/restart parkingu, operate |
| `PUT /api/v1/admin/users/{userId}/parking-grants/{parkingId}` | Jawny zakres uprawnień, admin |
| `GET /api/v1/auth/csrf`, `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me` | Identity cookie, CSRF, brak publicznej rejestracji |

Dalszy CRUD kamer/użytkowników, modyfikacja szkiców i zaawansowany edytor to rozszerzenia modułów przy M4, zgodne z tymi zasadami; projekt OpenAPI obejmuje pierwszy spójny przebieg, nie cały przyszły panel zarządzania. ETag prywatnego parkingu jest precondition operacji na jego konfiguracji; decyzja o szkicu używa ETag szkicu. Publiczny katalog nie ujawnia proposed wjazdów poza jawną demonstracją.

Query `bbox=minLon,minLat,maxLon,maxLat` i `longitude/latitude/radius_m` są wzajemnie wykluczające; promień 1–50 000 m na start, WGS84 longitude [-180,180], latitude [-90,90]. Bbox przez antymeridian wymaga jawnej obsługi dwóch zakresów, nie odwracania poligonu. Brak lokalizacji parkingu wyłącza go z wyników przestrzennych, ale nie z wyszukiwania po nazwie. Pagination ma opaque cursor i spójny zestaw filtrów; sort name/ID lub distance/ID. Availability nie służy jako trwały klucz sortowania bez odświeżenia strony.

## 9. Trasa i ponowny wybór celu

Przykład żądania:

```json
{
  "parking_id": "parking-a",
  "origin": {"kind": "geographic", "longitude": 17.04, "latitude": 51.1},
  "entrance_id": "entry-east",
  "internal_start_node_id": "entry-east-node",
  "target": {"kind": "available"},
  "expected_map": {"id": "map-a", "revision": 3}
}
```

Brak `entrance_id` oznacza wybór spośród zatwierdzonych, otwartych wjazdów po sprawdzeniu drogi i dostępu; pierwszy slot nie wyznacza centroidu wjazdu. `target.kind=slot` dodaje slot_id i nadal wymaga ważnej dostępności dla wyboru jako wolnego. Ręczne oglądanie trasy do zajętego miejsca powinno mieć odrębny przyszły use case, nie obchodzić tego kontraktu.

Odpowiedź rozdziela segmenty i ich status. `road` ma provider, datę datasetu, GeoJSON LineString, dystans/czas i snapped entrance; `internal` ma map/graph/closure revisions, node/edge IDs, koszt, jednostki i demonstration. `availability_cursor`, target i deadline pochodzą ze snapshotu użytego do obliczeń. Brak metrycznej kalibracji lokalnej → koszt relative, bez fałszywych metrów i ETA.

Wyniki domenowe z HTTP200: `route`, `no_available_slot`, `no_internal_route`, `no_road_route`, `entrance_unavailable`, `origin_outside_region`, `availability_changed`. Gdy działa tylko dojazd, odpowiedź może mieć `road.status=route` i `internal.status=no_available_slot`, bez twierdzenia, że kompletna nawigacja jest dostępna. Niedostępny provider to HTTP503 albo jawny częściowy wynik z `road.status=provider_unavailable`, nigdy zapisany dawny free jako substytut.

Klient obserwuje target. Gdy stan/ważność/closures zmienią się, zatrzymuje lokalny plan do tego miejsca i żąda nowego, z ostatnim potwierdzonym punktem startowym. Nie używa domniemanego GPS w budynku. Backend ponownie sprawdza snapshot po odpowiedzi agenta; niespójny wynik raz przelicza, potem zwraca availability_changed. Nie tworzy reservation ani gwarancji kolejki pierwszeństwa.

## 10. Konfiguracja, approval i błędy

Mutacje konfiguracji używają `If-Match` wersji rekordu i `Idempotency-Key`; tworzenie pierwszego parkingu wymaga tylko klucza idempotencji. Scope klucza to user+parking+operation; retencja 24 h. Ten sam klucz i body → ta sama odpowiedź/operation ID, inne body →409. Approval wiąże draft ID, wersję, dokładny hash i jawny komentarz decyzji. Actor i czas pochodzą z uwierzytelnionej sesji oraz zegara serwera, nie z dowolnego JSON klienta. Import pliku z approved_by nie uwierzytelnia historycznej osoby i nie wystarcza do aktywacji bez lokalnego przeglądu.

Błędy jako `application/problem+json`: `type`, `title`, `status`, stabilny `code`, `trace_id`, opcjonalne field errors; bez ścieżek i sekretów. HTTP400 wadliwy JSON/query, 401 brak sesji, 403 brak permission, 404 nieznany lub niewidoczny zasób, 409 konflikt revision/generation/idempotencji, 412 niezgodny If-Match, 422 poprawny JSON z błędną semantyką mapy, 428 brak wymaganej precondition, 429 limit z Retry-After, 503 zależność niedostępna. Konto/scope nie jest wybierane z `parking_id` bez autoryzacji.

```json
{
  "type": "urn:parkvision:problem:map-revision-mismatch",
  "title": "Mapa i dostępność mają różne rewizje",
  "status": 409,
  "code": "map_revision_mismatch",
  "trace_id": "trace-example-01"
}
```

## 11. Scenariusze akceptacyjne kontraktu

| Scenariusz | Oczekiwane zachowanie |
| --- | --- |
| Start bez source | Mapa działa, wszystkie miejsca unknown, brak liczenia jako free |
| Journal N+1, snapshot N | Agent wiąże spójną parę N lub czeka; nie udaje zatwierdzonej publikacji N+1 |
| Pełna linia błędna / ucięta końcówka | Pierwsza: błąd i withdrawal; druga: oczekiwanie, bez pomijania zaakceptowanego wpisu |
| Retry po utracie ACK | Duplicate bez nowego TTL lub stream seq |
| Stary run po restarcie | 409 fencing; aktywny stan i checkpoint bez zmian |
| Transport milczy ponad 5 s | Withdrawal i fencing; nowe heartbeat starego run nie przywraca free; nowy run zaczyna unknown |
| Naturalny view expiry i nowy wynik | Engine F01-R1 zachowany; backend nie ocenia go ponownie z raw |
| A traci kamerę, B pracuje | Wycofany wkład A; B pozostaje ważna; oba parking/camera keys zachowane |
| Taki sam camera_id w dwóch parkingach | Oddzielne sesje, metryki nested, konfiguracje i granty |
| GET seq120, przed SSE powstaje121 | after120 odtwarza121, bez luki startowej |
| Event seq122 bez121 | Klient nie stosuje delty; reset/full snapshot |
| Zmiana map3→4 podczas trasy | Brak kolorowania map3 danymi4; retry lub409, trasa map3 unieważniona |
| Wygasły free i cofnięcie zegara | Monotoniczny timer nie przywraca dostępności; reset przy korekcie czasu |
| Replay host_utc, qualified fixture | Pozostaje replay, nie publiczny live; nazwa trust mode nie omija polityki źródła |
| Niegeograficzny schemat | Lokalny plan działa; GeoJSON EPSG4326 niedostępny; brak sztucznej lokalizacji GPS |
| Zajęcie celu w czasie obliczeń | Ponowna walidacja i ograniczony retry; brak rezerwacji |
| Operator parkingu A pyta o B | Brak dostępu również przez SSE/map projection/artefakty/operation IDs |
| Restore DB ze starymi lease | Nowy epoch i unieważnione dawne generacje; monitoring rozpoczyna nowe sesje |

Testy tych scenariuszy powstają podczas implementacji M0–M7. W niniejszym etapie sprawdzono projekt i przykłady, nie wykonano gotowego protokołu sieciowego.

## 12. Minimalna historia dla przyszłego Parking Analytics

Historia biznesowa nie jest replay SSE ani surowym JSONL Engine. Od pierwszej implementacji ingest zachowuje kompaktowe fakty z niezmiennym `event_id`, rosnącym **history_sequence per parking niezależnym od restartów publicznego stream**, `event_version`, `recorded_at`, `effective_at` i czasem/domeną źródła. Kontekst przypina map/config/graph revision i hashe, run/generation/session, authority oraz kwalifikację i pochodzenie `live|replay|test|demonstration`. Sama nazwa qualified z testowego replay nie trafia do raportu biznesowego live.

Typ faktu to zmiana stanu, odnowienie ważności, expiry/withdrawal, source health, history gap lub aktywacja konfiguracji/rejestru miejsc. Payload ma dotknięte `(parking_id,slot_id)`, wynik i termin oraz odpowiedni powód; odnowienia są batchowane. Nie dodajemy kopii raw inference, obrazu ani identyfikacji kierowcy. Dłuższy okres bez zmiany state nadal wymaga informacji o przedłużaniu ważności, inaczej statystyki nie odróżnią działającej kamery od wygasłego dowodu.

`effective_at` nie udaje dokładnego czasu fizycznego przyjazdu. Dla expiry jest oryginalnym deadline; dla innej zmiany jest czasem obowiązywania opublikowanego rozstrzygnięcia wraz z deklarowaną niepewnością. Fakty spóźnione zapisujemy z odrębnym recorded_at. Duplikat retry nie tworzy drugiego faktu. Gap w źródłowych publikacjach zostaje w historii także wtedy, gdy pełny snapshot przywróci bieżącą spójność: nie znamy pominiętych przejść i nie odtwarzamy z nich rotacji. Source-health i przyczyna withdrawal pozostają obok samego unknown.

Przynależność slotu do obszaru/sektora/poziomu i okres jego aktywności wynikają z przypiętej historycznej rewizji, nie z dzisiejszego katalogu. Zmiana konfiguracji zamyka poprzedni przedział. Przy braku pokrycia lub przy awarii pozostaje czas nieznany; nie zaliczamy go do free ani do potwierdzonego postoju. Osobne publiczne SSE może zostać zredukowane/coalesced, ale trwała historia zapisuje każdy przyjęty fakt o stanie/ważności i jawne luki źródła.

Przyszły worker odczytuje fakty po checkpointach i zapisuje agregaty/upsert wraz z checkpointem atomowo. Jego opóźnienie jest jawne. Brak workera nie blokuje runtime; nie ma synchronicznego wywołania Analytics w ingest i nie liczymy statystyk w triggerze. Rotacja w pierwszym wariancie będzie mogła oznaczać wyłącznie obserwowane cykle zajęcia w ciągłym kwalifikowanym pokryciu, bez łączenia cykli przez unknown i bez założenia, że occupied→occupied oznacza ten sam pojazd. Szczegóły metryk, interfejsów i ekranów modułu pozostają poza tym etapem.
