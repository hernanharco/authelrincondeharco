/**
 * Tests para componente CompanyProfileForm.svelte (S2/S3 — panel-toasts):
 * guardar el perfil de empresa despacha toasts `authcore:toast` en window —
 * éxito y error (con el detalle del backend) — sin romper el feedback inline
 * existente.
 *
 * Contrato real (src/pages/dashboard/profile.astro y users/[id].astro):
 *  - Al montar hace GET del perfil (sin userId → /api/v1/company/me); 404 =
 *    sin perfil previo (formulario "Crear perfil").
 *  - Submit → PUT /api/v1/company/me con el form y Bearer del token SSR.
 *  - Éxito → aviso inline "Perfil de empresa guardado correctamente" (3 s)
 *    y toast de éxito; error → aviso inline con el detalle y toast de error.
 */
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/svelte';
import { describe, it, expect, afterEach, vi } from 'vitest';
import CompanyProfileForm from '../../src/components/dashboard/CompanyProfileForm.svelte';
import { TOAST_EVENT } from '../../src/lib/toast';

const TEST_TOKEN = 'test-token-789';

function jsonResponse(data: unknown, ok = true, status = 200) {
  return { ok, status, json: async () => data } as Response;
}

function notFoundResponse() {
  return { ok: false, status: 404, json: async () => ({ detail: 'Not Found' }) } as Response;
}

describe('CompanyProfileForm — toasts al guardar', () => {
  let offToast: (() => void) | null = null;

  /** Escucha `authcore:toast` en window y devuelve los eventos recibidos. */
  function collectToasts(): CustomEvent<{ message: string; type: string }>[] {
    const events: CustomEvent<{ message: string; type: string }>[] = [];
    const onToast = (e: Event) => events.push(e as CustomEvent);
    window.addEventListener(TOAST_EVENT, onToast);
    offToast = () => window.removeEventListener(TOAST_EVENT, onToast);
    return events;
  }

  /** Monta el formulario (GET de perfil → 404, sin perfil previo). */
  async function renderForm(fetchMock: ReturnType<typeof vi.fn>) {
    render(CompanyProfileForm, { props: { token: TEST_TOKEN } });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    await fireEvent.input(screen.getByLabelText(/Nombre de la empresa/), {
      target: { value: 'ACME SL' },
    });
  }

  afterEach(() => {
    offToast?.();
    offToast = null;
    cleanup();
    vi.unstubAllGlobals();
  });

  it('con un PUT correcto despacha un toast de éxito y mantiene el aviso inline', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(notFoundResponse())
      .mockResolvedValueOnce(jsonResponse({}));
    vi.stubGlobal('fetch', fetchMock);

    const toasts = collectToasts();
    await renderForm(fetchMock);

    await fireEvent.click(screen.getByRole('button', { name: /Crear perfil/ }));

    await waitFor(() => expect(toasts).toHaveLength(1));
    expect(toasts[0].type).toBe(TOAST_EVENT);
    expect(toasts[0].detail).toEqual({
      message: 'Perfil de empresa guardado correctamente',
      type: 'success',
    });
    // El feedback inline sigue funcionando
    expect(screen.getByText('Perfil de empresa guardado correctamente')).toBeInTheDocument();
  });

  it('con un PUT fallido despacha un toast de error con el detalle del backend', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(notFoundResponse())
      .mockResolvedValueOnce(jsonResponse({ detail: 'CIF inválido' }, false, 400));
    vi.stubGlobal('fetch', fetchMock);

    const toasts = collectToasts();
    await renderForm(fetchMock);

    await fireEvent.click(screen.getByRole('button', { name: /Crear perfil/ }));

    await waitFor(() => expect(toasts).toHaveLength(1));
    expect(toasts[0].detail).toEqual({ message: 'CIF inválido', type: 'error' });
    // El error inline conserva el detalle del backend
    expect(screen.getByText('CIF inválido')).toBeInTheDocument();
  });

  it('sin detalle del backend usa un mensaje de error genérico', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(notFoundResponse())
      .mockResolvedValueOnce(jsonResponse({}, false, 500));
    vi.stubGlobal('fetch', fetchMock);

    const toasts = collectToasts();
    await renderForm(fetchMock);

    await fireEvent.click(screen.getByRole('button', { name: /Crear perfil/ }));

    await waitFor(() => expect(toasts).toHaveLength(1));
    expect(toasts[0].detail).toEqual({
      message: 'Error al guardar el perfil',
      type: 'error',
    });
  });
});
