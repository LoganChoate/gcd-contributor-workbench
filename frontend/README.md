# Frontend PWA

Responsive **React 19 + TypeScript + Vite + Tailwind CSS v4** PWA with custom responsive SVG charts and zero heavy charting dependencies.

## Core Views
1. **Analytics & Queue (`/`)** — Completeness KPIs, Donut/Gauge breakdown, snapshot trend line, missing-field bars, Publisher/Decade/Country drilldowns, ranked Impact Queue with Forum Verification modal, and the **Global Legal-Deposit Harvesters** panel (**NDL Japan CC0**, **BnF France Licence Ouverte 2.0**, **DNB Germany CC0** + Global Coverage Gap Report exports).
2. **My Collection (`/collection`)** — Streaming CLZ XML/CSV & LOCG import (up to 50 MB), multi-tier GCD parity matching, **Barcode-Ready (Comic-in-Hand) Quick Wins**, bulk series confirmation, and override-preserving Sync / Update.
3. **Indexing Studio (`/workbench`)** — 3-pane photo/scan viewer (with `blob:` URL cleanup and rotation), accessible keyboard-first Issue + Sequences editor backed by FTS5 autocomplete, Creator Auto-Linking Preview, Saved Drafts, Session Timer, Benchmarks 6-state drawer + Email Sync, and live Rule Coach + UTF-8 TSV / JSON / YAML export.
4. **Mobile Capture (`/capture`)** — Touch-friendly camera capture (`capture="environment"`) for cover, barcode, indicia, and credits photos with optional auto-detected `gcd_issue_id`.

## Commands

```bash
npm run typecheck   # TypeScript check (tsc --noEmit)
npm test            # Vitest unit & component tests (vitest run)
npm run build       # Production build (tsc -b && vite build)
npm run test:e2e    # Full-stack Playwright Chromium E2E tests
```

Canonical TypeScript types live in `../shared/schemas/types.ts` (re-exported via `src/types/gcd.ts`) and API routes in `../shared/schemas/api_contract.md`.
