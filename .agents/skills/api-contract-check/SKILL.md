---
name: api-contract-check
description: Verify API and integration contract compatibility when implementing or modifying endpoints, schemas, DTOs, clients or inter-component interfaces.
---

# API Contract Check

## Workflow

1. Identify affected contracts, their producers and consumers.
2. Compare existing and proposed contracts:
   - Field names, types and required fields.
   - Nullability, defaults and validation.
   - Serialization and deserialization.
   - HTTP methods, paths and status codes.
   - Error response formats.
   - Authentication and authorization requirements.
3. Identify breaking changes and their impact on existing consumers.
4. Verify consistency between schemas, handlers, business logic and clients.
5. For approved contract changes, update affected consumers within the assigned scope.
6. Create or update relevant contract tests when required.
7. Report unresolved compatibility risks and required runtime verification.

Do not introduce unapproved breaking changes.

Use static inspection and checks permitted by AGENTS.md. Do not execute live API requests or start external services without authorization.