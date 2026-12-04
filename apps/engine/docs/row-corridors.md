# Półautomatyczne uzupełnianie otwartych rzędów

LSD, grupowanie fragmentów i topologia mogą poprawnie znaleźć separatory, a jednocześnie nie ustalić fizycznej głębokości stanowisk. Skończony fragment farby nie potwierdza końca fizycznego obszaru. Domyślna odmowa w takiej sytuacji pozostaje zachowana.

`parkvision.geometry_setup propose --row-corridors plik.json` opcjonalnie przyjmuje jawne polilinie tylnej granicy i strony wjazdu. Przecina z nimi indywidualnie wykryte separatory. Wymiary i kąty sąsiednich miejsc mogą się różnić. Niewystarczające, niezgodne lub niejednoznaczne źródłowe linie nadal nie tworzą poligonu. Wynik zawsze ma status estimated i wskazuje źródło operator_guidance; nie zatwierdza konfiguracji.

Plik ma `schema_version=1` oraz listę `corridors`. Każdy wpis zawiera `id`, `source`, `reference_pixel_sha256`, `image_size=[width,height]`, `rear`, `entrance` oraz opcjonalne `max_extension_px=0`. Obie granice są otwartymi poliliniami we współrzędnych pikselowych natywnego obrazu. Hash obejmuje ciągłe bajty BGR uint8, a osobne wymiary wiążą układ współrzędnych. Identyczny ciąg bajtów o innym kształcie obrazu jest odrzucany.

Operator wskazuje rzeczywiste granice na nawierzchni; nie obrys samochodu i nie umowną długość identyczną dla wszystkich miejsc. `source` opisuje pochodzenie. Limit przedłużenia jest jawny; domyślnie nie wolno przedłużyć zmierzonej linii. Ruch kamery wymaga nowej oceny widoku. Samo przepisanie hasha innej klatki nie kwalifikuje przeniesienia prowadnic.

Workflow:

1. Przypnij obraz i zachowaj osobną ręczną referencję do oceny. Wyznacz granice rzędu tylko tam, gdzie materiał je uzasadnia.
2. Uruchom istniejący geometry setup z opcjonalnymi prowadnicami. Obejrzyj evidence.json i preview.png, również pominięcia i nierozstrzygnięte wiersze.
3. Popraw propozycje w istniejącym workflow LabelMe. Ich identyfikatory są stabilne dla powtarzanej identycznej propozycji, lecz pozostają identyfikatorami szkicu do chwili jawnego przypisania fizycznych ID i przeglądu.
4. Eksportuj draft istniejącym `parkvision-spatial-map`. Mapa obrazowa ma piksele; rektyfikacja schematyczna ma jednostki umowne. Żadna z nich nie otrzymuje automatycznie metrów ani georeferencji.
5. Do mapy metrycznej zbierz fizyczne pomiary FIT i niezależne, przestrzennie rozproszone CHECK, jak w [kontrakcie SpatialMap](spatial-mapping.md). CHECK nie mogą być wyliczone z tej samej homografii ani powtarzać FIT. Brak takich danych pozostawia mapę schematyczną.

Prowadnice wyprowadzone z tej samej referencji co metryki ograniczają niezależność oceny. W takim eksperymencie raportuje się warunkową rekonstrukcję i wymagany wkład operatora. Nie jest to dowód samodzielnego automatycznego wykrywania granic. Istniejące zatwierdzone ROI nie są nadpisywane przez tę funkcję.
