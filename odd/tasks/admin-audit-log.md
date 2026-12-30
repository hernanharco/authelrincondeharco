# admin-audit-log

Registrar quién ejecutó acciones de administración en authCore y poder verlas en el panel.
Hoy «Quitar a un usuario del tenant» borra la fila de `user_tenants` y no deja rastro; no hay
tabla de auditoría (ver mapeo 2026-12-30).

## Specs

S1. **Tabla `authharco.admin_audit_events`** (modelo SQLAlchemy `AuditEvent`, registrado en
`app/models/__init__.py`): `id` UUID pk, `created_at` timestamptz not null default now,
`actor_user_id` UUID null FK `users.id` (ondelete SET NULL), `actor_email` text (snapshot),
`actor_role` text, `action` text not null, `target_user_id` UUID null, `target_user_email`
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
| T1 | S1, S2 | worker (backend) | Modelo `AuditEvent` + DDL idempotente + `AuditService` + hooks en `MembershipService` (remove/add/role) y `UserUpdateService` (status/role/lock) + tests. | — |
| T2 | S3 | worker (backend) | Esquemas + endpoint `GET /api/v1/audit/events` (admin, filtros, paginación) + registro del router + tests. | — |
| T3 | S4 | worker (frontend) | Página `/dashboard/actividad` + entrada en sidebar + endpoint en `api.config.ts` (+ test si aplica). | — |

## Log

- **L1 (dueño, pedido original, verbatim):** «vale hagamos la parte de authcore que habiamos visto para ver cuando un cliente se quita de authcore» — a raíz de la corrida real de baja de `rider-defensa` (2026-12-30) donde «Quitar a elianayhernan19» del tenant no dejó registro alguno.
