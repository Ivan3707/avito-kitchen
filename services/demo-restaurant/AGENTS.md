# Demo Restaurant — Coding Agent Instructions

The repository-level `AGENTS.md` applies in full. This file adds Restaurant-specific constraints, not additional permissions. Read applicable BR/INV/NFR in `docs/product/REQUIREMENTS.md` and AR in `docs/architecture/ARCHITECTURE.md` (repository-relative paths). Inspect actual paths before editing.

## Ownership and module boundaries

- Restaurant owns its PostgreSQL and is authoritative for catalog, branch prices/availability, order acceptance and business statuses. Kitchen holds a projection, not write authority.
- `catalog` owns source catalog, mutations/revision/state; `catalog/sync` owns consistent snapshot construction/delivery; `orders` owns RestaurantOrder and its items, acceptance and statuses. Orders may depend on Catalog through agreed interfaces; no reverse business dependency. Follow AR-DEP.
- Keep grouped UoW, shared DB machinery and Kitchen HTTP adapters in service infrastructure. Common security in `core/security/` when needed. Admin routes belong to owning modules and call business operations, not direct SQL or bypassing writes. No separate admin module or cross-service DB access.

## Invariants and integration

- Preserve BR-SYNC revision protocol: catalog-state row lock, shared write transaction, exactly one revision increment for changed final state, none for no-op/rollback. Preserve CatalogMutationService and rollback-only semantics; no intermediate manual commit/rollback or partial commit after a caught exception.
- Snapshot uses REPEATABLE READ for data and revision from one state; close transaction before HTTP. Preserve identifiers, cross-references, schema version, checksum semantics, activity/availability and retry identity/content.
- RestaurantOrder is an aggregate root; mutate children through root and public aggregate repository. Preserve idempotency (same ID/payload returns stored result, conflicting payload no duplicate), historical data and approved catalog/order concurrency guarantees. Access catalog through agreed interfaces, do not modify it from Orders.
- Use approved Kitchen contracts/adapters; no unapproved change to paths, payloads, errors or schema versions. Keep service and user/admin identities separate, never bypass authorization. Preserve security; only implement approved scope. Future status transitions, delivery, Kafka and administrative functionality are not automatically authorized.

## Verification

Only checks explicitly authorized by root AGENTS may run. Execute authorized `uv run ruff check .`, formatting and isolated unit checks from `services/demo-restaurant`. Inspect actual pytest configuration, markers and fixtures before execution. No PostgreSQL access, migration execution, integration tests, Docker or app startup without separate explicit authorization. For authorized DB checks verify resolved `TEST_DATABASE_URL`/`DATABASE_URL`, overrides and dedicated disposable target; never run destructive schema fixtures/migrations on shared or production data.

Statically verify moved ORM models, relationships, registration, Alembic target_metadata and historical migration imports, schema drift and data compatibility. Maintain tests for revision/no-op/rollback, concurrent mutations, snapshot consistency, order idempotency, contracts and administrative security where applicable; delegate infrastructure verification unless explicitly authorized. Use applicable Skills. Report what remains unverified without asserting runtime success.
