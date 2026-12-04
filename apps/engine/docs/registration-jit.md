# Opcjonalna akceleracja Camera Integrity

`parkvision-engine[jit]` instaluje Numba 0.68.1 i zgodne llvmlite. Domyślny profil
`reference` zachowuje działanie bez kompilatora. Profil `numba` jest jawny i nie
zmienia progów, limitu wieku klatki ani TTL. Nie oznacza kwalifikacji terenowej.

Przed uruchomieniem procesu ustaw:

```bash
export PARKVISION_REGISTRATION_BACKEND=numba
export NUMBA_NUM_THREADS=2
export NUMBA_THREADING_LAYER=threadsafe
export NUMBA_CACHE_DIR=/writable/parkvision-numba-cache
export OPENCV_FOR_THREADS_NUM=2
export OPENCV_FFMPEG_THREADS=2
export OMP_NUM_THREADS=4
export MKL_NUM_THREADS=4
export OPENBLAS_NUM_THREADS=1
```

To punkt wyjścia dla dwóch kamer, nie gwarantowany budżet każdego hosta.
`NUMBA_NUM_THREADS` ogranicza zespół jednego wywołania; dwie kamery mogą wykonać
dwa zespoły równocześnie. Budżet należy liczyć łącznie z dekoderami, OpenCV,
PyTorch i wątkami koordynatora. `workqueue` jest odrzucany z powodu niezależnych
workerów. Ustawienia profilu i wątków pozostają stałe przez cały proces.

`warm_registration_acceleration()` kompiluje lub ładuje sygnatury przed startem
dekoderów w runtime pojedynczym i wielokamerowym. Zegar paced jest kotwiczony
później. Niski poziom API `CameraIntegrityReference.check()` może wywołać rozgrzewkę
sam, więc jego użytkownik powinien jawnie przygotować profil przed strumieniem.
Runtime wielokamerowy zapisuje czas przygotowania, wersję, warstwę wątków i cache
w `registration_acceleration`. Przygotowanie jest poza przepustowością warm runtime.

Kernele `njit(cache=True, nogil=True, fastmath=False)` obejmują całe pętle
próbkowania patchy, ich statystyk i NCC oraz uporządkowanego odseparowania cech
FIT/CHECK. Od 0.3.2 obejmują też dokładne lokalne dopasowanie deskryptorów ORB:
odległość Hamming, dwa najbliższe dopuszczalne deskryptory, test ilorazu 0,75
i wzajemność w obu kierunkach. Promień nadal należy do punktu źródłowego także
w wyszukiwaniu odwrotnym; remis i brak drugiego sąsiada zachowują odmowę.
Nie powstaje gęsta macierz dopuszczalnych par ani jej transponowana kopia.
Diagnostyczne dopasowanie globalne pozostaje w OpenCV.
Niezależne patche używają `parallel` i `prange`; wybór odseparowanych
cech pozostaje sekwencyjny. Mniejsze partie unikają narzutu zespołu wątków.
Akumulacja ocen NCC i odległości zachowuje float64. Interpolacja źródłowych
obrazów float32 zachowuje precyzję istniejącego etapu OpenCV, z dopuszczonym
numerycznym błędem zaokrągleń; nie obniża precyzji danych float64.

Wyszukiwanie korelacyjne OpenCV i rozwiązywanie SVD rafinacji pozostają wspólne
z wariantem referencyjnym. Ocena pików korelacji odbywa się grupowo w NumPy,
z tymi samymi mapami float32, kolejnością remisów, lokalnym veto, precyzją
interpolacji i progiem niejednoznaczności. Partie nadal są ograniczone do 256
cech. Nie zastępujemy SVD równaniami normalnymi. Pełne
dopasowanie w obu kierunkach, niejednoznaczność pików, kontrola lokalnych
przesunięć i niezależność dowodów pozostają w istniejącym pipeline.

Cache przechowuje kod, nie klatki ani aktualne dowody. Domyślnie trafia do
`XDG_CACHE_HOME/parkvision/numba` albo katalogu użytkownika `.cache/parkvision/numba`.
W katalogu musi być miejsce i prawo zapisu. Brak zależności lub bezpiecznej
warstwy wątków kończy jawnie wybrany profil błędem; nie ma cichej zmiany profilu.
Zimny start obejmuje import, kompilację i ewentualne przygotowanie zespołu.
Nowy proces z cache nadal ponosi koszt importu i ładowania kodu. Pomiary muszą
rozróżniać te przypadki i rozgrzane kontrole, a także pełny runtime od samego kernela.
