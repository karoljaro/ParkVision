# Zasady pracy ParkVision

- Engine w `apps/engine` pozostaje oddzielnym release. Zaakceptowany baseline v0.3.2: `ed37a34eadc2c60d16aea2f5939b0d5d1fc48984`. Osobno autoryzowany kandydat v0.3.3 zmienia wyłącznie kontrakt publikacji i wymaganych konsumentów (ADR017); nie rozpoczyna M2/M3. Package 1 nie zmieniał implementacji ani semantyki Engine.
- Aktualny zakres systemu: M0 i M1. Nie implementować ingest/SSE, sterowania agentem, Identity, OSRM, Angular ani Analytics bez nowego zadania. Nie tworzyć pustych modułów.
- Źródła kontraktów: `docs/architecture/KONTRAKTY.md`, nadrzędne korekty w ADR 015, wykonany kontrakt `contracts/public/v1/openapi.json`. `contracts/design/openapi.json` opisuje także przyszłe etapy; obecność ścieżki nie oznacza implementacji.
- Engine jest właścicielem kwalifikacji. Backend może tylko ograniczyć ważność; demonstration/replay/held nie stają się live. Unknown/gap nie są free. Zachować F01–F05/F01-R1 i R01–R04.
- ID parking/kamera oraz parking/slot są złożone, case-sensitive, bez normalizacji Unicode. Ścieżki API używają tokenów ADR 015. Nie rozdzielać ID po slash.
- Import zachowuje dokładne bajty i hash, nie odtwarza poligonów. Publiczna projekcja ma allowlistę pól i audience-scoped hash/ETag. Oryginał nigdy nie trafia do publicznego HTTP.
- Testy persistence/GIS wymagają prawdziwego PostgreSQL/PostGIS, migracji i odczytowej roli aplikacji. Brak DB to błąd testu; bez SQLite i bez cichego skip.
- SDK, NuGet, narzędzia, npm i obrazy mają piny i lockfile. Zmiany wersji wymagają restore/build/publish/test, migracji i aktualizacji dowodów. Nie używać preview ani legacy-peer-deps.
- Nie dodawać nagrań, wag, modeli, środowisk, sekretów i dużych wyników badawczych. Logi i raporty wykonawcze zapisywać w nowym katalogu poza repozytorium.
- Nie ustawiać operator approval/approved_by/approved_at na podstawie importu lub testu. Zachować źródłową deklarację osobno od uwierzytelnionej decyzji.
- Przed pracą sprawdzić branch/HEAD/status i zachować cudze zmiany. Bez zmiany gałęzi, Git staging, commit, push, merge i PR, dopóki użytkownik nie zleci tego osobno.
- Nie delegować pracy agentom automatycznie. Sprawdzenia krytyczne obejmują kontrakt, prywatność, bazę i spójność historycznej rewizji, z rozróżnieniem verified/partial/unverified.

- Nowe zlecenie z 11 grudnia 2026 autoryzuje M2.1 Engine Agent oraz minimalne rozszerzenie withdrawal i jego testy. Poprzednie ograniczenie M0/M1 nie blokuje tego zlecenia. M2.2/produkcja ingest, dalsze milestone'y i zmiany zaakceptowanego Engine pozostają poza zakresem. Kandydat Agenta: `apps/engine-agent`; niezależna akceptacja w osobnej sesji.

- Zlecenie z 11 grudnia 2026 autoryzuje M2.2 i M2.3 razem: produkcyjny ingest w monolicie, historia/agregacja/retencja i ich testy. Poprzednie ograniczenia etapów nie blokują tego zakresu. Bez stagingu, commitów i push. Baseline M2.1 to manifest 05c2e591164611027f607073bf7326e81e15c0d1529a3fcaa380ea108a69e230 zacommitowany odrębnie na wyraźne polecenie użytkownika jako dcf3955. Nowe zmiany M2.2/M2.3 pozostają bez stagingu i commitów.

- Zlecenie z 12 grudnia 2026 autoryzuje wspólne M3.1/M3.2: istniejący publiczny katalog + availability REST/SSE, checkpoint/cleanup outbox, operacje i celowane poprawki integracyjne. Baseline `d17717b`; wcześniejsze ograniczenia etapów nie blokują tego zakresu. Bez stagingu, commitów, push, frontendu i nowych workflow konfiguracji. Raporty i surowe dowody poza repozytorium. Obowiązkowe niewykonane bramki ROADMAP pozostają jawne.

- Zlecenie z 12 grudnia 2026 autoryzuje M4 Identity/operator/configuration: domknięcie N01–N03, Identity cookie/CSRF, parking permissions, szkice/approval/aktywacja, audyt, kontrakty i celowane testy. Baseline `a271324`; bez stagingu, commitów, push, niezależnego review i M5. Raporty poza repozytorium. M4 nie zmienia kwalifikacji CV ani nie nadaje approval terenowego.

- Zlecenie naprawcze z 13 grudnia 2026 autoryzuje poprawki IR-M4-01–03 oraz dotknięte regresje: typed configuration reconcile/observed w backendzie i Agencie, minimalne rozszerzenie istniejącego Protobuf/gRPC, ochrona receipts i server-side logout. Engine CV bez zmian. Zachować wcześniejsze raporty, bez stagingu/commitów/push i bez M5; raport poprawek poza repozytorium.

- Zlecenie Goal z 13 grudnia 2026 autoryzuje M5 Routing & Navigation na baseline `0810a52`: OSRM, fasada istniejącego Engine przez AgentControl, spójność zatwierdzonych pinów/Availability, kontrakty, Podman i celowana weryfikacja. Wcześniejsze zakazy M5 nie blokują tego zlecenia. Bez Angular/M6/Analytics, niezależnego review, stagingu/commitów/push. Raporty M5 poza repozytorium; po końcowym werdykcie zakończyć Goal, bez samodzielnych dalszych prób.

- Zlecenie Goal M7 z 14 grudnia 2026 autoryzuje kompletne operacje i konteneryzację, rzeczywisty demonstrator Engine→Angular, backup/restore, monitoring i przygotowanie akademickiego kandydata v0.4 na baseline 367909f. Bez stagingu/commitów/push/tagów/publikacji, zewnętrznego wdrożenia, Analytics i automatycznego niezależnego review. Raporty poza repo; po terminalnym M7 PASS lub BLOCKED i zweryfikowanym cleanup zakończyć zadanie.
