/**
 * Tests para ToastHost.svelte (S1 — panel-toasts): isla única que escucha
 * `authcore:toast` en window y apila toasts fijos arriba a la derecha.
 * success/info → role="status", error → role="alert", botón "Cerrar aviso",
 * auto-cierre a 4000 ms, pila limitada a 5 y detail malformado ignorado.
 */
import { render, screen, cleanup, fireEvent, within } from '@testing-library/svelte';
import { describe, it, expect, afterEach, vi } from 'vitest';
import { tick } from 'svelte';
import ToastHost from '../../src/components/ui/ToastHost.svelte';
import { showToast, TOAST_EVENT } from '../../src/lib/toast';

const hostNodes = () => document.querySelectorAll('[role="status"], [role="alert"]');

async function renderHost() {
  render(ToastHost);
  await tick(); // el listener se registra en onMount
}

afterEach(() => {
  cleanup(); // al destruirse limpia listener y timers
  vi.useRealTimers();
});

describe('ToastHost — render por tipo', () => {
  it('success → role="status" con su botón "Cerrar aviso"', async () => {
    await renderHost();
    showToast('Miembro añadido', 'success');
    await tick();

    const toast = screen.getByRole('status');
    expect(toast).toHaveTextContent('Miembro añadido');
    expect(within(toast).getByRole('button', { name: 'Cerrar aviso' })).toBeInTheDocument();
  });

  it('error → role="alert"', async () => {
    await renderHost();
    showToast('No se pudo guardar', 'error');
    await tick();

    expect(screen.getByRole('alert')).toHaveTextContent('No se pudo guardar');
  });

  it('apila varios toasts a la vez', async () => {
    await renderHost();
    showToast('Uno', 'success');
    showToast('Dos', 'error');
    showToast('Tres', 'info');
    await tick();

    expect(hostNodes()).toHaveLength(3);
    expect(screen.getByText('Uno')).toBeInTheDocument();
    expect(screen.getByText('Dos')).toBeInTheDocument();
  });

  it('limita la pila a 5 y descarta el más antiguo', async () => {
    await renderHost();
    for (let i = 1; i <= 6; i++) showToast(`msg ${i}`, 'info');
    await tick();

    expect(hostNodes()).toHaveLength(5);
    expect(screen.queryByText('msg 1')).not.toBeInTheDocument();
    expect(screen.getByText('msg 6')).toBeInTheDocument();
  });
});

describe('ToastHost — cierre', () => {
  it('auto-cierra a los 4000 ms (fake timers)', async () => {
    vi.useFakeTimers();
    await renderHost();
    showToast('Se cierra solo', 'info');
    await tick();

    await vi.advanceTimersByTimeAsync(3999);
    expect(screen.getByRole('status')).toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(1);
    await tick();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('se cierra al pulsar el botón', async () => {
    await renderHost();
    showToast('Cierre manual', 'success');
    await tick();

    await fireEvent.click(screen.getByRole('button', { name: 'Cerrar aviso' }));
    await tick();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
});

describe('ToastHost — entradas inválidas', () => {
  it('ignora detail malformado y luego acepta uno válido', async () => {
    await renderHost();
    window.dispatchEvent(new CustomEvent(TOAST_EVENT)); // sin detail
    window.dispatchEvent(new CustomEvent(TOAST_EVENT, { detail: null }));
    window.dispatchEvent(new CustomEvent(TOAST_EVENT, { detail: 'texto' }));
    window.dispatchEvent(new CustomEvent(TOAST_EVENT, { detail: { message: 42, type: 'success' } }));
    window.dispatchEvent(new CustomEvent(TOAST_EVENT, { detail: { message: 'sin type' } }));
    window.dispatchEvent(new CustomEvent(TOAST_EVENT, { detail: { message: 'malo', type: 'warning' } }));
    await tick();
    expect(hostNodes()).toHaveLength(0);

    showToast('Vale', 'success');
    await tick();
    expect(hostNodes()).toHaveLength(1);
  });
});
