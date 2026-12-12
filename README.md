# ParkVision

Backend systemu parkingowego v0.4, Package 1 (M0–M1), obok niezależnego ParkVision Engine v0.3.3. Katalog działa bez modeli ML, Torch i GPU. Odrębny Agent M2.1 jest kandydatem do niezależnego review; produkcyjny ingest, dostępność REST/SSE, Identity, routing, Angular i Analytics należą do kolejnych etapów.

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

To jawnie przełącza ten lokalny host na audience `demonstration`, importuje oryginalną mapę Collingwood/ClearPix i uruchamia API. Lista: `http://127.0.0.1:5186/api/v1/parkings`. Runtime OpenAPI: `/openapi/v1.json`. Health: `/health/live`, `/health/ready`. Brak endpointów modyfikujących dane. Kamera i slot zachowują pełną parę z parkingiem.

Ścieżki szczegółów/map używają `~base64url(UTF-8 ID)` bez paddingu; odpowiedź katalogu zawiera gotowy `map_url`. Zapytania: `q`, `bbox=minLon,minLat,maxLon,maxLat` albo `longitude/latitude/radius_m`, `cursor`, `limit`1–100. Filtr tekstowy i przestrzenny są stosowane łącznie, także podczas paginacji. Cursor jest opaque i związany z filtrami, audience i wersją katalogu. Wspierana zmiana przez import nowej rewizji konfiguracji wymaga rozpoczęcia paginacji od nowa (409). Błędy parsowania parametrów oraz walidacji zwracają HTTP400 z `application/problem+json`, `code` i `trace_id`.

## Build i testy

```sh
dotnet tool restore
dotnet restore --locked-mode
dotnet build --no-restore -c Release
dotnet publish apps/api --no-restore -c Release
python3 tools/backend/local.py test --evidence /tmp/parkvision-package1-tests
```

Testy wymagają uruchomionej prawdziwej bazy i odczytowej roli. Nie ma substytutu SQLite ani pomijania testów przy braku DB. Testy importują również jawnie syntetyczne dane z Unicode, kolizjami ID, poziomami, sektorami i geografią; nie są one dodawane przez polecenie `demo`. Dla własnego środowiska ustaw `ConnectionStrings__Catalog` (migrator/test setup) i `PARKVISION_PUBLIC_CONNECTION` (API w testach).

Migracje są jawnym zadaniem przed uruchomieniem API; host nie migruje bazy automatycznie. Lokalna komenda: `dotnet run --project apps/api -- --migrate true` z connection string migratora. Import pliku: `--import-map true --map FILE --settings PLAN`, w tym samym lokalnym CLI, po migracji. Obsługiwany w Package 1 jest wyłącznie jawny import demonstracyjny; nie tworzy terenowego approval.

## Kontrakty

`contracts/public/v1/openapi.json` jest eksportem działającego hosta Package 1. `contracts/design/openapi.json` opisuje pełny system i przyszłe endpointy, których obecność w projekcie nie oznacza implementacji.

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

Przed dodaniem kolejnych ścieżek zapisu pozostają ograniczenia wskazane w niezależnym review: N01 — bezpośrednia zmiana samej lokalizacji bez nowej rewizji nie resetuje cursora; N02 — część FK nie wymusza wspólnego pina/zakresu całej relacji; N03 — triggery nie blokują późniejszych INSERT do istniejącej rewizji. Obecny importer waliduje zakresy i nie rozszerza znanego pina, a publiczna rola ma tylko odczyt. Nie oznacza to pełnego domknięcia rewizji na poziomie DB wobec innych writerów.

IANA timezone jest częścią rewizji. Collingwood ma America/Toronto, ClearPix ma techniczne Etc/UTC do potwierdzenia przez operatora; nie wywnioskowano jego lokalizacji. `configured_slots` i `fresh_qualified_slots` są0 w M1: katalog nie deklaruje operacyjnego pokrycia ani dostępności. Źródłowy status provenance nie jest uwierzytelnionym zatwierdzeniem backendu.

Backup: `pg_dump -Fc` obejmuje katalog, oryginały i projekcje; osobno chronić wolumen `api-keys` i sekrety. Restore wykonywać do nowej bazy, sprawdzić migracje i hashe, uruchomić smoke HTTP. W M2 restore będzie dodatkowo wymagał rotacji zewnętrznego installation_epoch i unieważnienia leases; sam dump nie zapewnia fencing.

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

## M2.2 / M2.3 — backend ingest i historia (kandydat do review)

Produkcyjne `PublicationIngest` i `AgentControl` działają w istniejącym monolicie, na osobnym listenerze gRPC/mTLS, z prywatną rolą PostgreSQL i ACK po trwałym COMMIT. Wdrożono authority/epoch/lease/fencing, dokładny walidator source v2, withdrawal, historię przedziałową, trwałe agregaty godzinowe/dobowe i retencję blokowaną do czasu niezależnego odtworzenia backupu. Aktualne instrukcje: [ingest i historia](docs/operations/ENGINE-INGEST.md), [nakładka istniejącego Podmana](deploy/compose/compose.integration.yaml). Domyślne szczegóły: 72h + 24h grace, całe partycje UTC; cleanup jest domyślnie wyłączony.

Baseline zaakceptowanego M2.1: `dcf3955`; Engine i Agent pozostają bez zmian. Kandydat M2.2/M2.3 wymaga niezależnego review. Lokalny test obu jednostek jest demonstracją integracji, nie akceptacją terenową ani produkcyjnym pomiarem pojemności. Publiczne API dostępności/SSE pozostaje M3.1.
