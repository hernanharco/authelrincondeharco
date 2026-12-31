<script lang="ts">
  /**
   * ToastHost — pila de toasts del panel (S1): isla única con client:load
   * en DashboardLayout.astro. Escucha `authcore:toast` (lib/toast.ts) y
   * apila mensajes fijos arriba a la derecha; role="alert" en error y
   * role="status" en success/info; cierre solo a los ~4 s o a mano.
   */
  import { onMount } from 'svelte';
  import { TOAST_EVENT, type ToastType } from '../../lib/toast';

  interface Toast {
    id: number;
    message: string;
    type: ToastType;
  }

  const MAX_TOASTS = 5;
  const AUTO_DISMISS_MS = 4000;

  // Bordes = vars de global.css (--success/--danger/--accent) en hex,
  // igual que los banners inline del panel (p. ej. TenantMembers).
  const TOAST_STYLES: Record<ToastType, string> = {
    success: 'border-[#10B981]/30 text-[#10B981]',
    error: 'border-[#EF4444]/30 text-[#EF4444]',
    info: 'border-[#6366F1]/30 text-[#6366F1]',
  };

  let toasts = $state<Toast[]>([]);
  let nextId = 0;
  const timers = new Map<number, ReturnType<typeof setTimeout>>();

  function clearTimer(id: number): void {
    const timer = timers.get(id);
    if (timer !== undefined) {
      clearTimeout(timer);
      timers.delete(id);
    }
  }

  function dismiss(id: number): void {
    clearTimer(id);
    toasts = toasts.filter((t) => t.id !== id);
  }

  function push(message: string, type: ToastType): void {
    const id = nextId++;
    const added = [...toasts, { id, message, type }];
    while (added.length > MAX_TOASTS) {
      const dropped = added.shift();
      if (dropped) clearTimer(dropped.id); // pila limitada: descarta el más antiguo
    }
    toasts = added;
    timers.set(id, setTimeout(() => dismiss(id), AUTO_DISMISS_MS));
  }

  function isValidDetail(detail: unknown): detail is { message: string; type: ToastType } {
    if (typeof detail !== 'object' || detail === null) return false;
    const { message, type } = detail as { message?: unknown; type?: unknown };
    return (
      typeof message === 'string' &&
      message.trim().length > 0 &&
      (type === 'success' || type === 'error' || type === 'info')
    );
  }

  onMount(() => {
    const onToast = (event: Event): void => {
      const { detail } = event as CustomEvent<unknown>;
      if (!isValidDetail(detail)) return;
      push(detail.message, detail.type);
    };

    window.addEventListener(TOAST_EVENT, onToast);
    return () => {
      window.removeEventListener(TOAST_EVENT, onToast);
      for (const id of [...timers.keys()]) clearTimer(id);
    };
  });
</script>

<div class="fixed top-4 right-4 z-[100] flex w-80 max-w-[calc(100vw-2rem)] flex-col gap-2">
  {#each toasts as toast (toast.id)}
    <div
      class="flex items-start gap-3 rounded-lg border bg-[#1E2130] px-4 py-3 shadow-xl {TOAST_STYLES[toast.type]}"
      role={toast.type === 'error' ? 'alert' : 'status'}
    >
      <p class="flex-1 text-sm text-[#F9FAFB]">{toast.message}</p>
      <button
        type="button"
        aria-label="Cerrar aviso"
        class="shrink-0 text-[#6B7280] transition-colors hover:text-[#F9FAFB]"
        onclick={() => dismiss(toast.id)}
      >
        <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
        </svg>
      </button>
    </div>
  {/each}
</div>
