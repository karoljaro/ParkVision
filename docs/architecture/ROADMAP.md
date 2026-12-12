# Roadmapa implementacyjna v0.4

| Etap | Zakres | Bramka |
| --- | --- | --- |
| M0 | .NET11/EF11/Npgsql11, PostGIS18.7/3.7.0, lockfile, health, fixture i OpenAPI/TS6 | Rzeczywisty build/publish/test, migracja/update/drift/script/restore, SDK i runtime containers, walidacja OpenAPI |
| M1 | Katalog, rewizje i członkostwo slotów, import SpatialMap, publiczna projekcja, wyszukiwanie/ETag | PostgreSQL integration, dwa parkingi i kolizje ID, immutable bytes, scope, geografia warunkowa, brak Engine delta |
| M2 | Pełny agent/ingest, lease/fencing, bieżąca dostępność i kompaktowa historia | ADR017 source v2; najpierw review M2.0/ADR018, potem clocks/expiry/recovery/restore i budżet historii |
| M3 | SSE/replay/reset i klient synchronizacji | Opóźniona transmisja, stare deadline, reconnect/background, bounded byte queues |
| M4 | Identity, operator, import szkiców/approval/aktywacja | Uprawnienia i parking scope, CSRF, audyt, RLS przed wielodostępnym wdrożeniem |
| M5 | Routing OSRM i fasada istniejącej biblioteki Engine | Wjazdy/kalibracja, piny i ponowna walidacja celu |
| M6 | Angular i mapa | Typy z kontraktu, jawna jakość, dostępność, pomiary mobilne |
| M7 | Operacje, backup, metryki i release | Próby odtworzenia i ograniczenia field/live |
| Później | Parking Analytics | Osobny prywatny worker i agregaty, historia M2, brak analityki w ścieżce kwalifikacji |

M0 jest obowiązkową bramką przed implementacją M1. Kolejne etapy nie są dorozumianie autoryzowane. Raport wykonania i dokładne dowody są poza repozytorium. Demonstratory Collingwood/ClearPix nie mają zatwierdzenia terenowego ani kwalifikowanej dostępności. Katalog zachowuje IANA timezone i niezmienny kontekst konfiguracji członkostwa; właściwe zdarzenia są M2.

## Package 2 — wykonawczy podział po M2.0

M2.0 jest wyłącznie architekturą/eksperymentem ([ADR018](adr/018-grpc-integration.md)). Poniższe milestone'y nie są dorozumianie uruchomione. Source identity dostarcza zaakceptowany Engine0.3.3/ADR017; dawna bramka A01 v1 nie blokuje już v2, ale v1 nadal nie otrzymuje identity. Wspólne wymagania: F01–F05/F01-R1, R01–R04, parking-scoped authorization, brak implicit live/replay promotion, limity CPU/RAM/bytes i żadne odnawianie dowodu przez transport. Logi i raporty wykonania poza repo.

### M2.1 — Agent, źródło v2, stream i spool

- **Cel / zakres:** odrębny Python Agent bez FastAPI/ML; nadzór istniejącego CLI, immutable manifest, jednostka jednego parkingu, inkrementalny journal reader, exact current bytes, frozen envelope, trwały spool i checkpoint; klient publication/control gRPC z mTLS, credits i reconnect. Odczyt nie naprawia aktywnego journal.
- **Zależności:** niezależny odbiór M2.0; przypięty toolchain/kontrakty; testowy backend zgodny z protocol; jedno-parkingowe artefakty demonstracyjne z uczciwym provenance. Nie dzielić wieloparkingowego snapshotu transportowo. Reużyć obecne validators, pełna walidacja source kind/payload zamiast własnego wyliczania kwalifikacji.
- **Funkcjonalne / NFR:** snapshot4MiB/metadata64KiB/message6MiB; max4 i16MiB in-flight/parking, bounded journal/spool/global quota; osobny odbiór receipts; blocking I/O poza asyncio thread, żadnego Torch. Piny i pełne ID/session; immutable forwarded_at, U, gap. Restart Agenta fences starą jednostkę, nie odtwarza registry.
- **Niezmienniki:** tylko odczytana atomowa para stanowi publikację; identyczny retry; checkpoint ACK po durable local fsync; v1 odrzucony bez identity; żadnej utraty historii bez jawnego gap. Coalescing nie modyfikuje zamrożonej/wysłanej publikacji.
- **Akceptacja / testy:** realny Engine writer z fault injection przed/po append/replace/fsync; currentN/journalN+1; missed intermediate; run transition; truncated tail, malformed full line, inode rotation/truncation i symlink; crash spool fsync/ACK/checkpoint; maxuint64, Unicode/composite collisions, quotas, kontrolowany backpressure, mTLS i autoryzacja obcych scope; stopped/failing Engine wycofuje dane. Sprawdzić stop i SIGKILL bez zawieszenia asyncio.
- **Dowody:** wykonane transkrypty source identities/hash/spool/checkpoint, fault matrix PASS/FAIL/BLOCKED/NOT EXECUTED, RSS/queue/age/CPU, dwa parkingi izolowane jako dwie jednostki, brak zmian Engine/runtime. Echa testowego backendu nie nazywać durable ACK.
- **Odpowiedzialność / poza zakresem:** Agent dostarcza/nadzoruje, nie kwalifikuje; bez produkcyjnego ingestu, DB agregacji, SSE, Identity UI i konfiguracji/route commands M4/M5.

### M2.2 — ingest, idempotencja, durable ACK, lease i fencing

- **Cel / zakres:** EngineIntegration w istniejącym monolicie, osobny listener HTTP/2+mTLS, enrollment/grants i prywatna rola DB runtime, pełny walidator wire/envelope/source/pins. Migracje authority/backend-instance/inbox/current/history facts/outbox/checkpoints z numeric uint64. Oryginały i fingerprinty prywatne. Pierwsze poprawne envelope STARTING atomowo wiąże nowy run z nową generation; kontynuacja jest osobnym jawnie sprawdzanym warunkiem.
- **Zależności:** M2.1; projekt migracji zgodny z M1; N01–N03 przeanalizowane wobec nowych writerów. Nowy writer konfiguracji wymaga domknięcia tamtych gwarancji; sam runtime nie dostaje DML do katalogu. Zewnętrzny installation_epoch provisionowany przed ingress.
- **Funkcjonalne / NFR:** authority row locks i recheck po czekaniu; atomowy inbox/projection/facts/outbox; ACCEPTED po synchronous COMMIT, DUPLICATE bez zmiany TTL/historii; jawne conflict/stale/fenced/rejected i retry_after; grant/renewal/transfer w tym samym porządku lock. Readiness dostępności osobno od katalogu. Bounded validation concurrency i DB pool; żadnej inferencji w API.
- **Niezmienniki:** stary writer nie zatwierdza po zmianie generation; epoch chroni partial/full restore; nowy proces backendu wycofuje stare runtime przed otwarciem ingress; UTC+monotonic wykluczają resurrection; duplicate nie odświeża receipt/deadline. All slot set i scope zgodne z rewizją, bez podmiany nieobecnych slotów dawnym free.
- **Akceptacja / testy:** prawdziwy PostgreSQL/migracje i runtime rola, dwa równoczesne agenty, renewal/ingest/transfer race, błąd przed COMMIT i po COMMIT przed ACK, network cancel podczas commit, conflicting full envelope, unknown wire/enum/presence, hash/JSON duplicate keys/limity/głębia/UTF-8; nowe run i obce camera/session/pins; exact expiry ±1µs i F01-R1. Rollback UTC i za duże U. Backend restart oraz pełny/częściowy restore ze starymi leases/testem obu hostów.
- **Dowody:** transakcyjne odczyty/lock timelines i liczniki skutków, trwały ACK+hash, brak dodatkowego faktu dla duplicate; powtarzalne baseline migrations/restore; metryki p50/p95/p99 replace→COMMIT (monotonic clock dla lokalnego testu, osobno clock uncertainty zdalnego). Kontrola privacy i roli DB; lokalny PoC ledger nie zastępuje tych testów.
- **Odpowiedzialność / poza zakresem:** backend jedynie ogranicza kwalifikację; bez drugiego temporal/fusion, publicznego API dostępności/SSE, produkcyjnego history worker/retencji i nowych approved configurations.

### M2.3 — historia, agregacja, retencja i wydajność

- **Cel / zakres:** wdrożyć zatwierdzony po porównaniu wariant historii, ograniczony reducer i trwałe summaries, checkpoint/dirty windows, manifest weryfikacji partycji i bezpieczny cleanup. Początkowo BackgroundService monolitu z ograniczonym budżetem; odrębny proces dopiero z dowodem potrzeby.
- **Zależności:** M2.2 i rzeczywisty rozkład state/deadline/rozmiarów; przegląd projektu [historii](ARCHITEKTURA.md#m20-historia-agregacja-i-retencja), decyzja okresów/grace/quota i wymaganych trwałych miar. Brak automatycznej akceptacji wariantu mieszanego lub24–72h.
- **Funkcjonalne / NFR:** qualified durations obok unknown/stale/gap/coverage i observed/inferred; końce w oryginalnym deadline, UTC + pinned timezone/tzdb, map/config membership history; late/correction revisions, idempotent restart i MVCC high-water. Partycjonowanie recorded_at i osobny dedup inbox. Nie liczyć czasu na podstawie liczby publikacji.
- **Niezmienniki:** sumy rozłącznych slot-time = configured interval w każdej rewizji, brak free z przerw; przedział nie łączy expiry/session/revision/authority; checkpoint i wynik atomowe, żadnego DROP przed niezależną reprodukcją i brakiem dirty zakresu. Po utracie źródeł jawny limit rekonstrukcji/korekt.
- **Akceptacja / testy:** oracle ręcznie oznaczonych osi czasu vs fakty i agregaty; renewal przed/po expiry, missed publications/gaps, częste state changes, multiple authorities, config change, spóźnienia przed i po seal, crash po batch commit i między detach/drop, równoczesny ingest/reducer/retention, zegary/DST23h/25h i offsety minutowe, backup→restore→odtworzenie agregatów przed cleanup. Weryfikacja dwóch implementacji obliczenia sum na zachowanych źródłach.
- **Dowody:** rzeczywiste role DB i pomiary rozmiaru heap/index/TOAST/WAL/backup/restore, sustained load mały/pilot/rozszerzony i hot parking; CPU/RSS/p95 ingest z workerem i bez; quota/disk-full bez pozytywnego stale free; harmonogram i recovery procesu. Powtarzalny raport uzasadniający wybrany wariant, nie wyłącznie benchmark ciągłego state.
- **Odpowiedzialność / poza zakresem:** historia dokumentuje obserwowany stan, bez identyfikacji pojazdów, rzeczywistego czasu ekspozycji czy zgadywania rotacji. Bez ekranów Analytics i publicznych statystyk; nie zmienia progów Engine.

### M3.1 — publiczne availability REST i SSE

- **Cel / zakres:** bezpośrednio na osobnych publicznych DTO: parking/poziom/slot, qualified vs estimate, map/config pins, scope-safe cursor i publiczna projekcja; durable replay/outbox, reset i atomowe subscribe od cursor, bounded queues bajty/liczba. Bez expose source/proto.
- **Zależności:** M2.2; dla pełnego odbioru Package2 także M2.3. M1 katalog i audience projection pozostają źródłem scope; istniejący OpenAPI design nie jest wykonanym endpointem.
- **Funkcjonalne / NFR:** snapshot do8MiB, delta256KiB, oryginalne effective_at/deadline i konserwatywny remaining TTL; nowe free nie powstaje przez replay. Last-Event-ID vs after i parking/epoch/version validation, nowe mapy resetują UI; filtr ważności przy każdym GET/serializacji niezależnie od watchdoga.
- **Niezmienniki:** publiczna allowlista, żadnych kamer/RTSP/envelope; unknown nie jest full/free; cursor nie pozwala przeciekać parkingu/audience; brak niezgodnych map/slot rows; demonstration osobny host/audience bez podnoszenia trust.
- **Akceptacja / testy:** GET→SSE race, replay starego free po deadline, cursor gap/out of window/obcy scope, restart/restore epoch, brak sequence/delta, map3→4 i expiry podczas serializacji, wolny klient, rozłączenie przed reset, background sleep i RTT/time uncertainty. ETag/public bytes bez danych prywatnych. Pomiary 20/500/2000 SSE według profilu, bez obietnicy pojemności przed pomiarem.
- **Dowody:** rzeczywisty HTTP klient/browser, captures SSE i monotonic time oracle, public OpenAPI eksport/types z hosta, bounded memory i latencies COMMIT→SSE. Każdy test jawnie rozróżnia publiczny i testowy/development audience.
- **Odpowiedzialność / poza zakresem:** bez Angular UI, rezerwacji i mapowego edytora. Kontrakty umożliwiają przyszły routing, ale nie realizują M5.

### M3.2 — operacje, reconnect i testy odporności

- **Cel / zakres:** domknąć obserwowalność Agent–DB–SSE, control reconciliation, cert rotation/revoke, restart/network/load/restore drills i instrukcje operatora. Krytyczne reconnect/fencing z M2.1/M2.2 działają od początku; M3.2 je weryfikuje i operacjonalizuje, nie odkłada bezpieczeństwa.
- **Zależności:** M2.1–M3.1; profile deploymentu i zatwierdzone budżety, realistyczne hosty (WAN/GPU nie zastępowane loopback).
- **Funkcjonalne / NFR:** metryki age/lag/U/queue/spool/ACK/gaps/lease/fence/DB/reducer/SSE i parking→camera diagnostyka R03; niskokardynalne etykiety, bez sekretów. Stop/config command idempotency i alarmy infrastruktury oddzielone od kwalifikacji CV. Obecna stabilna architektura jednego backendu, bez dorozumianego HA.
- **Niezmienniki:** recovery nie odżywia dowodu; stary cert odcięty także na istniejącym streamie; stare process instance/generation/run/epoch nie wracają po restore lub partition. Deployment nie nadaje operator approval.
- **Akceptacja / testy:** procesy SIGTERM/SIGKILL, rzeczywista utrata połączenia i opóźnienia/pakiety, powolny DB/wyczerpana pula, dysk/RAM/CPU quotas, długi outage/backlog, duże4MiB dokumenty/32kamery i burst; jednoczesne revoke/renew/ingest, cert expiry/overlap rotation; partial/full restore i drift konfiguracji; accepted-before-lost-ACK po restarcie i exact exclusive expiry. Minimum uzgodniony soak z raportem zasobów/utraconych faktów.
- **Dowody:** reproducible drills, rozróżnienie PASS/FAIL/BLOCKED/NOT EXECUTED/NOT APPLICABLE, surowe logi i hashe/trace timelines, RTO/RPO zmierzone osobno od celów, brak inferencji w backendzie, integralność zaakceptowanych komponentów i instrukcja odbudowy.
- **Odpowiedzialność / poza zakresem:** bez Kubernetes/brokera/nowego IAM i bez deklaracji field readiness CV na podstawie testów sieciowych. Finalne wdrożenie live wymaga własnych operator approvals i kwalifikacji źródeł.

Proponowane porcje wewnętrzne: M2.1a reader/spool→M2.1b streams/supervision; M2.2a schema/validator→M2.2b transactional safety; M2.3a model/oracle→M2.3b reducer→M2.3c retention/performance. To podział implementacji, nie nowy zakres funkcjonalny.

### Status wykonania M2.1 (11 grudnia 2026)

Kandydat `apps/engine-agent` realizuje reader/spool/publication/control, mTLS,
supervisor oraz autoryzowane minimalne withdrawal/correlated heartbeat extension.
Raport i dowody są w nowym zewnętrznym katalogu wykonania M2.1. Status kandydata
nie jest niezależną akceptacją. Produkcyjny backend M2.2 nie został rozpoczęty.
M20-N1: osobne manifesty/mapy przygotowane przed rzeczywistymi przebiegami Engine;
bez dzielenia snapshotów, demonstration bez kwalifikacji live. N2 i N3 zachowują
wcześniejsze bramki pojemności, backend validator i typed config/routing.

### Status kandydata M2.2 / M2.3 (11 grudnia 2026)

Wspólne zlecenie obejmuje obydwa milestone'y bez pośredniego etapu projektowego. Implementacja jest w `Modules/EngineIntegration` i `Modules/OccupancyHistory` istniejącego API; migracja `20261211192000_EngineIntegration`, osobne role ingest/history, opcjonalna nakładka istniejącego compose. M2.1 wydzielono na wyraźne polecenie użytkownika w `dcf3955`, zgodnym z zaakceptowanym manifestem 470 plików.

Wykonano prawdziwy przepływ Engine/Agent→gRPC/mTLS→PostgreSQL dla obu jednostek, regresje trwałości, authority/withdrawal, restart/epoch/restore, historii/korekt/retencji oraz krótkie pomiary z workerem i bez. Kryteria powyżej pozostają podstawą niezależnego review; implementacja nie oznacza niezależnej akceptacji. Wykonawcze dowody i werdykty są w zewnętrznym raporcie M2.2/M2.3. [Konfiguracja i limity](../operations/ENGINE-INGEST.md). WAN, soak, operacyjne DR i rotacja certyfikatów pozostają M3.2.

### Poprawki po niezależnym review M2.3 (12 grudnia 2026)

Review kandydata 503 plików: M2.2 APPROVED WITH NON-BLOCKING FINDINGS, M2.3 CHANGES REQUIRED (IR-M23-01–05). Nowa migracja HistoryRepair i poprawki obejmują kompletność permanent summaries, trwałe podzakresy/fair queue, terminalny fence we wszystkich dalszych oknach oraz korekty rolą maintenance i po DETACH. Nowy kandydat wymaga celowanego niezależnego recheck; wcześniejszy werdykt nie jest automatycznie podniesiony. Wymagania M2.2/M2.3 i granice M3 pozostają bez zmian.
