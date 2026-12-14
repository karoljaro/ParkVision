# ParkVision

Backend ParkVision v0.4: zaakceptowane M0–M3.2 oraz kandydat M4 z publiczną dostępnością REST/SSE i diagnostyką operacyjną. Engine v0.3.3 i Agent v0.4.0 uruchamiają się niezależnie. Backend nie wymaga ML, Torch ani GPU. Kandydat M4 dodaje Identity, przypisania operatorów i workflow szkic → approval → aktywna rewizja. Właściwy frontend i routing pozostają dalszymi etapami.

## Uruchomienie lokalne

Wymagania: Podman z podman-compose, Python 3, SDK .NET **11.0.100**, Node **24.22.2** lub zgodny z narzędziami npm. Wersje NuGet i npm mają lockfile; obrazy linux/amd64 mają digesty w `deploy/images.json`.

```sh
python3 tools/backend/local.py up
```

Polecenie tworzy prywatny `deploy/compose/.env` z losowymi lokalnymi hasłami, uruchamia PostgreSQL18.7/PostGIS3.7.0, buduje API, wykonuje migracje i nadaje publicznej roli tylko SELECT do publicznych tabel. API działa jako użytkownik bez uprawnień root. Domyślne porty: API5186, DB55440, tylko loopback. `up` zachowuje profil zapisany w `.env`; początkowy to `live`, z pustym katalogiem do przyszłego autoryzowanego publication workflow. Zatrzymanie: `python3 tools/backend/local.py stop` (zachowuje wolumeny).

Dwa rzeczywiste materiały demonstracyjne, bez georeferencji i bez kwalifikowanej dostępności:

```sh
python3 tools/backend/local.py demo
```

To jawnie przełącza ten lokalny host na audience `demonstration`, importuje oryginalną mapę Collingwood/ClearPix i uruchamia API. Lista: `http://127.0.0.1:5186/api/v1/parkings`. Runtime OpenAPI: `/openapi/v1.json`. Health: `/health/live`, `/health/ready`. Publiczny katalog nie udostępnia mutacji; osobny zakres operatorski wymaga włączonego profilu M4, HTTPS, sesji i CSRF. Kamera i slot zachowują pełną parę z parkingiem.

Ścieżki szczegółów/map używają `~base64url(UTF-8 ID)` bez paddingu; odpowiedź katalogu zawiera gotowy `map_url`. Zapytania: `q`, `bbox=minLon,minLat,maxLon,maxLat` albo `longitude/latitude/radius_m`, `cursor`, `limit`1–100. Filtr tekstowy i przestrzenny są stosowane łącznie, także podczas paginacji. Cursor jest opaque i związany z filtrami, audience i wersją katalogu. Wspierana zmiana przez import nowej rewizji konfiguracji wymaga rozpoczęcia paginacji od nowa (409). Błędy parsowania parametrów oraz walidacji zwracają HTTP400 z `application/problem+json`, `code` i `trace_id`.

## Build i testy

```sh
dotnet tool restore
dotnet restore --locked-mode
dotnet build --no-restore -c Release
dotnet publish apps/api --no-restore -c Release
python3 tools/backend/local.py test --evidence /tmp/parkvision-package1-tests
```

Pełna obecna suite wymaga jawnych `ConnectionStrings__Catalog`, `PARKVISION_PUBLIC_CONNECTION`, `PARKVISION_INGEST_CONNECTION` i `PARKVISION_HISTORY_TEST_CONNECTION` wskazujących odrębne disposable fixtures oraz wcześniejszego rzeczywistego Engine/Agent E2E (co najmniej12 zachowanych envelope). `local.py test` zachowuje te połączenia i odmawia uruchomienia bez nich; nie wybiera automatycznie działającej bazy demonstracyjnej. Testy katalogu/historii zmieniają fixture i nie mogą pracować na aktywnej bazie demonstratorów.

Testy wymagają uruchomionej prawdziwej bazy i odczytowej roli. Nie ma substytutu SQLite ani pomijania testów przy braku DB. Testy importują również jawnie syntetyczne dane z Unicode, kolizjami ID, poziomami, sektorami i geografią; nie są one dodawane przez polecenie `demo`. Dla własnego środowiska ustaw `ConnectionStrings__Catalog` (migrator/test setup) i `PARKVISION_PUBLIC_CONNECTION` (API w testach).

Migracje są jawnym zadaniem przed uruchomieniem API; host nie migruje bazy automatycznie. Lokalna komenda: `dotnet run --project apps/api -- --migrate true` z connection string migratora. Import pliku: `--import-map true --map FILE --settings PLAN`, w tym samym lokalnym CLI, po migracji. Obsługiwany w Package 1 jest wyłącznie jawny import demonstracyjny; nie tworzy terenowego approval.

## Kontrakty

`contracts/public/v1/openapi.json` jest eksportem aktualnego hosta katalogu, availability REST/SSE i Identity/operator M4. `contracts/design/openapi.json` opisuje pełny system i przyszłe endpointy, których obecność w projekcie nie oznacza implementacji.

```sh
cd contracts
npm ci --ignore-scripts
npm --prefix check ci --ignore-scripts
npm run validate
npm run generate
npm run check
```

Generator jest przypięty do obsługiwanego TS5.9.3; wynik kompiluje się oddzielnym TS6.0.2. Eksport OpenAPI wykonuj z uruchomionego API (`/openapi/v1.json`), bez ręcznego przepisywania DTO. Fixture map można dodatkowo sprawdzić oryginalnym walidatorem Engine:

```sh
python tools/contracts/validate_engine_fixtures.py --engine-src apps/engine/src
```

Ten ostatni krok wymaga środowiska z bazowymi zależnościami Engine (NumPy/OpenCV), bez ML extras. Sam backend i jego narzędzie importu nie wymagają Pythona ani Torch.

## Dane i ograniczenia

Oryginały map są zachowane jako bytea z SHA256, transakcyjnie z katalogiem. Baza blokuje UPDATE/DELETE zapisanych wierszy rewizji, członkostwa i projekcji; importer przy znanym pinie zwraca duplicate/conflict. Publiczna projekcja ma allowlistę pól, własny hash i ETag z dokładnych bajtów reprezentacji oraz audience. `If-None-Match` obsługuje304; przed każdym odczytem jest sprawdzana publikacja parkingu. Lokalne mapy nie mają geograficznego GeoJSON. Dane geograficzne wymagają jawnej ramy EPSG4326; syntetyczne współrzędne są tylko fixture.

M4 domyka N01–N03 przed nowymi writerami: lokalizacja uczestniczy w fingerprint katalogu/cursora, pełne złożone FK spinają parking/configuration/map/area/feature/slot, a dzieci rewizji można dopisać tylko w transakcji jej utworzenia. Zatwierdzony szkic, decyzja i audyt mają osobne zabezpieczenia niezmienności. [Instrukcja M4](docs/operations/OPERATOR-MANAGEMENT.md) opisuje role/RLS, Identity, migracje i pełny workflow.

IANA timezone jest częścią rewizji. Collingwood ma America/Toronto, ClearPix ma techniczne Etc/UTC do potwierdzenia przez operatora; nie wywnioskowano jego lokalizacji. W historycznym M1 `configured_slots` i `fresh_qualified_slots` były0. Kandydat M3 wylicza je wraz z licznikami dostępności z aktualnej zgodnej projekcji, a brak źródła nadal nie oznacza FREE. Źródłowy status provenance nie jest uwierzytelnionym zatwierdzeniem backendu.

Backup: `pg_dump -Fc` obejmuje katalog, oryginały i projekcje; osobno chronić wolumen `api-keys` i sekrety. Restore wykonywać do nowej bazy, sprawdzić migracje i hashe, uruchomić smoke HTTP. Restore wymaga także rotacji zewnętrznego installation_epoch i unieważnienia leases; sam dump nie zapewnia fencing. Aktualna procedura jest w instrukcji M3 operations.

[Architektura](docs/architecture/ARCHITEKTURA.md), [kontrakty](docs/architecture/KONTRAKTY.md), [ADR015 i blokada przyszłego ingest](docs/architecture/adr/015-contract-hardening.md), [roadmapa](docs/architecture/ROADMAP.md), [pochodzenie](docs/architecture/PROVENANCE.md), [zasady pracy](AGENTS.md). Raport wykonania, logi i RESUME są poza repozytorium. Żadna część Package 1 nie zmienia źródeł Engine.

Engine v0.3.3 przygotowuje source v2 z atomową tożsamością publikacji; [ADR017](docs/architecture/adr/017-publication-identity.md) opisuje kontrakt i granicę przyszłego Package 2. Package 1 pozostaje historycznie zaakceptowanym M0–M1; produkcyjny ingest pozostaje poza zakresem, a kandydat Agenta M2.1 jest opisany poniżej.

## M2.0 — architektura integracji i laboratorium gRPC

[ADR018](docs/architecture/adr/018-grpc-integration.md) projektuje wychodzący gRPC/mTLS Agenta, dwukierunkowe publikacje i ACK po COMMIT, bez FastAPI/brokera. [Kontrakt Protobuf](contracts/engine-grpc/v1/integration.proto) jest niezależny od source v2 i publicznego REST/SSE. [PoC i odtworzenie testów](experiments/m20-grpc/README.md) obejmują Python3.15.2 i ASP.NET Core11 lokalnie oraz w Podmanie. To laboratorium kompatybilności, nie wdrożony Agent/ingest. [Plan M2.1–M3.2](docs/architecture/ROADMAP.md) wymaga osobnego zlecenia; projekt historii wycofuje90 dni szczegółów na rzecz krótkiej historii i weryfikowanych trwałych podsumowań. M2.0 zostało zaakceptowane z nieblokującymi ograniczeniami; IR-M20-01 zamknięto niezależnie. Nowa implementacja M2.1 wymaga osobnego review.

## M2.1 — Engine Agent (zaakceptowany baseline)

[Odrębny Agent](apps/engine-agent/README.md) nadzoruje niezmieniony Engine0.3.3,
waliduje source v2, utrwala exact envelope/spool i inicjuje gRPC/mTLS publication
oraz control. M2.1 dodaje autoryzowane jawne withdrawal do istniejącej usługi
AgentControl i korelację heartbeat. Backend produkcyjny ingest nadal należy do
M2.2; harness testowy nie jest dowodem durable ACK produkcyjnej bazy. Instrukcje
instalacji, systemd, kontenera i ograniczeń są w README Agenta. Nie oznacza to
akceptacji terenowej, live ani wdrożenia całego Package2.

## M2.2 / M2.3 — zaakceptowany backend ingest i historia

Produkcyjne `PublicationIngest` i `AgentControl` działają w istniejącym monolicie, na osobnym listenerze gRPC/mTLS, z prywatną rolą PostgreSQL i ACK po trwałym COMMIT. Wdrożono authority/epoch/lease/fencing, dokładny walidator source v2, withdrawal, historię przedziałową, trwałe agregaty godzinowe/dobowe i retencję blokowaną do czasu niezależnego odtworzenia backupu. Aktualne instrukcje: [ingest i historia](docs/operations/ENGINE-INGEST.md), [nakładka istniejącego Podmana](deploy/compose/compose.integration.yaml). Domyślne szczegóły: 72h + 24h grace, całe partycje UTC; cleanup jest domyślnie wyłączony.

Baseline zaakceptowanego M2.1: `dcf3955`; Engine i Agent pozostają bez zmian. M2.2/M2.3 zaakceptowano z nieblokującymi ograniczeniami w d17717b po zamknięciu findings. Lokalny test obu jednostek jest demonstracją integracji, nie akceptacją terenową ani produkcyjnym pomiarem pojemności. Kandydat publicznego API/SSE i operacji M3 jest opisany poniżej.

## M3.1 / M3.2 — publiczne API i operacje

[Kontrakt, uruchomienie i recovery](docs/operations/PUBLIC-AVAILABILITY.md) opisuje nowe `GET /api/v1/parkings/{parkingId}/availability` oraz `/availability/stream`, pełne snapshoty SSE, replay/reset, live/demonstration, expiry, checkpointy i bounded cleanup. Istniejący katalog zawiera podsumowanie dostępności; wewnętrzny Protobuf i authority nie trafiają do publicznych DTO. Uruchomienie istniejącej nakładki: `python3 tools/backend/local.py integration` po przygotowaniu prywatnego `.env`, PKI i zewnętrznego epoch. Agent/Engine pozostają odrębnymi procesami.

Health: `/health/live`, `/health/ready`, `/health/integration`, `/health/availability`. Prywatne metryki/status mają osobny listener loopback; Agent zapisuje prywatną diagnostykę lokalną. Runtime OpenAPI i wygenerowane typy opisują wykonane REST/SSE. Publiczny SSE stosuje pełne zastąpienia, bez frontendowej aplikacji i bez deklaracji exactly-once.

Historyczne M2.2/M2.3 zaakceptowano w `d17717b` po zamknięciu IR-M23-01–05/R01. Wcześniejsze wzmianki „kandydat” w historycznych sekcjach odnoszą się do tamtych etapów. Status M3 i wykonane oraz niewykonane obowiązkowe bramki są w ROADMAP i zewnętrznym raporcie; nie oznacza to akceptacji terenowej.

## M4 — kandydat do niezależnego review

[Identity i zarządzanie konfiguracją](docs/operations/OPERATOR-MANAGEMENT.md) działa w istniejącym monolicie, z dodatkową ograniczoną rolą DB i nakładką `compose.management.yaml`, bez nowej usługi infrastrukturalnej. Uruchom `local.py management` po profilu integracji, przygotuj HTTPS i wykonaj jednorazowy bootstrap administratora. Konta, granty, hasła/TOTP, prywatny katalog, szkice, approval, aktywacja, historia audytu i typowane komendy runtime są dostępne przez rzeczywiste API/OpenAPI/TypeScript. Engine zachowuje własny release; Agent pobiera zatwierdzony pakiet geometrii przez typowany gRPC control i uruchamia nowy manifest z lokalnymi źródłami/sekretami. Runtime active wymaga zgodnego observed i durable snapshotu, osobno od catalog_status. Logout unieważnia wszystkie sesje konta, a receipts credentials używają klucza spoza DB. Aktywacja nie oznacza field readiness ani automatycznego live. NuGet Identity/EF Core i dotnet-ef są przypięte do 11.0.1 z powodu wykrytych podatności Identity 11.0.0. SDK pozostaje 11.0.100; obraz ASP.NET runtime jest przypięty digestem do 11.0.1, a M4 odmawia startu na starym Identity Core.

M5 backend routing (OSRM + existing Engine facade), configuration/target pins and
executed REST contracts: [routing operations](docs/operations/ROUTING.md),
[ADR020](docs/architecture/adr/020-routing-navigation.md). Plans are not
reservations or approved field navigation.

M6 now provides the Angular driver and authenticated operator application in
`apps/web`, over the real REST/SSE/Identity/routing APIs. Build and launch the
HTTPS Podman gateway with `python3 tools/backend/local.py web` after preparing
the existing management environment. See [frontend operations](docs/operations/FRONTEND.md)
and [ADR021](docs/architecture/adr/021-frontend-interactive-map.md) for the stack,
workflow, coordinate/freshness rules and scoped browser verification.
