# ParkVision v0.4 — System Architecture & Technology Selection

> Current delivery: M0–M6 accepted; M7 academic release candidate uses the existing
> system and contracts. Historical design/status sections below retain their dates.
> [M7 operations](../operations/SYSTEM.md), [release inventory](../operations/RELEASE.md),
> [ADR022](adr/022-operations-release.md). No LIVE/field or independent M7 acceptance is implied.

> M2.0, 10 grudnia 2026: [ADR018](adr/018-grpc-integration.md) i sekcje M2.0 poniżej zastępują wcześniejszy wybór HTTP, potrzebę FastAPI i retencję90 dni. Wdrożone: M0/M1 i niezależny Engine0.3.3. Zweryfikowane eksperymentalnie: Python3.15 ↔ ASP.NET Core11 gRPC/mTLS. Projekt usług i historii oczekuje niezależnego review; M2.1–M3.2 nie są zaimplementowane.

> Aktualizacja Engine v0.3.3: [ADR017](adr/017-publication-identity.md) wdraża tożsamość publikacji source v2 przed Package 2; dalsze analizy baseline v0.3.2 poniżej są historyczne.

> Aktualizacja Package 1: [ADR 015](adr/015-contract-hardening.md) ma pierwszeństwo w sprawach cursorów, URL, fencing, rozmiarów, idempotencji i powiązania publikacji. Poniższe analizy technologiczne i historyczne dowody zachowano jako podstawę decyzji. Implementowane M0/M1 opisuje [roadmapa](ROADMAP.md).

Data odniesienia: **4 grudnia 2026, Europe/Warsaw**. Status: **PARKVISION V0.4 SYSTEM ARCHITECTURE & TECHNOLOGY SELECTION READY FOR REVIEW**.

Rekomendacja: **modularny monolit .NET 11 STS / ASP.NET Core 11 / C# 15 / EF Core 11 / Npgsql 11, PostgreSQL 18 z PostGIS 3.7, niezależny ParkVision Engine 0.3.2 z cienkim agentem integracyjnym, Angular 22 w CSR, REST i SSE, MapLibre dla geografii, SVG dla lokalnego planu oraz OSRM dla dojazdu drogowego**. Wewnętrzny routing korzysta z istniejących funkcji Python silnika. Pierwsze wdrożenie nie potrzebuje brokera, Redis ani Kubernetes.

Zmiana stosu backendowego na stabilną linię 11 została zaakceptowana przez użytkownika 4 grudnia 2026. **Package 1 pozostaje ograniczony do M0–M1**. Akceptacja wyboru technologii nie zastępuje obowiązkowej weryfikacji wykonawczej w M0; aktualne konfiguracje wykonawcze są w katalogu głównym repozytorium, a dowody bramek w osobnym raporcie Package 1.

To architektura systemu z zaimplementowanym fundamentem M0–M1; odbiór całego systemu pozostaje przed nami. Kontrakty, kolejność prac i bramki akceptacji znajdują się poniżej i w [KONTRAKTY.md](KONTRAKTY.md). [openapi.json](../../contracts/design/openapi.json) zawiera projekt interfejsów HTTP; semantyka SSE i Engine–Backend jest opisana w kontraktach. Zakres M0–M1 opisano poniżej; napraw NF01–NF04 nie rozpoczęto.

## Package 1 — stan implementacji

M0 i M1 są zaimplementowane: host .NET11, EF/Npgsql11, PostgreSQL18.7/PostGIS3.7.0, jawne migracje, lokalne kontenery i read-only katalog. Mapy są immutable bytea/projekcjami w DB ([ADR016](adr/016-artifacts-and-toolchain.md)); model zachowuje historyczne członkostwo i timezone konfiguracji. Publiczny API jest opisany w [eksporcie działającego hosta](../../contracts/public/v1/openapi.json). Lokalny import nie nadaje uwierzytelnionych approval i obsługuje jawny profil demonstration. Wyniki wykonania i ograniczenia są w osobnym raporcie poza repozytorium.

M2–M7 pozostają planem. A01 historycznego v1 potwierdzono ponownie na baseline Package 1. Osobno autoryzowany Engine v0.3.3 dodaje atomową tożsamość w source v2 ([ADR017](adr/017-publication-identity.md)); zgodność transportu i pełny Agent nadal wymagają M2. Package 1 nie implementuje ingest i nie wznawia dostępności ze starych danych.

## 1. Stan źródeł i zakres weryfikacji

### Baseline przed Package 1

Repozytorium ParkVision: gałąź `main`, HEAD **`ed37a34eadc2c60d16aea2f5939b0d5d1fc48984`**, czyste drzewo i staging, zgodność z lokalną referencją `origin/main` +0/−0. Nie odpytywano zdalnego repozytorium; ten ostatni wynik opisuje lokalne referencje.

### Zgodność z zamrożeniem 327 plików

Porównano wszystkie SHA256 oraz pełny zbiór śledzonych i nieignorowanych nieśledzonych źródeł: **327/327 zgodnych, 0 brakujących, 0 dodatkowych, 0 różnic**. Manifest ma zaakceptowany hash `16f6d05ffaa7dd9e48cc3868ff3298239e5ff9c0bf7f82afe7433bc0ac451c37`.

Manifest i historyczne raporty wskazują HEAD `b1d1641…`, ponieważ v0.3.2 było wtedy lokalną deltą. Aktualny HEAD jest późniejszy; identyczność zawartości potwierdza hash każdego źródła, a nie sam historyczny opis Git. Dowód: [stan początkowy](PROVENANCE.md#architecture-inputs), [kontrola końcowa](PROVENANCE.md#architecture-inputs).

Podstawa odbioru silnika:

- [Raport implementacji v0.3.2](PROVENANCE.md#history-0e23a304df).
- [Niezależna weryfikacja v0.3.2](PROVENANCE.md#history-88d982e808): **PERFORMANCE OPTIMIZATION APPROVED WITH NON-BLOCKING FINDINGS**.

W tym etapie wykonano inwentaryzację kontraktów i kontrolę tożsamości. Nie powtarzano kompleksowego audytu CV, testów wydajności ani inferencji. Historyczne wyniki testów pozostają wynikami poprzedniego odbioru.

## 2. Inwentaryzacja i wcześniejsze decyzje

Repozytorium zawiera `apps/engine`, `apps/dashboard`, `research`, konfigurację edytora i licencję MIT. Nie ma backendu biznesowego, aplikacji Angular, migracji bazy, głównego README ani katalogu ADR. Nie znaleziono obowiązującego `AGENTS.md` w repozytorium ani jego katalogu nadrzędnym. Pakiet `parkvision-engine` ma wersję 0.3.2 i pięć CLI. `research` zachowuje osobny cel i nie staje się zależnością aplikacji.

| Istniejący element | Użycie w v0.4 | Konieczny zakres rozwoju |
| --- | --- | --- |
| `domain/{parking,camera,parking_slot,slot_projection}.py` | Zachować fizyczne ID i rozdzielenie miejsca od projekcji kamery | Trwałość i uprawnienia w backendzie; DTO nie zastępują domeny CV |
| `configuration.py`, LabelMe, preview | Reużyć walidację, import, eksport oraz semantykę szkic/zatwierdzenie | Adapter eksportujący pliki z zatwierdzonych rewizji, audyt uwierzytelnionego operatora |
| `spatial/model.py`, `transform.py`, `preview.py` | SpatialMap v1, walidacja mapy, niezależne ramy, JSON/SVG/warunkowy GeoJSON | Import i niezmienny magazyn, publiczna projekcja mapy; bez ręcznego przepisywania wielokątów |
| `occupancy/multicamera.py` | ModelPool i AvailabilityRegistry pozostają jedynymi właścicielami odpowiedniej logiki | Adapter transportowy odczytujący gotowy snapshot, bez drugiego agregatora kamer |
| `occupancy/runtime.py`, `runtime_cli.py` | Wielokamerowy runtime, sesje, kolejki, zegary, manifest z pinami | Nadzór procesu, desired/observed configuration, zdalny transport wyników |
| `capture/occupancy_output.py` | Trwały JSONL przed atomową podmianą snapshotu, jeden writer | Odczyt i wznowienie przez agenta, ograniczona retencja zakończonych uruchomień |
| `spatial/routing.py` | `validate_graph`, `shortest_route`, `route_to_available` | Interfejs zapytań z dowolnym początkiem, filtrowanie zamknięć, formalna kwalifikacja dróg |
| `apps/dashboard` | Pozostawić lokalny panel diagnostyczny i regresje świeżości | Nowy frontend biznesowy; lokalny serwer loopback nie jest publicznym backendem |
| `research/*` | Niezależny tor danych, anotacji i eksperymentów | Jawne, ręcznie kontrolowane promowanie artefaktów w osobnym zadaniu |

Dashboard obsługuje `/api/v1/status`, historię i demonstrację, odczytując pliki i stosując konserwatywną ważność. Jego obecne API jest skierowane do wcześniejszych publikacji pojedynczego runnera/demonstratora. Nie zakładamy, że konsumuje bez zmian `kind=parkvision_multi_camera`. Reużywamy zasady świeżości i testowe przypadki, nie wystawiamy obecnego serwera do internetu.

Źródła implementacji: [runtime](<../../apps/engine/docs/multi-camera-runtime.md>), [SpatialMap](<../../apps/engine/docs/spatial-mapping.md>), [dashboard](<../../apps/dashboard/README.md>), [pakiet](<../../apps/engine/pyproject.toml>).

### Zmiany wobec dokumentacji projektowej 1.1

Odczytano dokumentację ODT z 8 listopada, rewizja r2, oraz jej projekt bazy, a także przegląd architektury z 29 listopada. Są poza repozytorium. Dokumentacja 1.1 zakładała Python/FastAPI, SQLite, administratora i anonimowego kierowcę, pojedynczy host; nawigacja była poza MVP. Wiele ówczesnych funkcji planowanych zostało już wykonanych w silniku. Listopadowy przegląd zawiera historyczne ścieżki do `research/occupancy`; bieżące źródła przeniosły wykonanie do instalowalnego pakietu.

Nowe wymagania świadomie zmieniają trzy decyzje: GIS i współbieżna konfiguracja uzasadniają PostgreSQL; niezależny cykl CV uzasadnia osobny proces; operator z zakresem parkingu staje się rolą obok administratora systemu. Nie przenosimy do backendu historycznego projektu agregatora temporalnego ani zapisu każdej obserwacji. Nowy zakres routingu zastępuje dawne wyłączenie nawigacji z MVP. Historyczne pliki pozostają bez zmian.

Źródła: [dokumentacja 1.1](PROVENANCE.md#history-57cdafa39e), [opis zmian r2](PROVENANCE.md#history-0daee115bd), [historyczny przegląd architektury](PROVENANCE.md#history-4019c4a475).

## 3. Wymagania i planowana skala

Kierowca anonimowo wyszukuje opublikowane parkingi po nazwie, odległości i granicach widoku. Widzi zakres pokrycia, świeżość i dostępność, wybiera wjazd, plan parkingu, poziom i cel. Zmiana zajętości może wymusić ponowny wybór celu. Operator zarządza przypisanymi parkingami, kamerami, szkicami i aktywacją rewizji. Administrator zarządza kontami, uprawnieniami i instalacją. Silnik jest uwierzytelnionym komponentem integracyjnym.

Nie ma wymogu konta kierowcy, rezerwacji, płatności, rozpoznawania tablic, publicznego wideo ani lokalizacji pojazdu wewnątrz budynku. Stan wolny jest informacją z ograniczonym terminem ważności, nie obietnicą miejsca po przyjeździe.

Brak uzgodnionej prognozy liczby klientów i kamer. Poniższe wartości są **założeniami do testów**, nie zmierzoną pojemnością ani SLA:

| Profil | Parkingi / kamery / miejsca | Odbiorcy i ruch | Cel weryfikacji |
| --- | --- | --- | --- |
| Demonstrator | 2 / 2–4 / do 200 | 20 połączeń SSE, 1 próbka/s/kamerę | Semantyka i izolacja, także dwa niezależne materiały rzeczywiste |
| Pierwszy pilotaż | do 20 / do 100 / do 10 000 | 500 SSE, 50 odczytów HTTP/s, do 100 publikacji/s | p95 od przyjęcia publikacji do wysłania SSE <500 ms, p95 katalogu <300 ms |
| Próba rozszerzenia | 100 / 500 / 50 000 | 2 000 SSE, obciążenie i hot parking | Ustalenie potrzeby replik API, podziału danych i brokera |

Limit manifestu silnika 1–32 źródła nie dowodzi wydajności 32 kamer. GPU i Camera Integrity wymiaruje się osobno; historyczne około 2 completed/s w odtwarzaniu 1 Hz/kamerę nie jest maksymalnym throughputem. Budżet liczby workerów, RAM/VRAM i sample rate ustala profilowanie konkretnego hosta.

Wymagania niefunkcjonalne: brak pozytywnej dostępności po wygaśnięciu, izolacja parkingów, zachowanie ID i pochodzenia geometrii, odtwarzalna konfiguracja, ograniczone kolejki i pamięć, bezpieczne ponawianie, działanie katalogu mimo niedostępnego GPU, metryki opóźnienia i utraty danych. Proponowane cele odzyskiwania: konfiguracja RPO ≤24 h i RTO ≤4 h przy kopii dobowej; po włączeniu WAL/PITR docelowe RPO ≤15 min. Każdy cel wymaga próby odtworzenia. Runtime odtwarza się z nowego dowodu, nie z backupu potwierdzonego free.

## 4. Architektura i odpowiedzialność

```mermaid
flowchart LR
  D["Kierowca anonimowy"] --> W["Angular CSR"]
  O["Operator lub administrator"] --> W
  W -->|"HTTPS REST i SSE"| B["ASP.NET Core modularny monolit"]
  B --> DB[("PostgreSQL i PostGIS")]
  B --> A["Magazyn niezmiennych artefaktów"]
  G["Agent Python: klient, bez FastAPI"] -->|"inicjuje gRPC mTLS: publication i osobny control stream"| B
  B -->|"ACK po COMMIT / polecenia w otwartym streamie"| G
  G -->|"manifest, sygnały, atomowe pliki"| E["Engine w oddzielnym procesie CPU lub GPU"]
  C["Kamery RTSP lub nagrania"] --> E
  G -->|"wywołuje istniejącą bibliotekę"| R["parkvision.spatial.routing"]
  B --> OS["OSRM regionalny"]
  W --> T["Dostawca kafelków lub własne kafelki"]
```

Strzałki pokazują przepływ wywołań lub danych, nie zaufanie. Publiczny internet kończy się na reverse proxy; prywatny listener gRPC backendu weryfikuje klienta bezpośrednio w Kestrel. Agent i Engine nie wystawiają przychodzącego API integracji. Kamery wysyłają obraz wyłącznie do silnika. Backend nie ładuje modeli, nie uruchamia inferencji i nie otrzymuje każdej klatki.

Moduły monolitu: **Catalog**, **SpatialConfiguration**, **EngineIntegration**, **Availability**, **Routing**, **IdentityAccess**, **Operations**; zarezerwowane miejsce dla przyszłego **ParkingAnalytics**. Mają własne serwisy aplikacyjne i kontrolę zapisu tabel. Jeden deployment API i jedna baza; bez osobnej usługi dla każdego modułu, uniwersalnego event busa, event sourcingu lub frameworka CQRS. Wystarczą jawne wywołania interfejsów i transakcje EF Core. Moduł Availability jest projekcją wyników, nie nową implementacją AvailabilityRegistry. Analytics będzie konsumentem historii i nie znajdzie się na ścieżce kwalifikacji lub publikacji.

Engine działa osobno na hoście z właściwym GPU/sterownikami. Agent jest cienką warstwą procesu i transportu; nie implementuje temporal, fusion ani oceny Camera Integrity. Początkowa jednostka nadzoru to **runtime jednego parkingu** z wieloma kamerami. Pozwala zatrzymać lub rekonfigurować parking bez zatrzymania innych. Współdzielenie modeli między parkingami w jednym procesie jest późniejszą optymalizacją po pomiarze VRAM i wpływu awarii. ModelPool obecnie nie jest pulą między procesami.

### Porównanie wariantów architektury

| Wariant | Korzyść | Koszt lub ryzyko w ParkVision | Decyzja |
| --- | --- | --- | --- |
| Jeden proces Python z API i CV | Mało granic, bezpośrednie użycie typów | Restart weba zatrzymuje monitoring; RAM i natywne blokady CV dzielą cykl HTTP | Odrzucony dla aplikacji systemowej |
| Modularny monolit API + osobny proces Engine | Transakcje i proste wdrożenie, izolacja GPU, wymienny transport | Dwa języki i adapter kontraktu | **Początek** |
| Kilka usług: API, osobny ingest, routing, konfiguracja | Niezależne skalowanie wybranych obciążeń | Więcej stanów awarii i kontraktów, brak dzisiejszego uzasadnienia | Ścieżka rozwoju po pomiarach |
| Mikroserwisy domenowe, broker i osobne bazy | Autonomia wielu zespołów, duża skala | Transakcje rozproszone, utrzymanie infrastruktury, brak takich wymagań | Odrzucone na start |

Rozszerzać kolejno: więcej hostów Engine przypisanych parkingom; następnie wydzielony ingest lub dystrybucja realtime, jeśli API traci budżet opóźnienia. Repliki API wymagają wspólnego dziennika zmian i powiadomień. PostgreSQL pozostaje źródłem replay; `LISTEN/NOTIFY` może budzić odczyt, ale nie jest trwałym dziennikiem. Broker wprowadzić przy trwałym backlogu wielu niezależnych konsumentów, wymaganiu długiego replay lub organizacyjnym podziale właścicieli. Redis dopiero dla zmierzonej potrzeby cache/fanout, nie jako warunek v0.4.

## 5. Wybór technologii backendu

Ocena poniżej jest jakościową oceną dopasowania, nie rankingiem syntetycznej szybkości. Nie zmierzono porównawczego RSS ani RPS czterech implementacji ParkVision.

| Kryterium | ASP.NET Core / C# | Go | Rust | Python / FastAPI |
| --- | --- | --- | --- | --- |
| HTTP i realtime | Typowane HTTP, SSE, WebSocket i gRPC w dojrzałym ekosystemie | Prosty `net/http`, SSE; WS i gRPC jako biblioteki | Axum/Tokio, SSE/WS; tonic dla gRPC | ASGI, SSE/WS i osobne gRPC; pilnować blokujących wywołań |
| Współbieżność | Async IO, pula wątków, kontrolowane hosted services | Goroutines i prosty model anulowania | Async i jawna kontrola pamięci; większa złożoność implementacji | Async IO dobre dla API; CPU/native wydzielić do procesu |
| Baza i GIS | EF Core, Npgsql, udokumentowane NTS/PostGIS | pgx/sqlc; GIS głównie SQL lub dodatkowe typy | SQLx/Diesel; GIS wymaga składania integracji | SQLAlchemy/psycopg/GeoAlchemy, bogate GIS |
| Typowanie i kontrakty | Silne typy, nullability, OpenAPI; dobre refaktoryzacje | Silne typy, generacja OpenAPI wymaga wyboru narzędzi | Silne typy i kontrola błędów; więcej kodu na granicy | Adnotacje/Pydantic; więcej kontroli runtime |
| Zasoby i wydajność | GC i wyższy bazowy koszt niż mały Go/Rust; wysoka wydajność IO | Zwykle lekki binarny deployment z GC | Potencjalnie najściślejszy budżet bez GC | Interpreter i procesy zwiększają koszt; sam ingest jest lekki |
| Bezpieczeństwo i obserwowalność | Identity, polityki, rate limits, OpenTelemetry, dojrzałe testy HTTP | Dobre biblioteki, więcej decyzji integracyjnych | Bezpieczeństwo pamięci; auth/DB/telemetria wymagają składania | Dojrzałe biblioteki; uważać na zakresy wyjątków, sekrety i IO |
| Kontenery i utrzymanie | CPU obraz niezależny od CUDA, szeroki tooling | Prosty obraz i wdrożenie | Dłuższy build i wyższy koszt zmian zespołowych | Najprostsze współdzielenie języka z Engine; izolować zależności |
| Angular | Każdy wariant równie dobrze obsłuży HTTP/OpenAPI/SSE | Tak samo | Tak samo | Tak samo |

**Wybór ASP.NET Core** wynika z przewagi w typowanej aplikacji konfiguracyjnej z autoryzacją, transakcjami i długotrwałym utrzymaniem. Nie wymaga przepisywania CV. Go jest drugim wyborem przy małym zespole znającym Go i bardzo ciasnym budżecie CPU/RAM API; obecnie koszt składania auth/GIS i kontraktów nie przynosi wykazanej korzyści. Rust warto zachować dla zmierzonego wąskiego gardła, a nie formularzy i orkiestracji. FastAPI jest wiarygodnym wariantem oszczędzającym drugi język, ale w pełnym backendzie nie daje równie spójnego zestawu typowania, kont i persistence; w aktualnym Agencie nie jest potrzebny, ponieważ Agent jest wyłącznie klientem gRPC (ADR018).

Oficjalne punkty odniesienia: [ASP.NET Core](https://learn.microsoft.com/en-us/aspnet/core/fundamentals/minimal-apis/responses?view=aspnetcore-11.0), [Npgsql GIS](https://www.npgsql.org/efcore/mapping/nts.html), [chi](https://github.com/go-chi/chi), [Axum](https://github.com/tokio-rs/axum), [FastAPI](https://fastapi.tiangolo.com/), [OpenTelemetry .NET](https://opentelemetry.io/docs/languages/dotnet/). Ocena kosztu wdrożenia i utrzymania jest wnioskiem architektonicznym dla tego zakresu.

### Wersje i kompatybilność na dzień odniesienia

| Obszar | Zweryfikowany stan stabilny | Wybór początkowy |
| --- | --- | --- |
| .NET / ASP.NET Core / C# | Stabilne .NET i ASP.NET Core 11.0.0 STS; SDK 11.0.100, domyślny C# 15; wsparcie platformy do 14.11.2028 | **.NET 11.0.0 / ASP.NET Core 11.0.0 / `net11.0` / C# 15.0**, SDK **11.0.100**, bez preview. [Polityka](https://dotnet.microsoft.com/en-us/platform/support/policy/dotnet-core), [SDK i runtime](https://dotnet.microsoft.com/en-us/download/dotnet/11.0), [wersjonowanie C#](https://learn.microsoft.com/dotnet/csharp/language-reference/language-versioning) |
| PostgreSQL | 19.0 najnowszy major; 18.7 wspierany do 14.11.2030 | **18.7**: dojrzała gałąź, aktualne poprawki. [Wersje](https://www.postgresql.org/support/versioning/) |
| PostGIS | 3.7.0; obrazy projektu wspierają m.in. PG18 i PG19 | **3.7.0 na PG18**, obraz przypięty digestem przy M0. [Release](https://postgis.net/2026/10/PostGIS-3.7.0/), [obrazy](https://github.com/postgis/docker-postgis) |
| EF Core / Npgsql | Stabilny provider Npgsql EF 11.0.0: `net11.0`, EF Core >=11.0.0 i <12.0.0 oraz Npgsql >=11.0.0 | **EF Core 11.0.0 + Npgsql.EntityFrameworkCore.PostgreSQL 11.0.0 + Npgsql 11.0.0**. [EF Core](https://www.nuget.org/packages/Microsoft.EntityFrameworkCore/11.0.0), [provider i zakresy zależności](https://www.nuget.org/packages/npgsql.entityframeworkcore.postgresql/), [Npgsql](https://www.nuget.org/packages/Npgsql/11.0.0) |
| Narzędzia i OpenAPI backendu | `dotnet-ef`, EF Design, ASP.NET OpenApi i Mvc.Testing mają stabilną linię 11 | **dotnet-ef 11.0.0**, EF Design **11.0.0**, Microsoft.AspNetCore.OpenApi **11.0.0**, Mvc.Testing **11.0.0**; lokalny manifest narzędzi i centralne wersje pakietów. [EF tool](https://www.nuget.org/packages/dotnet-ef/), [Design](https://www.nuget.org/packages/microsoft.entityframeworkcore.design/), [OpenAPI](https://www.nuget.org/packages/Microsoft.AspNetCore.OpenApi/11.0.0), [test host](https://www.nuget.org/packages/Microsoft.AspNetCore.Mvc.Testing/) |
| Angular | 22.3.2 stabilny; Angular 22 aktywnie wspierany | **22.3.2** core/CLI oraz Material/CDK z zgodnej linii; sprawdzić zgodność CLI przy zamrożeniu. [Core](https://github.com/angular/angular/releases/tag/v22.3.2), [komponenty](https://github.com/angular/components/releases/tag/v22.3.2) |
| Node / TypeScript / RxJS | Angular22: Node ^22.22.3, ^24.15.0 lub ^26.0.0; TS >=6.0 <6.1; RxJS ^6.5.3 lub ^7.4 | **Node26 LTS, TS6.0.x, RxJS7.x**; dokładne patche do lockfile M0. [Macierz](https://angular.dev/reference/versions), [Node LTS](https://nodejs.org/en/about/previous-releases) |
| MapLibre / OpenLayers | Oficjalny release MapLibre 6.20.0; OpenLayers 10.11.0 | **MapLibre6.20.0**. Registry npm pokazał również 6.21.0, ale nie potwierdził go oficjalny release; nie uznajemy rozbieżności za ustalony nowy pin. [Release](https://github.com/maplibre/maplibre-gl-js/releases/tag/v6.20.0), [OL](https://openlayers.org/) |
| Routing drogowy | OSRM26.11.0, Valhalla3.9.3, GraphHopper11.1 | **OSRM26.11.0**, regionalny profil samochodowy. [OSRM](https://github.com/Project-OSRM/osrm-backend/releases/tag/v26.11.0), [Valhalla](https://github.com/valhalla/valhalla/releases/tag/3.9.3), [GH](https://github.com/graphhopper/graphhopper/releases/tag/11.1) |
| Pozostałe języki | Go1.27.4, Rust1.100.1, Python3.15.2 | Python3.15.2 dla zaakceptowanego Engine; bez migracji jego zależności. [Go](https://go.dev/dl/), [Rust](https://blog.rust-lang.org/), [Python](https://www.python.org/downloads/) |
| Agent gRPC | M2.0: grpcio/grpcio-tools1.86.0 + Protobuf7.37.0, Python3.15.2 | Stabilne piny i rzeczywisty PoC: [ADR018](adr/018-grpc-integration.md); bez FastAPI |

To weryfikacja dokumentacyjna, nie wykonany restore, build lub test kompatybilności całego stosu. W M0 należy zapisać dokładne SDK, patche narzędzi, zależności przechodnie, obrazy i digesty, wykonać restore/build i sprawdzić migrację oraz zapytanie GIS. Nie używać ruchomego `latest`. Bieżące poprawki bezpieczeństwa z tej samej wspieranej linii mają pierwszeństwo przed historycznym pinem po przejściu regresji.

Na początku GIS ogranicza się do parametryzowanych zapytań SQL PostGIS zwracających wartości skalarne/GeoJSON. Nie trzeba dodawać NTS do aplikacji tylko dla wyszukiwania promieniem. EF obsługuje tabele biznesowe, a migracja SQL tworzy kolumny przestrzenne i indeksy. NTS dodać w zgodnej linii 11 providera dopiero przy edycji/operacjach na typowanych geometriach; jego integracja jest oficjalnie wspierana, ale nie wykonano tutaj testu konkretnego pakietu NTS 11.

### Konfiguracja SDK, pakietów i obrazów dla Package 1

Konfiguracje referencyjne znajdują się w [konfiguracje główne](../../global.json). Są materiałem do użycia w M0, bez utworzenia backendu w repozytorium:

- [global.json](../../global.json): SDK 11.0.100, `rollForward=disable`, `allowPrerelease=false`; ta sama wersja lokalnie, w CI i build stage obrazu. Aktualizacja SDK wymaga jawnej zmiany pinów.
- [Directory.Build.props](../../Directory.Build.props): `net11.0`, `LangVersion=15.0`, nullable, wyłączone preview i lockfile NuGet. Flaga `ContinuousIntegrationBuild=true` w CI uruchamia locked restore.
- [Directory.Packages.props](../../Directory.Packages.props): centralne wersje EF/Npgsql/OpenAPI/test host z linii 11.0.0. To katalog wersji; projekt odwołuje się tylko do potrzebnych pakietów. EF Design jest zależnością narzędziową z `PrivateAssets=all` w odpowiednim csproj. ASP.NET Core runtime pochodzi ze shared framework, bez sztucznego PackageReference do Microsoft.AspNetCore.App.
- [.config/dotnet-tools.json](../../.config/dotnet-tools.json): lokalne `dotnet-ef` 11.0.0 odtwarzane przez `dotnet tool restore`; `dotnet build/test/format` korzystają z przypiętego SDK. Narzędzia frontendowe i generator typów pozostają zgodne z wcześniejszym wyborem, a ich dokładne patche zamraża M0.
- [przypięte obrazy](../../deploy/images.json): build **`mcr.microsoft.com/dotnet/sdk:11.0.100-resolute`**, runtime API **`mcr.microsoft.com/dotnet/aspnet:11.0.0-resolute`**. Oba warianty to Ubuntu 26.04 i są opublikowane w oficjalnym wykazie [SDK](https://github.com/dotnet/dotnet-docker/blob/main/README.sdk.md) oraz [ASP.NET](https://github.com/dotnet/dotnet-docker/blob/main/README.aspnet.md). Zestaw pozostaje niezależny od obrazu CUDA silnika.

Manifest obrazów celowo nie zawiera zmyślonych digestów: M0 musi rozwiązać tagi do rzeczywistych digestów dla wybranej platformy, wykonać pull/build/run i zapisać obrazy finalne jako `tag@sha256:…`. Dokładny tag jest punktem startowym, nie gwarancją niezmienności bajtów. Wariant PostgreSQL 18.7 / PostGIS 3.7.0 pozostaje bez zmian i również wymaga przypięcia realnego obrazu/digestu. Nie wybieramy Alpine, AOT, trimming ani obrazu preview w ramach tej korekty stosu.

Przy przenoszeniu konfiguracji w M0 `global.json`, props i `.config` trafią do wspólnego katalogu głównego rozwiązania .NET zgodnie z layoutem monorepo. Wersje NuGet zapisujemy centralnie, zależności przechodnie w `packages.lock.json`, a CI stosuje `dotnet restore --locked-mode`. Początkowe wygenerowanie lockfile odbywa się kontrolowanie przed tym sprawdzeniem. Weryfikujemy rzeczywiste wartości SDK/TFM/LangVersion, a nie sam fakt obecności plików. Podstawa konfiguracji: [global.json](https://learn.microsoft.com/en-us/dotnet/core/tools/global-json), [Central Package Management](https://learn.microsoft.com/en-us/nuget/consume-packages/central-package-management).

### Licencje i zależności zewnętrzne

.NET/ASP.NET Core/EF Core oraz Angular/Material/CDK używają MIT; Npgsql licencji PostgreSQL; PostgreSQL licencji PostgreSQL; PostGIS GPL-2.0-or-later; Python PSF; Go BSD-3-Clause; Rust MIT/Apache-2.0; FastAPI MIT. MapLibre ma BSD-3-Clause, OpenLayers BSD-2-Clause, OSRM BSD-2-Clause, Valhalla MIT, GraphHopper Apache-2.0. Źródła licencji są w repozytoriach projektów: [ASP.NET](https://github.com/dotnet/aspnetcore/blob/main/LICENSE.txt), [Angular components](https://github.com/angular/components/blob/main/LICENSE), [Npgsql](https://github.com/npgsql/efcore.pg/blob/main/LICENSE), [PostgreSQL](https://www.postgresql.org/about/licence/), [PostGIS](https://github.com/postgis/postgis), [MapLibre](https://github.com/maplibre/maplibre-gl-js), [OSRM](https://github.com/Project-OSRM/osrm-backend/blob/master/LICENSE.TXT), [Valhalla](https://github.com/valhalla/valhalla), [GraphHopper](https://github.com/graphhopper/graphhopper).

Przy dystrybucji zachować wymagane notices i obowiązki poszczególnych licencji, w tym źródła objętych komponentów GPL. Nie utożsamiać licencji renderera z licencją map, kafelków, stylu, fontów, danych modeli lub nagrań. Manifest wydania i SBOM obejmą również zależności natywne. Licencje i uprawnienia do modeli/nagrań pozostają warunkiem ich konkretnego użycia; akceptacja kodu nie nadaje praw do publikacji wideo.

## 6. Kontrakt Engine–Backend i nadzór

### Wybór transportu

| Mechanizm | Właściwe zastosowanie | Decyzja |
| --- | --- | --- |
| Atomowy snapshot + JSONL | Istniejący lokalny kontrakt, łatwy replay, zero zmian Engine | **Engine → agent** |
| Unix socket / lokalne IPC | Niskie opóźnienie na jednym hoście | Możliwe później; obecnie brak takiego API Engine i brak wykazanego zysku |
| HTTP/JSON | Publiczne REST i SSE | Historyczny projekt ingestu zastąpiony ADR018 |
| gRPC/Protobuf | Typowane bidirectional streams, ACK/control na połączeniach inicjowanych przez Agenta | **Agent ↔ backend; ADR018 i PoC M2.0** |
| Broker zdarzeń | Wielu konsumentów i niezależne długie backlogi | Nie na początek |
| Wspólny katalog sieciowy dla API | Pozorna prostota | Nie: blokady, atomowość, opóźnienia i sekrety wiążą hosty |

Agent otwiera dwa rodzaje strumieni gRPC: publikacje per parking i niezależny control per agent, zgodnie z [kontraktami](KONTRAKTY.md#3-grpc-integrationv1--envelope-strumienie-i-trwały-ack). Bez równoległego serwera HTTP. Transport wyników przekazuje pełną autorytatywną projekcję runtime, co upraszcza odzyskanie pominiętych publikacji. Publiczne SSE może być przyrostowe. Surowe obserwacje pozostają w dzienniku przy silniku, poza główną bazą. Manifest początkowej jednostki wybiera mapę jednego parkingu. Import wieloparkingowego SpatialMap jest obsługiwany w katalogu, ale do niezależnego nadzoru trzeba zatwierdzić odrębne artefakty jednostek. Wspólny runtime demonstracyjny wielu parkingów wymaga jawnego zakresu grupy; nie rozdziela się jego pełnego snapshotu po cichu na różne autorytety.

**Bieżący Engine nie ma HTTP/gRPC, hot reload ani per-camera zdalnego start/stop.** Agent jest nowym adapterem do wykonania, a nie odkrytym istniejącym komponentem. `parkvision-multi-camera --manifest … --output-dir …` dostaje nowy katalog uruchomienia. Manifest i artefakty są niezmienne i przypięte SHA256. SIGTERM/SIGINT inicjuje `runtime.stop()`. Supervisor czeka proponowane 15 s, potem kończy grupę procesu; przed oczekiwaniem backend wycofuje publikację danego uruchomienia. Native decode/inference może kończyć się dłużej, więc zamknięcie HTTP nie czeka na dowolnie długą pracę.

Do start/stop jednej kamery w v0.4 agent rekoncyliuje manifest i restartuje jednostkę parkingu; oznacza chwilowe unknown również dla pozostałych kamer tego parkingu. Awaria transportu jednej kamery korzysta z istniejącej izolacji runtime, bez restartu pozostałych. Precyzyjny zdalny restart wybranej kamery jest późniejszym rozszerzeniem API Engine z regresjami sesji, nie funkcją obiecaną przez v0.3.2.

### Tożsamość, kolejność i ważność

Transport zachowuje `(parking_id, slot_id)`, `(parking_id, camera_id)`, `run_id`, pełne `session_id`, mapę `(map_id, revision)`, rewizje i hashe konfiguracji. Nie wyprowadza ID z nazw plików ani nie ucina Unicode. Nowy `deployment_generation` jest tokenem fencing backendu, nie zamiennikiem wewnętrznej generacji Engine. `event_index` to pozycja publikacji w run; `bundle_sequence` to kolejność pracy kamery nadana przed dispatch; sequence/PTS źródła ma jeszcze inne znaczenie.

Jeden aktywny writer na parking ma lease i generation zapisane w DB. Retry tej samej publikacji z identycznym hashem jest idempotentne. Ten sam klucz z inną zawartością jest konfliktem. Stara generation, nieaktywny run, obca kamera lub inna mapa są odrzucane atomowo. Nie wybiera się autorytetu kamery według czasu odebrania danych. Metryka `throughput_samples_per_second` zachowuje dokładnie **parking_id → camera_id → rate**.

API korzysta z kwalifikowanego wyniku Engine i może go tylko ograniczyć: wycofać przy wygaśnięciu, utracie źródła, niewłaściwej rewizji, zamknięciu parkingu lub ograniczeniu uprawnień. `demonstration` i `held` nigdy nie zwiększają kwalifikowanego licznika. Oddzielne są tryby `rtsp`, `paced`, `offline`, domena czasu i trust mode. `host_utc` z nagrania paced nie czyni materiału rzeczywistą usługą live. Publiczny zbiór live przyjmuje wyłącznie autoryzowane źródła RTSP i właściwy tryb zaufania; demonstracje mają osobny namespace/UI.

Dokładny algorytm ważności i odtwarzania znajduje się w KONTRAKTY.md. Proponowany limit świeżości transportu snapshotu to 5 s; heartbeat agenta nie odświeża dowodu. Synchronizacja hostów i budżet niepewności czasu są warunkiem publikacji live. Przy braku wiarygodnego zegara pozostaje unknown.

### Zmiana konfiguracji

```mermaid
sequenceDiagram
  participant O as Operator
  participant B as Backend i DB
  participant A as Agent
  participant E as Engine
  O->>B: Zatwierdzenie konkretnego hasha szkicu
  B->>B: Zapis approval i niezmiennego pakietu
  O->>B: Aktywacja z If-Match
  B->>B: desired generation + withdrawal + outbox
  B->>A: Reconcile generation i piny
  A->>E: Stop starego procesu
  A->>E: Start nowego manifestu i run
  A->>B: observed generation oraz mapa i hashe
  A->>B: Pełny snapshot nowego run
  B->>B: Weryfikacja tożsamości; brak dziedziczenia free
  B-->>O: Stan active po zgodnym observed
```

Zatwierdzenie i aktywacja są różnymi czynnościami. Wskaźniki desired/observed ujawniają częściowe wdrożenie. Błąd startu pozostawia `activation_failed` i unknown, nie przywraca starego potwierdzenia. Rollback tworzy nową generation i sesje nawet dla poprzedniego artefaktu. Zmiana mapy publikowana do klienta jest atomowa z wycofaniem stanu poprzedniej rewizji. Żaden aktor automatyczny nie wpisuje operatora ani daty zatwierdzenia.

## 7. Model domenowy i trwałe dane

Parking jest granicą administracyjną, nie pojedynczą płaszczyzną. Może zawierać wiele poziomów, sektorów i obszarów z różnymi ramami. Poziom ma jawne ID i etykietę; nie musi być liczbą ani należeć do jednego budynku. Sektor i poziom są niezależnymi opcjonalnymi grupowaniami obszarów. Obszary można pokazać razem tylko przy jawnej zgodnej transformacji; sąsiedztwo ekranowe nie dowodzi połączenia fizycznego.

```mermaid
erDiagram
  PARKING ||--o{ AREA : zawiera
  PARKING ||--o{ SLOT : identyfikuje
  PARKING ||--o{ CAMERA : obejmuje
  MAP_REVISION ||--o{ MAP_AREA : opisuje
  MAP_AREA }o--|| FRAME : uzywa
  MAP_REVISION ||--o{ FEATURE : zawiera
  SLOT ||--o{ PROJECTION : ma
  CAMERA ||--o{ PROJECTION : obserwuje
  CONFIG_REVISION ||--o{ PROJECTION : przypina
  MAP_REVISION ||--o{ GRAPH_REVISION : przypina
  PARKING ||--o{ DEPLOYMENT : uruchamia
  USER ||--o{ PARKING_GRANT : otrzymuje
  PARKING ||--o{ PARKING_GRANT : ogranicza
```

Diagram przedstawia relacje logiczne, `||` oznacza jeden, `o{` zero lub wiele. Pełne klucze złożone i reguły poniżej zapobiegają łączeniu obcych parkingów.

| Tabela / rodzina | Klucz i istotne dane | Zasady |
| --- | --- | --- |
| `parkings` | `parking_id text PK`, nazwa, publikacja, adres, lokalizacja geographic nullable, wersja zapisu | Anonimowo tylko opublikowane; miejsce katalogowe nie georeferuje wszystkich poligonów |
| `levels`, `sectors`, `areas` | `(parking_id,id)`; nazwa, opcjonalne powiązania poziomu/sektora | Obszar i ramę wiąże konkretna rewizja mapy; brak sztywnego jednego piętra |
| `slots`, `cameras` | `(parking_id,slot_id)`, `(parking_id,camera_id)` | Stabilne ID, soft retire; źródło kamery przez prywatny `secret_ref` |
| `map_revisions` | `(map_id,revision)`; schema, dokładny artefakt/hash, status review | Niemutowalne po zatwierdzeniu; mapa może zawierać wiele parkingów |
| `map_parkings` | `(map_id,revision,parking_id)` | Zakres publikacji i FK; brak globalnego przecieku przy mapie łączonej |
| `map_frames`, `map_areas`, `map_features` | klucze w obrębie `(map_id,revision)` plus frame/area/feature ID | Zachować tożsamość źródła; feature→area→parking; maks. jeden poligon physical slot w mapie |
| `configuration_revisions`, `configuration_cameras` | `(parking_id,revision)` i kamera, rozmiar, referencja i hashe | Schemat konfiguracji różny od revision; export istniejącym serializerem |
| `slot_projections` | `(parking_id,configuration_revision,camera_id,slot_id)`; polygon JSON, reference | FK do tej samej kamery, miejsca i rewizji; ROI w znormalizowanej przestrzeni obrazu |
| `calibrations` | map/frame/camera/config hash, FIT/CHECK, jednostki, źródło i wyniki | Oddzielne fakty pomiarowe, wynik numeryczny i zatwierdzenie |
| `slot_authorities` | deployment/config + `(parking_id,slot_id)`→camera_id | Jedna jawna kamera; brak automatycznego failover/fusion |
| `entrances`, `exits` | `(parking_id,id)`, geografia nullable, node/area, status, kierunek dojazdu | Łączą drogę z lokalnym grafem; nie używać centroidu parkingu jako wjazdu |
| `graph_revisions`, `route_nodes`, `route_edges` | graph ID/revision + map pin, węzły, skierowane krawędzie, koszt i jednostki | Edge source/target FK, koszt dodatni, provenance; odwrotna krawędź osobno |
| `road_closures` | parking/graph/edge, rewizja zamknięć, od/do, autor/powód | Filtrowanie grafu w adapterze, bez zmiany Dijkstry |
| `approvals`, `audit_log` | actor, czas serwera, obiekt i hash, zakres/komentarz, decyzja | Append-only; plikowe approved_by jest deklaracją, DB uwierzytelnia decyzję |
| `users`, `parking_grants` | Identity user ID, uprawnienia globalne; `(user,parking,permission)` | Operator tylko przypisane parkingi; bez kont kierowcy w MVP |
| `deployments`, `agent_leases`, `commands`, `outbox` | desired/observed generation, run, map/config/graph pins, status | Idempotentne polecenia, fencing i audyt aktywacji |
| `ingest_checkpoints`, `current_publications` | parking/run/generation/source index/hash; bieżący pełny dokument | Jedna transakcja przyjęcia i publikacji; nie jest stanem TemporalState |
| `availability_changes`, `stream_state` | parking + stream epoch + rosnący seq; zmiany, reset, map change | Trwały krótki replay SSE; expiry również tworzy zmianę |
| `availability_history` | event ID + trwały history_sequence per parking, czas źródła/zapisu/obowiązywania, wiersze stanu i odnowienia ważności, piny i kontekst jakości | Kompaktowe fakty do przyszłego Analytics; niezależne od retencji i resetów SSE, bez surowych inferencji/obrazu |
| `analytics_checkpoints`, `availability_aggregates` | przyszły consumer/version/checkpoint; parking/slot/area + okno, jakość/pokrycie | Miejsce w modelu dla okresowych agregatów; tabele/worker wdrażane wraz z modułem, bez przebudowy Engine |

Źródłowe artefakty JSON i prywatne referencje mają dokładny hash bajtów i niezmienny magazyn plików na start. JSONB służy do odczytu/projekcji, nie zastępuje zachowanych bajtów, bo serializacja JSONB może zmienić hash. Baza jest właścicielem aktywnego wskaźnika i uprawnień; zatwierdzony artefakt jest niezmiennym produktem rewizji. Nie utrzymujemy dwóch niezależnie edytowalnych wersji geometrii.

### Cztery reprezentacje geometrii

1. **Image:** piksele pełnej referencji lub znormalizowane ROI z regułą `x/(width−1)`, `y/(height−1)`. Wymiary i hash referencji są częścią tożsamości.
2. **Schematic:** lokalne jednostki bez obietnicy odległości. W JSONB lub opcjonalnej geometrii SRID0 wraz z jawnym frame ID; nie mieszać różnych frame w operacji geometrycznej.
3. **Metric:** metry w określonym lokalnym układzie i z pomiarem/kalibracją. SRID0 z frame ID, dopóki nie istnieje rzeczywisty zdefiniowany CRS. Nie nadawać arbitralnie EPSG:3857.
4. **Geographic:** longitude/latitude EPSG:4326; PostGIS `geometry(...,4326)` do geometrii i `geography(Point,4326)` do odległości katalogowych. Brak georeferencji oznacza brak GeoJSON geograficznego.

Geometrie lokalne mają canonical JSON SpatialMap; na początku nie potrzebują osobnej kolumny PostGIS. Indeks GiST lokalizacji parkingu/wjazdu i `ST_DWithin(geography, geography, radius_m)` obsługuje promień. Bbox i filtry publikacji po stronie DB, keyset pagination po `(distance,parking_id)` dla stałego punktu zapytania. Nie liczyć metrów na stopniach w pamięci NTS. Konwersja do GIS domyka pierścień tylko w kopii reprezentacji, ponieważ SpatialMap Polygon nie powtarza końcowego wierzchołka.

### Retencja i restart

Polityka90 dni szczegółów jest wycofana. Krótkoterminowe szczegóły, cykliczne przetwarzanie i trwałe podsumowania opisuje [projekt M2.0](#m20-historia-agregacja-i-retencja). Konkretne okresy/quota pozostają do walidacji M2.3. Konfiguracje i decyzje approval są przechowywane niezależnie od szczegółów runtime; replay SSE15min jest osobnym, limitowanym magazynem. Cleanup szczegółów wymaga potwierdzonego przetworzenia i możliwości odbudowy agregatów przed usunięciem.
JSONL silnika obejmuje surowe dokumenty i może być duży. Na hoście agenta: budżet 24 h lub 2 GiB na parking, co nastąpi wcześniej, alarm przy 80%; nie obcinać aktywnego pliku pisanego przez Engine. v0.3.2 nie ma rotacji: planowo co najwyżej dobowe nowe uruchomienie z krótkim unknown, archiwizacja/usuwanie wyłącznie zamkniętych runów. Późniejszy mechanizm rotacji musi mieć osobny kontrakt i testy. Brak miejsca → wycofanie, alarm, zatrzymanie jednostki zamiast nieograniczonego retry. Obrazy referencyjne tylko dla uzasadnionej konfiguracji; nagrywanie wideo domyślnie wyłączone.

API po restarcie nie wystawia historycznego free z DB. Tworzy nowy epoch strumienia, zeruje efektywną dostępność i żąda świeżej pełnej publikacji z aktywnego lease. Agent po restarcie nie odświeża starego snapshotu czasem odczytu. Run może zostać wznowiony tylko po potwierdzeniu żywego procesu i nowej publikacji; najprostszy domyślny recovery to nowy run z unknown. Przy utracie DB API przestaje publikować pozytywny stan, klient wygasza go lokalnie. Odtworzenie backupu odwołuje dawne lease/generation, żeby stary host nie odzyskał autorytetu.

### Przygotowanie pod Parking Analytics

Moduł będzie początkowo prywatny dla administratora oraz właściciela/operatora z osobnym parkingowym uprawnieniem `analytics.read`. Właściciel z dostępem do statystyk nie musi uzyskać dostępu do obrazu, sekretów lub zatwierdzania konfiguracji. Publiczne statystyki dla kierowców pozostają przyszłą opcją; nie dodajemy teraz endpointów, ekranów ani implementacji modułu.

**Wybór: trwałe, kompaktowe zdarzenia w tej samej transakcji co projekcja dostępności oraz asynchroniczny worker okresowo aktualizujący agregaty.** Historia obejmuje zmianę stanu, odnowienie terminu, wygaśnięcie, awarię/recovery źródła, lukę, zmianę sesji/konfiguracji/mapy i okres obowiązywania rejestru miejsc. Zapis faktu ma stały mały koszt; transakcja ingest nie wykonuje obliczeń statystycznych. Nie utrwalamy każdej klatki ani raw inference. Same zmiany koloru nie wystarczą: bez historii odnowień ważności nie można ustalić czasu wiarygodnej obserwacji w okresie bez zmian zajętości. Odnowienia można zapisywać jako jeden batch dla zmienionych wierszy.

Proponowany reducer .NET `BackgroundService` działa początkowo w modularnym monolicie, z osobną ograniczoną pulą DB, małymi porcjami, timeoutami i checkpointem per parking. Oddzielenie procesu dopiero po wykazaniu wpływu na realtime. Warianty okresów i podsumowań porównano w sekcji M2.0; nie przyjęto z góry okien5min. Awaria lub backlog workera obniża aktualność statystyk; nie zatrzymuje API, SSE ani Engine. Odczyty dużych raportów korzystają z agregatów i ograniczonych zapytań; read replica/oddzielny magazyn dopiero po pomiarach. Checkpoint i zapis agregatu w jednej transakcji, retry idempotentny po event ID i wersji algorytmu; wywołania po zewnętrznym brokerze nie są wymagane. [Hosted/Worker Services .NET](https://learn.microsoft.com/en-us/aspnet/core/fundamentals/host/hosted-services?view=aspnetcore-11.0).

Triggery nie będą liczyć obłożenia ani rotacji: wykonują pracę w transakcji modyfikującej dane, a sam upływ TTL nie generuje SQL UPDATE. Nie widzą też wszystkich kontekstów źródła równie jawnie jak zdarzenia aplikacji. Mogą później wymuszać prostą integralność/audyt, ale nie są drugim właścicielem historii. Materialized views są możliwe do prostych raportów, lecz okresowy refresh nie zastępuje inkrementalnego checkpointu i wymaga kontroli obciążenia. [Triggery PostgreSQL](https://www.postgresql.org/docs/18/sql-createtrigger.html), [materialized views](https://www.postgresql.org/docs/18/rules-materializedviews.html). Scheduler in-memory bez trwałego offsetu grozi utratą postępu; broker lub TimescaleDB nie są potrzebne do przygotowania tej granicy.

Statystyki będą **ważone czasem**, nie liczbą próbek. Obłożenie obserwowanego zakresu to occupied-time/(qualified free-time + qualified occupied-time), zawsze obok pokrycia czasowego i przestrzennego. Unknown, stale, brak kamery i luka historii nie są free i nie znikają z raportu. Wygaśnięcie kończy przedział dokładnie w deadline, także gdy watchdog zapisze fakt później. Rewizja przypina ówczesną liczbę aktywnych miejsc i przynależność do obszaru; późniejsza zmiana sektora nie przepisuje historii. UTC przechowujemy trwale, godziny szczytu grupujemy według zapisanej strefy IANA parkingu z poprawnym rozróżnieniem DST. Qualified, demonstration, replay/test i domeny czasu są osobnymi wymiarami; domyślne raporty biznesowe obejmują tylko kwalifikowane dane rzeczywiste live.

Rotacja pojazdów wymaga szczególnej ostrożności: przejścia free→occupied→free w ciągłym, kwalifikowanym pokryciu mogą dać **zaobserwowane cykle zajęcia**, nie liczbę unikalnych pojazdów. Zmiana pojazdu podczas ciągłego occupied jest niewidoczna, a przez unknown/awarię nie łączymy cyklu ani nie zgadujemy czasu postoju. Dokładne przyjazdy/wyjazdy i rotacja wymagają przyszłego, niezależnie zweryfikowanego dowodu; architektura dopuszcza nowy typ faktu z własnym pochodzeniem bez rozpoznawania tożsamości kierowcy. Na tym etapie nie projektujemy pełnego modelu statystycznego.

## 8. API i realtime

Publiczny REST: katalog i wyszukiwanie, szczegóły, wersjonowana mapa, snapshot dostępności i wyznaczenie trasy. Operatorski REST: kamery, szkice konfiguracji/map, zatwierdzenie, aktywacja, polecenia procesu, historia, diagnostyka i uprawnienia. Identyfikatory domenowe są nieprzezroczystymi stringami; w URL percent-encode, nie parsować po separatorach.

**REST + SSE** jest najmniejszym interfejsem odpowiadającym jednostronnym aktualizacjom. WebSocket wymaga zarządzania protokołem i ponawianiem również dla zwykłych zapytań; nie ma obecnie komunikacji dwukierunkowej o częstotliwości wymagającej stałego kanału. gRPC nie jest podstawowym interfejsem przeglądarki. Polling co 2 s pozostaje kontrolowanym fallbackiem przy niedostępnym SSE, z tymi samymi terminami ważności.

SSE ma pełny snapshot startowy, przyrostowe **zastąpienia wierszy**, numery sekwencji, epoch, map pin, replay i `reset`. Ingest, projekcja bieżąca, checkpoint i zdarzenie SSE są zapisywane razem w transakcji; wysłanie dopiero po commit. Dzięki temu awaria między DB i wysłaniem nie gubi zdarzenia. To lokalny outbox w jednej bazie, bez brokera. Watchdog wygaśnięć zapisuje wycofania także bez nowej inferencji, a odczyt zawsze sprawdza termin ponownie.

SSE nie jest dziennikiem surowych klatek. Jeden strumień na otwarty parking; lista parkingów aktualizowana osobną zbiorczą subskrypcją dopiero po wykazaniu potrzeby. Limit 256 KiB/1 MiB proponowany odpowiednio dla delta/snapshot, batch zmian do 100 ms; krytyczne withdrawal bez czekania na ten batch. Wolny odbiorca ma ograniczoną kolejkę; po jej przepełnieniu dostaje reset/rozłączenie i pobiera pełny snapshot. Reverse proxy: brak buforowania SSE, heartbeat 15 s, idle timeout ≥60 s, HTTP/2. Utrata połączenia nie przedłuża free. [Standard SSE](https://html.spec.whatwg.org/multipage/server-sent-events.html).

Mapy: immutable URL z revision, ETag i hash; `304` dla tej samej projekcji. Dynamiczne endpointy `Cache-Control: no-store`; bez cache availability w PWA/CDN. API `/api/v1` wersjonuje semantykę publiczną niezależnie od Engine `schema_version=1`. Nieznany major lub nowy enum decyzyjny daje bezpieczny reset/unknown, nie domyślny free. Dodatkowe pola opisowe mogą być ignorowane. Zmiana geometrii to nowa revision, nie nowy numer protokołu.

## 9. Architektura mapy

**Engine → niezmienny SpatialMap → walidowany import backendu → publiczna projekcja mapy → Angular → poligony SVG**. Publiczna projekcja usuwa prywatne ROI kamer, referencje, nazwy plików i szczegóły konfiguracji. Zachowuje ID, współrzędne, osie, jednostki, pochodzenie oraz map pin. Ma własny `representation_sha256` obok `source_sha256`; nie podszywa się pod bajtowo identyczny eksport. Operator pobiera pełny oryginał przez chroniony interfejs.

Mapa geograficzna pokazuje parkingi, prawdziwie georeferowane granice/wjazdy i trasę drogową. Lokalny plan pokazuje oddzielne obszary/poziomy nawet wtedy, gdy parking ma tylko punkt katalogowy na Ziemi. Nie nakładamy planu schematycznego na mapę miasta jako geometrii WGS84.

| Kandydat | Mocna strona | Koszt | Wybór |
| --- | --- | --- | --- |
| MapLibre GL JS | Mapy wektorowe, stylowanie stanów, ruch kamery i warstwy WebGL | WebGL, worker/CSP, kontekst urządzenia | **Geografia** |
| OpenLayers | Wiele projekcji, raster i OGC, narzędzia GIS | Większy zakres niż potrzebny kierowcy | Alternatywa dla przyszłego zaawansowanego edytora GIS |
| SVG | Bezpośrednie poligony, hit testing, tekst, dostępność DOM | Rosnący koszt dużej liczby węzłów | **Plan parkingu** |
| Canvas2D | Mniej DOM, dobre tysiące obiektów | Własny hit testing i dostępność | Zmiana renderera po pomiarach |
| WebGL lokalnie | Bardzo duże plany i animacje | Największy koszt obsługi/QA | Później, gdy SVG/Canvas nie spełnią budżetu |

Wybór opiera się na [MapLibre](https://maplibre.org/maplibre-gl-js/docs/) i [OpenLayers](https://openlayers.org/); kompromis SVG/Canvas jest decyzją projektową. Nie instalujemy równocześnie dwóch geograficznych rendererów.

Angular pobiera geometrię raz na revision. Słownik stanu ma klucz `(parking_id,slot_id)`; aktualizacja zmienia styl/etykietę, nie wierzchołki. `area_id` wybiera panel i ramę, a opcjonalne level/sector grupują widoki. Na pierwszy ekran pobierać tylko bieżący parking/obszar; pełny source artefakt nie musi być wielokrotnie parsowany. Przy dużej mapie dopuszczalne endpointy projekcji obszaru zachowują ten sam pin źródła.

Wolne, zajęte, nieznane i nieaktualne różnią się kolorem, symbolem i tekstem. Osobny znacznik `demonstration`, provenance geometrii i aktualność nie są procentem pewności modelu. Jeżeli źródło nie dostarcza skalibrowanej pewności, UI pokazuje kategorię zaufania i powód ograniczenia; nie tworzy „95% pewności” ze score klasyfikatora. Niezatwierdzoną geometrię kierowca widzi tylko w jawnej demonstracji, operator w trybie review. Wymaganie zatwierdzenia nie może zostać ominięte zielonym stanem zajętości.

Pozycja GPS użytkownika wymaga zgody przeglądarki, pokazuje accuracy circle i nie jest zapisywana jako historia. GPS wyświetlamy na geografii; w lokalnym planie tylko po istnieniu wiarygodnego przekształcenia. W podziemiu punkt startu wybiera się ręcznie, z wjazdu/QR lub niezależnego przyszłego systemu lokalizacji.

### Dane mapowe i koszty

Na początek konfigurowalny komercyjny dostawca wektorowych kafelków, np. MapTiler Cloud, z limitem budżetu i kluczem ograniczonym do domen. Konkretnego planu nie kupuje się w tym etapie; wolumen, sposób liczenia sesji/requestów, cache, geocoding i offline trzeba dopasować do regulaminu planu. [Oferta i limity MapTiler](https://www.maptiler.com/cloud/pricing/).

Alternatywa: własny regionalny zestaw OSM/OpenMapTiles i serwer kafelków, z własnym kosztem CPU/dysku/transferu/aktualizacji oraz licencjami stylu, glyphów i sprite’ów. OSM to ODbL z atrybucją; widoczna atrybucja danych i dostawcy nie może znikać pod UI. Publiczne `tile.openstreetmap.org` ma ograniczoną pojemność, brak SLA i zakaz masowego pobierania; nie jest domyślną infrastrukturą produkcyjną/PWA offline. [Polityka OSMF](https://operations.osmfoundation.org/policies/tiles/), [OpenMapTiles](https://openmaptiles.org/).

## 10. Routing zewnętrzny i wewnętrzny

### Dojazd do wjazdu

| Wariant | Dopasowanie | Zasoby i utrzymanie | Decyzja |
| --- | --- | --- | --- |
| OSRM self-host | Szybki routing samochodowy, HTTP, profile i preprocess regionalny | Import/PBF i preprocessing mogą wymagać dużo RAM/dysku; CPU poza GPU, wielkość zależy od regionu | **Domyślny silnik drogowy** |
| Valhalla | Dynamic costing, multimodalność, map matching | Więcej konfiguracji i tile build; dobry przy rzeczywistych wymaganiach pieszych/transportowych | Rezerwa rozwoju |
| GraphHopper OSS | JVM, custom models, samochód/rower/pieszo | Heap i preprocessing; inny stos runtime | Pełnoprawna alternatywa, brak przewagi w obecnym zakresie |
| Hosted GraphHopper / inny dostawca | Krótszy start i utrzymanie danych przez dostawcę | Opłaty, limity, prywatność punktu startu, zależność od SLA i regulaminu | Opcjonalny provider przy braku zasobów self-host |

Źródła funkcji i licencji: [OSRM](https://github.com/Project-OSRM/osrm-backend), [Valhalla](https://github.com/valhalla/valhalla), [GraphHopper](https://github.com/graphhopper/graphhopper), [hosted limity i ceny](https://www.graphhopper.com/pricing/). Brak porównawczego benchmarku regionalnych buildów; nie deklarujemy stałej liczby GiB dla całej Polski/świata.

Backend definiuje port `RoadRouter` i adapter OSRM, ogranicza profil do samochodu oraz region. Cel to **zatwierdzony wjazd** powiązany z właściwym node lokalnym i dozwolonym kierunkiem; operator sprawdza ostatnie metry trasy. Kontrolujemy odległość snap, stronę drogi, dostęp i kierunek. Brak zgodnego snap, zamknięty wjazd, punkt poza regionem lub brak drogi daje odrębny wynik, bez prostej linii udającej drogę. Parametry `radiuses`, `bearings`, `approaches` wspomagają dopasowanie; należy sprawdzić ich działanie w przypiętym wydaniu, ponieważ publiczna [dokumentacja API](https://project-osrm.org/docs/v5.24.0/api/) opisuje historyczną wersję protokołu.

Dane OSM mogą pomijać prywatny wjazd, ograniczenie, remont lub właściwy kierunek. Wjazdy i końcowy dojazd mają testy terenowe. Nie obiecujemy ruchu live ani aktualnych zamknięć, jeśli provider ich nie dostarcza. Import regionalny początkowo co tydzień, dataset z datą i hashem, build poza ścieżką żądania, test znanych tras, atomowe przełączenie i możliwość rollbacku. Aktualizacja danych drogowych jest niezależna od mapy miejsc i modeli CV. Publiczny serwer demonstracyjny OSRM nie jest podstawą usługi.

Koszt self-host to VM/dysk/backup/transfer i czas importu; hosted to abonament plus requesty/credits. Dla testu budżetowego policzyć np. 1 000 użytkowników/dzień × 3 wyznaczenia = 3 000 żądań/dzień; to przykład, nie prognoza popytu. Rerouting ma debounce, limit częstotliwości i cache statycznego dojazdu, lecz dostępność celu sprawdzana jest za każdym razem.

### Plan przejazdu wewnątrz parkingu

Algorytm pozostaje w `parkvision.spatial.routing`, na początku bez wydzielania nowej biblioteki. Agent w **osobnym środowisku bez modeli ML** instaluje base wheel i obsługuje przyszłe zlecenia routing przez inicjowany przez siebie strumień AgentControl (ADR018). Wywołuje istniejące `route_to_available()`/`shortest_route()` na przypiętej mapie, grafie i dostarczonym świeżym snapshotcie. Wczytanie mapy nie może ładować Torch ani modeli. Backend wybiera parking/wjazd i politykę dostępu, a agent wykonuje obliczenie. Awaria tej fasady nie blokuje katalogu ani dojazdu drogowego.

Obecna publikacja runtime ma opcjonalną trasę od jednego `route_start`; nie wystarcza do dowolnych jednoczesnych kierowców. Nowa fasada wykonuje zapytania per request, nie dodaje stanu wszystkich kierowców do runtime. Wyodrębnienie `parkvision-routing` można rozważyć, jeśli baza Engine staje się kłopotliwą zależnością; na razie nie ma uzasadnienia kopiowania kodu do C# lub TypeScript.

Krawędzie są skierowane. Punkt dostępu do slotu musi należeć do obszaru znanego poligonu. Przejazd między niezależnymi ramami, piętrami i rampami wymaga jawnego połączenia i kosztu; nie wylicza się odległości euklidesowej między obcymi ramami. Aktualne zamknięcia filtrują krawędzie w kopii grafu przed istniejącym algorytmem, z pinem rewizji zamknięć i ponowną walidacją. Reguły wysokości, szerokości, promienia skrętu, dostępności dla pojazdu i prawa ruchu to dodatkowe dane i walidacja — obecny graf ich nie dowodzi.

Backend przekazuje świeży snapshot tej samej mapy i przy odbiorze ponownie sprawdza generation, map pin, cel oraz termin. Race powoduje ponowne zapytanie maksymalnie raz, potem `availability_changed`; brak wolnego miejsca i brak trasy pozostają różnymi wynikami. Trasa nie rezerwuje miejsca. Zmiana celu jest nową propozycją, z komunikatem dla kierowcy; nie zakładamy GPS pod ziemią ani bezpiecznego automatycznego manewru.

`operator_approved` na krawędzi nie wystarcza do deklaracji zatwierdzonej nawigacji. Przed takim statusem potrzebne są zatwierdzone wjazdy, przejezdność i kierunki całej trasy, kalibracja jednostek oraz terenowy przegląd bezpieczeństwa. Początkowo UI mówi **plan przejazdu / demonstracja**, bez obietnicy prowadzenia turn-by-turn. Połączenie Collingwood i ClearPix może być tylko jawnie umownym scenariuszem, z niezależnymi parking ID i ramami, względnym kosztem połączenia i wyłączonym routingiem kwalifikowanym przez taki most.

## 11. Angular i renderowanie

**Angular22, TypeScript strict i strictTemplates, standalone components, lazy routes, Signals dla stanu widoku i RxJS dla połączeń/asynchroniczności.** Store w serwisach funkcjonalnych: `ParkingSearchStore`, `ParkingMapStore`, `AvailabilityStore`, `RouteStore`, `OperatorConfigurationStore`. Nie dodawać NgRx na start; powód do jego wprowadzenia to duży współdzielony workflow i trudne do śledzenia efekty, nie sama obecność SSE. Signals nie zastępują protokołu strumienia. [Interop Angular](https://angular.dev/api/core/rxjs-interop/takeUntilDestroyed).

| Renderowanie | Korzyść dla ParkVision | Kompromis | Decyzja |
| --- | --- | --- | --- |
| CSR | Mapy, GPS i SSE w jednym środowisku; statyczne hostowanie; brak procesu Node na serwerze | Koszt pobrania JS i słabszy pierwszy render/SEO | **Aplikacja kierowcy i operatora w v0.4** |
| SSG | Szybkie statyczne informacje i indeksowanie | Dodatkowy build, dane dostępności muszą być live po starcie | Później dla informacji i publicznych opisów parkingów |
| SSR | Dynamiczne HTML i potencjalnie szybszy widoczny katalog | Runtime Node, cache użytkownika, hydration i rozdział browser API | Dopiero gdy wyniki mobilne/SEO uzasadnią koszt |
| Hybrydowe per route | SSG/SSR opisów, CSR aplikacji/map | Więcej ścieżek QA i deploymentu | Preferowany kierunek rozszerzenia, nie obowiązek startowy |

Angular wspiera CSR, prerendering i renderowanie per route. [Renderowanie hybrydowe](https://angular.dev/guide/ssr). Hydration ma zastosowanie do HTML z SSR/SSG; przyszłe mapy uruchamiać po renderze w przeglądarce, z wydzielonym hostem DOM i stabilnym placeholderem. Nie tworzyć WebGL/Canvas po stronie serwera. [Hydration](https://angular.dev/guide/hydration).

Publiczne wyszukiwanie/mapa i operator mają osobne lazy feature routes, wspólne kontrakty i warstwę transportową. Mapa biblioteczna poza cyklem aktualizacji całej aplikacji; jeden adapter imperatywny, lifecycle cleanup, batching stylów i selektory po ID. Mobilnie najpierw lekka lista wyników i lokalny plan; MapLibre ładowany na żądanie. Błąd WebGL daje listę i SVG, nie pustą stronę.

Proponowany początkowy budżet: główny pakiet aplikacji ≤300 KiB gzip bez modułu geograficznego, funkcjonalna lista w ≤3 s na ustalonym profilu mobilnym, p95 interakcji planu <100 ms dla 2 000 miejsc, brak długich zadań >200 ms przy typowej delta. Są to kryteria przyszłych pomiarów, nie wyniki. Testować Android średniej klasy i iOS, jasny/ciemny motyw, landscape, touch i reduced motion. Przy przekroczeniu budżetu SVG przejść na Canvas za tym samym interfejsem renderera.

**UI: Material/CDK z własnym motywem i CSS/SCSS tokens**. Daje dojrzałe dialogi, formularze i dostępność operatora. Spartan UI jest sensownym kandydatem przy większej potrzebie własnego wyglądu, ale kopiuje helm do projektu i wymaga brain/CDK/Tailwind v4; zwiększa odpowiedzialność za aktualizacje. Tailwind sam nie rozwiązuje dostępności komponentów, a przy Material nie jest konieczny. Nie łączyć obu systemów bez potrzeby. [Spartan instalacja](https://spartan.ng/documentation/installation), [Angular components](https://github.com/angular/components).

Kontrakty REST generują typy przez **openapi-typescript7.x**, a cienkie fasady Angular `HttpClient` zapewniają DI, interceptory, anulowanie i cookies. Generator typów obsługuje OpenAPI3.1, nie wymaga specyficznego szablonu Angular22. Nie generować ręcznie równoległych DTO. SSE ma mały osobny dekoder z walidacją runtime. [Dokumentacja i licencja generatora](https://openapi-ts.dev/introduction).

Połączenie SSE ma jednego właściciela na feature, cleanup przy wyjściu, reconnect z backoff/jitter do 30 s, restart po odzyskaniu widoczności i sieci. `401` operatora kończy retry i prowadzi do logowania. `409 map_revision_mismatch` pobiera nową mapę i snapshot. UI nie kwalifikuje miejsc: renderuje wynik i może go tylko wygasić. Nie wykonuje reguły D, temporal ani fuzji kamer.

PWA po podstawowej aplikacji: instalowalność i cache app shell/static map revision. Dostępność, pozycja, auth i prywatne obrazy poza service-worker cache. Offline oznacza brak bieżących danych i nieaktywne „prowadź do wolnego”. Kafelki offline tylko przy licencji dostawcy; brak automatycznego prefetch publicznych OSM tiles.

## 12. Bezpieczeństwo i prywatność

| Aktor | Dostęp | Granica |
| --- | --- | --- |
| Kierowca anonimowy | Opublikowany katalog, publiczna mapa/stany, żądanie trasy | Bez kamer, sekretów, prywatnych szkiców i historii operacyjnej |
| Operator | Odczyt i zmiany w przypisanych parkingach; uprawnienia configure/approve/operate/history | Parking scope sprawdzany na każdym odczycie/zapisie i w SSE |
| Administrator systemu | Konta, granty, agent enrollment, globalne ustawienia | Jawne uprawnienia; działania audytowane |
| Agent/Engine | Przydzielone parkingi, lease/generation, pobranie zatwierdzonych artefaktów, publikacja wyników | Osobna tożsamość maszyny; bez prawa zatwierdzania geometrii i zarządzania użytkownikami |

Logowanie operatorów przez ASP.NET Core Identity i cookie sesyjne `Secure`, `HttpOnly`, `SameSite`, wspólna domena z API. CSRF token dla mutacji, kontrola Origin, brak tokenów w URL i localStorage. Brak publicznej rejestracji; konta tworzy administrator. Hasła przez standardowy hasher Identity, lockout i rate limits, MFA dla administratora przed wdrożeniem docelowym. Data Protection keys trwałe i chronione; nie tracić sesji przy każdym restarcie kontenera. Zewnętrzny OIDC można później podłączyć za tą samą sesją BFF, bez narzucania Keycloak na start. Podstawa funkcji: [Identity](https://learn.microsoft.com/en-us/aspnet/core/security/authentication/identity?view=aspnetcore-11.0), [ochrona CSRF](https://learn.microsoft.com/en-us/aspnet/core/security/anti-request-forgery?view=aspnetcore-11.0).

Autoryzacja łączy permission i parking scope. Wszystkie FK kamer/miejsc/projekcji zawierają parking. RLS jako druga bariera przed wielodostępnym wdrożeniem: rola aplikacji bez BYPASSRLS i bez ownership tabel, `SET LOCAL` zakresu w transakcji, testy puli połączeń i braku przecieku. Sam globalny filtr ORM nie wystarcza. Publiczny odczyt ma osobną politykę `is_public`; identyfikator obcego parkingu nie nadaje dostępu. Przy wspólnej mapie wielu parkingów publiczna projekcja i cache są związane z zakresem odbiorcy.

TLS na zewnątrz; prywatny gRPC mTLS jest zakończony bezpośrednio w Kestrel, bez przyjmowania tożsamości klienta z nagłówków. Certyfikat jest mapowany na agent enrollment, a parking/camera scope jest odrębnym grantem w backendzie (ADR018). Krótkie timeouty, limity rozmiaru i częstotliwości, ścisły parser JSON, kontrola schema i hash. Agent nie przyjmuje dowolnych komend shell ani dowolnej ścieżki; tylko zamknięte działania i piny artefaktów. Źródła RTSP i adresy routingu są allowlistowane: konfiguracja nie staje się SSRF do metadata/cloud/localhost. Kontener agenta bez Docker socket i bez uprawnień do całego hosta.

Publicznie nigdy nie wysyłać source URL, haseł, ścieżek, ROI referencyjnych, surowych błędów dekodera ani obrazu kamery. Prywatny podgląd referencji ma osobne uprawnienie, audyt i brak cache; nie wchodzi do SSE ani zwykłej mapy. Stanowiska i trasy można udostępnić bez identyfikowania kierowcy. Pozycja z żądania trasy jest przetwarzana doraźnie, nie trafia do logów query/body ani trwałej historii. Logi maskują źródła i sekrety. Wyłączenie publikacji parkingu od razu zamyka jego publiczne subskrypcje, a dynamiczny odczyt nie jest cache’owany publicznie.

## 13. Wdrożenie i obserwowalność

| Środowisko | Układ | Dane i granice |
| --- | --- | --- |
| Lokalne | Compose API+PostGIS, Angular dev, agent i Engine jako proces/oddzielny profil GPU | Syntetyczne fixture/replay; brak obowiązku GPU dla testów API |
| Testowe | Jednorazowe DB, atrapa transportu z rzeczywistymi kontraktami, opcjonalny host GPU | Deterministyczne zegary, wymuszone awarie, bez produkcyjnych sekretów |
| Demonstracyjne | Reverse proxy + statyczny Angular + API + DB + oddzielny Engine | Widoczny banner replay/demonstration; Collingwood/ClearPix niezależne |
| Docelowe | Ten sam układ, osobny host GPU i VM aplikacji; zarządzana lub własna DB | TLS, backup/PITR, monitoring, prywatna sieć, plan utrzymania |

Kontenery OCI dla API/bazy/OSRM, silnik jako przypięty obraz CUDA z odpowiednim runtime lub systemd + venv na kontrolowanym hoście. Agent nadzorowany systemd, Engine proces potomny bez autoreload; agent ma własne środowisko base wheel bez Torch, proces Engine własne zaakceptowane zależności. Nie budować modeli przy deployu weba. Kontrola CPU/RAM, VRAM, liczby wątków BLAS/OpenCV/Numba i kolejki pochodzi z profilu hosta; nie kopiować limitów bez sprawdzenia. Kubernetes rozważyć dopiero przy wielu hostach i rzeczywistej potrzebie schedulera/HA.

Health API `/health/live` sprawdza działanie procesu; `/health/ready` dostęp DB, właściwy schemat i możliwość publikacji. Brak GPU nie zabiera katalogowi readiness. Osobny status integracji wskazuje age publikacji, zgodność generation/map, opóźnienie i stan każdej kamery. Agent liveness nie dowodzi świeżości kamery. Engine gotowy do źródeł dopiero po model load/JIT warmup; gotowość obserwacji wymaga nowych ważnych dowodów. Oddzielne alarmy dla procesu, źródła, Camera Integrity i braku kwalifikowanej dostępności.

Logi JSON z correlation/command/run/session/parking/camera IDs, bez pikseli i sekretów. OpenTelemetry dla HTTP/DB/agent; metryki Prometheus lub exporter OTel i dashboard Grafana. Startowe metryki: ingest lag i age snapshotu, odrzucenia schema/generation/order, reconnect/resets/gaps SSE, aktywne lease, wdrożenia pending/failed, camera health, CI p95, model warmup, GPU/RSS/VRAM, queue/in-flight, expired/discarded/inference_errors i uptime źródła. Nie dodawać slot_id/session_id jako nieograniczonych etykiet metryk; są w logach. Liczniki Engine nie są rozłącznymi klasami i nie sumują się do total. Throughput zachowuje strukturę parking→kamera→rate i oddziela PTS-paced od maksimum.

Proponowane alarmy: snapshot live >5 s → natychmiast withdraw i incydent dostępności; brak agenta >15 s → alarm infrastruktury; clock uncertainty >250 ms → zakaz publikacji live; disk >80% → alarm; powtarzające się restart/backoff lub failed activation → eskalacja operatora. Alarmy nie zmieniają kwalifikacji Camera Integrity. Wznowienie źródła nie czyści przyczyn ani historii decyzji.

Migracje DB jako jeden jawny job przed startem nowej wersji, z blokadą i kopią, nie równocześnie z wielu replik. Zmiany rozszerzające przed usuwającymi; stare API/agent wspierane przez ustalony okres kompatybilności. Backup obejmuje DB, dokładne artefakty map/config/graph, klucze Data Protection i potrzebne referencje; sekrety w osobnym zabezpieczonym magazynie. Codzienny backup do innego hosta, okresowy restore w środowisku testowym i kontrola hashy. Backup nie obejmuje domyślnie wideo ani odbudowywalnych kafelków/danych routingu.

## 14. Zachowanie gwarancji i ryzyka

| Gwarancja z odbioru | Obowiązek integracji |
| --- | --- |
| F01 / F01-R1 | Exclusive TTL, naturalne wygaśnięcie z pollingiem i bez; nowe dane transportowe nie odnawiają starego dowodu; zakaz resurrection po przerwie |
| F02 | Dostęp do slotu we właściwym obszarze/piętrze; przejazd tylko jawnymi krawędziami |
| F03 | Blokada współdzielonych modeli pozostaje w Engine; backend/agent nie wołają inferencji obok ModelPool |
| F04 / F05 | Samodzielna tożsamość GeoJSON; tylko geografia, poprawne pierścienie i otwarte LineString, antymeridian bez zmiany źródła |
| R01 | Host receipt clock RTSP, limit wieku klatki <5 s i odmowa przyszłych/spóźnionych wyników bez zwiększania progów |
| R02 | Pełna para parking/kamera, Unicode i długie ID, rozdzielenie run/generation/session; restart od unknown |
| R03 | Nested throughput parking→camera→rate, bez spłaszczania kamer o tej samej nazwie |
| R04 | Zachowanie konserwatywnego cutoff i FIT/CHECK; warstwa systemowa nie „naprawia” odmowy transformacji |

| NF z v0.3.2 | Zachowane ograniczenie |
| --- | --- |
| NF01 | Ogon CPU/reference przy dwóch workerach pozostaje niepewny; własne p95 poprawiło się tylko opisowo o ok. 1,5%, bez uniwersalnego przyspieszenia |
| NF02 | Długi steady używa jednego unikalnego obrazu; potwierdza stabilne obciążenie i zegary, nie zmienny ruch/światło |
| NF03 | Nowy kernel zwiększa cold warmup ok. 0,52 s; readiness uwzględnia przygotowanie przed źródłami |
| NF04 | Pierwszy profil wall ma niepełną proweniencję polecenia/częstotliwości; nie uzupełniamy jej deklaracją |

Źródło NF i granic F/R: niezależny raport v0.3.2, sekcje 3, 10–11. Nie rozpoczęto napraw. p95 pełnej Camera Integrity ≤1 s, wielodniowe zasoby, fizyczny RTSP, kalibracja terenowa i generalizacja CV pozostają odrębnymi dowodami. Architektura może działać z unknown i jawnie demonstracyjnymi danymi, dlatego badania nie blokują katalogu, autoryzacji, wersjonowanych map i transportu.

Największe ryzyka systemowe: pomylenie zegarów replay/live, przywrócenie starego snapshotu, mieszanie mapy i stanu, split-brain agenta, nieograniczony JSONL, błędny wjazd drogowy, zbyt kosztowny SVG i przeciek wieloparkingowej mapy. Każde ma konkretny test w następnej sekcji. Pozostające decyzje operatorskie dotyczą realnych lokalizacji, zatwierdzenia geometrii/dróg, praw do źródeł i retencji. Nie są nierozstrzygniętym wyborem technologii.

## 15. Testowanie i kryteria akceptacji

Testy backendu mają wstrzykiwany zegar i rzeczywisty PostgreSQL/PostGIS w jednorazowym środowisku. Nie stosować SQLite jako substytutu testów GIS, FK, transakcji i RLS. Testy transportu opierają się na zamrożonych dokumentach Engine; atrapa nie przedstawia się jako rzeczywista inferencja. Prawdziwy GPU/RTSP ma osobny profil integracyjny.

| Etap | Zakres implementacji | Kryterium zamknięcia |
| --- | --- | --- |
| **M0 Kontrakty i narzędzia** | SDK 11.0.100, C# 15 / net11.0, pakiety i narzędzia 11, lockfile i obrazy, minimalny host API, migracja PostGIS, generator typów, walidatory źródłowe | **Obowiązkowa rzeczywista bramka zgodności**: restore/build/publish/test, PostgreSQL18.7/PostGIS3.7.0, migracje EF11/Npgsql11, OpenAPI3.1 i generowany klient; szczegóły poniżej. Zachowane fixture v0.3.2 i odmowa nieznanego schema; bez modeli/GPU w API i agencie |
| **M1 Katalog i mapa read-only** | Model parking/slot/camera, import immutable artefaktów, projekcja publiczna, wyszukiwanie i ETag | Dwa parkingi z tymi samymi camera/slot ID nie kolidują; lokalna mapa bez GeoJSON; map projection bez ROI/sekretów; brak zmian w Engine |
| **M2 Agent i aktualna dostępność** | Nadzór istniejącego CLI, lease/fencing, ingest, checkpoint, snapshot API, expiry i kompaktowa historia | Crash między journal a snapshot; duplikat/inna treść; gap; restart agenta/API; stary run i generation odrzucone; `at==valid_until` niedostępne; reconnect nie ożywia dowodu; offline/paced nie wchodzą do live; historia ma terminy, jakość i rewizje potrzebne przyszłemu Analytics |
| **M3 Realtime i obserwowalność** | Trwały stream, replay/reset, watchdog, metryki, backpressure | Snapshot→subscribe bez luki; utrata eventu/map change; wolny klient; restart epoch; brak free po TTL mimo braku SSE; profile obciążenia i pamięci z sekcji 3 |
| **M4 Operator i konfiguracja** | Identity, parking grants, szkic/review/approve/activate, outbox komend, secret refs | `If-Match` konflikt, idempotencja, rollback nową generation, awaria połowicznej aktywacji; operator A nie czyta/zatwierdza B; CSRF; formalny hash decyzji; RLS i pula bez przecieków |
| **M5 Routing** | RoadRouter/OSRM, zatwierdzone wjazdy, fasada istniejącego Python routing, closures | Trasa do właściwej strony wjazdu; brak snap/no_route/no_available_slot oddzielnie; directed edges, slot access area i rampy; zmiana mapy/celu podczas request; brak niejawnego mostu Collingwood–ClearPix |
| **M6 Frontend kierowcy i operatora** | CSR, lista/geografia/SVG, Signals/RxJS, SSE, mobile i a11y | Poligony z API; same delty bez pobrania mapy; unknown/stale/demo czytelne; GPS denied, WebGL loss, offline; klawiatura/czytnik; budżety mobilne z sekcji 11 |
| **M7 Pilotaż wdrożeniowy** | TLS, nadzór, backup/restore, migracje i aktualizacja niezależnych komponentów | Restore z hashami; rotacja runów; awaria dysku/DB/GPU; test docelowej kamery i wjazdu; monitoring i instrukcja operatora; osobna decyzja o publikacji live |

M6 może zacząć się po M1/M2 na mockach wygenerowanych z kontraktów; M4 i M5 mogą postępować po ustaleniu podstaw integracji. Kolejność to zależności prac, nie wymóg osobnego odbioru każdego wewnętrznego kroku. Przed pełnym frontendem ukończyć podstawowy kontrakt snapshot/replay. Reprezentatywny E2E: import mapy → start run → nowe potwierdzenie → wygaśnięcie bez ruchu → zerwanie SSE → recovery → nowa rewizja → ponowny wybór celu, z niezależną kamerą parkingu B działającą cały czas.

### Package 1 i obowiązkowa bramka M0

**Package 1 = M0–M1.** Zmiana wersji stosu nie dodaje prac M2–M7, właściwego frontendu, procesu agenta, routingu ani modułu Analytics. Pozostają one planem dalszego rozwoju. M1 zachowuje dotychczasowe API katalogu, import i publiczną mapę read-only, wyszukiwanie i ETag oraz wcześniejsze kryteria izolacji i geometrii.

M0 można zamknąć dopiero na podstawie zapisanych wyników wykonania dla dokładnych wersji i digestów:

1. **SDK i język:** `dotnet --info` oraz wynik MSBuild potwierdzają SDK 11.0.100, `net11.0` i C# 15.0, bez preview. Restore lokalnych narzędzi, restore/build/publish oraz testy działają lokalnie/CI i w obrazie SDK; locked restore nie zmienia lockfile ani nie ukrywa konfliktów pakietów. SDK/CLI/EF Design/EF/Npgsql pochodzą ze zgodnych linii 11.
2. **PostgreSQL/PostGIS:** rzeczywista jednorazowa baza, odczyt `version()` i `postgis_full_version()`, połączenie Npgsql11, `ST_DWithin` na geography w metrach i warunkowy GeoJSON. Nie używamy SQLite/in-memory jako dowodu zgodności GIS. Uprawnienie do instalacji rozszerzenia należy do provisioningu/migratora, nie publicznej roli aplikacji.
3. **Migracje:** EF11 + provider Npgsql11 + lokalne `dotnet-ef`/Design11 generują i stosują migrację do pustej bazy oraz wykonują ponowny update bez zmian; kontrola schematu nie zgłasza niezamierzonego driftu. Scenariusz aktualizacji istniejącego schematu dotyczy tylko przygotowanego baseline, jeżeli taki jest w M0 — nie wymyślamy migracji nieistniejącego backendu .NET10. Skrypt/bundle migracji i odtworzenie bazy w testowym środowisku wymagają dowodu.
4. **OpenAPI:** rzeczywiście uruchomiony host ASP.NET11 z Microsoft.AspNetCore.OpenApi11 eksportuje OpenAPI3.1; pełny walidator sprawdza dokument, a test kontraktu sprawdza ID, decimal-string sekwencje, nullable, enumy, błędy oraz kontrakty udostępniane na tym etapie. Typy wygenerowane wybranym narzędziem kompilują się z TypeScript6; nie budujemy przez to właściwego frontendu. Nie muszą istnieć endpointy M2–M7 tylko dlatego, że są opisane w projekcie pełnego systemu.
5. **Testy integracyjne i kontenery:** test host11 wykonuje HTTP→API→Npgsql11→PostgreSQL/PostGIS na rzeczywistych migracjach. Obraz runtime11 startuje jako użytkownik bez uprawnień root, działa health/readiness i połączenie DB; dokumentujemy platformę i digesty. Brak GPU w tym obrazie. Wynik dokumentacyjnej kontroli pinów nie jest wynikiem tych testów.

Blokująca niezgodność oznacza niezaliczone M0 i konkretny opis problemu. Nie obniżamy TFM do10, nie wracamy do providera10 i nie włączamy preview jako cichego obejścia. Poprawki w stabilnej linii11 aktualizujemy spójnie wraz z pinami i ponawiamy dotkniętą bramkę. Te warunki uszczegóławiają istniejące sprawdzenie kompatybilności; nie rozszerzają funkcji Package 1.

Przy przyszłym dodaniu Analytics obowiązują osobne kryteria: restart/duplikat workera nie zmienia sum czasu, opóźniony expiry kończy przedział w deadline, luka i zmiana konfiguracji nie tworzą fałszywej rotacji, demonstration nie trafia do raportu qualified, stare przypisanie obszaru jest odtwarzalne, a obciążony/zatrzymany worker nie pogarsza przyjętych budżetów realtime. Teraz powstaje jedynie projekt tej granicy i wymagania dla historii.

## 16. Rejestr decyzji architektonicznych

Status ADR: **ADR 002 — wybór stosu .NET11/ASP.NET11/C#15/EF11/Npgsql11 zaakceptowany przez użytkownika 4 grudnia 2026; wykonawcza zgodność oczekuje na M0**. Pozostałe ADR zachowują dotychczasowy status propozycji do przeglądu v0.4. Żaden z tych statusów nie oznacza odebranego wdrożenia systemu.

| ADR | Decyzja i powód | Koszt / warunek ponownego rozpatrzenia |
| --- | --- | --- |
| 001 | Modularny monolit API + osobny Engine: transakcje i niezależny GPU lifecycle | Więcej usług dopiero po wykazanym problemie skalowania lub podziale zespołów |
| 002 | **Zaakceptowane: .NET11 STS / ASP.NET Core11 / C#15 / EF Core11 / Npgsql11**. Stabilny stos dla nowego backendu, bez migracji istniejącej aplikacji; typowana konfiguracja, auth i persistence. Zastępuje wcześniejszy wybór .NET10 LTS | Wsparcie11 do14.11.2028 — taka sama data końca jak10 LTS; akceptujemy świeży major ze zgodnymi stabilnymi pakietami. Obowiązkowy M0 i późniejsze aktualizacje w stabilnej linii11; bez zmiany pozostałej architektury i Package 1 |
| 003 | PostgreSQL18/PostGIS3.7 zastępuje plan SQLite | Jeden proces DB więcej; uzasadnienie: geograficzne zapytania, concurrency i RLS |
| 004 / 018 | Snapshot/JSONL lokalnie; gRPC publication/control, bez FastAPI | ADR018 zastępuje HTTP; PoC nie jest produkcyjnym Agentem |
| 005 | Engine właścicielem kwalifikacji, backend projekcją z expiry | System może pokazać mniej free, nigdy sam podnieść trust mode |
| 006 | Niemutowalne map/config/graph i desired/observed generation | Aktywacja może czasowo wycofać parking; hot reload dopiero z dowodem bezpieczeństwa |
| 007 | REST+SSE z trwałym krótkim replay i reset | WS gdy pojawi się uzasadniona częsta komunikacja dwukierunkowa |
| 008 | Angular CSR teraz, hybryda per route w razie SEO/pomiarów | Pierwszy render wymaga JS; oszczędzamy stale działający serwer SSR |
| 009 | Material/CDK + CSS, Signals/RxJS bez globalnego NgRx | Własny wygląd może później uzasadnić Spartan; nie dublować design systemów |
| 010 | MapLibre dla geografii, SVG dla planu | Canvas po przekroczeniu budżetu; brak fałszywej georeferencji |
| 011 | OSRM przez port RoadRouter; wewnętrzny routing istniejącym Python API | Własny preprocessing regionu; hosted provider jako wymienny adapter |
| 012 | Anonimowy kierowca, operator parkingowy i admin, Identity cookies | Zmiana listopadowego modelu dwóch aktorów; OIDC przy integracji organizacyjnej |
| 013 | Bez brokera/Redis/Kubernetes na start | Potrzeby HA/fanout/backlog mają być udokumentowane metrykami przed zmianą |
| 014 | Parking Analytics jako prywatny konsument kompaktowej historii; okresowy worker poza procesem API, bez obliczeń w triggerach | Eventual consistency i jawne pokrycie; rotacja jedynie jako obserwowane cykle do uzyskania silniejszego dowodu |

## 17. Proponowana struktura monorepo

```text
apps/
  engine/                 # istniejący pakiet; osobny release i obraz
  dashboard/              # istniejąca lokalna diagnostyka
  api/                    # jeden ASP.NET host i moduły
    Modules/{Catalog,SpatialConfiguration,EngineIntegration,
             Availability,Routing,IdentityAccess,Operations,
             ParkingAnalytics}/ # ostatni moduł rezerwowany na przyszłość
    Infrastructure/
    tests/
  engine-agent/           # przyszły Python base wheel, klient gRPC, nadzór i routing facade
  workers/                # przyszły host Analytics z tych samych modułów
  web/                    # Angular feature routes i renderer adapters
contracts/
  public/v1/              # OpenAPI i SSE schemas, przykłady
  engine-bridge/v1/       # envelope i source fixture, bez kopii logiki CV
  generated/              # wyłącznie generowane typy, weryfikowany drift
deploy/
  compose/                # profile local/test/demo
  systemd/                # agent i nadzór engine
docs/
  architecture/           # ten projekt po osobnej decyzji o włączeniu do repo
research/                 # istniejący niezależny tor badań
```

Nie wprowadzamy Nx/Turborepo tylko z powodu trzech języków. CLI Angular, rozwiązanie .NET i Python packaging działają niezależnie; CI uruchamia sprawdzenia zależne od zmienionych ścieżek plus wspólne testy kontraktów. Nie przenosimy historycznych danych i wag do Git. Package 1 tworzy wyłącznie potrzebne katalogi API, kontraktów, testów i wdrożenia. Przyszłe moduły nie mają pustych projektów.

## 18. Niezależny plan CV i warunki rozszerzenia

| Tor | Kolejny dowód | Wpływ na aplikację |
| --- | --- | --- |
| Automatyczna geometria i rekonstrukcja tła | Niezależne anotacje, sekwencje i ocena na nowych scenach; rozdzielone paint/curb/uncertainty | Nowe szkice map przez ten sam review/approval workflow |
| Segmentacja oznaczeń | Proweniencja, podziały grupowe, pomiar generalizacji | Sugestie nigdy nie stają się automatycznie fizycznymi slotami |
| ClearPix | Własne etykiety, wszystkie komentarze operatora, osobna walidacja widoczności | Niezależny parking i status demonstracyjny do kwalifikacji |
| Kalibracja i Camera Integrity | Fizycznie niezależne FIT/CHECK, pomiar, terenowe scenariusze odmowy | Może podnieść kwalifikację po osobnej decyzji, bez przebudowy API |
| Optymalizacja | Profilowanie konkretnego hosta, NF01–NF04, jakość/latencja/zużycie | Osobny release Engine i regresje kontraktów |
| RTSP terenowe | Autoryzowane źródła, transportowy wiek, utraty/restarty, wielodniowe zasoby | Zmiana źródła w pinowanym deployment; brak domyślnej obietnicy SLA |

Backend rozwija katalog, role, trwałość, mapy i streaming na kontraktowych fixture i zaakceptowanym runtime. Frontend rozwija prezentację także dla unknown i demonstration. Nowe modele/geometrie wchodzą przez istniejące rewizje, hashe i operatora. Nie istnieje automatyczna promocja modelu ani fuzja wyników research z produkcyjną dostępnością.

## 19. Historyczny zakres dostawy etapu architektury

Poniższe zamknięcie dotyczy źródłowego projektu przed Package 1. Bieżący stan implementacji M0–M1 jest na początku dokumentu.

Dostawa obejmuje ten projekt, kontrakty z payloadami/scenariuszami, projekt OpenAPI oraz dowody tożsamości i kontroli dokumentacji. Weryfikacja maszynowa sprawdza składnię JSON, lokalne referencje OpenAPI, przykłady i niezmienność źródeł. Zakres i wynik zapisano w [kontroli dokumentacji](PROVENANCE.md#architecture-inputs); nie jest to pełna certyfikacja OpenAPI ani test przyszłego systemu.

Repozytorium, zaakceptowany silnik i historyczne materiały pozostawiono bez zmian. Nie wykonano checkoutu gałęzi, stagingu, commitów, push, merge ani PR. Nie nadano zatwierdzeń geometrii, modeli lub parkingów.

**PARKVISION V0.4 SYSTEM ARCHITECTURE & TECHNOLOGY SELECTION READY FOR REVIEW**


## M2.0 — sesje, bezpieczeństwo i odporność

Docelowy przepływ (wdrożone pozostają wyłącznie M0/M1 i Engine; poniższy ingest to projekt):

```mermaid
sequenceDiagram
  participant E as Engine: niezmieniony writer
  participant A as Agent M2.1
  participant B as Backend M2.2
  participant D as PostgreSQL
  E->>E: tmp fsync → journal fsync → replace → dir fsync
  A->>E: current bytes + jawna para → zgodny journal
  A->>A: pełna walidacja → frozen envelope/spool fsync
  A->>B: Connect OpenSession (mTLS, scope)
  B->>D: authority lock / grant sesji
  B-->>A: SessionGrant / credit
  A->>B: FrozenPublication
  B->>B: wire/hash/source/pins/scope/time validation
  B->>D: lock authority; recheck fence; inbox + projection + history + outbox
  D-->>B: COMMIT
  B-->>A: Receipt ACCEPTED/hash/commit_sequence
  A->>A: trwały checkpoint → cleanup spool
```

Control stream jest niezależny; Agent inicjuje go nawet bez danych publikacji. Publiczne REST/SSE otrzymują wyłącznie projekcję Availability i outbox, nie source JSON/Protobuf. Podział odpowiedzialności: Engine kwalifikuje; Agent wiąże artefakty/nadzoruje i dostarcza; EngineIntegration waliduje authority i wykonuje transakcję; Availability ogranicza deadline i projektuje; Operations obserwuje; przyszłe Analytics redukuje historię asynchronicznie. Katalog/mapy i routing drogowy pozostają dostępne bez modeli/GPU. Poziomy/sektory/członkostwo pochodzą z przypiętych rewizji, nawigacja nie używa domniemanego GPS wewnątrz budynku.

### Stany jednostki i dostawy

```mermaid
stateDiagram-v2
  [*] --> Unknown
  Unknown --> Starting: autoryzowany grant / nowe run i session
  Starting --> Active: nowe dowody + poprawne piny i zegar
  Active --> Suspect: zerwanie sieci / brak postępu ACK
  Suspect --> Active: reconnect przed expiry; dowód nadal ważny
  Active --> Fenced: source TTL / lease expiry / stop / zmiana konfiguracji
  Suspect --> Fenced: deadline dowodu / lease / restart Agenta
  Starting --> Fenced: błędne pliki / start failure
  Fenced --> Unknown: withdrawal + nowa generacja i run
```

Każdy wiersz ma własny exclusive deadline; Active nie jest globalną kwalifikacją wszystkich slotów. Nawet przed Fenced żaden wygasły wiersz nie może być free. Po fence ta sama generacja/run nie odżywa od heartbeat. Backend/Agent restart wymaga nowego run zgodnie z ADR015, a nie odtworzenia registry z pliku.

```mermaid
stateDiagram-v2
  [*] --> Candidate
  Candidate --> Spooling: spójny current + record
  Candidate --> Gap: pominięty index / utrata journal
  Spooling --> Pending: fsync immutable envelope
  Pending --> InFlight: credit
  InFlight --> Pending: timeout / rozłączenie / niepewny COMMIT
  InFlight --> Checkpointing: ACCEPTED lub DUPLICATE o zgodnym hash
  Checkpointing --> Done: fsync checkpoint
  Checkpointing --> Pending: crash przed checkpoint
  InFlight --> Quarantine: conflict / rejected
  Pending --> Fenced: epoch lub generation nieaktywna
  Gap --> Candidate: nowa pełna spójna para + jawna luka
```

### Macierz awarii i punkt liniaryzacji

| Zdarzenie | Wymagana reakcja / trwały ślad |
| --- | --- |
| Restart Engine | Nowy run/sesje, index0, unknown; stary tail journal nie jest commit proof |
| Restart Agenta | Odczyt immutable spool/checkpoint; stare zaakceptowane bytes diagnostycznie rozliczone, bez nowego TTL; fence starej jednostki i nowy run przed live |
| Restart backendu | Zanim listener/readiness dostępności: pod advisory lock nowy backend_instance_id, fence aktywnych jednostek i nowy stream epoch; persisted free nieważne; nowy run. Katalog ma osobną readiness |
| Sieć przerwana | Ograniczony backlog/credit, retry dokładnych bytes; lokalny timeout nie dowodzi rollback. Source freshness5s może zakończyć run wcześniej niż lease15s |
| Lease wygasł | Nieodnawialny po deadline, nowa generacja/run. Heartbeat jedynie odnawia aktywny lease w transakcji, nie source deadline |
| Dwóch agentów | Bez automatycznej preempcji; grant/transfer i każdy ingest pod tym samym lock authority |
| Przed COMMIT | Rollback całego inbox/projection/history/outbox, retry identycznej publikacji |
| Po COMMIT przed ACK | Retry → duplicate, oryginalny receipt sequence, żadnego nowego faktu/TTL |
| Starszy index / duplicate | STALE albo DUPLICATE/CONFLICT zgodnie z inbox, bez nowego checkpointu i ważności |
| Gap source | Pełny snapshot może przywrócić bieżącą spójność tylko przy ważnym fence/dowodzie; historia zachowuje lukę i nie rekonstruuje pominiętych przejść |
| Restore całej lub części DB | Ingress zamknięty; nowy installation_epoch poza backupem DB; zgranie wszystkich API i kontrolerów, fence leases/run, nowy stream epoch, kontrola hash/revisions; dopiero nowe źródło. Częściowy restore nie jest zwolniony z rotacji całej instalacji |
| Zmiana map/config | Najpierw withdrawal/fence, nowe zatwierdzone piny i run. Stare rows/komendy/mapa nie zasilają nowej projekcji |
| Cofnięcie/rozjazd UTC | U przekracza250ms lub porównanie UTC z monotonic wykrywa skok → unknown/fence; już wygasły dowód nie wraca po cofnięciu UTC |
| Przeciążenie / dysk pełny | RESOURCE_EXHAUSTED/credit0, ograniczone spool/queues, alarm i source TTL. Coalescing wyłącznie kandydatów z gap. Withdrawal ma rezerwę zasobów i nie czeka na Analytics |

Backend-instance jest dodatkowym fence procesu, nie nowym installation_epoch. W obecnym planie jeden host API jest właścicielem ingestu. Startup blokuje konkurencyjny host; wznowiony stary proces sprawdza aktualny backend-instance pod lock w każdej mutacji. W przyszłym HA potrzebny osobny zatwierdzony model ownership; nie wolno po prostu skalować replik z tym startup reset. Epoch porównuje się z aktywną konfiguracją provisioningu i kopią DB; mismatch blokuje ingest i availability readiness. Przechowywanie epoch wyłącznie w tej samej kopii bazy nie chroni restore.

Lease jest ograniczony zarówno terminem serwera, jak i monotonicznym budżetem lokalnej sesji backendu. Odnowienie po oczekiwaniu na lock ponownie sprawdza expiry i skoki czasu; przy braku wiarygodnego zegara nie przedłuża autorytetu. Widoczność przy GET/SSE także filtruje deadline/fence nawet bez działania watchdoga. Nigdy nie persistować reusable TTL, który restart/replay może uruchomić od nowa.

### Tożsamość i PKI

mTLS bezpośrednio w Kestrel z dedykowanym prywatnym trust bundle. SAN URI np. `urn:parkvision:agent:<opaque-id>` mapowany na enrollment (agent ID, dozwolone cert thumbprint/serial/issuer, aktywny status), potem na parking i pełne camera keys z config revision. SAN weryfikowany dokładnie, CN ani podany agent_id nie są tożsamością. Zaufany cert bez enrollment/grantu nie uzyskuje prawa publikacji. Per-frame sprawdzane epoch/session/fence/scope; TLS connection nie zamraża autoryzacji na całe30min.

Jedna mała offline CA + issuing workflow admina wystarczą; nie dodajemy Vault/OIDC/automatycznej infrastruktury PKI. Klucz CA poza hostem API. Klucze agentów tworzone lokalnie,0600, tylko UID usługi, poza repo i logami, mount read-only; rotacja przez nowy klucz/cert i ograniczone nakładanie aktywnych thumbprintów. Revoke w enrollment/denylist natychmiast zamyka przypisane streamy, unieważnia lease i wycofuje stan, nawet jeśli TLS sesja trwa. Data ważności certyfikatu jest sprawdzana również timerem streamu. Zmiana bundle wymaga kontrolowanego reload/restart; stary cert odrzucony przed końcem overlap. Próby rotacji/revoke żywego streamu są bramką M3.2, nie zaliczonym testem PoC. PoC używa jednorazowej CA i celowo RevocationMode.NoCheck z lokalnym testowym enrollment; tego ustawienia nie wolno kopiować jako kompletną politykę produkcji.

Tenant nie jest nowym polem domenowym: obecny model to instalacja i parking-scoped grants. Przyszłe niezależne organizacje wymagają osobnej migracji RLS/modelu przed wielodostępnym wdrożeniem, nie zaufania tenant_id z envelope. N02/N03 blokują wprowadzanie innych writerów konfiguracji bez sprawdzenia pinów; ingest ma własne ograniczone DML tylko na tabelach runtime, bez prawa zmiany zatwierdzonego katalogu. Logi: codes/rozmiary/hash/correlation, autoryzowane ID w ograniczonym audycie; bez cert private keys, RTSP URL, raw snapshot/frame_result i obrazu. Publiczny klient nie poznaje Agent/Engine IDs ani źródeł kamer.

<a id="m20-historia-agregacja-i-retencja"></a>

## M2.0 — historia, agregacja i retencja

Historia to kwalifikacja obserwowana w określonym przedziale, nie liczba publikacji i nie prawdziwy czas fizycznego postoju. Evidence horizon dotyczy obserwacji/werdyktu Engine; renewal ciągłego dowodu przed expiry może rozszerzyć odcinek, retransmisja/heartbeat nie może. Metryki przechowują jawnie: qualified free/occupied duration, unknown, stale, gap, unobserved, configured slot-time oraz coverage, osobno source_class, authority, map/config revision i algorithm_version. Śledzenie inferred/estimate jest osobnym wymiarem, nie qualified availability. Kategorie czasu są rozłączne według reguły gap → stale → unknown/unobserved przy braku kwalifikacji; przyczyny można zachować dodatkowo, bez podwójnego sumowania. Nie mieszać czasu parkingu z sumą slot-time.

| Wariant | Zalety | Koszt / ryzyko |
| --- | --- | --- |
| Godzinowy batch | Małe opóźnienie raportu i ograniczony zakres retry/korekty | Powtarza skan szczegółów, watermark zamknięcia i rezerwa na late events; koszt slot-hour nawet bez zmian |
| Dzienny batch | Mało rekordów i prosty job | Do25h oczekiwania DST, większy backlog i szczegóły potrzebne do zakończenia doby; brak intraday raportu |
| Inkrementalny | Praca proporcjonalna do zmian, szybki checkpoint, przedziały ciągłych stanów | Trudniejsze korekty poza kolejnością i recovery; renewal nie zawsze da się złączyć; nie zastępuje weryfikacji zamknięcia |
| Mieszany — rekomendowany | Małe porcje reducerów + kontrola godziny/doby + trwałe kompaktowe podsumowania | Więcej stanu roboczego i wymagana niezależna weryfikacja przed cleanup; bez atomowego checkpointu podwójne zliczenie |

### Projekt tabel i procesu M2.3

1. `runtime_inbox` (numeric source index/gen, exact envelope/hash i commit reference) ma własny horyzont deduplikacji; kompaktowy tombstone tożsamości nie jest automatycznie usuwany z historią. Po wygaszeniu run/generation fencing pozwala odmówić dawnego retry bez przechowywania wszystkich blobów. Stan aktywnego run nie może utracić fingerprintów i potem akceptować zmienionego starego indexu.
2. `history_facts` partycjonowane po recorded_at UTC, z `(parking,history_sequence,event_version)` i efektywnym czasem, oryginalnym deadline, authority/session/source_class/pinami, slot set i przyczyną. Małe append batch i dedup w transakcji ingest. Zdarzenia nie mają obrazów ani raw inference. Indeks lokalny `(parking,history_sequence)`; unikat globalny nie jest udawany przez partition PK pozbawiony klucza partycji. Dedup pozostaje niepartycjonowanym inbox, a sequence alokowana pod authority parkingu.
3. `history_intervals`/stan reducera: półotwarte [start,end), slot tuple, rewizja, state/quality, authority i źródłowy zakres facts. Łączenie tylko ciągłych/nakładających się **ważnych** odcinków o identycznych wymiarach, bez gap, expiry, zmian revision/session/authority. Następny inny stan skraca poprzedni; na przykład free do5, renewal w3 do8, occupied w7 do10 daje free[0,7), occupied[7,10), potem stale. Renewal w6 po expiry5 nie uzupełnia [5,6). Unknown i niesłuszne stare odnowienie nie odżywiają free (F01-R1).
4. Trwałe `parking_hour_summary` (parking/obszar, bucket_start/end UTC, revision, tzdb/algorithm), `slot_day_summary` i `parking_day_summary`: integer microseconds per rozłączna kategoria, configured slot-time, coverage, late/gap/correction flags, input sequence bounds i digest wejścia. Per-slot-hour tylko jeżeli uzasadni go produkt/budżet, nie zakładamy jego wiecznej retencji. Zakres kolumn i indeksów mierzyć przed M2.3. Slot-day zachowuje dawne członkostwo, nie dołącza dzisiejszego sektora.
5. `aggregation_checkpoint`/dirty ranges i `partition_processing_manifest`: source high-water, algorithm, input count/hash, sum control, zakres korekt, verification status/verified_at. Worker pobiera parkingowy advisory lock i bounded batch po history_sequence; zapisuje zastąpione agregaty i checkpoint atomowo, nie dodaje przyrostów drugi raz przy retry. Używa snapshotu MVCC/high-water; nowy ingest powyżej granicy trafia do kolejnego przebiegu, late effective_at oznacza dirty history buckets, nie cichy skip. Weryfikacja niezależnym query/reference sweepem liczy sumy także unknown/gap, nie tylko checksum wierszy.

Rzeczywista niezmienność rewizji i pełne composite FK muszą być domknięte przed nowymi writerami konfiguracji (N01–N03). Nowy model nie zmienia migracji M0/M1 w M2.0. Wszystkie source uint64 mają numeric(20,0) CHECK; wewnętrzny history_sequence może być signed bigint z jawnym fail-closed przed końcem zakresu, nigdy wrap.

### Czas, korekty i bezpieczne usuwanie

UTC przechowuje się trwale; timezone i wersja tzdb są pinem klasyfikacji bucketów. Doba ma23/24/25h; historyczny slot/config podlega okresowi aktywności, nie zawsze86400s. Powtórzona lokalna godzina jesienna ma dwa różne UTC bucket IDs. Agregacja civil-day jest obliczana z przedziałów przed cleanup, z rozcięciem po rzeczywistych granicach strefy; nie wolno ślepo sumować UTC godzin do lokalnej doby, bo offsety mogą mieć minuty i zmieniać się wewnątrz godziny. Korekta timezone nie przepisuje dawnych bucketów bez wersjonowanej operacji i dostępnych szczegółów.

Spóźniony fakt/correction zachowuje recorded_at i effective_at oraz odniesienie do poprzedniego faktu. W otwartym horyzoncie szczegółów worker przelicza całe dotknięte okno do nowej aggregate revision i atomowo zastępuje, nie inkrementuje drugi raz. Zatwierdzony late watermark to operacyjna polityka, nie dowód, że później nic nie przyjdzie. Po usunięciu szczegółów korekta wymaga wystarczającego jawnego źródła/archiwum; inaczej summary jest oznaczone incomplete/correction_unresolved. Brak danych nie jest odgadywanym free.

Cleanup wymaga zamknięcia partycji na nowe zapisy (nowe late facts do aktywnej correction partycji), braku aktywnych batchy czytających usuwany segment, osiągnięcia high-water przez wszystkich wymaganych konsumentów, zerowego dirty backlog dla zakresu, niezależnej reprodukcji summary z nadal dostępnych facts, integralności pinów i zweryfikowanego backup/restore. Krótka transakcja/advisory maintenance lock przechodzi verified→sealed→detached; ponownie sprawdza warunki przed DROP. Awaria pomiędzy fazami jest idempotentna i zachowuje manifest; sam checkpoint nie uprawnia do DELETE. Korekty do sealed zakresu nie mutują jego starych facts.

Proponowany eksperymentalny horyzont szczegółów24–72h i grace spóźnień należy dobrać w M2.3, razem z quota i szybkością odbudowy; **nie jest zatwierdzonym okresem retencji**. Agregaty trwałe, dopóki istnieje uzasadniony produktowo wymóg i zasoby. Jeżeli quota zostaje osiągnięta przed weryfikacją, nie kasujemy cicho nieprzetworzonych danych: alarm, ograniczenie przyjmowania niekrytycznej historii/jawny trwały gap według zatwierdzonej polityki. Withdrawal i unknown działają mimo braku miejsca na szczegóły. Bezstratne łączenie dotyczy zadanych miar czasu/kwalifikacji, a nie odtwarzania każdego renewal/oryginalnej serializacji. Po DROP nie będzie możliwe wyliczenie dowolnej przyszłej metryki ze źródeł, których już nie ma; ta granica musi być jawna dla Analytics.

### Pomiary i model skali

PoC SQL na PostgreSQL18.7/PostGIS3.7.0: 1 200 000 syntetycznych slot-renewals, 1 000 slotów ×1 200 s, dwie ciągłe klasy stanu. Heap/TOAST81 969 152B, indeks37 871 616B, łącznie119 840 768B (~99.9B/fakt); WAL149 756 584B obejmuje INSERT i zbudowanie indeksu. Zredukowane **dla tego ciągłego przypadku**2 000 przedziałów zajęły221 184B, bez dowodu takiej redukcji przy częstych zmianach/gap. 168 000 slot-hour:25 272 320B (~150.4B/wiersz), 7 000 slot-day:1 130 496B (~161.5B/wiersz). Eksperyment rozmiaru użył tmpfs, więc jego czasy SQL nie są prognozą dysku produkcyjnego; osobny test ledger COMMIT używał dyskowego wolumenu i fsync/synchronous_commit=on.

| Założenie (jeden parking publikuje cały swój zakres) | 2 parkingi /4 kamery /200 slotów | 20 /100 /10 000 | 100 /500 /50 000 |
| --- | --- | --- | --- |
| Częstotliwość publikacji | 1Hz/parking | 1Hz/parking | 1Hz/parking |
| Publikacje/dobę | 172 800 | 1 728 000 | 8 640 000 |
| Slot-renewals/dobę, każdy slot odnowiony1Hz | 17.28 mln | 864 mln | 4.32 mld |
| Surowy wariant ~100B/fakt, bez WAL/backup | 1.73GB/d | 86.4GB/d | 432GB/d |
| Trwały slot-day ~162B | 32.4KB/d | 1.62MB/d | 8.10MB/d |

Wariant0.2Hz mnoży renewals przez0.2; wariant2Hz przez2. Obecny Engine publikuje także zdarzenia/heartbeat per kamera; **nie ma gwarancji jednego snapshotu/s/parking**. Przy100 kamerach emitujących1Hz może być100 publikacji/s, a pełny parkingowy snapshot wielokrotnie odnawia te same sloty; gdy100 publikacji/s zawiera średnio500 slotów, to4.32mld pozycji/dobę przed redukcją. Górna granica zależy od liczby naprawdę zmienionych state/deadline, nie tylko odebranych publikacji. Przy50% czasu unknown nie wolno zakładać50% free. Profile są założeniami wymiarującymi, nie zmierzoną pojemnością.

Rzeczywisty terminal snapshot PoC:6 422B, z kompaktowym envelope około7KiB; observation fixture jest większy. Koszt transportu = parking publications/s × zmierzony rozmiar wire, bez obrazów. Dla100pub/s i7KiB to~0.7MiB/s payload, ale przy4MiB limicie~400MiB/s; należy walidować deployment i mierzyć reprezentatywne duże dokumenty, nie ekstrapolować małego terminala. Kopie: file read→Python bytes→protobuf buffer→C-core→Kestrel/ByteString→JSON DOM→Npgsql/WAL; brak zero-copy end-to-end. Runtime walidacja i DB mają ograniczoną współbieżność, ponowny parse source po obu stronach jest kosztem poprawności. PoC rozdziela RPC echo/validation i RPC z prawdziwym COMMIT; nie mierzy produkcyjnej projekcji/SSE ani inferencji. Dane p50/p95/CPU/RSS i surowe logi pozostają w raporcie poza repo.

Przy zmierzonym małym payload parser Python JSON zajmuje dziesiątki mikrosekund; nie wykazano potrzeby simdjson. Nie dodano alternatywnej biblioteki ani nie deklaruje się jej zgodności. Gzip przetestowano rzeczywiście jako kompresję request gRPC i osobno zmierzono rozmiar/CPU; domyślnie off do testów większego profilu, bo oszczędność sieci może nie rekompensować CPU/RAM i ryzyka dekompresji.


```mermaid
stateDiagram-v2
  [*] --> StartupClosed
  StartupClosed --> RuntimeFenced: lock startowy / nowy backend_instance
  RuntimeFenced --> ReadyUnknown: reset sesji i stream epoch
  ReadyUnknown --> Serving: nowe run i ważne dowody
  Serving --> Serving: duplikat bez TTL / drugi agent odrzucony
  Serving --> ReadyUnknown: lease lub source expiry / restart Engine lub Agenta
  Serving --> SafetyClosed: skok zegara / quota / przeciążenie
  SafetyClosed --> RuntimeFenced: odzyskanie zasobów i nowa generacja
  Serving --> RestoreQuarantine: partial lub full restore DB
  RestoreQuarantine --> EpochRotated: ingress zamknięty / nowy zewnętrzny epoch
  EpochRotated --> RuntimeFenced: piny i kopia DB zweryfikowane
  Serving --> StartupClosed: restart backendu
```

```mermaid
stateDiagram-v2
  [*] --> OpenPartition
  OpenPartition --> Processing: MVCC high-water i checkpoint
  Processing --> OpenPartition: late event / dirty bucket / retry
  Processing --> Verified: niezależna reprodukcja sum i pinów
  Verified --> OpenPartition: korekta przed seal
  Verified --> Sealed: wszyscy konsumenci i backup sprawdzeni
  Sealed --> Detached: maintenance lock / ponowna kontrola
  Detached --> Removed: verified manifest / idempotent DROP
```

## Kandydat Engine Agent M2.1 (11 grudnia 2026)

W `apps/engine-agent` powstał odrębny klient Python, bez Torch/inferencji i bez
HTTP serwera. Nadzoruje zaakceptowany Engine0.3.3 jako osobny proces; reader i
walidacja/SQLite spool działają poza asyncio, grpc.aio pozostaje w jednej pętli.
Każdy parking ma własny reader, runtime i scope sesji; publikacje i control używają
oddzielnych wychodzących kanałów mTLS. Lokalny SQLite nie jest bazą ingest ani
zamiennikiem PostGIS. Kandydat nie zmienia źródeł Engine, API i migracji Package1.

Ujawniony brak terminalnego Agent→Backend withdrawal rozwiązano po osobnej
zgodzie użytkownika małym rozszerzeniem istniejącego AgentControl; bez nowej
usługi infrastrukturalnej. [Dokładna semantyka](KONTRAKTY.md#m21--wykonawczy-profil-agenta-i-autoryzowana-korekta-control)
i [uruchomienie/ograniczenia](../../apps/engine-agent/README.md).
M2.1 jest kandydatem do niezależnego review; produkcyjny ingest M2.2 i wcześniejsze
bramki field/WAN/clock/revoke/backend-validator pozostają osobne.

## M2.2 / M2.3 — wykonany kandydat

`Modules/EngineIntegration` wiąże oba istniejące RPC z monolitem ASP.NET Core. Jeden proces posiada advisory lock ingress; transakcja utrzymuje installation/enrollment locks, authority `FOR UPDATE`, następnie sprawdza aktualny grant/piny. Inbox, pełna projekcja, fakty, outbox i checkpoint zatwierdzają się razem z `synchronous_commit=on`. Withdrawal, transfer, revoke, startup i istniejący importer konfiguracji stosują ten sam fence. Runtime ma osobną pulę dla safety operacji i nie może modyfikować katalogu. Zewnętrzny installation_epoch jest wymagany także po restore.

`Modules/OccupancyHistory` przetwarza ograniczone okna 5-minutowe, z per-timeline cursor, dirty markers i MVCC high-water. Przedziały dzielą wspólny kontekst; identyczne odnowienia nie zwiększają liczby stanów. Permanentne wymiary obejmują membership/map/config i archiwalne reguły strefy czasowej. Live/unassigned tworzą fizyczną oś UTC, pozostałe klasy osobne, ograniczone czasem źródła zbiory per run. Obserwacje i inferred estimates zachowują oddzielne sumy; gap/stale/unknown nie dają kwalifikowanej dostępności. Terminalny fence ogranicza również dowody o nieznacznie przyszłym czasie źródła.

Wybrana polityka: 72h szczegółów + 24h grace, zaokrąglone do pełnych dni UTC (konfigurowalna, minimum 48h szczegółów). Przed seal/detach/drop wymagane są sprawdzone źródła z odrębnej odtworzonej bazy, niezależna reprodukcja wszystkich wymaganych okien, zgodny manifest agregatów, checkpoint i brak dirty scope. Korekta po seal może otworzyć zachowane źródła i unieważnia stary proof; po utracie szczegółów pozostaje jawnie unresolved. Domyślnie cleanup jest wyłączony. [Instrukcja uruchomienia, limity i recovery](../operations/ENGINE-INGEST.md).

## M3 — wykonana projekcja publiczna i operacje

`Modules/Availability` jest publiczną granicą DTO nad istniejącym katalogiem i
EngineIntegration; nie klasyfikuje obrazu. Osobna ograniczona pula PostgreSQL
materializuje pełne publiczne snapshoty i konsumencki checkpoint istniejącego
transactional outbox. GET i worker stosują spójny MVCC odczyt map/config/membership
oraz aktualnej authority/evidence. Backend może wyłącznie ograniczyć kwalifikację.
SSE korzysta z trwałego replay, jednego znacznika wake-up/subskrypcję i współdzielonej
projekcji, z osobną pętlą na parking. Wolny klient nie utrzymuje transakcji ani
kolejki dokumentów ingestu/historii. Publiczny epoch jest niezależny od wewnętrznych
ID integracji. Szczegóły: [wykonany profil](KONTRAKTY.md#m31--wykonany-profil-pełnych-zastąpień-12-grudnia-2026).

Wcześniejsze projektowe `stream_state` / `availability_changes` mają wykonane nazwy
`engine_integration.availability_streams` / `availability_changes`. Surowy outbox
jest konsumowany po checkpoint, a kontekst potrzebny korektom pozostaje w
kompaktowym rejestrze. Retencja SSE nie zastępuje niezależnej historii v2 i jej
restore-gated cleanup. Publikacje/fakty/authority pozostają własnością
EngineIntegration, agregaty i proof2 własnością OccupancyHistory.

`Modules/Operations` zapewnia prywatny listener diagnostyczny, rzeczywiste metryki
procesu/DB/workerów/SSE i standardowe Meter/ActivitySource/JSON log scopes. Agent
zapisuje prywatną świeżą diagnostykę bez serwera przychodzącego i archiwizuje
potwierdzoną kwarantannę spool przed usunięciem. Nie dodano infrastruktury monitoringu,
brokera, HA, UI ani nowego IAM. [Praktyczne operacje i granice](../operations/PUBLIC-AVAILABILITY.md).

## M4 — wykonana warstwa zarządzania

[ADR019](adr/019-identity-configuration.md) opisuje implementację Identity i
workflow konfiguracji po baseline `a271324`. Nowy moduł Management korzysta z
istniejącego importera, domeny katalogu, blokad authority oraz CatalogHistory;
nie przenosi algorytmów CV. Szkic i uwierzytelniony approval są oddzielone od
aktywnej rewizji, a aktywacja/fence/membership/public projections/history/audit
zatwierdzają się w jednej transakcji. N01–N03 mają migracyjne zabezpieczenia
przed nowymi writerami. RLS chroni scope ograniczonej roli operatorskiej;
nie wprowadzono domeny tenantów. Identity i wymagane EF Core są przypięte do
11.0.1 po odrzuceniu podatnego Identity 11.0.0 przez NuGet audit.

API wystarcza do przyszłego panelu operatora; UI pozostaje poza M4.
Zatwierdzany pakiet geometrii jest niezmienny. Typowany APPLY_CONFIGURATION i
porcjowane pobieranie po istniejącym mTLS/gRPC pozwalają Agentowi przygotować
nowy manifest z lokalnie provisionowanymi źródłami i uruchomić nowy Engine run.
Backend odróżnia catalog_status od desired/observed; runtime active wymaga
zgodnych pinów i snapshotu potwierdzonego durable ACK. Błąd/expiry fencingują
próbę; retry tworzy nową generation. Geometry approval nie kwalifikuje live.
Logout unieważnia wszystkie wydane sesje konta, a receipts credentials mają
commitment HMAC z kluczem poza bazą. [Instrukcja M4](../operations/OPERATOR-MANAGEMENT.md)
opisuje uruchomienie, ograniczenia profilu źródeł, retry, bezpieczeństwo i audyt.
OpenAPI/TypeScript są eksportowane z rzeczywistego hosta.

### M5 execution note — 13 December 2026

The routing direction in section10 is now implemented by the existing monolith,
OSRM26.11.0 MLD/car and the outgoing AgentControl/base Engine facade.
[ADR020](adr/020-routing-navigation.md) records bounded typed payloads, immutable
settings/closure ownership, entrance/target checks and evidence limits. The
[runbook](../operations/ROUTING.md) documents the small real OSRM setup and public
map/topology API. Backend routing is a travel plan, never a reservation or field
navigation approval. Source Engine algorithm/CV release is unchanged.

### M6 execution note — 13 December 2026

The explicit M6 assignment implements the driver/operator CSR frontend in
`apps/web`. [ADR021](adr/021-frontend-interactive-map.md) supersedes the earlier
Material/MapLibre proposals with native controls/CSS, on-demand Leaflet ESM
geography and a frame-aware SpatialMap SVG adapter. Strict generated DTOs,
REST/SSE clock/expiry/reset behavior, M5 revalidation and the existing M4 exact
configuration workflow remain authoritative. The HTTPS Nginx gateway joins the
accepted Podman environment. See [frontend operations](../operations/FRONTEND.md).
One bounded deployments-list read restores desired/observed after page reload;
command deadline precision is aligned with the existing microsecond contract.
No Engine CV, source classification, M7 or Analytics changes are introduced.

## Local driver guidance

[ADR 023](adr/023-local-guidance.md) extends M5 routing and M6 Angular with
a separate driver screen and scoped operator views on the M7 local profile.
