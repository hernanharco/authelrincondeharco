/**
 * Helpers puros de la página /dashboard/actividad (T3, S4). El prefijo `_`
 * impide que Astro registre el archivo como ruta. Sin dependencias de Astro:
 * se testean desde frontend/tests/pages/actividad.test.ts.
 */

/** Fila de `GET /api/v1/audit/events` (espejo de AuditEventOut, S3). */
export interface AuditEventRow {
  id: string;
  created_at: string;
  actor_user_id?: number | null;
  actor_email?: string | null;
  actor_role?: string | null;
  action: string;
  target_user_id?: number | null;
  target_user_email?: string | null;
  target_tenant_slug?: string | null;
  details?: Record<string, unknown> | null;
  ip?: string | null;
}

/** Acciones que registra el backend (S2) → etiqueta en español. */
const ACTION_LABELS: Record<string, string> = {
  'membership.add': 'Añadir al tenant',
  'membership.remove': 'Quitar del tenant',
  'membership.role_change': 'Cambio de rol (membresía)',
  'user.status': 'Cambio de estado',
  'user.role': 'Cambio de rol',
  'user.lock': 'Bloquear usuario',
  'user.unlock': 'Desbloquear usuario',
};

const DESTRUCTIVE = new Set(['membership.remove', 'user.lock']);
const POSITIVE = new Set(['membership.add', 'user.unlock']);

/** Etiqueta legible de la acción; si no se conoce, la acción tal cual. */
export function auditActionLabel(action: string): string {
  return ACTION_LABELS[action] ?? action;
}

/** Clases Tailwind del badge de la acción (destructiva/positiva/otra). */
export function auditActionBadgeClass(action: string): string {
  if (DESTRUCTIVE.has(action)) return 'bg-[#EF4444]/10 text-[#EF4444]';
  if (POSITIVE.has(action)) return 'bg-[#10B981]/10 text-[#10B981]';
  if (action.startsWith('user.')) return 'bg-[#F59E0B]/10 text-[#F59E0B]';
  return 'bg-[#6366F1]/10 text-[#6366F1]';
}

/** Actor: email snapshot o, sin email, `#id`; sin actor (llamada de sistema) `—`. */
export function formatActor(event: Pick<AuditEventRow, 'actor_email' | 'actor_user_id'>): string {
  if (event.actor_email) return event.actor_email;
  return event.actor_user_id != null ? `#${event.actor_user_id}` : '—';
}

/** Objetivo: email/id del usuario + slug del tenant; sin objetivo `—`. */
export function formatTarget(
  event: Pick<AuditEventRow, 'target_user_email' | 'target_user_id' | 'target_tenant_slug'>,
): string {
  const user =
    event.target_user_email || (event.target_user_id != null ? `#${event.target_user_id}` : '');
  const tenant = event.target_tenant_slug || '';
  const parts = [user, tenant].filter(Boolean);
  return parts.length > 0 ? parts.join(' · ') : '—';
}

function detailValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—';
  if (typeof value === 'boolean') return value ? 'Sí' : 'No';
  return String(value);
}

/** Resumen `from → to` de details; sin ese par, `—`. */
export function formatDetails(details: Record<string, unknown> | null | undefined): string {
  if (!details) return '—';
  const { from, to } = details;
  if (from === undefined && to === undefined) return '—';
  return `${detailValue(from)} → ${detailValue(to)}`;
}

/** href de paginación que conserva los filtros de la URL. */
export function actividadHref(
  filters: { tenant_id?: string; action?: string; user_id?: string },
  offset = 0,
): string {
  const params = new URLSearchParams();
  if (filters.tenant_id) params.set('tenant_id', filters.tenant_id);
  if (filters.action) params.set('action', filters.action);
  if (filters.user_id) params.set('user_id', filters.user_id);
  if (offset > 0) params.set('offset', String(offset));
  const qs = params.toString();
  return `/dashboard/actividad${qs ? `?${qs}` : ''}`;
}
