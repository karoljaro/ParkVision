# ADR 015 — Doprecyzowanie integracji Package 1

Status: decyzje backendu przyjęte w Package 1; autoryzowane 10 grudnia 2026 rozszerzenie źródła Engine v0.3.3 opisuje [ADR017](017-publication-identity.md). Historyczna propozycja poniżej stanowi uzasadnienie, nie aktualny format. Zakres kodu Package 1: walidacja fixture, identyfikatory i katalog. Ingest/realtime są M2–M3.

## Tożsamość publikacji

Równość treści snapshotu nie dowodzi event_index. Reprodukcja `tools/contracts/reproduce_snapshot_ambiguity.py` używa oryginalnego LiveOutput: e0 zapisuje S; e1 append/fsync zapisuje S, przerwanie przed replace. Po e1 snapshot nadal pochodzi z e0. Drugi przebieg kończy replace e1. Snapshot i journal mają identyczne bajty w obu przebiegach, lecz ostatni wykonany replace ma różną tożsamość. Numer inode/mtime lub wybór największego matching index nie jest kontraktem publikacji. Lock Engine jest trzymany przez życie writera, więc agent nie może uzyskać wspólnej blokady wokół odczytu.

Dla obecnego v1 adapter musi **odmówić publikacji**, gdy przypisanie jest niejednoznaczne; nie losuje indexu. Nawet pojedyncze dopasowanie wymaga spójnych pinów/run, ciągłego journal i świeżości. Nie jest to rozwiązanie gwarantujące postęp dla każdego legalnego przebiegu Engine.

Propozycja minimalna dla osobno autoryzowanej wersji Engine: w tym samym obiekcie snapshotu i journal.snapshot dodać `publication: {event_index: <integer>}` nadane przed wywołaniem LiveOutput.publish. Wersja schematu/nowy kind musi być uzgodniona z istniejącymi strict readers; bez cichego rozszerzenia v1. Nie zmieniać as_of, valid_until, watermarków ani obserwacji. Sam sidecar/plik commit nie wystarcza: kolejny rename nie jest atomowy z snapshotem. Kryterium regresji: identyczne S, crash po fsync journal, replace przed directory fsync, retry, uruchomienia o nowych run_id. M2 live wymaga decyzji o tej propozycji albo jawnej zmiany źródła prawdy na journal; Package 1 katalog nie konsumuje dostępności.

## Idempotencja całego envelope

Aktualizacja M2.0: [ADR018](018-grpc-integration.md) zastępuje JSON/Base64 przez zamrożone Protobuf envelope_wire i hash dokładnych bajtów. Wymóg fingerprintu całego envelope i identycznego retry pozostaje; historyczne szczegóły formatowania JSON/Base64 poniżej nie opisują nowego transportu.

Backend liczy SHA256 **dokładnych bajtów całego żądania envelope**, nie tylko snapshot_sha256. Po pełnej walidacji zapisuje fingerprint pod kluczem `(installation_epoch,agent_id,parking_id,deployment_generation,run_id,event_index)`. Retry wysyła identyczne bajty, w tym forwarded_at. Jakakolwiek zmiana metadanych (source_event, history_gap, clock_uncertainty_ms, event_type, pinów, dat lub Base64), także nowe formatowanie, daje 409 publication_conflict. Snapshot hash pozostaje osobną kontrolą integralności. Duplicate nie odnawia lease, receipt ani deadline i nie dopisuje historii. Brakująca/nieznana właściwość, duplicate key, niekanoniczna decimal-string i Base64 są błędem przed transakcją.

## Fencing i restore

Sama rosnąca generation z backupu jest niewystarczająca: po restore mogłaby ponownie nadać stary numer. Nowe envelope i control plane zawierają `installation_epoch` (losowe UUID, 128 bit). Operator provisioningu przechowuje aktywny epoch **poza backupem DB**, w konfiguracji wszystkich API/agent-control. Po każdym restore obowiązkowo generuje nowy epoch przed otwarciem ingress, unieważnia lease/run, zmienia stream epoch i ponownie uruchamia jednostki od unknown. DB przechowuje kopię; niezgodność konfiguracja/DB blokuje ingest i readiness modułu dostępności. Generacje porównuje się tylko wewnątrz epoch. Stary host odrzucany nawet przy zbieżnych generation i command_id. Zwykły restart API także wycofuje dostępność i wymaga nowego run; nie wystarcza restore dump bez procedury rotacji. M0/M1 nie mają lease ani ingest, więc nie udają wykonanego testu fencing M2.

## Identyfikatory HTTP

Każdy domenowy path parameter parkingId/mapId/cameraId/slotId jest **tokenem** `~` + Base64url UTF-8 bez paddingu. Odpowiedzi i DTO zawierają oryginalne ID, bez NFC/NFD, przycinania i dzielenia separatorów. Linki serwera używają tokenów. Bez aliasu raw/percent-encoded: `/`, `%2F`, `?`, spacje, backslash, Unicode i dot-segments nie mogą zmienić routingu. Dekoder wymaga ścisłego UTF-8 i kanonicznego roundtrip. ID Engine do 160 znaków Unicode; para parking/kamera i parking/slot pozostaje tuple/FK, nigdy konkatenacją. Zasada dotyczy także przyszłych endpointów operatorskich/agenta. Proxies nie muszą odkodowywać zakodowanego slash. Maksymalny token 855 znaków; host/proxy request-target co najmniej 16 KiB, z limitami query. Błędny token 400, poprawny nieistniejący 404.

## Cursor i ważność realtime

AvailabilitySnapshot ma `stream.cursor` jako rzeczywisty opaque token wydany przez serwer w tej samej transakcji/wersji co snapshot. Klient przekazuje go bez rekonstrukcji do after; `epoch` i decimal-string `sequence` pozostają diagnostyczne. Cursor wiąże parking, publiczny scope/projection_version, epoch i sekwencję; jest uwierzytelniony, limitowany i resetowany po restore/restart. Catalog cursor jest osobnym typem, wiąże filtry, audience, limit, pozycję sortowania i rewizję katalogu; zmiana katalogu =>409 cursor_reset_required, nie mieszanie stron.

Trwały log SSE zapisuje oryginalne absolute deadlines i oryginalny effective_at; **nie zapisuje reusable TTL**. Replay nie może ożywić historycznego free. Przed każdą serializacją serwer ogranicza wiersze przez bieżący czas i fences, liczy remaining_ttl_ms od oryginalnego min-deadline, nigdy od daty wysłania/replay. Brak możliwości bezpiecznego złożenia delty =>reset i GET snapshot; konserwatywnie reset przy potrzebie odtworzenia dawnych zmian map/run. Sequence nadal oznacza oryginalny commit; expiry filtering nie nadaje nowej obserwacji.

Każda transmisja ma `server_time`, oryginalne `valid_until` oraz `remaining_ttl_ms`. Klient musi mieć ograniczenie niepewności czasu/age transportu. Dla GET mierzy monotoniczny RTT i odejmuje **cały RTT** od TTL odpowiedzi oraz budżet zegara. Dla SSE wcześniej uzgadnia bound server-client clock z GET i w chwili odbioru odlicza od absolute deadline minus bound (również timer monotoniczny); nie rozpoczyna pełnego TTL od eventu odebranego późno. Bez wiarygodnego bound pokazuje unknown i resynchronizuje. Po sleep/background/reconnect czyści positive przed fetch. W dokładnej granicy now>=deadline brak qualified. Heartbeat i ACK nie odnawiają dowodu. Po restarcie/restore nowy epoch, withdrawal i nowy run; persisted free nie wraca. Są to kontrakty przyszłego klienta i M2/M3, bez implementacji SSE w Package 1.

## Spójny profil limitów

- Surowy runtime snapshot: 4 194 304 B UTF-8; Base64 do `4*ceil(n/3)` = 5 592 408 znaków, ścisły alfabet i padding, bez whitespace.
- Cały envelope: 6 291 456 B, narzut metadanych do 64 KiB; brak kompresji request (ochrona przed rozpakowaniem bez limitu). 32 kamery/10 000 slotów to dodatkowe limity, nie dowód zmieszczenia każdego dokumentu. Odrzucenie przed aktywacją, bez obcinania tablic.
- Publiczny snapshot dostępności: do 8 MiB; pełny GET nie ograniczony do dawnego 1 MiB SSE. Map source i publiczna projekcja: każde do 8 MiB. Publiczna projekcja może być większa od źródła; limit sprawdzany przed zapisem importu.
- Delta SSE do 256 KiB UTF-8, zdarzenie snapshot do 8 MiB plus maksymalnie 1 KiB framing. Jeśli delta nie mieści się: reset i pełny GET; bez porcjowania, które udawałoby atomowość. Snapshot na SSE jest opcjonalny; reset+GET zawsze dostępny. Kolejka per klient ma również limit bajtów; sama liczba eventów nie wystarcza.
- Powyższe limity oznaczają zgodny profil, nie gwarancję wydajności dla 10 000 slotów. Proxy i Kestrel muszą stosować zgodne pułapy. Agent sprawdza decode size przed kosztownym parsowaniem, hash i wszystkie limity przed wysłaniem.

## Koszt historii odnowień

Aktualizacja M2.0: retencja90 dni szczegółów jest wycofana. Poniższe90-dniowe liczby pozostają wyłącznie historyczną analizą kosztu. Aktualne warianty, pomiary i rekomendacja są w [architekturze M2.0](../ARCHITEKTURA.md#m20-historia-agregacja-i-retencja).

Historia M2 musi zachować każdy przyjęty fakt o ważności; batch zmniejsza overhead wierszy, nie liczbę informacji. Przy 100 publikacjach/s: 8 640 000 batchy/dzień i 777 600 000/90 dni. Przy 10 000 slotów/s odnawianych raz/s: 864 000 000 slot-renewals/dzień. Przy 32 B/slot +256 B/batch to około 29,9 GB/dzień /2,69 TB/90 dni **sam payload**, bez indeksów, tuple overhead, WAL, kopii, replik i vacuum. Przy 50 000 slotów/s same wpisy slotów to około 138,24 GB/dzień; z 500 batchami/s po 256 B około 149,30 GB/dzień, czyli 13,44 TB/90 dni przed indeksami/WAL/backupem. Przykład 100 publikacji/s to górna granica testowa, nie zmierzony ruch; heartbeat obejmujący pełny parking może zwielokrotnić liczbę powtórzeń, więc nie zakładać jednego odnowienia na slot/s bez pomiaru.

M2: zapisywać wyłącznie faktycznie zmienione deadline/state, batchować wspólny deadline po authority/session i pinach, partycjonować po czasie, mierzyć pg_total_relation_size, WAL i restore. Zachować jawne gaps; żadnej stratnej kompakcji, dopóki nie udowodniono równoważności przedziałów kwalifikacji. Historyczna propozycja retencji90 dni została wycofana w M2.0; przy osiągnięciu quota alarm i jawna utrata historii według polityki, bez blokowania safety withdrawal. Nie obiecujemy 90 dni na małym dysku. Worker/agregaty/Analytics pozostają poza Package 1.

## Gwarancje

F01/F01-R1: exclusive deadline, żadnego odnowienia przez transport i braku resurrection. F02: revision-scoped area/frame/slot i jawne związki. F03: brak inferencji w API. F04/F05: geografia wyłącznie z geographic frame, jawne feature/map/parking ID i poprawne pierścienie/linie, odmowa niesplitowanego antymeridianu. R01: nie zmieniamy progu wieku ani zegara RTSP. R02: pary ID, pełne sesje, nowy run. R03: zagnieżdżona diagnostyka parking→camera. R04: brak nowej transformacji lub automatycznego approval. Package 1 zachował źródła Engine byte-identical z baseline; osobna zmiana v0.3.3 dotyczy wyłącznie publikacji i jej konsumentów, zgodnie z ADR017.
