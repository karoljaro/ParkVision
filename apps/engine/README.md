# ParkVision Engine

Silnik przetwarza obraz i nagrania na podstawie zapisanej geometrii kamery. Biblioteka podstawowa obejmuje konfigurację, geometrię, Camera Integrity, reguły i logikę temporalną. Rozszerzenie `occupancy` dodaje zależności potrzebne obu modelom ROI i detektorowi pojazdów.

Wersja 0.2 dodaje [wersjonowaną mapę przestrzenną, diagnostykę homografii, eksperymentalny routing i fundament wielu kamer](docs/spatial-mapping.md). Statyczne poligony i maski ROI4 są przygotowywane ponownie przy zmianie tożsamości geometrii. Istniejące kontrakty Occupancy i konfiguracji v1 pozostają zgodne.

Wersja 0.3 dodaje [runtime wielu źródeł, jawne zegary, integrację dostępności i mapy](docs/multi-camera-runtime.md) oraz [opcjonalne półautomatyczne uzupełnianie rzędów](docs/row-corridors.md). Automatyczna geometria i kwalifikacja terenowa pozostają ograniczone; nie należy interpretować demonstracji jako potwierdzonej dostępności.

## Instalacja

Obsługiwane środowisko tej wersji to Linux z Pythonem 3.14.8 lub nowszym oraz wheelami NumPy i OpenCV odpowiednimi dla interpretera. Do Occupancy potrzebna jest para PyTorch 2.14.1 i TorchVision 0.29.1 w tej samej odmianie CPU lub CUDA. Walidacja wydania używała Pythona 3.15.2 i wariantu `+cu126` na hoście z RTX 4070.

Zbuduj wheel ze źródeł lub użyj otrzymanego artefaktu.

```bash
python -m pip wheel --no-deps --wheel-dir dist apps/engine
```

W osobnym środowisku zainstaluj podstawę i sprawdź, czy polecenia są dostępne. Pomoc CLI działa także bez bibliotek ML.

```bash
python -m venv pv-engine
source pv-engine/bin/activate
python -m pip install /ścieżka/do/parkvision_engine-0.3.3-py3-none-any.whl
python -m parkvision.geometry_setup --help
parkvision-occupancy-live --help
```

Do uruchomienia modeli zainstaluj rozszerzenie. Jeśli wybierasz konkretną odmianę PyTorch, najpierw zainstaluj obie biblioteki z tego samego indeksu lub z katalogu wheel zgodnych z Pythonem, platformą i, w przypadku CUDA, sterownikiem. Następnie zainstaluj rozszerzenie. PyTorch i TorchVision w powyższych wersjach, w tym ich warianty `+cpu` lub `+cu126`, spełniają wymagania rozszerzenia.

```bash
# Opcjonalnie wybierz źródło zgodnych wheel PyTorch i TorchVision.
python -m pip install --no-index --find-links "$TORCH_WHEELHOUSE" \
  'torch==2.14.1' 'torchvision==0.29.1'
python -m pip install '/ścieżka/do/parkvision_engine-0.3.3-py3-none-any.whl[occupancy]'
python -m pip check
```

Użyj `--device cpu` do jawnego uruchomienia na CPU. `--device cuda` zgłasza błąd, jeśli PyTorch lub operacja TorchVision NMS nie działa na GPU. `--device auto` zapisuje wybrane urządzenie i powód wyboru. Błąd ładowania checkpointu po wyborze urządzenia kończy przebieg.

## Zasoby Occupancy

Manifest zasobów jest plikiem JSON. Klucze są wspólne dla wszystkich punktów wejścia. Podaj ścieżki absolutne lub względne wobec manifestu.

| Backend | Klucze manifestu |
| --- | --- |
| `acpds-rcnn` | `detector_weights`, `per_slot_weights`, `acpds_pooler` |
| `convnext-roi4` | `detector_weights`, `per_slot_weights` |

Oba backendy używają lokalnego checkpointu Faster R-CNN ResNet-50 FPN v2 COCO_V1. Oczekiwane pełne SHA-256 checkpointów i poolera są w [adapterach](src/parkvision/occupancy/models.py). Loader weryfikuje je przed załadowaniem. ConvNeXt sprawdza też architekturę, receptę ROI4, klasy, epokę i tożsamość manifestu treningowego zapisane w checkpoincie. Recepta ROI4 jest wspólna z narzędziami badawczymi. Modele, dane i pliki referencyjne dostarcza operator.

## Uruchomienie

Demonstracja używa szkicu LabelMe. `--unpaced` przetwarza materiał offline, a domyślny tryb `--paced` odtwarza według PTS. Start poza repozytorium wymaga jedynie zainstalowanej paczki oraz przekazanych plików.

```bash
parkvision-occupancy-demo \
  --video "$VIDEO" --video-sha256 "$(sha256sum "$VIDEO" | cut -d' ' -f1)" \
  --annotation "$DRAFT" --annotation-sha256 "$(sha256sum "$DRAFT" | cut -d' ' -f1)" \
  --reference "$REFERENCE_IMAGE" --output-dir "$DEMO_OUT" \
  --model convnext-roi4 --assets "$ASSETS_CONVNEXT" --device cuda --unpaced
```

Dla toru kwalifikowanego podaj zatwierdzoną konfigurację oraz manifest referencji i masek Camera Integrity. Wskaż bezwzględny czas PTS 0 pliku. W trybie na żywo zastosuj `--rtsp-env` ze zmienną `PARKVISION_RTSP` i pomiń oba argumenty pliku.

```bash
parkvision-occupancy-live \
  --video "$VIDEO" --video-anchor "$VIDEO_PTS_ZERO" \
  --configuration "$CONFIGURATION" --parking-id "$PARKING_ID" --camera-id "$CAMERA_ID" \
  --view-confirmed --view-reference "$VIEW_MANIFEST" --session-id "$SESSION_ID" \
  --output-dir "$LIVE_OUT" --model acpds-rcnn --assets "$ASSETS_RCNN" --device cpu
```

Tor kwalifikowany wymaga projekcji każdego stanowiska parkingu w wybranej kamerze. W demonstracji wyniki są estymatami na roboczej geometrii. Format manifestu widoku, cykl życia i kontrakt publikacji opisuje [instrukcja runtime](docs/live-occupancy.md). `parkvision-occupancy-observe` obsługuje pojedynczy obraz i zapisuje obserwację v1 do audytu.

## Testy w checkoutcie

Z katalogu głównego repozytorium uruchom testy w środowisku z zainstalowanym silnikiem i `pytest`. Przy testowaniu bieżących zmian dodaj ścieżkę źródeł jak w poleceniach poniżej. `PYTHONPATH` służy w nich do testowania checkoutu. Próbę instalacji wheel wykonuj osobno w świeżym środowisku, poza repozytorium, po usunięciu `PYTHONPATH`.

```bash
# Biblioteka podstawowa
PYTHONPATH="$PWD/apps/engine/src:$PWD" python -m pytest apps/engine/tests

# Zależności Occupancy oraz lokalne HTTP
PYTHONPATH="$PWD/apps/engine/src:$PWD" python -m pytest research/occupancy apps/dashboard/tests

# Testy panelu
node --test apps/dashboard/tests/*.test.mjs
```

Testy parytetu CPU/CUDA używają lokalnych manifestów `assets-rcnn.json` i `assets-convnext.json`. Ustaw `PARKVISION_CUDA_PARITY_ASSETS_DIR` na ich katalog i uruchom zestaw z widoczną kartą. Testy rzeczywistych modeli i lokalnego HTTP zgłaszają pominięcia, jeśli brakuje zasobów, CUDA lub dostępu do loopback. Dodatkowe narzędzia badawcze mają własne środowiska i instrukcje w `research/`.

Poprawka 0.2.1 usuwa ustalenia F01–F05 niezależnego review. API `AvailabilityRegistry.observe` wymaga teraz `bundle_sequence` nadanego przed rozpoczęciem pracy, także dla pustych paczek wycofujących wkład. Szczegóły migracji opisuje instrukcja spatial mapping. Kontrakty konfiguracji, SpatialMap JSON i publikacji Occupancy v1 pozostają bez zmian.

Poprawka 0.2.2 domyka F01-R1: odnowienie wygasłego widoku nie przywraca dostępności bez nowej obserwacji Occupancy, również bez pośredniego odczytu snapshotu.

Opcjonalny profil `parkvision-engine[jit]` przyspiesza pętle numeryczne Camera
Integrity przez Numba i llvmlite. Wariant referencyjny pozostaje domyślny.
[Instrukcja JIT](docs/registration-jit.md) opisuje rozgrzewkę przed źródłami,
cache, wspólny budżet wątków oraz granice pomiarów.

Poprawka 0.3.3 dodaje atomową tożsamość publikacji runtime w source v2: `publication.run_id` i `publication.event_index` (decimal-string uint64), zgodną z journal.snapshot. Zmiana dotyczy obu runtime; nie zmienia kwalifikacji, modeli ani TTL. [Kontrakt i kompatybilność](../../docs/architecture/adr/017-publication-identity.md).
