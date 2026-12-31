# panel-toasts

Feedback visual (toast) en el panel de authCore cuando se guarda o se aprieta un botón de acción.
Hoy cada pantalla usa `alert()` o un cartel inline, y algunas acciones (agregar/quitar miembro del
tenant) no avisan nada cuando salen bien (mapeo 2026-12-31).

## Specs

S1. **ToastHost + helper**: componente `frontend/src/components/ui/ToastHost.svelte` (Svelte 5)
montado una sola vez en `frontend/src/layouts/DashboardLayout.astro` con `client:load`. Escucha el
evento de `window` `authcore:toast` con `detail = { message, type: 'success' | 'error' | 'info' }`,
apila los toasts fijos arriba a la derecha por encima del contenido, cada uno con `role="status"`
(success/info) o `role="alert"` (error), cierre automático (~4 s) y botón de cerrar manual. Helper
`showToast(message, type)` en `frontend/src/lib/toast.ts` que despacha el evento (usable desde
componentes Svelte y desde `<script>` de páginas Astro). Colores acordes a las variables
`--success/--warning/--danger` de `global.css`.

S2. **Acciones con toast** (éxito y error; los errores usan el detalle del backend cuando existe;
sin `alert()` en lo tocado):
- `TenantMembers.svelte`: agregar miembro y quitar miembro (hoy el éxito no avisa nada).
- `CompanyProfileForm.svelte`: guardar perfil de empresa (éxito y error).
- `pages/dashboard/pending/index.astro`: aprobar / rechazar / re-aprobar (reemplaza `alert`).
- `pages/dashboard/users/[id].astro`: cambiar rol / estado / lock (reemplaza `alert`; el error de
  red hoy no muestra nada).
- `pages/dashboard/tenants/[slug]/manage.astro`: toggles de módulo y proveedor (reemplaza `alert`).

S3. **Tests** (Vitest + Testing Library Svelte): ToastHost muestra el mensaje con su tipo,
auto-cierra y se cierra a mano; `showToast` despacha el evento; los componentes tocados invocan el
toast en éxito y error sin romper sus tests actuales. `pnpm test:run` verde y `pnpm build` ok.

## Tasks

| ID | Specs | Route | Task | Commit |
|---|---|---|---|---|
| T1 | S1, S3 | worker (frontend) | `ToastHost.svelte` + `lib/toast.ts` + montaje en `DashboardLayout.astro` + tests de host/helper. | — |
| T2 | S2, S3 | worker (frontend) | Cablear `showToast` en las acciones listadas (éxito y error, sin `alert`) + tests de componentes tocados. | — |

## Log

- **L1 (dueño, pedido original, verbatim):** «verificado quedo genial. algo que falta es un toad que avise cuando se da guardar se presiona los botones».
