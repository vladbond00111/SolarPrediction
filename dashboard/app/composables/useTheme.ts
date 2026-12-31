// Тема: системна за замовчуванням, перемикач перекриває її (зберігається в localStorage).
export type ThemeName = 'light' | 'dark'

export interface Tokens {
  surface: string
  text: string
  text2: string
  grid: string
  axis: string
  s1: string
  s2: string
  s3: string
  s4: string
  muted: string
  serious: string
  critical: string
  wash: string
}

const TOKENS: Record<ThemeName, Tokens> = {
  light: {
    surface: '#ffffff', text: '#191919', text2: '#666666', grid: '#e7e7e7', axis: '#c2c2c2',
    s1: '#257de0', s2: '#f47230', s3: '#00b894', s4: '#b8317f', muted: '#b4b4b4',
    serious: '#f18a59', critical: '#dc3c3d', wash: 'rgba(241,138,89,0.14)',
  },
  dark: {
    surface: '#191919', text: '#efefef', text2: '#9c9c9c', grid: '#303030', axis: '#474747',
    s1: '#338ced', s2: '#e76624', s3: '#00a888', s4: '#c2378f', muted: '#5a5a5a',
    serious: '#f18a59', critical: '#dc3c3d', wash: 'rgba(241,138,89,0.18)',
  },
}

export function useTheme() {
  const theme = useState<ThemeName>('theme', () => {
    const q = new URLSearchParams(window.location.search).get('theme')
    if (q === 'light' || q === 'dark') return q
    const saved = localStorage.getItem('theme') as ThemeName | null
    if (saved === 'light' || saved === 'dark') return saved
    return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
  })
  watchEffect(() => {
    document.documentElement.dataset.theme = theme.value
  })
  const tokens = computed(() => TOKENS[theme.value])
  function toggle() {
    theme.value = theme.value === 'dark' ? 'light' : 'dark'
    localStorage.setItem('theme', theme.value)
  }
  return { theme, tokens, toggle }
}
