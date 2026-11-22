import { useThemeStore, ThemePreference, ResolvedTheme } from '@/stores/themeStore'

export function useTheme() {
  const preference = useThemeStore((s) => s.preference)
  const resolvedTheme = useThemeStore((s) => s.resolvedTheme)
  const setPreference = useThemeStore((s) => s.setPreference)

  return {
    preference,
    resolvedTheme,
    setPreference,
    isDark: resolvedTheme === 'dark',
  }
}

export type { ThemePreference, ResolvedTheme }
