/**
 * toast.ts — helper de toasts del panel (S1 — panel-toasts).
 *
 * Despacha el CustomEvent `authcore:toast` en window; el host
 * ToastHost.svelte (montado en DashboardLayout.astro) lo escucha y
 * renderiza la pila. Usable desde componentes Svelte y desde el
 * <script> de páginas Astro.
 */
export type ToastType = 'success' | 'error' | 'info';

/** Nombre del evento de window que consume ToastHost. */
export const TOAST_EVENT = 'authcore:toast';

export function showToast(message: string, type: ToastType = 'info'): void {
  // SSR / entornos sin DOM (build de Astro, jsdom sin window): no-op.
  if (typeof window === 'undefined') return;
  window.dispatchEvent(new CustomEvent(TOAST_EVENT, { detail: { message, type } }));
}
