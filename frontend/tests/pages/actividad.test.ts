/**
 * Tests para T3 (S4, admin-audit-log): endpoint en src/config/api.config.ts
 * + helpers puros de la página (src/pages/dashboard/actividad/_helpers.ts).
 * La página .astro es SSR y no se renderiza con testing-library (mismo motivo
 * que tests/pages/login.test.ts), así que se testea lo que cablea: el builder
 * ENDPOINTS.audit.events (path + query, vacíos omitidos, con apiUrl) y los
 * helpers (etiquetas/badges, actor/objetivo/detalles, href de paginación).
 * Descartado (fallaría): render del .astro y redirecciones 401/403 (usan
 * Astro.cookies/Astro.redirect).
 */
import { describe, it, expect } from 'vitest';
import { ENDPOINTS, apiUrl } from '../../src/config/api.config';
import {
  auditActionLabel,
  auditActionBadgeClass,
  formatActor,
  formatTarget,
  formatDetails,
  actividadHref,
} from '../../src/pages/dashboard/actividad/_helpers';

describe('ENDPOINTS.audit.events (config)', () => {
  it('debería apuntar a /api/v1/audit/events sin query por defecto', () => {
    expect(ENDPOINTS.audit.events()).toBe('/api/v1/audit/events');
    expect(apiUrl(ENDPOINTS.audit.events({ limit: 50 }))).toBe(
      `${apiUrl('')}/api/v1/audit/events?limit=50`,
    );
  });

  it('debería incluir limit y offset como query params', () => {
    expect(ENDPOINTS.audit.events({ limit: 50, offset: 0 })).toBe(
      '/api/v1/audit/events?limit=50&offset=0',
    );
  });

  it('debería añadir los filtros tenant_id, action y user_id', () => {
    const path = ENDPOINTS.audit.events({
      limit: 50,
      tenant_id: 't-1',
      action: 'user.status',
      user_id: 42,
    });
    const params = new URLSearchParams(path.split('?')[1]);

    expect(path.startsWith('/api/v1/audit/events?')).toBe(true);
    expect(params.get('tenant_id')).toBe('t-1');
    expect(params.get('action')).toBe('user.status');
    expect(params.get('user_id')).toBe('42');
    expect(params.get('limit')).toBe('50');
  });

  it('debería omitir params vacíos o undefined', () => {
    expect(
      ENDPOINTS.audit.events({ tenant_id: '', action: undefined, user_id: '', limit: 50 }),
    ).toBe('/api/v1/audit/events?limit=50');
  });
});

describe('auditActionLabel / auditActionBadgeClass', () => {
  it('debería etiquetar en español las acciones del backend y pasar el resto tal cual', () => {
    expect(auditActionLabel('membership.add')).toBe('Añadir al tenant');
    expect(auditActionLabel('membership.remove')).toBe('Quitar del tenant');
    expect(auditActionLabel('user.lock')).toBe('Bloquear usuario');
    expect(auditActionLabel('user.unlock')).toBe('Desbloquear usuario');
    expect(auditActionLabel('user.role')).toBe('Cambio de rol');
    expect(auditActionLabel('user.status')).toBe('Cambio de estado');
    expect(auditActionLabel('foo.bar')).toBe('foo.bar');
  });

  it('debería usar rojo en destructivas, verde en positivas, ámbar en user.* e índigo en el resto', () => {
    expect(auditActionBadgeClass('membership.remove')).toContain('#EF4444');
    expect(auditActionBadgeClass('user.lock')).toContain('#EF4444');
    expect(auditActionBadgeClass('membership.add')).toContain('#10B981');
    expect(auditActionBadgeClass('user.unlock')).toContain('#10B981');
    expect(auditActionBadgeClass('user.status')).toContain('#F59E0B');
    expect(auditActionBadgeClass('membership.role_change')).toContain('#6366F1');
    expect(auditActionBadgeClass('foo.bar')).toContain('#6366F1');
  });
});

describe('formatActor / formatTarget / formatDetails', () => {
  it('debería preferir el email del actor y caer a #id sin email', () => {
    expect(formatActor({ actor_email: 'a@b.c', actor_user_id: 7 })).toBe('a@b.c');
    expect(formatActor({ actor_email: null, actor_user_id: 7 })).toBe('#7');
    expect(formatActor({ actor_email: null, actor_user_id: null })).toBe('—');
    expect(formatActor({})).toBe('—');
  });

  it('debería mostrar email/id del objetivo y slug del tenant unidos con ·', () => {
    expect(formatTarget({ target_user_email: 'x@y.z', target_user_id: 3, target_tenant_slug: 'acme' })).toBe(
      'x@y.z · acme',
    );
    expect(formatTarget({ target_user_email: null, target_user_id: 3 })).toBe('#3');
    expect(formatTarget({ target_user_email: null, target_tenant_slug: 'acme' })).toBe('acme');
    expect(formatTarget({ target_user_email: null, target_user_id: null })).toBe('—');
    expect(formatTarget({})).toBe('—');
  });

  it('debería resumir details como from → to', () => {
    expect(formatDetails({ from: 'MANAGER', to: 'ADMIN' })).toBe('MANAGER → ADMIN');
    expect(formatDetails({ from: false, to: true })).toBe('No → Sí');
    expect(formatDetails({ from: 'ACTIVE', to: null })).toBe('ACTIVE → —');
  });

  it('debería marcar — sin details o sin el par from/to', () => {
    expect(formatDetails(null)).toBe('—');
    expect(formatDetails(undefined)).toBe('—');
    expect(formatDetails({})).toBe('—');
    expect(formatDetails({ target_user_id: 1 })).toBe('—');
  });
});

describe('actividadHref (paginación conservando filtros)', () => {
  it('debería volver a la página base sin filtros ni offset', () => {
    expect(actividadHref({})).toBe('/dashboard/actividad');
    expect(actividadHref({ tenant_id: '', action: '' }, 0)).toBe('/dashboard/actividad');
  });

  it('debería conservar filtros activos y omitir offset=0', () => {
    expect(actividadHref({ action: 'user.lock', user_id: '7' }, 0)).toBe(
      '/dashboard/actividad?action=user.lock&user_id=7',
    );
    expect(actividadHref({ tenant_id: 't-1' }, 0)).toBe('/dashboard/actividad?tenant_id=t-1');
    expect(actividadHref({ tenant_id: 't-1' }, 50)).toBe(
      '/dashboard/actividad?tenant_id=t-1&offset=50',
    );
  });
});
