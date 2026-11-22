import React from 'react'
import { useTheme, ThemePreference } from '@/hooks/useTheme'
import { Sun, Moon, Monitor } from 'lucide-react'
import { cn } from '@/lib/utils'

export interface ThemeSwitcherProps {
  className?: string
  showLabels?: boolean
}

export const ThemeSwitcher: React.FC<ThemeSwitcherProps> = ({
  className,
  showLabels = false,
}) => {
  const { preference, setPreference } = useTheme()

  const options: { id: ThemePreference; label: string; icon: React.ReactNode }[] = [
    { id: 'light', label: 'Light', icon: <Sun className="w-3.5 h-3.5" /> },
    { id: 'dark', label: 'Dark', icon: <Moon className="w-3.5 h-3.5" /> },
    { id: 'system', label: 'System', icon: <Monitor className="w-3.5 h-3.5" /> },
  ]

  return (
    <div
      className={cn(
        'inline-flex items-center bg-bg-secondary p-1 rounded-card border border-border/70',
        className
      )}
      role="radiogroup"
      aria-label="Theme preference selector"
    >
      {options.map((opt) => {
        const isSelected = preference === opt.id

        return (
          <button
            key={opt.id}
            role="radio"
            aria-checked={isSelected}
            onClick={() => setPreference(opt.id)}
            className={cn(
              'flex items-center space-x-1.5 px-2.5 py-1 text-xs font-medium rounded-input transition-all duration-theme select-none',
              isSelected
                ? 'bg-surface text-accent shadow-subtle font-semibold'
                : 'text-text-secondary hover:text-text-primary'
            )}
            title={`Switch to ${opt.label} mode`}
          >
            {opt.icon}
            {showLabels && <span>{opt.label}</span>}
          </button>
        )
      })}
    </div>
  )
}
