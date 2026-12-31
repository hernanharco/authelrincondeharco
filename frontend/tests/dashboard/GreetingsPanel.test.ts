/**
 * Tests para GreetingsPanel.svelte (T3 — S5, sección Felicitaciones):
 * cubre el panel de felicitaciones del dashboard —
 *  - lista las festividades de GET /greetings/celebrations con vista previa
 *    de la tarjeta SVG, nombre, fecha (o «Automática» para cumpleaños) y mensaje;
 *  - link «Compartir por WhatsApp» a https://wa.me/?text=<mensaje + url de
 *    tarjeta> codificado con encodeURIComponent, en pestaña nueva;
 *  - botón «Enviar por email» solo para festividades con fecha: POST
 *    /greetings/celebrations/{id}/send y toast con los contadores
 *    {total, sent, skipped, failed};
 *  - formulario «Agregar festejo»: POST /greetings/celebrations, recarga de la
 *    lista y toast de éxito;
 *  - errores del backend al toast con showToast(..., 'error').
 *
 * La página .astro es SSR y no se renderiza con testing-library (mismo motivo
 * que tests/pages/login.test.ts y actividad.test.ts), así que se testea el
 * componente que cablea toda la lógica de S5.
 */
import { render, screen, cleanup, fireEvent, waitFor, within } from '@testing-library/svelte';
import { describe, it, expect, afterEach, vi } from 'vitest';
import GreetingsPanel from '../../src/components/dashboard/GreetingsPanel.svelte';
import { TOAST_EVENT } from '../../src/lib/toast';
import { apiUrl, publicApiUrl, ENDPOINTS } from '../../src/config/api.config';

const TEST_TOKEN = 'test-token-greetings';

const NAVIDAD = {
  id: 1,
  name: 'Navidad',
  slug: 'navidad',
  month: 12,
  day: 25,
  message: '¡Feliz Navidad a todos!',
  is_birthday: false,
  is_active: true,
};

const ANO_NUEVO = {
  id: 2,
  name: 'Año Nuevo',
  slug: 'ano-nuevo',
  month: 1,
  day: 1,
  message: '¡Próspero Año Nuevo!',
  is_birthday: false,
  is_active: true,
};

const CUMPLEANOS = {
  id: 3,
  name: 'Cumpleaños',
  slug: 'cumpleanos',
  month: null,
  day: null,
  message: '¡Feliz cumpleaños!',
  is_birthday: true,
  is_active: true,
};

function jsonResponse(data: unknown, ok = true, status = 200) {
  return { ok, status, json: async () => data } as Response;
}

describe('GreetingsPanel — S5', () => {
  let offToast: (() => void) | null = null;

  /** Escucha `authcore:toast` en window y devuelve los eventos recibidos. */
  function collectToasts(): CustomEvent<{ message: string; type: string }>[] {
    const events: CustomEvent<{ message: string; type: string }>[] = [];
    const onToast = (e: Event) => events.push(e as CustomEvent);
    window.addEventListener(TOAST_EVENT, onToast);
    offToast = () => window.removeEventListener(TOAST_EVENT, onToast);
    return events;
  }

  /** Monta el panel y espera el GET inicial de festividades. */
  async function renderPanel(fetchMock: ReturnType<typeof vi.fn>) {
    render(GreetingsPanel, { props: { token: TEST_TOKEN } });
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    await screen.findByText(NAVIDAD.name);
  }

  afterEach(() => {
    offToast?.();
    offToast = null;
    cleanup();
    vi.unstubAllGlobals();
  });

  it('lista las festividades con tarjeta SVG, nombre, fecha o «Automática» y mensaje', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse([NAVIDAD, CUMPLEANOS]));
    vi.stubGlobal('fetch', fetchMock);

    await renderPanel(fetchMock);

    // Nombre y mensaje
    expect(screen.getByText(NAVIDAD.name)).toBeInTheDocument();
    expect(screen.getByText(NAVIDAD.message)).toBeInTheDocument();
    expect(screen.getByText(CUMPLEANOS.name)).toBeInTheDocument();
    expect(screen.getByText(CUMPLEANOS.message)).toBeInTheDocument();

    // Fecha concreta vs. «Automática» (cumpleaños sin fecha)
    expect(screen.getByText('25 de diciembre')).toBeInTheDocument();
    expect(screen.getByText('Automática')).toBeInTheDocument();

    // Vista previa de la tarjeta SVG pública
    const preview = screen.getByAltText('Tarjeta de Navidad') as HTMLImageElement;
    expect(preview).toHaveAttribute(
      'src',
      publicApiUrl('/api/v1/greetings/card/navidad.svg'),
    );

    // GET con Bearer del token
    expect(fetchMock).toHaveBeenCalledWith(apiUrl(ENDPOINTS.greetings.celebrations), {
      headers: { Authorization: `Bearer ${TEST_TOKEN}` },
    });
  });

  it('el link «Compartir por WhatsApp» lleva mensaje + url de la página share codificados y abre en pestaña nueva', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse([NAVIDAD]));
    vi.stubGlobal('fetch', fetchMock);

    await renderPanel(fetchMock);

    const link = screen.getByRole('link', { name: /Compartir por WhatsApp/ }) as HTMLAnchorElement;
    const shareUrl = publicApiUrl('/api/v1/greetings/share/navidad');
    expect(link).toHaveAttribute(
      'href',
      `https://wa.me/?text=${encodeURIComponent(`${NAVIDAD.message} ${shareUrl}`)}`,
    );
    expect(link).toHaveAttribute('target', '_blank');
  });

  it('al hacer clic en la miniatura abre la tarjeta en grande y se cierra con «Cerrar» o Escape', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse([NAVIDAD]));
    vi.stubGlobal('fetch', fetchMock);

    await renderPanel(fetchMock);

    await fireEvent.click(
      screen.getByRole('button', { name: 'Ver tarjeta de Navidad en grande' }),
    );

    const dialog = screen.getByRole('dialog', { name: 'Tarjeta de Navidad en grande' });
    expect(within(dialog).getByAltText('Tarjeta de Navidad en grande')).toHaveAttribute(
      'src',
      publicApiUrl('/api/v1/greetings/card/navidad.svg'),
    );

    await fireEvent.click(within(dialog).getByRole('button', { name: 'Cerrar' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    // Reabrir y cerrar con Escape
    await fireEvent.click(
      screen.getByRole('button', { name: 'Ver tarjeta de Navidad en grande' }),
    );
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    await fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('«Enviar por email» (solo festividades con fecha) hace POST al send y avisa con los contadores', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse([NAVIDAD, CUMPLEANOS]))
      .mockResolvedValueOnce(jsonResponse({ total: 5, sent: 3, skipped: 1, failed: 1 }));
    vi.stubGlobal('fetch', fetchMock);

    const toasts = collectToasts();
    await renderPanel(fetchMock);

    // El cumpleaños (sin fecha) no tiene botón de email
    const sendButtons = screen.getAllByRole('button', { name: 'Enviar por email' });
    expect(sendButtons).toHaveLength(1);

    await fireEvent.click(sendButtons[0]);

    await waitFor(() => expect(toasts).toHaveLength(1));
    expect(toasts[0].detail).toEqual({
      message: 'Envío completado: 3 enviados, 1 omitidos, 1 fallidos de 5 destinatarios',
      type: 'success',
    });

    expect(fetchMock).toHaveBeenLastCalledWith(apiUrl('/api/v1/greetings/celebrations/1/send'), {
      method: 'POST',
      headers: { Authorization: `Bearer ${TEST_TOKEN}` },
    });
  });

  it('un error del backend al enviar va al toast con tipo error', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse([NAVIDAD]))
      .mockResolvedValueOnce(jsonResponse({ detail: 'La felicitación de cumpleaños no se envía' }, false, 400));
    vi.stubGlobal('fetch', fetchMock);

    const toasts = collectToasts();
    await renderPanel(fetchMock);

    await fireEvent.click(screen.getByRole('button', { name: 'Enviar por email' }));

    await waitFor(() => expect(toasts).toHaveLength(1));
    expect(toasts[0].detail).toEqual({
      message: 'La felicitación de cumpleaños no se envía',
      type: 'error',
    });
  });

  it('el formulario «Agregar festejo» crea la festividad, recarga la lista y avisa con toast', async () => {
    const REYES = {
      id: 4,
      name: 'Reyes',
      slug: 'reyes',
      month: 1,
      day: 6,
      message: '¡Felices Reyes!',
      is_birthday: false,
      is_active: true,
    };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse([NAVIDAD, CUMPLEANOS])) // GET inicial
      .mockResolvedValueOnce(jsonResponse(REYES, true, 201)) // POST alta
      .mockResolvedValueOnce(jsonResponse([NAVIDAD, CUMPLEANOS, REYES])); // GET recarga
    vi.stubGlobal('fetch', fetchMock);

    const toasts = collectToasts();
    await renderPanel(fetchMock);

    await fireEvent.input(screen.getByLabelText('Nombre'), { target: { value: 'Reyes' } });
    await fireEvent.input(screen.getByLabelText('Día'), { target: { value: '6' } });
    await fireEvent.input(screen.getByLabelText('Mes'), { target: { value: '1' } });
    await fireEvent.input(screen.getByLabelText('Mensaje'), {
      target: { value: '¡Felices Reyes!' },
    });
    await fireEvent.click(screen.getByRole('button', { name: 'Agregar festejo' }));

    await waitFor(() => expect(toasts).toHaveLength(1));
    expect(toasts[0].detail).toEqual({
      message: 'Festejo «Reyes» agregado correctamente',
      type: 'success',
    });

    // POST con el body del contrato y luego recarga de la lista
    expect(fetchMock).toHaveBeenCalledTimes(3);
    const [postUrl, postInit] = fetchMock.mock.calls[1];
    expect(postUrl).toBe(apiUrl(ENDPOINTS.greetings.celebrations));
    expect(postInit.method).toBe('POST');
    expect(postInit.headers.Authorization).toBe(`Bearer ${TEST_TOKEN}`);
    expect(JSON.parse(postInit.body)).toEqual({
      name: 'Reyes',
      day: 6,
      month: 1,
      message: '¡Felices Reyes!',
    });

    // La lista se recargó (3er call = GET) y ya muestra el festejo nuevo
    expect(fetchMock.mock.calls[2][0]).toBe(apiUrl(ENDPOINTS.greetings.celebrations));
    expect(fetchMock.mock.calls[2][1].method).toBeUndefined();
    await screen.findByText('Reyes');

    // El formulario quedó limpio
    expect((screen.getByLabelText('Nombre') as HTMLInputElement).value).toBe('');
    expect((screen.getByLabelText('Mensaje') as HTMLInputElement).value).toBe('');
  });

  it('un error del backend al crear el festejo va al toast con tipo error', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse([NAVIDAD]))
      .mockResolvedValueOnce(jsonResponse({ detail: 'El mes debe estar entre 1 y 12' }, false, 422));
    vi.stubGlobal('fetch', fetchMock);

    const toasts = collectToasts();
    await renderPanel(fetchMock);

    await fireEvent.input(screen.getByLabelText('Nombre'), { target: { value: 'Raro' } });
    await fireEvent.input(screen.getByLabelText('Día'), { target: { value: '10' } });
    await fireEvent.input(screen.getByLabelText('Mes'), { target: { value: '13' } });
    await fireEvent.input(screen.getByLabelText('Mensaje'), { target: { value: 'x' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Agregar festejo' }));

    await waitFor(() => expect(toasts).toHaveLength(1));
    expect(toasts[0].detail).toEqual({
      message: 'El mes debe estar entre 1 y 12',
      type: 'error',
    });
    // El error no recarga la lista: solo hubo GET inicial + POST
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
