# ADR 018 — M2.0: gRPC, strumienie i granice dowodów

Status: **M2.0 zaakceptowane niezależnie z nieblokującymi ograniczeniami**, IR-M20-01 zamknięte. M2.0 nadal nie jest implementacją Agenta ani ingestu. Autoryzowana korekta wykonawcza M2.1 na końcu ADR jest częścią nowego kandydata, oczekującego osobnego review. Historyczny baseline M2.0: `1c99315`. Zastępuje wybór HTTP/JSON Agent–Backend w ADR004 i starsze fragmenty architektury/kontraktów. ADR015 pozostaje nadrzędny dla bezpieczeństwa, zegarów i fences; poniższe zmienia tylko reprezentację envelope i wycofaną politykę retencji. ADR017/source v2 pozostaje niezależny.

## Decyzje i uzasadnienie

1. Agent inicjuje wychodzące połączenie HTTP/2 z mTLS do modularnego monolitu ASP.NET Core11. `PublicationIngest.Connect` to jeden dwukierunkowy stream na parking; `AgentControl.Connect` to osobny stream na agenta. Bez serwera FastAPI, portu przychodzącego agenta, brokera, Redis i nowej usługi infrastrukturalnej. Niezależny stream control zapobiega blokowaniu stop/withdrawal przez backlog publikacji. Usługi są logicznymi granicami tego samego hosta backendu.
2. Kontrakt transportowy jest w `contracts/engine-grpc/v1/integration.proto`. Generowanie obu języków pochodzi z tego pliku. Runtime/source v2, pakiet Engine0.3.3, transport v1 i publiczne REST/SSEv1 mają niezależne wersje. `experiments/m20-grpc/probe.proto` definiuje wyłącznie interfejs laboratorium, nigdy publiczny/produkcyjny ingest.
3. Snapshot to protobuf `bytes`, bez Base64. Agent raz serializuje `PublicationEnvelope`, zapisuje **dokładne envelope_wire**, SHA256 i oryginalny snapshot w trwałym spool. `FrozenPublication` przenosi te bajty bez parsowania/reserializacji na drodze retry. Backend liczy SHA256 odebranych envelope_wire; nie liczy fingerprintu z ponownie wygenerowanego Protobuf. Równoważne semantycznie, ale inne bajty pod tym samym kluczem to conflict. Rozwiązuje to brak kanonicznej serializacji Protobuf bez własnego drugiego formatu kodowania wszystkich pól. [Dokumentacja Protobuf](https://protobuf.dev/programming-guides/serialization-not-canonical/).
4. Agent waliduje pełny lokalny journal, ale transportuje tylko wybrany kontekst `SourceEvent` i hash oryginalnego rekordu. Nie wysyła raw inference ani kopii całego journal w produkcyjnym envelope. PoC przekazuje pełny rekord osobnym testowym polem w celu wywołania zaakceptowanego walidatora C#. To nie nowe źródło prawdy. Backend nadal musi wdrożyć pełny walidator payloadu/pinów/trybu z M2.2; istniejący `RuntimeSource` nie dowodzi wszystkich tych właściwości.
5. ACCEPTED dopiero po trwałym COMMIT inbox + checkpoint + bieżąca projekcja + historia + outbox SSE w jednej bazie. Dostawa co najmniej raz z idempotencją; brak obietnicy exactly-once. Lease odnawia osobny heartbeat; publikacja/ACK nie odnawia lease ani ważności dowodu. Fencing chroni wszystkie ścieżki zapisu.
6. Source v2 certyfikuje tożsamość odczytanego current, nie pełną historię wszystkich replace. Wybrany protokół transportuje oryginalne odczytane bajty, jawnie oznacza pominięcia i nie odtwarza brakujących snapshotów z journal jako oryginałów. Szczegóły: [kontrakty](../KONTRAKTY.md#ograniczenia-dowodowe-journalu).
7. Kierunek historii: krótkie fakty + ograniczony inkrementalny reducer przedziałów + weryfikowane podsumowania godzinowe i dobowe. Jest to **rekomendacja**, nie z góry zatwierdzona polityka produktu. Retencja 90 dni szczegółów jest wycofana. Trwałe sumy nie są kompletną historią pojazdów; unknown/gap nigdy nie zwiększa free. M2.3 wymaga niezależnych testów korekt i retencji. Szczegóły/warianty: [architektura](../ARCHITEKTURA.md#m20-historia-agregacja-i-retencja).

## Zgodność potwierdzona wykonawczo

| Element | Wybrany stabilny pin / wynik |
| --- | --- |
| Python | 3.15.2, lokalnie Fedora x86_64 i obraz Debian slim |
| grpcio / grpcio-tools | 1.86.0 / 1.86.0; oba cp315 manylinux x86_64 |
| grpc.aio | API w grpcio, nie osobny pakiet; unary i wszystkie streaming wykonane |
| Python Protobuf | 7.37.0, cp310-abi3 wykonany pod3.15; deklaracja >=3.10, brak osobnej deklaracji classifier315 nie zastępuje testu |
| .NET / ASP.NET Core / C# | SDK11.0.100 / runtime11.0.0 / C#15 |
| Grpc.AspNetCore | 2.85.0, aktualny stabilny w odczytanym registry; target net8+ i rzeczywisty build/publish/run net11 |
| Google.Protobuf / Grpc.Tools | 3.37.0 / 2.86.0; obie implementacje protoc raportują35.1 |
| PostgreSQL / PostGIS | 18.7 / 3.7.0; rzeczywiste SQL i oddzielny dyskowy ledger testujący commit/retry |

Źródła wersji: publiczne JSON PyPI/NuGet oraz nuspec i raport instalacji utrwalone w raporcie M2.0. Dokumentacja online `grpc.aio` w momencie odczytu opisuje1.85; [deklaruje stabilność API](https://grpc.github.io/grpc/python/grpc_asyncio.html), ale wynik1.86 potwierdza eksperyment. Python requirements.lock jest profilem **Linux x86_64** z hashami wheeli. ARM/free-threaded Windows nie były wykonane. Piny PoC nie aktualizują zależności produkcyjnego Engine ani API.

## Alternatywy

HTTP/JSON pozostaje sensowny dla publicznego API, lecz wymagałby osobnych mechanizmów ACK/control i Base64; nie wybrano równoległego fallback ingestu. Broker nie rozwiązuje lokalnego dowodu replace, TTL, fencing ani atomowości z bazą. FastAPI nie ma obecnie uzasadnionej funkcji w Agencie; liveness procesu zapewnia systemd, diagnostyka idzie control stream. Wspólny sieciowy katalog plików wiązałby hosty i semantykę fsync. Własne generowane jednocześnie DTO Python/C# poza proto groziłyby dryftem. Deterministic Protobuf nie jest formatem kanonicznym między językami/wersjami. simdjson odłożono: parser JSON mały na zmierzonym dokumencie, brak dowodu wąskiego gardła uzasadniającego zależność.

## Ograniczenia i bramki

PoC nie implementuje produkcyjnych usług z integration.proto, nowej migracji, Agenta, publicznej dostępności ani SSE. Test ledger nie implementuje authority/session i nie udaje pełnego ingestu. Dwa parkingi w rzeczywistym snapshot fixture służą wyłącznie testowi transportu; docelowy profil jednostki jednego parkingu musi odrzucić taki snapshot bez cichego rozdzielania. Nie jest to wada Engine: katalog wspiera mapy wielu parkingów; przygotowanie zatwierdzonych artefaktów jednostek wymaga osobnego workflow.

Wyniki są dowodem kompatybilności, nie pojemności pilota/field readiness. Pozostają testy długotrwałe, rzeczywiste WAN/utraty pakietów, rotacja certyfikatu na żywym streamie, pełne lock races, publiczny SSE i pełna ścieżka replace→projekcja→SSE w milestone'ach wdrożeniowych. Power loss nośnika nie był symulowany. N01–N03 katalogu nie są naprawiane w M2.0; żaden nowy writer konfiguracji nie może ominąć bramki ich domknięcia. [Plan M2.1–M3.2](../ROADMAP.md).

## Korekta wykonawcza M2.1 (11 grudnia 2026)

W trakcie implementacji ujawniono brak jawnego Agent→Backend withdrawal,
niezależnego od publication credits i semantyki przejściowego disconnect/resume.
Użytkownik autoryzował minimalne rozszerzenie i testy. `AgentControl.Withdraw`
wiąże pełny target i hash utrwalonych request bytes; potwierdzenie jest odrębne
od receipt publikacji. Dodano capability w grant i korelację lease status z
heartbeat. Istniejące RPC/field numbers i source v2 pozostają zgodne strukturalnie;
nowa obowiązkowa capability jest jawną bramką semantyczną Agenta M2.1, więc stary
backend nie aktywuje tej wersji klienta. [Semantyka i wymagany przyszły COMMIT](../KONTRAKTY.md#m21--wykonawczy-profil-agenta-i-autoryzowana-korekta-control).
Test harness sprawdza realny mTLS/strumienie i symulowane authority/ACK, nie
produkcję M2.2. Generowanie obu języków/API build i osobne testy semantyczne nadal
są obowiązkowe obok descriptor gate.

## Stan implementacji M2.2 / M2.3 (kandydat)

Produkcyjny adapter obu RPC działa w istniejącym API (`Modules/EngineIntegration`), z osobnym listenerem mTLS i transakcyjnym PostgreSQL. `Modules/OccupancyHistory` realizuje mieszany wariant: krótkie fakty, ograniczone okna/przedziały, trwałe sumy godzinowe/dobowe, niezależna reprodukcja przed cleanup. Wybrany domyślny profil szczegółów to72h +24h grace z pełnymi granicami partycji UTC; pozostaje konfigurowalny. To wynik implementacji i lokalnej weryfikacji, nie zmiana wcześniejszej decyzji ani automatyczna akceptacja pojemności. [Uruchomienie i recovery](../../operations/ENGINE-INGEST.md).
