---
name: ci-cd-config-check
description: Statically verify CI/CD configurations when implementing or modifying automated build, test, delivery and deployment pipelines.
---

# CI/CD Configuration Check

## Workflow

1. Inspect affected pipeline configurations and related project scripts.
2. Verify pipeline triggers, branch filters and execution conditions.
3. Check job dependencies, execution order and failure handling.
4. Verify consistency of:
   - Runtime versions and dependencies.
   - Working directories and file paths.
   - Build, linting and test commands.
   - Environment variables and configuration.
   - Cache keys and build artifacts.
5. Check security:
   - Secret handling.
   - Token and job permissions.
   - External actions and dependencies.
   - Execution of untrusted code.
6. For deployment pipelines, verify:
   - Target environment and deployment conditions.
   - Artifact and image versioning.
   - Required approval and verification gates.
   - Failure handling and rollback mechanisms where applicable.
7. Correct confirmed configuration defects within the assigned scope.

## Restrictions

- Do not introduce unnecessary pipeline stages or infrastructure.
- Do not expose secrets or weaken security controls.
- Do not trigger pipelines, publish artifacts or deploy applications without explicit authorization.
- Execute only checks permitted by AGENTS.md and the assigned task.

Report unresolved configuration risks and required runtime verification.

Static inspection does not guarantee successful pipeline execution or deployment.