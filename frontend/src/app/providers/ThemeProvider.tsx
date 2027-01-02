import React, { useEffect } from 'react'
import { useThemeStore } from '@/stores/themeStore'

interface ThemeProviderProps {
  children: React.ReactNode
}

export const ThemeProvider: React.FC<ThemeProviderProps> = ({ children }) => {
  const { preference, resolvedTheme, setResolvedTheme } = useThemeStore()

  useEffect(() => {
    const mediaQuery = window.matchMedia('(prefers-color-scheme: dark)')

    const updateResolvedTheme = () => {
      if (preference === 'system') {
        const isDark = mediaQuery.matches
        setResolvedTheme(isDark ? 'dark' : 'light')
      } else {
        setResolvedTheme(preference)
      }
    }

    // Initial update
    updateResolvedTheme()

    // Listen for OS theme preference changes
    const handler = () => {
      if (useThemeStore.getState().preference === 'system') {
        updateResolvedTheme()
      }
    }

    mediaQuery.addEventListener('change', handler)
    return () => mediaQuery.removeEventListener('change', handler)
  }, [preference, setResolvedTheme])

  useEffect(() => {
    const root = document.documentElement
    if (resolvedTheme === 'dark') {
      root.classList.add('dark')
    } else {
      root.classList.remove('dark')
    }
    root.style.colorScheme = resolvedTheme
    root.dataset.theme = resolvedTheme
  }, [resolvedTheme])

  return <>{children}</>
}
