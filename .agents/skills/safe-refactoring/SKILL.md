---
name: safe-refactoring
description: Perform structural refactoring, component reorganization and code relocation while preserving existing behavior, contracts and data compatibility.
---

# Safe Refactoring

## Workflow

1. Identify the approved refactoring scope and behavior that must remain unchanged.
2. Inspect affected components, dependencies, callers and existing tests.
3. Identify public interfaces, business invariants and side effects that must be preserved.
4. Perform structural changes using existing project conventions.
5. Update affected imports, references, dependency injection, configuration and component registration.
6. Verify preservation of:
   - Business logic and validation.
   - Public interfaces and contracts.
   - Database schemas and constraints.
   - Transaction boundaries.
   - Error handling.
   - Security mechanisms.
7. Update affected tests without changing their behavioral expectations.
8. Inspect the diff for unintended functional changes and unrelated modifications.

## Restrictions

- Do not combine structural refactoring with unapproved functional changes.
- Do not introduce unnecessary abstractions or dependencies.
- Do not introduce schema changes solely because code was reorganized.
- Report unrelated defects instead of fixing them without authorization.
- Execute only checks permitted by AGENTS.md and the assigned task.

Report any intentional behavior changes, unresolved compatibility risks and required runtime verification.