---
name: test-implementation
description: Create or update tests for business logic, API contracts, data integrity and changed application behavior using existing project testing conventions.
---

# Test Implementation

## Workflow

1. Identify the behavior, requirements and acceptance criteria to verify.
2. Inspect existing tests, fixtures, helpers and testing conventions.
3. Select appropriate test types: unit, integration or end-to-end.
4. Cover applicable scenarios:
   - Successful execution.
   - Invalid input and boundary conditions.
   - Business invariant violations.
   - Authentication and authorization failures.
   - Duplicate requests and concurrent operations.
   - Transaction rollback and partial failures.
   - Regression risks.
5. Verify observable behavior and resulting state rather than implementation details.
6. Reuse existing fixtures and helpers. Mock external dependencies only when appropriate for the test type.
7. Keep tests deterministic, independent and isolated from real data.
8. Add regression tests for confirmed defects when applicable.

## Restrictions

- Do not introduce unnecessary testing frameworks or abstractions.
- Do not duplicate existing test coverage without justification.
- Do not weaken assertions to make tests pass.
- Do not change production behavior solely to satisfy incorrect tests.
- Execute only checks authorized by AGENTS.md and the assigned task.

Report implemented test scenarios and any verification that remains necessary.