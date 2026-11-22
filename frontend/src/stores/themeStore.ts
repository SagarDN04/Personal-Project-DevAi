import { create } from 'zustand'

export type ThemePreference = 'light' | 'dark' | 'system'
export type ResolvedTheme = 'light' | 'dark'

interface ThemeState {
  preference: ThemePreference
  resolvedTheme: ResolvedTheme
  setPreference: (preference: ThemePreference) => void
  setResolvedTheme: (theme: ResolvedTheme) => void
}

const STORAGE_KEY = 'devpilot-theme-preference'

function getInitialPreference(): ThemePreference {
  try {
    const saved = localStorage.getItem(STORAGE_KEY)
    if (saved === 'light' || saved === 'dark' || saved === 'system') {
      return saved
    }
  } catch (e) {
    // LocalStorage might be inaccessible in some environments
  }
  return 'system'
}

function resolveTheme(preference: ThemePreference): ResolvedTheme {
  if (preference === 'dark') return 'dark'
  if (preference === 'light') return 'light'
  if (typeof window !== 'undefined' && window.matchMedia) {
    return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
  }
  return 'light'
}

export const useThemeStore = create<ThemeState>((set) => ({
  preference: getInitialPreference(),
  resolvedTheme: resolveTheme(getInitialPreference()),
  setPreference: (preference: ThemePreference) => {
    try {
      localStorage.setItem(STORAGE_KEY, preference)
    } catch (e) {}
    const resolved = resolveTheme(preference)
    set({ preference, resolvedTheme: resolved })
  },
  setResolvedTheme: (resolvedTheme: ResolvedTheme) => set({ resolvedTheme }),
}))
