// Завантаження JSON з public/data. Кеш у пам'яті, щоб не тягнути місяць повторно.
// Шлях — від app.baseURL: сайт може жити в підкаталозі (GitHub Pages: /SolarPrediction/).
const cache = new Map<string, Promise<unknown>>()
let base: string | null = null

export function loadJson<T>(path: string): Promise<T> {
  // перший виклик завжди з setup сторінки, де runtime config доступний
  base ??= useRuntimeConfig().app.baseURL
  if (!cache.has(path)) {
    const p = $fetch<T>(`${base}data/${path}`, { query: { v: Math.floor(Date.now() / 300_000) } })
    p.catch(() => cache.delete(path))
    cache.set(path, p)
  }
  return cache.get(path) as Promise<T>
}

export function useJson<T>(path: string) {
  const data = shallowRef<T | null>(null)
  const error = ref<string | null>(null)
  loadJson<T>(path)
    .then((d) => (data.value = d))
    .catch((e) => (error.value = String(e)))
  return { data, error }
}
