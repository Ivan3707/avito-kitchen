---
name: migration-review
description: Perform static verification of SQLAlchemy models, Alembic migrations and ORM metadata when implementing schema-related changes or reorganizing ORM models. No database or infrastructure execution.
---

# Migration Review

## Purpose

Statically verify schema-related changes and ORM model reorganizations within the assigned implementation task.

This skill does not replace independent code review or runtime database verification.

## Workflow

1. Identify affected SQLAlchemy models, Alembic revisions and related schema declarations.

2. Distinguish intentional schema changes from structural refactoring. Do not introduce schema changes solely because Python code has been reorganized.

3. Check consistency between models and migrations:
   - Tables and columns.
   - Data types.
   - Nullability.
   - Python and server defaults.
   - Primary and foreign keys.
   - Unique constraints.
   - Indexes.
   - Relationships.

4. Inspect migration safety:
   - Potential data loss.
   - Compatibility with existing rows.
   - Type conversions.
   - Backfill ordering.
   - Referential integrity.
   - Potential locks and table rewrites.
   - Migration revision dependencies.

5. When ORM models are moved or reorganized, inspect:
   - Declarative Base.
   - Metadata registration.
   - Model discovery and imports.
   - Alembic target_metadata.
   - Relationship resolution.
   - Foreign-key references.
   - Historical migration imports.

6. Compare schema changes with the assigned task and applicable project requirements.

7. Check downgrade behavior when provided. Identify irreversible or lossy operations.

8. Correct confirmed defects within the authorized implementation scope. Report significant risks or problems outside that scope.

## Safety Restrictions

Unless explicitly authorized by the developer:

- Do not connect to a database.
- Do not execute migrations.
- Do not start Docker containers or external services.
- Do not execute application code for database verification.
- Do not generate migrations through commands requiring database access.
- Do not perform destructive operations.

Use static inspection and permitted local checks only.

## Reporting

Include significant findings and limitations in the standard task completion report.

Report:

- Confirmed schema inconsistencies.
- Potential migration risks.
- Unverified database behavior.
- Required runtime verification.

Do not generate a separate lengthy review report.

Static verification does not prove that migrations will execute successfully against a real database.

Runtime verification is performed by the developer together with Code Reviewer.