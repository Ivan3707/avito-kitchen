# Kitchen API — Coding Agent Instructions

The repository-level `AGENTS.md` applies in full. This file adds Kitchen-specific rules, not additional permissions. Read the applicable BR/INV/NFR in `docs/product/REQUIREMENTS.md` and AR in `docs/architecture/ARCHITECTURE.md` (repository-relative paths). Use the actual source tree, including reorganized auth packages; never assume old flat file paths.

## Ownership and module boundaries

- `catalog` owns the local projection; `catalog/sync` owns snapshot application. `cart` owns Cart/CartItem; `orders` owns Order/OrderItem; `users` owns accounts/customer data; `auth` owns authentication, tokens and sessions; `checkout` coordinates without own persistence unless separately approved. Follow the dependency matrix in AR-DEP.
- Business dependencies differ from technical ORM relationships, infrastructure, composition-root wiring and access guards. Read other modules through agreed interfaces, write through owners. Keep routers/schemas and repositories with the owning modules; grouped UoW and HTTP adapters in service infrastructure, lifecycle/config/DI in core/application entry points.
- Cart and Order are aggregate roots; mutate children through roots and public aggregate repositories. Do not reintroduce independent item writes or bypass invariants.

## Invariants and security

- Kitchen owns local user, cart and order records; Restaurant is authoritative for source catalog, acceptance and business statuses. Do not invent a Restaurant decision. Preserve one cart per customer/branch, separation by branch, idempotency, historical order data and distinction between rejection and pending/unknown result. Preserve atomic snapshot application, revision ordering, checksum, deduplication and concurrency guarantees.
- Respect AR-UOW: application services own transactions, nested operations share active UoW when required, external HTTP outside open transactions; no application SQL from routers/domain models.
- Keep user identity in `users` and auth/session mechanisms in `auth`. Protect password hashes, JWT private keys, credentials and tokens; deliver tokens only by approved contracts. Do not trust caller-supplied identity headers or IDs. Enforce authentication, permission and ownership; role admin alone does not grant another user's data. Preserve public catalog and approved access/session behavior. Do not add password reset or change token semantics without a separately approved task.
- Coordinate changes to models, migrations, schemas and HTTP contracts. Report out-of-scope gaps rather than implementing them because target requirements mention them.

## Verification

Only the explicitly authorized checks in root AGENTS apply. Run authorized `uv run ruff check .`, formatting and isolated unit checks from `services/kitchen-api`. Inspect actual pytest configuration, registered markers and fixtures; test collection/selection may have side effects. Do not run database/integration tests or migrations without separate explicit authorization. When specifically authorized, verify resolved `.env.test`/`test_database_url`/`TEST_DATABASE_URL` and `DATABASE_URL` plus overrides point to a dedicated disposable PostgreSQL; fixtures can create/drop schema objects. If uncertain, do not run.

For moved ORM or Auth code, statically inspect imports, registration, relationships, Alembic target_metadata, historical migration imports, DI wiring, route registration, error semantics and unintended schema drift. Add or maintain relevant unit, integration/contract and regression tests for ownership, auth, idempotency, transactions, concurrency and sync; delegate infrastructure execution unless explicitly authorized. Use applicable Skills and report unverified runtime behavior. Never change tests to hide regressions.
