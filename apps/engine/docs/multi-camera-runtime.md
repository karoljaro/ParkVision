# Runtime wielu kamer v0.3

Pakiet dodaje `parkvision-multi-camera --manifest … --output-dir …` oraz API `parkvision.occupancy.runtime.MultiCameraRuntime`, `CameraSpec` i `SourceClock`. Wyjściem jest wspólny `snapshot.json`, trwały `events.jsonl`, statyczny `map.json`, diagnostyczny `map-live.svg` i końcowy `result.json`. Katalog uruchomienia musi być nowy. `occupancy` pozostaje opcjonalnym rozszerzeniem; pomoc CLI działa bez Torch.

To implementacja runtime i integracji mapy. Nie oznacza kwalifikacji terenowej, niezawodnej automatycznej geometrii ani zakończonej walidacji modeli na nowych parkingach. FP32 pozostaje profilem domyślnym; FP16 wymaga jawnego wyboru i CUDA.

## Źródła, kolejki i sesje

Każda kamera ma osobny dekoder, stan temporalny i monitor Camera Integrity. Koordynator jest jedynym właścicielem stanów oraz istniejącego AvailabilityRegistry. Nadaje `bundle_sequence` przed wysłaniem pracy, osobno dla sesji. Worker zwraca wynik i nie publikuje stanów domenowych. Jeden strumień ma najwyżej jeden job, jedną oczekującą klatkę i jedną klatkę w trakcie dekodowania. RTSP zachowuje także własny istniejący bufor najnowszej klatki. Konfiguracja dopuszcza 1–32 źródła, ale liczba ta nie jest potwierdzonym budżetem sprzętu.

ModelPool przechowuje jedną instancję dla tego samego hasha manifestu, backendu i żądanego urządzenia. Różne modele i niezależne pule współdzielą blokadę wykonania na tym samym wybranym urządzeniu CUDA. Wagi można rozdzielić przez `share_models=false` dla pomiarów; harmonogram GPU pozostaje kontrolowany. CPU zachowuje działający wariant FP32. W tej wersji nie ma automatycznego batchowania wielu kamer.

Rozłączenie natychmiast wycofuje wkład kamery. Nowa sesja powstaje dopiero po otrzymaniu klatki po awarii. Wynik starej sesji lub starszej paczki nie odtwarza dostępności. Wygasły widok jest wycofywany również podczas trwania pracy. Odzyskanie Camera Integrity nie zastępuje nowej obserwacji Occupancy. Stop wycofuje wkłady przed czekaniem na zakończenie natywnej inferencji/dekodowania. Czas zakończenia natywnej operacji zależy od backendu; RTSP ma istniejące ograniczenia timeout.

Częściowe pokrycie jest jawne. `coverage_slot_ids` wybiera istniejące projekcje danej kamery; brak projekcji nie tworzy nowego ROI ani wolnego stanowiska. Diagnostyczne obszary nie są uwzględniane we wkładzie dostępności. Nie ma automatycznego przełączania autorytetu ani fuzji nakładających się widoków.

## Zegar

`offline` używa wspólnego wirtualnego zegara koordynatora. Każde źródło ma własne `origin_pts` i `offset_seconds`; jego czas jest odwzorowywany jako `coordinator_origin + PTS - origin_pts + offset_seconds`. Koordynator nie porównuje bezpośrednio PTS różnych plików. Zegar przesuwa po zakończeniu bieżących zadań, czekając na wejścia aktywnych źródeł. Przepustowość offline nie jest szybkością dostarczania danych na żywo.

`paced` zakotwicza zegary plików w czasie hosta po załadowaniu modeli. Odtwarzanie ma tempo PTS. Po restarcie pierwsza nowa klatka otrzymuje jawne nowe odwzorowanie, zapisane w zdarzeniu `source_clock_reanchored`. Są to symulowane czasy odtwarzania, a nie data przechwycenia archiwalnego filmu.

`rtsp` używa hostowego czasu odbioru z istniejącego RTSPSource. Nie jest to zegar ekspozycji kamery. Bufor serwera i transportu pozostaje poza kontrolą lokalnej kolejki. Brak danych, za stara klatka i nieważny widok nie oznaczają wolnego miejsca.

## Manifest wejściowy v1

Wymagane: `schema_version=1`, `mode`, `map` jako `{path, sha256}`, `cameras` oraz `authorities` jako lista `{parking_id, slot_id, camera_id}`. Pliki mają ścieżki bezwzględne lub względne wobec manifestu. Opcjonalne: `share_models` (domyślnie true), `graph` z pinem, `route_start`, `demonstration_routing` (domyślnie false), opis kontekstu/symulacji.

Kamera zawiera `camera_id`, `configuration` (`kind=approved` albo `labelme`, pin pliku), `assets` (pin manifestu lokalnych modeli), `backend` (`acpds-rcnn` / `convnext-roi4`), `device` (`cpu` / `cuda` / `auto`), `trust_mode` (`qualified` / `demonstration`). Dla LabelMe wymagany jest również pin `reference`. Opcjonalne: `coverage_slot_ids`, `diagnostic_slot_ids`, `sample_hz=1`, `precision=fp32`, `profile=false`, pin `integrity_reference`.

Źródło `video` ma `kind`, `path`, `sha256` oraz opcjonalne `origin_pts=0`, `offset_seconds=0`. Jest przypinane hashem i kontrolowane tożsamością pliku podczas odczytu. Źródło `rtsp` ma `kind` i autoryzowany `url`; używa się go wyłącznie w trybie RTSP. Model manifestu i checkpointy pozostają przypięte; zmiana pliku nie przełącza modelu w działającej sesji.

Qualified wymaga zatwierdzonej konfiguracji i ważnego wyniku Camera Integrity, a następnie nowych potwierdzeń Occupancy. Demonstration może konsumować szkic i publikuje osobną estymatę. Nie może uzyskać `confirmed_available=true`.

## Kontrakt dla przyszłego backendu

`SpatialMap v1` pozostaje źródłem statycznej geometrii. `combine_maps()` łączy niezależne ramy, weryfikuje tożsamości i odrzuca konflikty. Nie estymuje transformacji pomiędzy parkingami. Zachowano eksport JSON/SVG i istniejący GeoJSON, wymagający jawnej georeferencji. Zajętość nie przebudowuje mapy.

Od Engine v0.3.3 atomowy snapshot ma `schema_version=2`, `publication={run_id,event_index}` (index jako decimal-string uint64), `kind=parkvision_multi_camera`, `run_id`, `mode`, `map_id`, `map_revision`, `clock_domain`, `as_of`, `published_at`, `slots`, `confirmed_free`, `cameras` i opcjonalne `routing`. To złożenie istniejącego kontraktu registry, a nie drugi agregator.

Wiersz fizycznego stanowiska ma `parking_id`, `slot_id`, `state`, `confirmed_available`, `valid_until`, `authority_camera_id`. Opcjonalne `estimate` ma stan, status confirmed/held, `trust_mode=demonstration`, własny termin ważności i identyfikację sesji/konfiguracji. Konsument musi sprawdzać terminy wyłączne; held i demonstration nie są kwalifikowaną dostępnością. Klucz miejsca to para parking/slot, a nie nazwa ROI ani pozycja w tablicy.

Kamera udostępnia health, session ID, profil modelu, pin manifestu, mapowanie zegara, liczniki i ograniczenia kolejek. Zdarzenie observation zawiera numer paczki nadany przed pracą, źródłowy PTS/sequence, pin obrazu, surowe wyniki i stan temporalny. Dziennik umożliwia prześledzenie pochodzenia bez ponownego generowania geometrii.

`route_to_available()` używa istniejącego skierowanego grafu, map revision, ważności i jawnego autorytetu stanowisk. Przy zmianie dostępności ponownie wybiera cel. `no_available_slot` i `no_route` są różnymi wynikami. Proposed roads i estymaty wymagają jawnych flag. Drogi nie powstają z luk między ROI. Połączenia niezależnych obszarów muszą mieć jawne pochodzenie; w demonstracji są umowne i mają względne koszty, nie fizyczne odległości.

Wyniki końcowe rozdzielają inicjalizację modeli od przetwarzania. Latencja `latency_seconds` mierzy dispatch→odbiór wyniku i obejmuje oczekiwanie na GPU; `coordinator_age_seconds` mierzy wiek odwzorowanej klatki dla paced/RTSP. Kwantyle obejmują ostatnie maksymalnie 4096 zadań; pełne zdarzenia są na dysku. `skipped` oznacza próbkowanie dekodera, `dropped` zastąpienie bufora, `expired` zbyt stare zadania, `discarded` wyniki wycofanych sesji/paczek. Liczba zakończonych zadań jest oddzielna od successful_inferences i inference_errors.

Jawny [profil JIT](registration-jit.md) przygotowuje kompilowane kernele przed
startem dekoderów i kotwiczeniem zegara paced. `registration_acceleration`
zapisuje jego ustawienia i czas przygotowania. Ten czas, podobnie jak ładowanie
modeli, jest wyłączony z przepustowości przetwarzania. Domyślne wykonanie
referencyjne nie importuje Numba ani llvmlite.

Nie zaimplementowano bazy, REST API, SSR ani zewnętrznego routingu drogowego. Diagnostyczny SVG nie jest interfejsem produkcyjnej nawigacji.

## Poprawki 0.3.1

Tracking demonstracyjnego RTSP używa sekund hostowego czasu odbioru z własnej
osi sesji; pliki zachowują PTS. Restart nadal czyści historię. Wewnętrzny segment
sesji jest skrótem pełnej pary parking/kamera, bez zmiany domenowych ID.

Zmiana kształtu metryki: `throughput_samples_per_second` ma teraz strukturę
`{parking_id: {camera_id: samples_per_second}}`. Konsumenci wcześniejszego płaskiego
słownika muszą uwzględnić parking. Łączna przepustowość obejmuje wszystkie kamery
w tym samym oknie, niezależnie od powtarzanych CameraId.

Skalarny i batched tor rafinacji mają jawny wspólny próg rangi
`max(rows, columns) * eps(dtype derivatives)`. Zachowano konserwatywną odmowę
słabego drugiego kierunku float32; nie używa się domyślnego cutoff wewnętrznego
float64 z lstsq. Nie zmieniono TTL, limitu wieku ani pozostałych bramek.

Tożsamość, write-ahead, błędy i kompatybilność opisuje [ADR017](../../../docs/architecture/adr/017-publication-identity.md). `map.json`, manifest i wewnętrzny widok registry zachowują v1. Nowy index nie zmienia ważności dowodów.
