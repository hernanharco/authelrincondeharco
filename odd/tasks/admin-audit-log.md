# admin-audit-log

Registrar quién ejecutó acciones de administración en authCore y poder verlas en el panel.
Hoy «Quitar a un usuario del tenant» borra la fila de `user_tenants` y no deja rastro; no hay
tabla de auditoría (ver mapeo 2026-12-30).

## Specs

S1. **Tabla `authharco.admin_audit_events`** (modelo SQLAlchemy `AuditEvent`, registrado en
`app/models/__init__.py`): `id` UUID pk, `created_at` timestamptz not null default now,
`actor_user_id` Integer null FK `users.id` (ondelete SET NULL; `users.id` es entero en este repo), `actor_email` text (snapshot),
`actor_role` text, `action` text not null, `target_user_id` Integer null, `target_user_email`
text snapshot, `target_tenant_id` UUID null, `target_tenant_slug` text snapshot, `details`
JSON/text nullable (cambios: `from`/`to`), `ip` text null. Índices: `created_at` desc,
`target_tenant_id`, `target_user_id`. La tabla se crea en arranque por `create_all` y además
con DDL idempotente (`CREATE TABLE IF NOT EXISTS` + índices) en el mecanismo de migraciones
del repo (`app/db/migrations.py`), respetando su estilo y el esquema `authharco`.

S2. **Escritura desde los servicios, en la misma transacción que la acción** (si la acción falla
o es denegada, no queda evento). Acciones mínimas registradas con el usuario admin
autenticado como actor (`actor` resuelto en el endpoint y pasado al servicio; nullable cuando
la llamada es de sistema): `membership.remove` (quitar del tenant), `membership.add`,
`membership.role_change` si existe, `user.status`, `user.role`, `user.lock` /
`user.unlock`. `details` guarda los valores relevantes (`from`/`to`: rol, estado, etc.).

S3. **Lectura solo admin**: `GET /api/v1/audit/events` con permisos
`get_current_admin_user`, filtros `tenant_id`, `user_id` (objetivo), `action`, `from`, `to`,
paginación `limit` (máx 200, default 50) / `offset`, orden `created_at` desc. Devuelve
`{ items: [...], total }` con Pydantic schemas. No expone datos sensibles.

S4. **Panel**: página `/dashboard/actividad` (SSR, patrón de `pages/dashboard/users/index.astro`)
que lista los eventos con fecha, actor, acción, objetivo y tenant; entrada «Actividad» en el
sidebar de `layouts/DashboardLayout.astro`; endpoint en `config/api.config.ts`.

S5. **Tests** (pytest, `cd backend && python -m pytest`, cobertura ≥80): cada acción registra
un evento con actor/objetivo/tenant; una acción fallida/denegada no deja evento; el endpoint
lista, filtra, pagina, ordena y responde 401/403 a no admin. Frontend: test si hay patrón
para páginas/listas.

## Tasks

| ID | Specs | Route | Task | Commit |
|---|---|---|---|---|
| T1 | S1, S2 | worker (backend) | Modelo `AuditEvent` + DDL idempotente + `AuditService` + hooks en `MembershipService` (remove/add/role) y `UserUpdateService` (status/role/lock) + tests. | `11bbfea` |
| T2 | S3 | worker (backend) | Esquemas + endpoint `GET /api/v1/audit/events` (admin, filtros, paginación) + registro del router + tests. | `36dbf85` |
| T3 | S4 | worker (frontend) | Página `/dashboard/actividad` + entrada en sidebar + endpoint en `api.config.ts` (+ test si aplica). | `c6db115` |

## Log

- **L1 (dueño, pedido original, verbatim):** «vale hagamos la parte de authcore que habiamos visto para ver cuando un cliente se quita de authcore» — a raíz de la corrida real de baja de `rider-defensa` (2026-12-30) donde «Quitar a elianayhernan19» del tenant no dejó registro alguno.

- **L2 (T1, T2 y T3 cerrados; 2026-12-30):** commits `11bbfea` (T1: modelo `AuditEvent`/`admin_audit_events`, DDL idempotente, `AuditService.record_event` en la misma transacción, hooks en membership add/remove y user status/role/lock/unlock con actor/ip desde el endpoint), `36dbf85` (T2: `GET /api/v1/audit/events` solo admin con filtros y paginación) y `c6db115` (T3: página `/dashboard/actividad` + enlace en sidebar + `api.config.ts`). Suite backend: 409 passed, cobertura 88.48%; frontend: 149 tests + build ok. Decisiones: `users.id` es entero → FKs de actor/objetivo en Integer; no existe acción de cambio de rol de membresía; re-agregar un miembro que ya está no genera evento; `limit` > 200 → 422; timestamps naive se tratan como UTC. **Bug encontrado al validar contra el Postgres real (transacción + ROLLBACK):** la DDL calificaba el nombre del índice (`CREATE INDEX IF NOT EXISTS authharco.ix_…`), que PostgreSQL rechaza → habría roto el arranque; corregido (nombre de índice sin esquema, tabla calificada) y revalidado con `ON_ERROR_STOP=1` y ROLLBACK. Cada slice supera las 400 líneas de su AGENTS.md (1020 / 676 / 400): para publicar hay que apilarlos en PRs chicos. Pendiente: desplegar y ver el primer evento real (p.ej. repetir «Quitar a …» y mirar `/dashboard/actividad`).
