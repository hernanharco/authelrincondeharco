<script lang="ts">
  import { onMount } from 'svelte';
  import { apiUrl, publicApiUrl, ENDPOINTS } from '../../config/api.config';
  import { showToast } from '../../lib/toast';

  /** Festividad según el contrato de GET /api/v1/greetings/celebrations. */
  interface Celebration {
    id: number;
    name: string;
    slug: string;
    month: number | null;
    day: number | null;
    message: string;
    is_birthday: boolean;
    is_active: boolean;
  }

  interface Props {
    token: string;
  }

  let { token }: Props = $props();

  let celebrations = $state<Celebration[]>([]);
  let loading = $state(true);
  let sendingId = $state<number | null>(null);
  let creating = $state(false);
  let zoomed = $state<Celebration | null>(null);

  let form = $state({ name: '', day: '', month: '', message: '' });

  const MONTHS = [
    'enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio',
    'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre',
  ];

  function cardUrl(slug: string): string {
    return publicApiUrl(ENDPOINTS.greetings.card(slug));
  }

  /** «Automática» para el cumpleaños (sin fecha); fecha concreta en español. */
  function dateLabel(c: Celebration): string {
    if (c.is_birthday || !c.month || !c.day) return 'Automática';
    return `${c.day} de ${MONTHS[c.month - 1]}`;
  }

  function hasDate(c: Celebration): boolean {
    return Boolean(!c.is_birthday && c.month && c.day);
  }

  /** URL pública de la página share (meta OG → miniatura de WhatsApp, S8). */
  function shareUrl(slug: string): string {
    return publicApiUrl(ENDPOINTS.greetings.share(slug));
  }

  /** wa.me con mensaje + url de la página share, codificado. */
  function waHref(c: Celebration): string {
    return `https://wa.me/?text=${encodeURIComponent(`${c.message} ${shareUrl(c.slug)}`)}`;
  }

  function closeZoom(): void {
    zoomed = null;
  }

  async function load(): Promise<void> {
    loading = true;
    try {
      const res = await fetch(apiUrl(ENDPOINTS.greetings.celebrations), {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(
          typeof data.detail === 'string' ? data.detail : 'Error al cargar las festividades',
        );
      }
      celebrations = await res.json();
    } catch (e) {
      showToast(
        e instanceof TypeError
          ? 'Error de conexión con el servidor'
          : e instanceof Error
            ? e.message
            : 'Error al cargar las festividades',
        'error',
      );
    } finally {
      loading = false;
    }
  }

  async function sendEmail(c: Celebration): Promise<void> {
    sendingId = c.id;
    try {
      const res = await fetch(apiUrl(ENDPOINTS.greetings.send(c.id)), {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        showToast(
          typeof data.detail === 'string' ? data.detail : 'Error al enviar la felicitación',
          'error',
        );
        return;
      }
      const data = await res.json();
      showToast(
        `Envío completado: ${data.sent} enviados, ${data.skipped} omitidos, ${data.failed} fallidos de ${data.total} destinatarios`,
        'success',
      );
    } catch {
      showToast('Error de conexión al enviar la felicitación', 'error');
    } finally {
      sendingId = null;
    }
  }

  async function createCelebration(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (!form.name.trim() || !form.message.trim() || !form.day || !form.month) {
      showToast('Completá nombre, día, mes y mensaje', 'error');
      return;
    }
    creating = true;
    try {
      const res = await fetch(apiUrl(ENDPOINTS.greetings.celebrations), {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          name: form.name.trim(),
          month: Number(form.month),
          day: Number(form.day),
          message: form.message.trim(),
        }),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        showToast(
          typeof data.detail === 'string' ? data.detail : 'Error al agregar el festejo',
          'error',
        );
        return;
      }
      const created = await res.json().catch(() => null);
      showToast(`Festejo «${created?.name ?? form.name}» agregado correctamente`, 'success');
      form = { name: '', day: '', month: '', message: '' };
      await load();
    } catch {
      showToast('Error de conexión con el servidor', 'error');
    } finally {
      creating = false;
    }
  }

  onMount(() => {
    load();
  });
</script>

<svelte:window
  onkeydown={(e) => {
    if (e.key === 'Escape' && zoomed) closeZoom();
  }}
/>

<div class="space-y-6">
  <div class="bg-[#1E2130] border border-[#2D3148] rounded-lg p-6">
    <div class="flex items-center justify-between mb-4">
      <div>
        <h2 class="text-xl font-semibold text-[#F9FAFB]">Felicitaciones</h2>
        <p class="text-sm text-[#9CA3AF] mt-1">
          Catálogo de festividades: compartilas por WhatsApp o envialas por correo a los usuarios
          activos.
        </p>
      </div>
    </div>

    {#if loading}
      <p class="text-sm text-[#9CA3AF] py-6 text-center">Cargando festividades...</p>
    {:else}
      <div class="space-y-4">
        {#each celebrations as c (c.id)}
          <div
            class="flex flex-col sm:flex-row gap-5 border border-[#2D3148] rounded-lg p-4 bg-[#111827]/40"
            data-celebration={c.slug}
          >
            <button
              type="button"
              class="self-start cursor-zoom-in"
              onclick={() => (zoomed = c)}
              aria-label={`Ver tarjeta de ${c.name} en grande`}
            >
              <img
                src={cardUrl(c.slug)}
                alt={`Tarjeta de ${c.name}`}
                class="w-44 rounded-lg border border-[#2D3148]"
              />
            </button>
            <div class="flex-1 min-w-0">
              <div class="flex items-center gap-3 flex-wrap">
                <h3 class="text-lg font-semibold text-[#F9FAFB]">{c.name}</h3>
                <span class="text-xs px-2 py-1 rounded-full bg-[#6366F1]/10 text-[#6366F1]">
                  {dateLabel(c)}
                </span>
              </div>
              <p class="text-sm text-[#9CA3AF] mt-2 break-words">{c.message}</p>
              <div class="flex gap-3 mt-4 flex-wrap">
                <a
                  href={waHref(c)}
                  target="_blank"
                  rel="noopener noreferrer"
                  class="px-4 py-2 bg-[#10B981] text-white text-sm rounded-lg hover:bg-[#059669] transition-colors font-medium"
                >
                  Compartir por WhatsApp
                </a>
                {#if hasDate(c)}
                  <button
                    type="button"
                    onclick={() => sendEmail(c)}
                    disabled={sendingId === c.id}
                    class="px-4 py-2 bg-[#6366F1] text-white text-sm rounded-lg hover:bg-[#4F46E5] transition-colors font-medium disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    {sendingId === c.id ? 'Enviando...' : 'Enviar por email'}
                  </button>
                {/if}
              </div>
            </div>
          </div>
        {:else}
          <p class="text-sm text-[#9CA3AF] py-6 text-center">No hay festividades activas.</p>
        {/each}
      </div>
    {/if}
  </div>

  <form
    onsubmit={createCelebration}
    class="bg-[#1E2130] border border-[#2D3148] rounded-lg p-6 space-y-4"
  >
    <h2 class="text-lg font-semibold text-[#F9FAFB]">Agregar festejo</h2>
    <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
      <div>
        <label for="cel-name" class="block text-sm text-[#9CA3AF] mb-1.5">Nombre</label>
        <input
          id="cel-name"
          type="text"
          bind:value={form.name}
          maxlength={100}
          required
          disabled={creating}
          class="w-full px-3 py-2 bg-[#2D3148] border border-[#374151] rounded-lg text-[#F9FAFB] focus:outline-none focus:ring-2 focus:ring-[#6366F1]"
          placeholder="Día de la Madre"
        />
      </div>
      <div>
        <label for="cel-day" class="block text-sm text-[#9CA3AF] mb-1.5">Día</label>
        <input
          id="cel-day"
          type="number"
          bind:value={form.day}
          required
          disabled={creating}
          class="w-full px-3 py-2 bg-[#2D3148] border border-[#374151] rounded-lg text-[#F9FAFB] focus:outline-none focus:ring-2 focus:ring-[#6366F1]"
          placeholder="10"
        />
      </div>
      <div>
        <label for="cel-month" class="block text-sm text-[#9CA3AF] mb-1.5">Mes</label>
        <input
          id="cel-month"
          type="number"
          bind:value={form.month}
          required
          disabled={creating}
          class="w-full px-3 py-2 bg-[#2D3148] border border-[#374151] rounded-lg text-[#F9FAFB] focus:outline-none focus:ring-2 focus:ring-[#6366F1]"
          placeholder="5"
        />
      </div>
      <div>
        <label for="cel-message" class="block text-sm text-[#9CA3AF] mb-1.5">Mensaje</label>
        <input
          id="cel-message"
          type="text"
          bind:value={form.message}
          required
          disabled={creating}
          class="w-full px-3 py-2 bg-[#2D3148] border border-[#374151] rounded-lg text-[#F9FAFB] focus:outline-none focus:ring-2 focus:ring-[#6366F1]"
          placeholder="¡Feliz día!"
        />
      </div>
    </div>
    <button
      type="submit"
      disabled={creating}
      class="px-5 py-2 bg-[#6366F1] text-white rounded-lg hover:bg-[#4F46E5] transition-colors font-medium disabled:opacity-50 disabled:cursor-not-allowed"
    >
      {creating ? 'Agregando...' : 'Agregar festejo'}
    </button>
  </form>

  {#if zoomed}
    <div
      class="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4"
      role="dialog"
      aria-modal="true"
      aria-label={`Tarjeta de ${zoomed.name} en grande`}
      onclick={closeZoom}
    >
      <div class="relative max-w-4xl w-full" onclick={(e) => e.stopPropagation()}>
        <img
          src={cardUrl(zoomed.slug)}
          alt={`Tarjeta de ${zoomed.name} en grande`}
          class="w-full rounded-xl shadow-2xl"
        />
        <button
          type="button"
          onclick={closeZoom}
          class="mt-4 mx-auto block px-4 py-2 bg-[#2D3148] text-[#F9FAFB] rounded-lg hover:bg-[#374151] transition-colors font-medium"
        >
          Cerrar
        </button>
      </div>
    </div>
  {/if}
</div>
