# Roadmapa implementacyjna v0.4

| Etap | Zakres | Bramka |
| --- | --- | --- |
| M0 | .NET11/EF11/Npgsql11, PostGIS18.7/3.7.0, lockfile, health, fixture i OpenAPI/TS6 | Rzeczywisty build/publish/test, migracja/update/drift/script/restore, SDK i runtime containers, walidacja OpenAPI |
| M1 | Katalog, rewizje i członkostwo slotów, import SpatialMap, publiczna projekcja, wyszukiwanie/ETag | PostgreSQL integration, dwa parkingi i kolizje ID, immutable bytes, scope, geografia warunkowa, brak Engine delta |
| M2 | Pełny agent/ingest, lease/fencing, bieżąca dostępność i kompaktowa historia | Najpierw osobna decyzja o tożsamości publikacji Engine z ADR015, clocks/expiry/recovery/restore i budżet historii |
| M3 | SSE/replay/reset i klient synchronizacji | Opóźniona transmisja, stare deadline, reconnect/background, bounded byte queues |
| M4 | Identity, operator, import szkiców/approval/aktywacja | Uprawnienia i parking scope, CSRF, audyt, RLS przed wielodostępnym wdrożeniem |
| M5 | Routing OSRM i fasada istniejącej biblioteki Engine | Wjazdy/kalibracja, piny i ponowna walidacja celu |
| M6 | Angular i mapa | Typy z kontraktu, jawna jakość, dostępność, pomiary mobilne |
| M7 | Operacje, backup, metryki i release | Próby odtworzenia i ograniczenia field/live |
| Później | Parking Analytics | Osobny prywatny worker i agregaty, historia M2, brak analityki w ścieżce kwalifikacji |

M0 jest obowiązkową bramką przed implementacją M1. Kolejne etapy nie są dorozumianie autoryzowane. Raport wykonania i dokładne dowody są poza repozytorium. Demonstratory Collingwood/ClearPix nie mają zatwierdzenia terenowego ani kwalifikowanej dostępności. Katalog zachowuje IANA timezone i niezmienny kontekst konfiguracji członkostwa; właściwe zdarzenia są M2.
