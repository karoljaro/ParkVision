# Camera Integrity i budżet runtime 0.3.2

Profil `reference` pozostaje domyślnym wariantem CPU, bez Torch i Numba.
Jawny profil `numba` wymaga extra `[jit]`. Oba profile zachowują pełną liczbę
cech ORB, rozdzielenie FIT/CHECK, korelację w obu kierunkach, lokalne veto,
konserwatywny cutoff SVD i bramki ważności. Limit wieku klatki wynosi 5 s,
a TTL widoku 10 s. Przyspieszenie nie stanowi kwalifikacji terenowej.

0.3.2 usuwa duże tymczasowe tablice lokalnego dopasowania deskryptorów
w profilu Numba i grupuje ocenę pików NCC w obu profilach. Nie zmienia modeli,
ich precyzji, progów, rozdzielczości obrazu ani wyboru cech. Przygotowanie JIT
obejmuje nowy matcher przed uruchomieniem źródeł. Referencyjny matcher OpenCV
pozwala porównać wyniki; globalna próba diagnostyczna także pozostaje w OpenCV.

Ustawienia wątków z [registration-jit.md](registration-jit.md) są punktem startowym.
Numba ma osobny zespół dla każdego równoczesnego wywołania. OpenCV, dekodery,
PyTorch i koordynator współdzielą CPU. Model obecnie ustawia cztery wątki
PyTorch intra-op; samo ustawienie OMP nie jest dowodem zmiany tej liczby.
Praca modelu na wspólnym urządzeniu CUDA pozostaje serializowana, natomiast
kontrole CI dwóch kamer mogą działać jednocześnie na CPU.

Pomiary należy wykonywać seryjnie, oddzielając diagnostykę od benchmarków.
Tachyon Python 3.15 w trybach wall/cpu/gil z `--all-threads --native` pokazuje
koszty i oczekiwanie w Pythonie, ale jego znaczniki native nie są stosami C/C++
ani osią czasu kerneli CUDA. Do analizy GPU potrzebny jest odrębny profiler.
Raportować osobno zimny start, nowy proces z cache, rozgrzane CI i cały runtime.

Metryka `throughput_samples_per_second` nadal ma strukturę parking → kamera →
rate. `completed`, `successful_inferences`, `gated`, `expired`, `discarded`
i `dropped` opisują różne zdarzenia. Wbudowane `coordinator_age_seconds`
obejmuje przyjęte zakończenia; do badania przeterminowań trzeba dodatkowo
zmierzyć wiek wszystkich zakończonych zadań. Przepustowość offline oraz
wirtualny czas replay nie dowodzą rzeczywistego wieku transportowego RTSP.
