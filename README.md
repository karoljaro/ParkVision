# ParkVision v0.4

ParkVision pokazuje kierowcy plan parkingu i stan miejsc wynikający z obserwacji
kamer. Operator zarządza geometrią, konfiguracją i pracą źródeł; administrator
zarządza kontami i przypisaniami parkingów. Jest to akademicki system demonstracyjny.
Nagrania Collingwood i ClearPix zachowują oznaczenie demonstration; inferencja na
nagraniu nie staje się kwalifikowaną dostępnością LIVE.

```mermaid
flowchart LR
  CV[Engine CV] -->|source v2| A[Engine Agent]
  A -->|gRPC / mTLS| API[ASP.NET modular monolith]
  API --> DB[(PostgreSQL / PostGIS)]
  API -->|REST / SSE| W[Angular / HTTPS Nginx]
  API --> O[OSRM]
  A -->|typed control| CV
```

Engine odpowiada za detekcję, temporalny stan i kwalifikację. Agent nadzoruje jego
procesy, sprawdza publikacje i zachowuje trwały spool. Backend potwierdza dopiero
COMMIT, ogranicza ważność, utrwala historię i udostępnia publiczną projekcję.
Frontend renderuje rzeczywistą geometrię SpatialMap i wycofuje wygasłe informacje.
Routing łączy prawdziwy OSRM z istniejącą biblioteką Engine tylko wtedy, gdy
konfiguracja dostarcza jawne wjazdy i kalibrację. To plan podróży, nie rezerwacja.
Collingwood/ClearPix nie mają wymyślonych współrzędnych ani połączeń drogowych.

## Kompletny demonstrator

[Instrukcja całego systemu](docs/operations/SYSTEM.md) prowadzi przez jednorazowe
przygotowanie prywatnego katalogu, przypiętych źródeł/modeli, PKI i obrazu Engine.
Obejmuje GPU RTX4070 i jawny profil CPU. Wszystkie komponenty wykonują się pod
rootless Podman; codzienna obsługa nie wymaga osobnych terminali ani aktywacji venv.

Po przygotowaniu i pierwszej aktywacji konfiguracji:

```sh
python3 tools/backend/local.py up --work "$INSTALLATION"
python3 tools/backend/local.py status --work "$INSTALLATION"
python3 tools/backend/local.py logs --work "$INSTALLATION" --service agent
python3 tools/backend/local.py restart --work "$INSTALLATION"
python3 tools/backend/local.py stop --work "$INSTALLATION"
```

Domyślny browser origin: `https://localhost:54875`. Zaufaj publicznemu CA prywatnej
instalacji. Konto początkowe i losowe hasło są tylko w jej prywatnej konfiguracji.
Listener operations, DB i gRPC pozostają osobne, na loopback; gateway nie publikuje
ich w Internecie. Każdy katalog instalacji ma własne kontenery i wolumen bazy.
Nagrania są skończone: po EOF wkład źródła zostaje bezpiecznie wycofany. Operator
może uruchomić nowy run w panelu Runtime & diagnostics.

Starsze `local.py up/demo/integration/management/routing/web` bez `--work` nadal
obsługują istniejące `deploy/compose/.env`. Samo `demo` jest importem katalogu;
pełny demonstrator CV → Angular opisuje nowa instrukcja systemu.

## Dokumentacja i wersje

- [Architektura i ADR](docs/architecture/ARCHITEKTURA.md), [kontrakty](docs/architecture/KONTRAKTY.md), [roadmapa](docs/architecture/ROADMAP.md).
- [Instalacja, start, monitoring, shutdown i backup/restore](docs/operations/SYSTEM.md).
- [Engine/Agent ingest i historia](docs/operations/ENGINE-INGEST.md), [publiczne REST/SSE](docs/operations/PUBLIC-AVAILABILITY.md).
- [Frontend](docs/operations/FRONTEND.md), [Identity i operator](docs/operations/OPERATOR-MANAGEMENT.md), [routing](docs/operations/ROUTING.md).
- [Release notes, artefakty i licencje](docs/operations/RELEASE.md), [Engine](apps/engine/README.md), [Agent](apps/engine-agent/README.md).

Cały system jest kandydatem v0.4. Engine pozostaje 0.3.3, Agent 0.4.0, frontend
0.4.0. Publiczne REST/SSE i gRPC mają kontrakty v1, publikacja źródłowa schema v2,
a geometria schema v1. Wersje kontraktów nie są wersjami aplikacji. Nie utworzono
taga ani publicznego wydania. Piny infrastruktury: `deploy/images.json`, ML:
`deploy/engine-runtime.json`, zależności: istniejące lockfile NuGet/npm/Python.

## Build i weryfikacja

```sh
dotnet tool restore
dotnet restore --locked-mode
dotnet build --no-restore -c Release
npm --prefix apps/web ci
npm --prefix apps/web run typecheck
npm --prefix apps/web test
npm --prefix apps/web run build
python3 -m unittest discover -s tools/backend -p 'test_operations.py'
```

Build API wykonuje również przypięty Containerfile. Testy integracyjne baz wymagają
prawdziwego PostGIS i jawnych disposable connections; nie uruchamiaj destrukcyjnych
fixture katalogu/historii na działającym demonstratorze. `local.py test --evidence`
zachowuje cztery jawne połączenia z wcześniejszego runbooka. M7 wykonuje celowane
próby operacyjne i restore, bez ponownego pełnego audytu M0–M6.

Wykonany kontrakt to `contracts/public/v1/openapi.json` i generowany
`contracts/generated/public-v1.d.ts`. `contracts/design` jest projektem historycznym.
Pełne ID pozostają case-sensitive; ścieżki stosują `~base64url(UTF-8 ID)`.
Publiczne mapy mają allowlistę pól; oryginalne bajty, konfiguracje kamer i sekrety
pozostają prywatne. Nie zapisuj dużych modeli/nagrań, konfiguracji i logów do Git.

## Ograniczenia

Brak kwalifikacji terenowej/LIVE, HA i komercyjnego SLA. Unknown/gap/stale nie są
free; transport i approval geometrii nie kwalifikują obrazu. Historia zawiera
obserwacje i wersjonowane sumy czasu, bez identyfikacji pojazdów lub dowodu rotacji.
Cleanup historii pozostaje wyłączony i wymaga niezależnego proof2. Trwałe metadane,
audyt i ledger wymagają kontroli zasobów. Parking Analytics i zaawansowany edytor
poligonów są świadomie odłożone. Raporty wykonawcze i dowody są poza repozytorium.
