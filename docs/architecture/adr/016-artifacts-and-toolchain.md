# ADR 016 — Granice trwałości i narzędzi Package 1

Dokładne, ograniczone do 8 MiB artefakty SpatialMap przechowujemy jako PostgreSQL bytea obok SHA256 i immutable projections. To świadome uproszczenie wobec planowanego magazynu plików: backup/restore jest atomowy z katalogiem i nie ma drugiego źródła geometrii. Publiczna rola nie ma SELECT do oryginałów ani kamer. Gdy wolumen uzasadni object storage, zachować klucz/hash i transakcyjną publikację. Nie wprowadzamy odrębnego magazynu w M1 tylko dla diagramu.

SDK11.0.100, EF/Design/OpenApi/Mvc.Testing/Npgsql11.0.0 i PG18.7/PostGIS3.7.0 przeszły restore na aktualnym hoście. Piny obrazów `deploy/images.json` dotyczą linux/amd64. Bramka wykonawcza obejmuje dodatkowo build, testy, publish i restore.

openapi-typescript7.13.0 deklaruje peer TypeScript^5.x. Generator ma więc TS5.9.3 w swoim lockfile, a niezależne `contracts/check` przypina TS6.0.2 do kompilacji wyniku. Brak --force i --legacy-peer-deps. Node24.22.2 spełnia wymagania tego narzędzia; Angular/Node26 nie jest instalowany w Package 1. To weryfikowane korekty toolchainu, nie zmiana docelowego frameworka frontendu.

Source walidator backendu sprawdza strukturę, rodzaje geometrii, skończoność, piny i referencje; nie implementuje Camera Integrity ani homografii. Artefakt importowany lokalnie powinien dodatkowo przejść oryginalny `parkvision.spatial.model.load_map` z przypiętego Engine (narzędzie `tools/contracts/validate_engine_fixtures.py`). Import nie kwalifikuje ani nie zatwierdza geometrii. Nieznany source schema i obce referencje są odrzucane.

Źródła wersji i wsparcia: [NuGet Npgsql11](https://www.nuget.org/packages/Npgsql.EntityFrameworkCore.PostgreSQL/11.0.0), [projekt obrazów PostGIS](https://github.com/postgis/docker-postgis), [PostgreSQL versioning](https://www.postgresql.org/support/versioning/). Decyzja o faktycznej zgodności opiera się na zapisanych wykonaniach, nie wyłącznie na tych stronach.
