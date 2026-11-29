---
name: docker-config-check
description: Statically verify Dockerfiles and Docker Compose configurations when implementing or modifying containerized application infrastructure.
---

# Docker Configuration Check

## Workflow

1. Inspect affected Dockerfiles, Compose files, build contexts and related application configuration.
2. Verify Dockerfiles:
   - Base image and runtime compatibility.
   - Build context, COPY paths and dependencies.
   - Build stages and image size.
   - Entrypoint and startup commands.
   - User permissions and secret handling.
   - Appropriate .dockerignore configuration.
3. Verify Docker Compose:
   - Service names and dependencies.
   - Networks, ports and service addresses.
   - Environment variables and configuration references.
   - Volumes and data persistence.
   - Health checks and startup readiness.
   - Resource limits and restart policies where applicable.
4. Check consistency between container configuration and application requirements.
5. Identify unintended public exposure, data loss risks and configuration conflicts.
6. Correct confirmed defects within the assigned scope.

## Restrictions

- Do not introduce unnecessary infrastructure.
- Do not expose secrets or sensitive services.
- Do not build images, start or stop containers, or modify volumes without explicit authorization.
- Execute only checks permitted by AGENTS.md and the assigned task.

Report unresolved configuration risks and required runtime verification.

Static inspection does not guarantee successful builds or container startup.