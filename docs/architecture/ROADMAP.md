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

## M6 — frontend implementation (13 December 2026)

The explicit M6 assignment implements the complete Angular driver and operator
application over accepted M1/M3/M4/M5 APIs, with real SpatialMap SVG, optional
Leaflet geography, safe REST/SSE freshness and M5 road/internal travel plans.
Identity/TOTP, administration/grants, exact-byte configuration drafts/packages,
approval, activation, observed reconciliation, lifecycle and audit use the real
M4 workflow. One bounded authorized deployments-list read supports page reload;
locally created command deadlines now satisfy the existing microsecond wire
contract. See [ADR021](adr/021-frontend-interactive-map.md) and
[frontend operations](../operations/FRONTEND.md). Verification, screenshots,
performance measurements and the terminal M6 verdict are outside the repository.
No M7, Analytics, independent review or field qualification is started.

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
- **Zależności:** M2.1–M3.1; istniejący lokalny profil demonstracyjny i jego zmierzone limity zasobów. Decyzją użytkownika z 12 grudnia 2026 lokalna emulacja WAN jest wystarczająca do odbioru komunikacji sieciowej akademickiego ParkVision v0.4; rzeczywisty WAN między niezależnymi hostami nie jest bramką odbioru. Istniejący dowód GPU na RTX4070 zachowuje ważność.
- **Funkcjonalne / NFR:** metryki age/lag/U/queue/spool/ACK/gaps/lease/fence/DB/reducer/SSE i parking→camera diagnostyka R03; niskokardynalne etykiety, bez sekretów. Stop/config command idempotency i alarmy infrastruktury oddzielone od kwalifikacji CV. Obecna stabilna architektura jednego backendu, bez dorozumianego HA.
- **Niezmienniki:** recovery nie odżywia dowodu; stary cert odcięty także na istniejącym streamie; stare process instance/generation/run/epoch nie wracają po restore lub partition. Deployment nie nadaje operator approval.
- **Akceptacja / testy:** w zaakceptowanym lokalnym profilu demonstracyjnym: SIGTERM/SIGKILL, rzeczywista utrata połączenia TCP oraz kernelowa emulacja opóźnień/jitteru/strat pakietów, powolny DB/wyczerpana pula, dysk/RAM/CPU quotas, outage/backlog, duże4MiB dokumenty/32kamery i burst; jednoczesne revoke/renew/ingest, cert expiry/overlap rotation; partial/full restore i drift konfiguracji; accepted-before-lost-ACK po restarcie i exact exclusive expiry. Uzgodniony lokalny soak30min z raportem zasobów/utraconych faktów. Istniejące syntetyczne profile graniczne (w tym padding dokumentów4MiB, reconnect-overlap burst i65s/1024-item backlog) są wystarczające dla tego zakresu akademickiego; nie wymagają komercyjnego rozkładu ruchu ani wielogodzinnej kwalifikacji pojemności.
- **Dowody:** reproducible drills, rozróżnienie PASS/FAIL/BLOCKED/NOT EXECUTED/NOT APPLICABLE, surowe logi i hashe/trace timelines, RTO/RPO zmierzone osobno od celów, brak inferencji w backendzie, integralność zaakceptowanych komponentów i instrukcja odbudowy.
- **Odpowiedzialność / poza zakresem:** rzeczywisty WAN między niezależnymi hostami, komercyjny profil obciążenia, produkcyjne SLA i pełna kwalifikacja infrastruktury są **poza aktualnym zakresem akceptacji v0.4**, jako opcjonalny przyszły rozwój. Niewykonane próby zachowują status NOT EXECUTED / poza aktualnym zakresem akceptacji, nigdy PASS. Bez Kubernetes/brokera/nowego IAM i bez deklaracji field readiness CV na podstawie testów sieciowych. Ewentualne przyszłe wdrożenie live wymagałoby własnych operator approvals i kwalifikacji źródeł.

#### Decyzja użytkownika M3.2 — 12 grudnia 2026

Użytkownik jawnie zmienił kryteria odbioru: ParkVision jest projektem akademickim,
a istniejący lokalny profil demonstracyjny i wykonana emulacja WAN stanowią
wystarczający zakres weryfikacji komunikacji. Jest to świadoma zmiana zakresu,
bez nowych testów i bez zmiany implementacji; nie jest dowodem wykonania rzeczywistego
WAN ani kwalifikacji komercyjnej. Wcześniejsza blokada M3-G01 wynikała z szerszych
kryteriów. **M3-G01: RESOLVED — zamknięta według zmienionych kryteriów i istniejących
dowodów lokalnych**, w tym RTX4070, netem, burst, pool/resource faults i backlog.
Niezmienniki expiry/fencing/durable ACK, prywatność i rozdzielenie demonstration/live
pozostają wymagane. Werdykt wykonawczy obu milestone'ów: **IMPLEMENTED — READY FOR
INDEPENDENT REVIEW** w akademickim zakresie v0.4. Niezależnego review nie rozpoczęto.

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

Wykonano prawdziwy przepływ Engine/Agent→gRPC/mTLS→PostgreSQL dla obu jednostek, regresje trwałości, authority/withdrawal, restart/epoch/restore, historii/korekt/retencji oraz krótkie pomiary z workerem i bez. Kryteria powyżej pozostają podstawą niezależnego review; implementacja nie oznacza niezależnej akceptacji. Wykonawcze dowody i werdykty są w zewnętrznym raporcie M2.2/M2.3. [Konfiguracja i limity](../operations/ENGINE-INGEST.md). Zakres późniejszych prób sieciowych, soak, recovery i rotacji certyfikatów określa aktualna sekcja M3.2.

### Poprawki po niezależnym review M2.3 (12 grudnia 2026)

Review kandydata 503 plików: M2.2 APPROVED WITH NON-BLOCKING FINDINGS, M2.3 CHANGES REQUIRED (IR-M23-01–05). Nowa migracja HistoryRepair i poprawki obejmują kompletność permanent summaries, trwałe podzakresy/fair queue, terminalny fence we wszystkich dalszych oknach oraz korekty rolą maintenance i po DETACH. Nowy kandydat wymaga celowanego niezależnego recheck; wcześniejszy werdykt nie jest automatycznie podniesiony. Wymagania M2.2/M2.3 i granice M3 pozostają bez zmian.

### Kandydat M3.1 / M3.2 (12 grudnia 2026)

Wspólne zlecenie autoryzuje publiczny REST/SSE i niezawodność operacyjną w istniejącym
monolicie. Baseline `d17717b` odpowiada zaakceptowanym506 plikom M2.2/M2.3; findings
IR-M23-01–05/R01 zamknięto niezależnie. Nowa migracja PublicAvailability jest szóstą;
nie zmienia algorytmu occupancy-duration-v2, proof2 ani retencji72h+24h/cleanup OFF.

M3.1 ma implementację pełnych publicznych snapshotów, podsumowania w istniejącym
katalogu, map/config pins, SSE/replay/resync, expiry przy odczycie/serializacji,
audience privacy, niezależny stream epoch, checkpoint i ograniczony cleanup outbox.
Profil SSE wykorzystuje pełne zastąpienia zamiast opcjonalnych delt. Wykonywany
OpenAPI i TS pochodzą z hosta; klient synchronizacji jest narzędziem testowym.

M3.2 ma implementację prywatnej diagnostyki i metryk, health/readiness, telemetryki
Agenta/Engine, archive-first obsługi kwarantanny, cert revoke na bezczynnym streamie,
bezpiecznej kompaktacji tożsamości i instrukcji start/upgrade/backup/recovery. Wykryty
wyścig pre-ACK spool query naprawiono z deterministyczną regresją. Zastosowano
istniejący compose/overlay, bez nowej infrastruktury. Lokalna walidacja obejmuje
rzeczywisty mTLS/HTTP/SSE/PostgreSQL, dwa Engine, resync, map3→4, procesy/container
restart, TCP interruption, lost ACK, cert overlap/revoke, checkpoint/retencję i
ograniczone profile20/500/2000 SSE. Dokładne wyniki, status uzgodnionego30min soak,
manifest i odnośniki są w zewnętrznym RAPORT/RESUME.

Aktualny zakres odbioru określa świadoma decyzja użytkownika powyżej, która
zastępuje wcześniejszy wymóg rzeczywistego WAN i profilu deploymentu. Poza wcześniejszą
granicą4MiB/32kamer/7500slotów wykonano kernel netem, burst12 reconnect streams,
wyczerpanie puli DB, ENOSPC spoolu, OOM backendu, CPU throttling, backlog65s/1024 oraz
równoczesne revoke/renew/ingest. Istniejący lokalny Engine GPU na RTX4070 przeszedł
po5 inferencji obu demonstratorów. Zakresy i ograniczenia dowodów pozostają jawne
w RAPORT/RESUME; rzeczywisty WAN ma status **NOT EXECUTED — poza aktualnym zakresem
akceptacji**. **M3-G01 zamknięta** dla akademickiego v0.4.
N01–N03 pozostają przed M4; pozostałe M20-N2/M21-NFR-01 i pollingowe run-log/command-ledger
ograniczenia M21-OPS-01 nie uzyskują globalnej kwalifikacji terenowej. Ich lokalne
limity są opisane w instrukcji operacyjnej. Niezależne review jest osobnym krokiem.

Końcowa poprawka shutdown wiąże oba długie RPC z ApplicationStopping; realny SIGTERM
z otwartym gRPC kończy się kodem0. Uzgodniony lokalny soak1804,75s przetworzył7004ACK
bez błędów/utraty faktów i180 próbekHTTP PASS; rozpoczął się przed tą ostatnią zmianą
wyłącznie w ścieżce shutdown, sprawdzoną osobno. Nie opisuje się go jako pełnego soak
identycznego końcowego binary. M3.1: IMPLEMENTED — READY FOR INDEPENDENT REVIEW.
M3.2: IMPLEMENTED — READY FOR INDEPENDENT REVIEW w zaakceptowanym akademickim
zakresie v0.4. Zmiana werdyktu wynika z decyzji użytkownika o zakresie i istniejących
dowodów, bez nowego wykonania testów. Nie stanowi niezależnej akceptacji.

Po niezależnym review kandydata `2fb51e9a…` oba milestone'y otrzymały **CHANGES REQUIRED**
(IR-M31-01/02, IR-M32-01). Celowane poprawki obejmują resume/expiry klienta, widoczność
parkingów na SSE cache miss oraz pomijanie potwierdzonych LIVE przed age check i po await.
Weryfikacja wykonawcy:7 testów klienta,6 Agenta,6 API i26 assertions z realnym
Kestrelem/PostGIS/mTLS PASS. **M3.1 i M3.2: FIXED — READY FOR INDEPENDENT RECHECK**;
historyczny werdykt review pozostaje CHANGES REQUIRED do niezależnego recheck.
M3-G01 pozostaje RESOLVED, akademickie kryteria nie zostały zmienione.

## M4 — implemented candidate (13 December 2026)

Assignment baseline `a271324`; implementation does not imply independent review
or user acceptance. N01–N03 are closed in the new catalog sealing migration.
Identity cookies/CSRF/Origin, account/grant/password/TOTP management, assigned
parking permissions, draft validation/edit/import, hash-bound authenticated
approval, immutable revisions, atomic activation/history/fencing/audit and typed
runtime controls are implemented in the existing monolith. PostgreSQL RLS uses
request-local parking/map scope; this is one installation, without a new tenant
model. Runtime OpenAPI and generated TypeScript include the actual API.

M4 review returned CHANGES REQUIRED (IR-M4-01–03). The correction adds typed
immutable configuration packages, Agent reconcile with new run/generation,
matching observed/durable inbox confirmation, explicit failure/expiry/retry,
server-side logout of all sessions and externally keyed credential receipts.
Catalog-only import no longer claims runtime active. See [ADR019](adr/019-identity-configuration.md)
and [operations](../operations/OPERATOR-MANAGEMENT.md). Independent recheck remains
separate; historical review is not rewritten as accepted. No Angular/M5 or new
transport/infra, CV field qualification or commercial certification is implied.

## M5 — Routing & Navigation (13 December 2026 candidate)

Implemented the complete academic backend scope: RoadRouter/real pinned OSRM,
authenticated entrance/configuration/closure pins, typed AgentControl facade of
existing Engine routing, frame-aware topology/points, target selection and expiry,
one bounded race retry, revalidation API and honest road-only/failure outcomes.
Actual generated OpenAPI/TypeScript and Podman routing overlay are included.
See [ADR020](adr/020-routing-navigation.md) and [runbook](../operations/ROUTING.md).

Verification uses a small real Monaco road extract, a separate disconnected
synthetic OSRM dataset, real PostgreSQL/PostGIS/roles and HTTPS/mTLS plus synthetic
parking/Availability fixtures. This does not certify live CV, field-safe access,
turn-by-turn guidance, WAN/GPU/soak/SSE capacity or a geography joining the two
independent demonstrators. M6/Angular and Analytics have not started. The
implementation verdict and exact evidence are kept in the external M5 report.

## M7 — academic release candidate (14 December 2026)

The explicit M7 assignment extends existing Compose/local.py operations with
private isolated installations, containerized Agent/Engine and GPU/CPU profiles,
measured host chrony proof, ordered lifecycle/diagnostics and consistent backup
with distinct-DB/epoch-rotated restore. [ADR022](adr/022-operations-release.md)
and [SYSTEM.md](../operations/SYSTEM.md) describe the delivered interface.
Real recorded Engine→Angular demonstration, restore results and terminal M7 verdict
are recorded in a new external execution report. No repeated broad audit,
independent review, field/LIVE certification, Analytics, Git tag or publishing.
