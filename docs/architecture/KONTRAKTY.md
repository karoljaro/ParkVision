# ParkVision v0.4 — kontrakty integracyjne i scenariusze

> Current delivery: M0–M6 accepted; M7 academic release candidate uses the existing
> system and contracts. Historical design/status sections below retain their dates.
> [M7 operations](../operations/SYSTEM.md), [release inventory](../operations/RELEASE.md),
> [ADR022](adr/022-operations-release.md). No LIVE/field or independent M7 acceptance is implied.

> M2.0: [ADR018](adr/018-grpc-integration.md) zastępuje projekt HTTP/JSON wewnętrznym gRPC/Protobuf. Poniższe sekcje 2–5 opisują docelowe M2.1/M2.2; działający backend nadal obejmuje tylko M0/M1. PoC nie jest produkcyjnym ingestem.

> Aktualizacja Engine v0.3.3: [ADR017](adr/017-publication-identity.md) definiuje source v2 i ma pierwszeństwo w zakresie atomowej tożsamości publikacji.

> Aktualizacja Package 1: [ADR 015](adr/015-contract-hardening.md) ma pierwszeństwo w sprawach cursorów, URL, fencing, rozmiarów, idempotencji i powiązania publikacji. Poniższe analizy technologiczne i historyczne dowody zachowano jako podstawę decyzji. Implementowane M0/M1 opisuje [roadmapa](ROADMAP.md).

Status: projekt do przeglądu, 4 grudnia 2026. Powiązanie: [architektura i ADR](ARCHITEKTURA.md), [projekt OpenAPI 3.1](../../contracts/design/openapi.json). Przykłady są syntetyczne; identyfikatory, współrzędne i czasy nie zatwierdzają rzeczywistego parkingu. Definicje mostu nie zmieniają istniejącego schematu Engine v1.

## 1. Słownik wersji i tożsamości

| Pole | Znaczenie i zakres |
| --- | --- |
| `bridge_version` | Historyczny most HTTP v1; nowy transport ma package integration.v1 oraz envelope_version=1, niezależne od Engine |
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

Liczby sekwencji/generation w JSON REST/SSE są **ciągami cyfr dziesiętnych**, aby nie tracić precyzji JS powyżej 2^53; wewnętrzny Protobuf używa uint64. Porównuje się je jako BigInt/integer, nigdy leksykograficznie. Source v2 zapisuje publication.event_index i journal.event_index jako kanoniczne decimal-string uint64. Historyczny v1 zachowuje liczby JSON; nie dopisuje mu się tożsamości. Pozostałe numery źródłowe zachowują własne kontrakty. ID domenowe pozostają stringami, bez normalizacji Unicode, ucinania i sklejania par do nieodwracalnego klucza. URL koduje poszczególne ID kanonicznym tokenem z ADR 015; wewnętrznie klucz to para/tuple.

Nowy envelope ma ścisły schemat i limit 6 MiB całej wiadomości gRPC, 64 KiB metadanych i 4 MiB oryginalnego snapshotu dla jednostki parkingu, 32 kamer i 10 000 slotów w profilu startowym. To limity adaptera, nie zmiana limitu Engine. Wyższy profil wymaga jawnej konfiguracji/testu. Liczby niefinitywne, duplicate JSON keys, powtórzone ID i obce referencje są błędem. Nieznane pola source Engine obsługiwane przez zadeklarowaną parę schematów; nie przepuszczać dowolnych pól do publicznego DTO.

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

## 3. gRPC integration.v1 — envelope, strumienie i trwały ACK

Jedno źródło kontraktu: [integration.proto](../../contracts/engine-grpc/v1/integration.proto). Source schema v2 i walidacja payloadu pozostają osobne. Nie ma produkcyjnego endpointu POST `/internal/engine/v1/publications`; stary JSON/Base64 i `contracts/engine-bridge/v1` są historycznymi przykładami, nie drugim działającym transportem. Publiczny REST/SSE ma własne DTO i allowlistę.

### Sesje i kierunki

Agent otwiera `PublicationIngest.Connect` osobno na każdy przydzielony parking. Pierwszą i jedyną wiadomością otwarcia jest `OpenSession` z agent/parking/epoch/transport version. Backend mapuje certyfikat na enrollment i grant parkingu, sprawdza aktualny epoch i przydział jednostki; zwraca `SessionGrant` z lease, session, generation i credit. Drugi OpenSession, dane przed grant albo obca sesja są błędem protokołu. Jedna logiczna aktywna sesja na parking. Reconnect tego samego żywego Agenta przed terminem lease wymaga tej samej zarejestrowanej sesji i jednorazowego przejęcia streamu w DB (stary stream zamykany); stary stream nie jest źródłem nowej generacji. Po expiry/restart procesu nowy run/generation, unknown.

Agent inicjuje też `AgentControl.Connect` dla autoryzowanego zestawu parkingów. Backend wysyła zamknięte polecenia z epoch, parking, generation, command_id, deadline i pinami; Agent odpowiada wynikiem pod tym samym ID. Routing jest przyszłą odmianą polecenia z deadline/pinami i kontrolą rozmiaru; wynik nie stanowi rezerwacji i backend ponownie sprawdza ważność celu. Konfiguracje są niezmiennymi hash-pinned artefaktami, pobieranymi w kontrolowanych porcjach przez rozszerzenie control, bez dowolnych URL lub ścieżek. Wersja1 rezerwuje `bytes request/result`, ale schemat konkretnych komend **musi** zostać dodany i zwalidowany przed M4/M5; sam opaque bytes nie upoważnia do wykonywania arbitralnego JSON/shell. Nie implementujemy tych operacji w M2.0.

### Zamrożenie i fingerprint

Agent waliduje payload i odpowiedni pełny rekord journal, następnie buduje envelope: epoch, cert-bound agent, pełny parking, generation, lease/session, run/index, map/hash, uporządkowane pełne pary kamer i sesji/config pins, oryginalne snapshot_utf8, SHA256 snapshotu, kontekst SourceEvent/hash journal, niezmienne forwarded_at/U/source_class i ewentualny gap. Piny są potwierdzane względem zatwierdzonego deploymentu, nie przyjmowane na wiarę z klienta. `forwarded_at` jest diagnostyczny, nie nową datą dowodu.

Raz wygenerowane `envelope_wire` zapisuje się atomowo z fsync pliku i katalogu w prywatnym spool **przed pierwszym send**. Fingerprint = SHA256 tych dokładnych bajtów. FrozenPublication zawiera tylko envelope_wire i fingerprint. Reconnect/retry nie regeneruje envelope, czasu ani metadanych. Backend hashuje oryginalny slice, waliduje cały envelope, a dopiero potem używa sparsowanych pól. Nieznane pola Protobuf są zachowane w bajtach/hashu; można ignorować tylko rozszerzenia uzgodnione jako semantycznie obojętne dla negocjowanej wersji. Nieznana wartość enum, brak wymaganej presence lub niezrozumiały feature wymagany dla bezpieczeństwa → REJECTED. Powtórzone singular/oneof wire fields, duplicate semantic camera keys i niekanoniczna tożsamość źródłowa są odrzucane przez planowany walidator wire/schema; standardowy parser last-one-wins sam tego nie zapewnia. PoC nie jest kompletnym walidatorem produkcyjnym.

Optional uint64 rozróżnia nieobecny index od index0; enum0 nie jest live/accepted. Python int i C# ulong zachowują pełny zakres 0..18446744073709551615. W bazie source index/fencing: numeric(20,0) z CHECK zakresu; żadnego cast do signed bigint. Istniejące map/config revisions zachowują dotychczasowe dodatnie Int32, mimo szerszego typu wire; walidacja nie rozszerza ich semantyki. ID: pełne scalar UTF-8, max160 code points, collation C, bez normalizacji lub dzielenia slash. Par nie skleja się w string.

### Wyniki i transakcja

Klucz inbox: `(installation_epoch,agent_id,parking_id,fencing_generation,run_id,event_index)`. Hash obejmuje pełny envelope, nie tylko payload. Po TLS/app authorization i walidacji struktury transakcja READ COMMITTED blokuje authority parkingu `FOR UPDATE`, **po uzyskaniu blokady** ponownie sprawdza backend-instance, epoch, grant, lease, generation/run/session i piny. Wszystkie ścieżki renewal/transfer/withdraw/config activation stosują ten sam lock order. Pierwszy poprawny envelope nowej sesji STARTING atomowo przypina nowy run (znany Agentowi po uruchomieniu Engine); pominięty index0 wymaga jawnego gap, nie odziedziczenia dawnego run. Potem sprawdza inbox i monotoniczny checkpoint; wstawia inbox/fingerprint, aktualizuje pełną projekcję, zapisuje kompaktowe fakty i outbox/SSE sequence; COMMIT z synchronous_commit=on poprzedza odpowiedź.

| Receipt | Znaczenie i skutki |
| --- | --- |
| ACCEPTED | Wszystkie skutki powyższej transakcji zatwierdzone; zwraca oryginalny commit_sequence |
| DUPLICATE | Identyczny klucz/bajty już zatwierdzone w nadal poprawnym fence; oryginalny commit_sequence, bez ponownego TTL, faktu lub SSE |
| CONFLICT | Ten sam klucz, inne envelope_wire; nic nie aktualizuje, incydent/spool quarantine |
| STALE | Nieznany starszy index/nieaktualne wejście bez prawa do bieżącej projekcji; bez przesunięcia checkpointu |
| FENCED | Nieaktualny epoch/generation/lease/run/session albo backend-instance; bez zapisu, również dla dawniej przyjętego duplicate |
| REJECTED | Wadliwa wersja/schema/scope/pin/gap; code określa naprawialność, nie oznacza commit |

Syntaktycznie wadliwa wiadomość: INVALID_ARGUMENT; brak TLS/app tożsamości: UNAUTHENTICATED/PERMISSION_DENIED; przekroczenie limitu: RESOURCE_EXHAUSTED; niedostępność DB/sieci: UNAVAILABLE; upływ RPC: DEADLINE_EXCEEDED/CANCELLED. Te statusy nigdy nie dowodzą braku COMMIT. Agent zachowuje frozen bytes i retry, jeżeli fence pozostaje aktywny. ACK wiąże epoch/parking/gen/run/index/hash; obcy/niezgodny ACK nie przesuwa lokalnego checkpointu. Usunięcie spool dopiero po trwałym zapisie checkpointu ACK; crash po ACK przed checkpoint oznacza bezpieczny duplicate.

Przy dwóch writerach grant nie jest automatycznie wykradany: drugi dostaje odmowę; transfer/expiry pod tym samym lock zwiększa generation, zamyka run i wycofuje projekcję. Unique inbox nie zastępuje fence. Ingest i transfer współbieżne: poprzedni commit może liniowo poprzedzić transfer, ale **żaden** stary writer nie zatwierdzi zapisu po commit zmiany generacji. Dla przyszłego grupowego scope wielu parkingów potrzebna osobna atomowa authority i uporządkowane blokady; v1 profil jednostki jednego parkingu nie przyjmuje wieloparkingowego snapshotu.

### Ograniczenia dowodowe journalu

Bieżący v2 + zgodny kompletny rekord jawnej pary dowodzi odczytania atomowo widocznego snapshotu o tej tożsamości. Raw snapshot trzeba zachować od razu; obiekt `journal.snapshot` nie przechowuje oryginalnego formatowania jego pliku. Write-ahead N+1 przy currentN pozostaje niepotwierdzony. Po błędzie append/replace zaakceptowany writer jest fail-stop; nowy run nie potwierdza ostatniego replace starego run.

Dla zaufanego niezmienionego writera późniejszy rekord **w tym samym run** pozwala warunkowo wnioskować o zakończeniu poprzedniego wywołania według programu (po błędzie nie mógłby kontynuować). Nie dowodzi jednak posiadania oryginalnych bajtów wcześniejszego pliku, czasu odczytu przez Agenta ani kompletności obserwacji w świecie. Ten protokół nie promuje takiej implikacji do transportowej certyfikacji oryginalnego snapshotu. Agent publikuje tylko uchwycone spójne pary; pominięte indeksy to history_gap, nawet gdy journal zawiera ich pełne obiekty.

Nie wolno odbudować v1 identity, wysłać tail jako current, wybierać po timestamp/max index lub domniemywać kompletności po reconnect. Własny spool i backend inbox dowodzą wcześniejszych **dostarczonych/zaakceptowanych** bytes; utraconego spool nie odtwarza się przez ponowną serializację journal. Rotacja zamkniętych runów respektuje durable checkpoint i manifest archiwum. Missing/truncated/replaced journal lub luka w inode/offset → jawny gap i resync; current bez wymaganego rekordu nie przechodzi pełnej walidacji. Agent nie obcina/naprawia aktywnego journal i nie przejmuje flock writera. Błąd pełnej linii nie jest pomijany. Niekompletny tail jest oczekiwaniem ograniczonym timeoutem.

### Retry, credits i limity

Propozycje profilu do M2.1: snapshot4MiB, metadata64KiB, cała wiadomość6MiB, max4 in-flight oraz max16MiB sumy envelope per parking (oba warunki), osobny bounded control budget. Dla wiadomości >credit16MiB nie ma wyjątku. Journal lokalny: max16MiB kompletnej linii, odrzucenie/alarm zamiast truncation; deployment niepasujący do profilu nie jest aktywowany. Spool128MiB/parking, globalnie512MiB/agent i jawna quota run logs; quota nie blokuje withdrawal.

Credit odnawia dopiero przetworzony receipt; maksymalnie jedna kolejna uchwycona spójna para pending poza zamrożonym spool. Coalescing usuwa wyłącznie jeszcze niewysłane, nieutrwalone kandydaty i zapisuje gap; nie zmienia publikacji będącej w retry. Odczyt journal i walidacja mają własne byte limits i pracują poza pętlą asyncio; aio objects pozostają w jednym thread. Backoff z jitter0.5..30s, brak transparentnego replay side-effecting stream przez bibliotekę. Wycofanie lokalne i deadline są niezależne od backoff. Heartbeat co3s/lease15s to osobna liveness; source freshness5s może wymusić wcześniejszy fence. Opóźniona wiadomość nie dostaje nowego source TTL.

Timeout całego streamu jest operacyjny (np.30min z rozłożoną odnową), nie timeout pojedynczego ACK; brak postępu receipt5s powoduje zamknięcie strumienia, retry przy aktywnym fence. Równoległy task odbiera ACK, żeby write/read nie zablokowały się wzajemnie. Kolejki limitowane bajtami i liczbą, poza tym limity liczby parkingów/streamów na grant. Kompresja początkowo wyłączona, jawna odmowa nieoczekiwanego grpc-encoding przed kosztownym decode w produkcji; ewentualny profil gzip wymaga limitu **rozpakowanego** rozmiaru i pomiaru CPU. Nie ma automatycznej gwarancji pojemności dzięki HTTP/2.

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

Lease odnawiany samym heartbeat **nie zmienia source_deadline ani zapisanego effective_valid_until wiersza**. Odczyt może ten termin skrócić, ale nie przelicza go w górę po heartbeat/ACK/reconnect. Nowa publikacja nadal jest ograniczona oryginalnym deadline dowodu Engine; wcześniej wycofany run pozostaje fenced. Nieznana/za duża niepewność, nierealistycznie przyszły `published_at` lub cofnięcie zegara → unknown i alarm. Oprócz UTC procesy używają monotonicznego timera: raz przekroczonego deadline w danej projekcji nie cofa zmiana zegara. Po znaczącej korekcie czasu resetują stan i wymagają nowego run. Klient dostaje czas serwera i pozostałe TTL, używa monotonii; po uśpieniu karty/urządzenia pobiera nowy snapshot, nie odnawia licznika.

Wygaśnięcie slotu w poprawnie działającym źródle obsługuje Engine. Dodatkowe **wygaśnięcie transportu** (snapshot >5 s), lease, konflikt tożsamości lub awaria agenta powoduje fencing run i withdrawal. Początkowo recovery wymaga nowego run/generation dla jednostki parkingu, zaczynającego od unknown. Jest to świadomy konserwatywny koszt: qualified snapshot nie zawiera dowodu sekwencji per slot, więc samo nadejście nowszego heartbeat starego run nie może dowodzić nowej obserwacji. Pozwala uniknąć dopisywania drugiego watermarku temporalnego w backendzie.

Zerwanie SSE pojedynczej przeglądarki nie restartuje silnika. Klient wygasza swoje dane, następnie pobiera aktualny stan od działającego backendu. Nie może przywrócić zapisanej starej odpowiedzi ani przesunąć jej TTL. API przy każdym GET ponownie filtruje terminy, nawet gdy watchdog lub SSE są opóźnione.

`unknown` to brak obecnego kwalifikowanego rozstrzygnięcia; `stale` w API to prezentacyjny stan wygasłego poprzedniego rozstrzygnięcia. Backend nie zmienia Engine enum przez dopisanie stale do source JSON. Publiczna `quality` rozróżnia trust/źródło i ważność, bez sztucznego procentu pewności.

## 5. Sterowanie i aktualizacja mapy

Control stream z sekcji3 zastępuje dawny `/agent/v1/*`. Agent nie uruchamia FastAPI. Backend zapisuje desired deployment i command_id transakcyjnie; wznowienie streamu rekoncyliuje desired/observed po epoch i generation. Identyczny command_id/payload jest idempotentny, zmiana treści daje konflikt. Certyfikat nie nadaje uprawnień approve.

Aktywacja nowego config/map: najpierw withdrawal/fence, następnie dostarczenie zatwierdzonych pinów, stop jednostki parkingu, nowy run/session, nowa pełna publikacja unknown, dopiero nowe kwalifikowane obserwacje. Brak pliku/hash mismatch/start failure pozostawia unavailable i audyt operacji, nie rollback starego free. Obecny Engine nie wspiera hot reload ani zdalnego per-camera start/stop: zmiana manifestu restartuje jednostkę parkingu. SIGTERM, proponowane15s grace, potem koniec grupy procesu; unieważnienie backendu poprzedza oczekiwanie. Routing/config/zarządzanie secret_ref mają typed kontrakty do doprecyzowania przed M4/M5; nie są wykonywane w M2.0.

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

Aktualny projekt agregacji/retencji: [M2.0 w architekturze](ARCHITEKTURA.md#m20-historia-agregacja-i-retencja). Nie obowiązuje dawna propozycja90 dni szczegółów. Źródłowe fakty poniżej określają wymagane informacje, nie obowiązek przechowywania każdego renewal jako osobnego trwałego wiersza na zawsze.

Historia biznesowa nie jest replay SSE ani surowym JSONL Engine. Od pierwszej implementacji ingest zachowuje kompaktowe fakty z niezmiennym `event_id`, rosnącym **history_sequence per parking niezależnym od restartów publicznego stream**, `event_version`, `recorded_at`, `effective_at` i czasem/domeną źródła. Kontekst przypina map/config/graph revision i hashe, run/generation/session, authority oraz kwalifikację i pochodzenie `live|replay|test|demonstration`. Sama nazwa qualified z testowego replay nie trafia do raportu biznesowego live.

Typ faktu to zmiana stanu, odnowienie ważności, expiry/withdrawal, source health, history gap lub aktywacja konfiguracji/rejestru miejsc. Payload ma dotknięte `(parking_id,slot_id)`, wynik i termin oraz odpowiedni powód; odnowienia są batchowane. Nie dodajemy kopii raw inference, obrazu ani identyfikacji kierowcy. Dłuższy okres bez zmiany state nadal wymaga informacji o przedłużaniu ważności, inaczej statystyki nie odróżnią działającej kamery od wygasłego dowodu.

`effective_at` nie udaje dokładnego czasu fizycznego przyjazdu. Dla expiry jest oryginalnym deadline; dla innej zmiany jest czasem obowiązywania opublikowanego rozstrzygnięcia wraz z deklarowaną niepewnością. Fakty spóźnione zapisujemy z odrębnym recorded_at. Duplikat retry nie tworzy drugiego faktu. Gap w źródłowych publikacjach zostaje w historii także wtedy, gdy pełny snapshot przywróci bieżącą spójność: nie znamy pominiętych przejść i nie odtwarzamy z nich rotacji. Source-health i przyczyna withdrawal pozostają obok samego unknown.

Przynależność slotu do obszaru/sektora/poziomu i okres jego aktywności wynikają z przypiętej historycznej rewizji, nie z dzisiejszego katalogu. Zmiana konfiguracji zamyka poprzedni przedział. Przy braku pokrycia lub przy awarii pozostaje czas nieznany; nie zaliczamy go do free ani do potwierdzonego postoju. Osobne publiczne SSE może zostać zredukowane/coalesced, ale trwała historia zapisuje każdy przyjęty fakt o stanie/ważności i jawne luki źródła.

Przyszły worker odczytuje fakty po checkpointach i zapisuje agregaty/upsert wraz z checkpointem atomowo. Jego opóźnienie jest jawne. Brak workera nie blokuje runtime; nie ma synchronicznego wywołania Analytics w ingest i nie liczymy statystyk w triggerze. Rotacja w pierwszym wariancie będzie mogła oznaczać wyłącznie obserwowane cykle zajęcia w ciągłym kwalifikowanym pokryciu, bez łączenia cykli przez unknown i bez założenia, że occupied→occupied oznacza ten sam pojazd. Szczegóły metryk, interfejsów i ekranów modułu pozostają poza tym etapem.

## M2.1 — wykonawczy profil Agenta i autoryzowana korekta control

Kandydat implementacji jest w `apps/engine-agent`, instrukcje i pełny model awarii
w jego README. Engine/source v2 nie zmieniły się. Deployment używa istniejącego
multi-camera CLI również dla jednej kamery, z dokładnie jednym parkingiem i
oryginalnymi bajtami current; nie aktywuje samodzielnego live CLI.

Ujawniona luka v1: AgentFrame nie zawiera withdrawal, a ControlAgentFrame ma tylko
hello/result. Zamknięcie strumienia nie odróżnia terminalnego wycofania od
przejściowego przerwania z prawem resume. Wycofania nie wolno kodować jako
fikcyjnego source ani niezamówionego CommandResult. Użytkownik osobno autoryzował
minimalne rozszerzenie i jego testy 11 grudnia 2026.

Dodano unary `AgentControl.Withdraw` na niezależnym control channel, poza credits
publikacji. Nie zmieniono istniejących RPC ani source schema. SessionGrant musi
jawnie ogłaszać `withdrawal_supported`; brak capability blokuje aktywację Agenta
M2.1. Capability obejmuje też korelację `LeaseStatus.heartbeat_sequence` z wysłanym
heartbeat. Sam remaining_ms bez korelacji nie pozwala liczyć odnowienia od czasu
późniejszego heartbeat. Odpowiedź liczy lokalny deadline od skorelowanego send,
konserwatywnie uwzględniając czas transmisji/locku; spóźniona odpowiedź nie ożywia
wygasłego lease.

WithdrawRequest zawiera request_id, agent/epoch/parking, presence generation,
lease/session, run i zamknięty reason enum. Dokładne bytes i SHA256 są utrwalane;
retry jest identyczne. Backend M2.2 **musi** hashować oryginalny wire slice przed
parsowaniem, autoryzować mTLS enrollment/scope, blokować authority w przyjętym
porządku, ponownie sprawdzić pełny target i atomowo fence/withdraw. Nie wolno
wycofać nowszej sesji żądaniem starego targetu. Pusty run jest dozwolony tylko
przed jego związaniem; wskazany run przy jeszcze niezwiązanym STARTING może
identyfikować planowany run tej samej sesji. Odpowiedź zawiera request_id, hash,
WITHDRAWN/ALREADY_WITHDRAWN/TARGET_FENCED i commit_sequence. Pierwsze dwa po trwałym
COMMIT; TARGET_FENCED potwierdza istniejący trwały fence, nie modyfikuje nowego
ownership. Powtórzenie request_id o innych bytes to konflikt. Przy partycji sieci
brak potwierdzenia nie jest udanym withdrawal; Agent zatrzymuje lokalną jednostkę,
backend nadal obowiązkowo wygasza source/lease. To kontrakt M2.2, nie wdrożony
produkcyjny ingest w M2.1.

Kontrolowane START/STOP/RESTART mają pusty request i desired_revision równy
lokalnemu SHA256 immutable manifestu. Typed payloads konfiguracji/routingu nadal
nie istnieją i nie są wykonywane. Wynik APPLIED oznacza wykonany lifecycle, nigdy
kwalifikację CV. Nieukończone po crash command_id zwraca INDETERMINATE bez replay
side effect. STOP/RESTART próbują withdrawal przed oczekiwaniem na proces;
START wymaga backend grant, a fresh restart nowej generacji/session/run.

Spool jest prywatnym SQLite z FULL synchronous rollback journal; nie zastępuje
bazy ingest ani testów PostGIS. Trwałe potwierdzenia są porządkowane po lokalnym
prefiksie wysyłki; checkpoint/delete są atomowe. Niezgodny/non-committing ACK
zachowuje bytes i zatrzymuje jednostkę. Fenced stare sesje pozostają w kwocie jako
prywatna kwarantanna; nie są przepinane do nowej authority. Limity, fail-closed
profile, clock attestation i brak automatycznego kasowania dowodów opisano w
README Agenta. Pilotaż/WAN, revoke/rotation i pełny wire/source validator backendu
pozostają M2.2/M3.2 zgodnie z N2/N3.

### M2.2 / M2.3 — powiązanie z implementacją

Wykonawczy kandydat w `apps/api/Modules/EngineIntegration` realizuje powyższy kontrakt bez zmiany zaakceptowanego Protobuf ani źródeł Engine/Agenta. `StrictWire` zachowuje wejściowe bajty przed parserem last-wins; fingerprint dotyczy exact envelope. `IntegrationStore` i migracja współdzielą transakcyjne authority/inbox/current/facts/outbox oraz trwały ledger withdrawal. Wersja transportu 1 nie negocjuje dodatkowych nieznanych pól. Implementacja historii jest w `Modules/OccupancyHistory`; wymagania kwalifikacji pozostają nadrzędne. [Profil operacyjny](../operations/ENGINE-INGEST.md) opisuje parametry i zakres niezależnego review.

## M3.1 — wykonany profil pełnych zastąpień (12 grudnia 2026)

Wykonany runtime OpenAPI jest nadrzędnym opisem obecnych DTO:
`contracts/public/v1/openapi.json`. Sekcje6–7 opisują także opcjonalne delty; obecny
minimalny profil emituje pełne `snapshot` (≤8MiB), `heartbeat`, `map_changed` i
`reset`, bez `availability_changed`. JSON `data` tych zdarzeń ma wygenerowane typy
`AvailabilitySnapshot`, `AvailabilityHeartbeat`, `AvailabilityReset`; map_changed
używa reset payload. Nagłówek Last-Event-ID jest opisany w wykonywanym OpenAPI.

Snapshot zawiera także audience, configuration_revision, map_url, area/level/sector
przy slocie i podsumowania poziomów/obszarów. Istniejące DTO parkingu ma podsumowanie
availability. SSE sekwencjonuje trwałe pełne zastąpienia; może scalać kilka przyjętych
publikacji do jednego aktualnego zastąpienia. Historia biznesowa nadal zachowuje
wszystkie zaakceptowane fakty. Replay pełnych zastąpień sprawdza aktualny kontekst,
stan i oryginalne terminy; nie odtwarza dawnego FREE ponad nowszym zajęciem lub
withdrawal. Brak bezpiecznej podstawy daje reset/GET, bez obietnicy exactly-once.

Publiczny stream epoch jest odrębnym losowym ID, nie prywatnym backend_instance ani
installation_epoch. Cursor jest chroniony Data Protection i związany z parkingiem,
audience, epoch i wersją projekcji. Wykonany replay zachowuje15min lub1024 wiersze lub
32MiB/parking. Resume floor i usuwany prefiks zmieniają się atomowo. Po kompakcji
base event cursora może już wymagać pełnego GET. Opóźniony GET nie nadpisuje cache
SSE: cache ma jednego właściciela, worker projekcji, a nowszy cursor GET oczekuje
na ograniczony handoff do subskrypcji. Każdy parking ma osobną pętlę odświeżania.

GET odczytuje spójny MVCC stan niezależnie od workera i ponownie filtruje czas przy
serializacji. SSE ponownie sprawdza najnowszy kontekst oraz deadline **po** czekaniu
na limit writerów, bezpośrednio przed serializacją. Wymogi klienta z ADR015, w tym
RTT/niepewność czasu, exclusive deadline i czyszczenie stanu po background, pozostają
obowiązkowe. Controlled replay nie jest przeliczany na świeży host_utc estimate.

[Uruchomienie, limity, health/diagnostyka, checkpointy i recovery](../operations/PUBLIC-AVAILABILITY.md).
M3 nie dodaje operator approval, Identity, publicznej analityki ani nowego writera
konfiguracji. Historyczne N01–N03 pozostają bramką przyszłych workflow M4.

## M4 — wykonane kontrakty operatorskie

Wykonany kontrakt ma źródło w runtime `/openapi/v1.json`, eksport
`contracts/public/v1/openapi.json` i generowany `contracts/generated/public-v1.d.ts`.
[ADR019](adr/019-identity-configuration.md) oraz [instrukcja](../operations/OPERATOR-MANAGEMENT.md)
opisują sesje, role, CSRF/Origin, RLS, granice i pełny przebieg. Nowy szkic jest
jednoparkingowym SpatialMap + dokładne `settings_utf8`; ma wersję/hash/ETag i
nie zmienia katalogu. Zatwierdzenie wiąże tę konkretną wersję i komentarz.
Aktywacja jest atomową transakcją backendu, ma UUID operacji, wycofuje poprzednią
dostępność. Oddzielny `catalog_status` nie oznacza runtime `active`.
Runtime wymaga zgodnego desired/observed i durable commit snapshotu Agenta;
nie oznacza kwalifikacji live.
Oryginalny lokalny importer demonstracyjny nadal obsługuje wspólne mapy.

Operator API obejmuje parkingi/permissions/cameras, walidację, listę/tworzenie/
edycję/odczyt szkiców, approval, deployments/operations, history, runtime-binding
oraz start/stop/restart i odczyt wyników commands. Kamery/tożsamości i ich piny są
rejestrowane przez pełny zatwierdzany szkic. GET/PUT
`/drafts/{draftId}/runtime-package` pozwala przygotować i odczytać dokładny
pakiet przed approval; decyzja wiąże jego SHA256. Aktywacja kolejkuje typowany
`APPLY_CONFIGURATION` oraz desired generation w istniejącym gRPC control.
`AgentControl.GetConfigurationArtifact` dostarcza maksymalnie 32768 bytes na
porcję, z deployment UUID, SHA256, offset i total, do 16 MiB całości.
`ConfigurationPackage` zawiera source-profile SHA256, mapę, konfiguracje kamer,
trust i authorities; nie zawiera źródeł, ścieżek poleceń, interpreterów ani sekretów.
`Command.configuration` wybiera deployment/package/config-revision;
`CommandResult.observed` ma piny map/config, manifest SHA, sesję, run i durable
commit_sequence. OpenSession wiąże deployment/package/desired generation z grantem.
Backend sprawdza te dane względem aktualnego katalogu, authority i inbox.
Stany: `awaiting_configuration`, `reconciling`, `active`, `activation_failed`,
`inactive`, `unavailable`, `superseded`. Retry `/deployments/{id}/reconcile`
tworzy nową generation. ROUTE i opaque request nadal nie są wykonywane.
Legacy runtime-binding nie zastępuje zarządzanego pakietu.

Admin API obejmuje konta, access, password reset, przypisania parkingów (PUT/DELETE),
tworzenie prywatnego parkingu i globalny audyt. Auth obejmuje csrf/login/logout/me,
zmianę hasła oraz TOTP setup/enable; logowanie z włączonym TOTP wymaga kodu.
Katalogowy audience parkingu jest wybierany przy utworzeniu i nie jest zmieniany
importem. Zmiana timezone wymaga nowej konfiguracji; PATCH parkingu może zmieniać
nazwę/adres/lokalizację/publikację. Historia konfiguracji używa jawnego `after`
(exclusive audit ID) i limitu 1–100, zawsze z parking scope. To nie jest publiczna
historia surowych obserwacji ani Analytics.

Logout unieważnia wszystkie sesje konta przez security stamp. Receipts credentials
używają HMAC z kluczem poza DB; migracja usuwa stare szybkie hashe. Błędy mediatype
415 i rozmiaru 413 mają ProblemDetails (`unsupported_media_type`,
`request_too_large`) i są obecne w wykonanym OpenAPI/TS.

## M5 — executed Routing API and typed control

M5 implementation is specified by [ADR020](adr/020-routing-navigation.md) and
[operations](../operations/ROUTING.md); the actual OpenAPI/TypeScript includes
`GET /parkings/{parkingId}/routing`, `POST .../routing/routes` and
`POST .../routing/revalidate`. No reservation is created. Responses carry exact
map/source/settings/configuration pins, selected approved entrance, OSRM dataset
pin, separate WGS84 road geometry and frame/level-aware internal points. Public
capabilities include allowlisted graph topology without edge source provenance.
The original SpatialMap and Engine schema remain unchanged.

Optional `routing` is part of the existing exact M4 settings document. Approval
and activation bind its Engine graph1, entrance→road/node binding and closures;
settings SHA256/configuration revision are the closure revision. A new approved
revision is required to change them. Limits:8 entrances,128 nodes,512 edges,
64KiB settings,128 candidate slots. No virtual edge or georeferencing is inferred.

`Command.routing` field10 contains `RoutingQuery`; `CommandResult.routing` field7
contains `RoutingResult`, defined in the single integration.proto. Queries pin
map bytes/configuration/settings and carry graph, closures, entrance and fresh
candidate deadlines/trust. They are read-only and use the installed base Engine
map; no inference or process lifecycle action is part of ROUTE. The Agent's
control receive ceiling becomes256KiB, its bounded result remains<=64KiB. Old
strict Agents reject the new field; missing/rejected facade returns entrance-only.
No existing field number, RPC signature or source publication semantics changes.

OSRM uses fixed private origin/car/MLD,3s requests, snap limits, bearing and
approach, configured region and bounded GeoJSON. Planning has a30s overall
budget,6s Agent commands, concurrency4/process and default20 requests/min/IP.
A race gets at most one retry, then409 `availability_changed`. The backend checks
the returned directed approved edges, closures, cost and eligible target.
Revalidation tokens bind audience/parking, pins, entrance, authority safety key,
target/trust and min(30s, ORIGINAL source deadlines). Tokens never extend expiry.
Qualified FREE is eligible only in the live audience; demonstration must be
explicit, confirmed, non-held and unexpired. UNKNOWN/stale/occupied never become
live FREE. Plans remain `travel_plan_demonstration`, including routes to qualified
observations. Field navigation approval is a separate unmet operational gate.

## M6 execution note — 13 December 2026

The Angular application consumes `contracts/generated/public-v1.d.ts`, generated
from the executed OpenAPI. Its availability implementation uses the accepted
M3.1 full-snapshot SSE profile, conservative server-clock bounds, original
absolute expiry, matching immutable maps and reset/reconnect/background
invalidation. Heartbeats never renew state. Public driver coordinates/tokens
and authentication secrets remain memory-only.

The only new HTTP surface is GET
`/api/v1/operator/parkings/{parkingId}/deployments`, returning the latest 50
`DeploymentDto` values in descending configuration revision order. It requires
the same authenticated parking read scope/RLS as GET operation-by-ID and is
no-store. It exposes the existing catalog/desired/observed/failure projection,
not an alternate status model or writer. Unknown/unassigned parking is hidden;
no history permission is required to recover a current operation after reload.
Locally produced apply/start/stop/restart deadlines are floored to microseconds
before both DB and Protobuf writes, preserving the existing strict time parser.
No source timestamp or qualification rule is relaxed. [ADR021](adr/021-frontend-interactive-map.md).


#### M6 correction: authoritative account security state

Authenticated `UserSession` returned by login and `/api/v1/auth/me` includes the
required boolean `mfa_enabled`, read from the current Identity user's
`TwoFactorEnabled`. No authenticator secret or recovery data is added to this
projection. Password change retains the existing
`password_changed_sign_in_required` response and backend sign-out; the frontend
must discard its session, CSRF token and pending mutation keys and require sign-in.

## Local driver guidance

[ADR 023](adr/023-local-guidance.md) defines optional M4 routing links,
revision-bound public plans, RoutingQuery field 9 and local private camera
frames. The generated public v1 schema includes the three additional GETs.

## Parking history and driver actions

Public routing capabilities add enabled links (display name, node, revision-bound path).
RouteRequest.road_only defaults to false. True selects an approved road entrance through
OSRM and omits the internal request. The global driver screen uses this option.
The local screen continues to use [ADR 023](adr/023-local-guidance.md).

GET /api/v1/operator/parkings/{parkingId}/occupancy-history?hours=168&mode=inferred
uses Identity, history permission and parking RLS. Hours are 24 or 168, with 720 also available in synthetic mode. Modes observed
and inferred read the current catalog revision and audience. The most recent reduced
recording is isolated by replay run. History is asynchronous and never supplies
current availability. Synthetic mode is available only in the demonstration audience.
It builds intervals in memory for the seven days starting 7 December 2026 in parking
time. The 24-hour option selects the end of that week. No persistence or ingest path.

ParkingReport returns clipped half-open intervals and M2.3 duration buckets in
microseconds. The archived collection contains separately verified overlapping
whole buckets and must never be added to the clipped view. No transitions are
reconstructed from retained summaries. Hourly boundaries are UTC, local days use
the reducer's archived rules. Occupancy divides occupied duration by occupied plus
free. Coverage divides known duration by period duration times configured spaces.
No known time means no occupancy value. Requests cover up to 128 current spaces
and 20000 combined stored rows. Larger requests fail explicitly with HTTP 422.
Apply deploy/compose/management-role.sql via the standard M7 launcher after migrations.
