# ParkVision web

Angular 22 CSR application: public parking explorer, geographic/local maps,
safe REST/SSE availability and M5 travel plans; authenticated M4 operator,
administration and account security features.

See [frontend operations](../../docs/operations/FRONTEND.md) and
[ADR021](../../docs/architecture/adr/021-frontend-interactive-map.md) for build,
Podman HTTPS startup, contracts, coordinate/freshness rules and scoped E2E.

```sh
npm ci
npm run typecheck
npm test
npm run build
```

Node 24.22.2, npm 11.19.1, installed CLI 22.3.1. Direct dependencies are pinned;
use `npm ci`. Browser tests require the explicit external M6 fixture directory
and running real backend. No credentials or locations are stored by the app.
