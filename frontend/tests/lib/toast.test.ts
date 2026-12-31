/**
 * Tests para lib/toast.ts (S1 — panel-toasts): `showToast(message, type =
 * 'info')` despacha `authcore:toast` en window con detail `{ message, type }`
 * — el evento que escucha ToastHost — y es no-op sin DOM (SSR).
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { showToast, TOAST_EVENT } from '../../src/lib/toast';

describe('showToast', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('despacha authcore:toast con el detail correcto y type por defecto "info"', () => {
    const seen: CustomEvent<{ message: string; type: string }>[] = [];
    const onToast = (e: Event) => seen.push(e as CustomEvent);
    window.addEventListener(TOAST_EVENT, onToast);

    showToast('Perfil guardado', 'success');
    showToast('Solo mensaje'); // type por defecto
    window.removeEventListener(TOAST_EVENT, onToast);

    expect(seen).toHaveLength(2);
    expect(seen[0].type).toBe('authcore:toast');
    expect(seen[0].detail).toEqual({ message: 'Perfil guardado', type: 'success' });
    expect(seen[1].detail).toEqual({ message: 'Solo mensaje', type: 'info' });
  });

  it('es no-op sin window (SSR)', () => {
    vi.stubGlobal('window', undefined);

    expect(() => showToast('hola', 'error')).not.toThrow();
  });
});
