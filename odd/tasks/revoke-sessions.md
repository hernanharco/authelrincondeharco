# revoke-sessions

Cerrar el hueco que dejó la baja real de `rider-defensa` (2026-12-30): al quitar a un usuario de un
tenant quedaban sesiones vivas en `user_sessions` y `/auth/data-token` no revalidaba la membresía.

## Specs

S1. **`/auth/data-token` revalida la membresía del tenant**: si el hub JWT trae claim `tenant`, el
usuario debe seguir con acceso: `SUPERADMIN` siempre; el resto, fila en `user_tenants`
(`user_id = sub`, `tenant_id = tenant.id`). Si no es miembro → **403** con mensaje claro y ningún
data token emitido (aunque el JWT sea válido y la sesión `sid` esté viva).

S2. **Revocación automática al inactivar/bloquear**: cuando `update_user_status` pasa a un estado
distinto de `ACTIVE` o `update_user_lock` bloquea (`is_locked = true`), todas las sesiones activas
de ese usuario (`revoked_at IS NULL`, `expires_at > now()`) quedan con `revoked_at = now()` en la
misma transacción. Desbloquear o reactivar no resucita sesiones revocadas (hay que loguearse).

S3. **Quitar de un tenant**: no se revocan las sesiones si al usuario le quedan otros tenants (la
sesión es del hub, multi-tenant; el acceso al tenant se corta por S1). Si pierde su **último**
tenant (0 membresías restantes y no es `SUPERADMIN`) → se revocan todas sus sesiones activas.

S4. **`/auth/refresh`**: rechaza (401) si la cuenta no está activa, está bloqueada o su estado no es
`ACTIVE` (hoy solo mira `is_active`).

S5. **Tests** (pytest, suite completa con cobertura ≥80): data-token 403 tras quitar la membresía
aunque el JWT traiga el tenant; 200 si sigue siendo miembro o es SUPERADMIN; sesiones revocadas al
inactivar/bloquear; sesiones intactas al quitar de un tenant si quedan otros (y revocadas si era el
último); refresh rechazado con cuenta bloqueada/inactiva. Sin regresiones.

## Tasks

| ID | Specs | Route | Task | Commit |
|---|---|---|---|---|
| T1 | S1, S5 | worker (backend) | Revalidación de membresía en `data_token` + tests. | `08c1b38` |
| T2 | S2, S3, S4, S5 | worker (backend) | Revocación de sesiones en status/lock/último-tenant + `refresh` endurecido + tests. | `08c1b38` |

## Log

- **L1 (dueño, pedido, verbatim):** «si y se puede hacer para que no pase esto» — tras revocar a mano las 2 sesiones vivas de `user_id 10` y ver que al quitar del tenant quedaban sesiones sin revocar.

- **L2 (T1 y T2 cerrados, commit `08c1b38`):** `data_token.py` revalida membresía del tenant (SUPERADMIN exento, 403 si no es miembro) antes de mintear; `UserUpdateService` revoca las sesiones activas al pasar a estado ≠ ACTIVE o lock=true (misma transacción, desbloquear/reactivar no las resucita); `MembershipService.remove_member` revoca solo si el usuario pierde su último tenant (no SUPERADMIN) y no toca las sesiones si le quedan otros; `refresh_session` rechaza (401) si no está activo, bloqueado o status ≠ ACTIVE. Suite: 472 passed, cobertura 89.40% (17 tests nuevos en `test_revoke_sessions.py`). Notas: la consulta de membresía usa `UserTenant.user_id == user.id` (Integer); la UPDATE de revocación está duplicada en los dos servicios; la rama se cambió sola una vez por otro proceso y se retomó.
