import React, { useCallback, useEffect, useId, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Check, ChevronDown } from 'lucide-react'
import { cn } from '@/lib/utils'
import { useThemeStore } from '@/stores/themeStore'

export interface SelectOption {
  id: string
  label: string
  disabled?: boolean
}

export interface SelectProps {
  id?: string
  label?: string
  value: string
  onChange: (value: string) => void
  options: SelectOption[]
  placeholder?: string
  disabled?: boolean
  hint?: string
  error?: string
  className?: string
  triggerClassName?: string
  size?: 'sm' | 'md'
}

interface MenuCoords {
  top: number
  left: number
  width: number
  openUpward: boolean
}

export const Select: React.FC<SelectProps> = ({
  id,
  label,
  value,
  onChange,
  options,
  placeholder = 'Select an option…',
  disabled = false,
  hint,
  error,
  className,
  triggerClassName,
  size = 'md',
}) => {
  const generatedId = useId()
  const selectId = id || (label ? label.toLowerCase().replace(/\s+/g, '-') : generatedId)
  const listboxId = `${selectId}-listbox`
  const resolvedTheme = useThemeStore((s) => s.resolvedTheme)

  const [isOpen, setIsOpen] = useState(false)
  const [hoveredIndex, setHoveredIndex] = useState<number>(-1)
  const [keyboardIndex, setKeyboardIndex] = useState<number>(-1)
  const [menuCoords, setMenuCoords] = useState<MenuCoords | null>(null)

  const containerRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)

  const selectedOption = options.find((opt) => opt.id === value)

  const updateMenuPosition = useCallback(() => {
    if (!triggerRef.current || typeof window === 'undefined') return
    const rect = triggerRef.current.getBoundingClientRect()
    const viewportHeight = window.innerHeight || 768
    const estimatedHeight = Math.min(260, options.length * 36 + 12)
    const spaceBelow = viewportHeight - rect.bottom
    const openUpward = spaceBelow < estimatedHeight && rect.top > spaceBelow
    setMenuCoords({
      top: openUpward ? rect.top - 4 : rect.bottom + 4,
      left: rect.left,
      width: rect.width,
      openUpward,
    })
  }, [options.length])

  useEffect(() => {
    if (!isOpen) {
      setHoveredIndex(-1)
      setKeyboardIndex(-1)
      return
    }
    updateMenuPosition()
    setHoveredIndex(-1)
    setKeyboardIndex(-1)

    const handleOutsideClick = (e: MouseEvent) => {
      const target = e.target as Node
      if (
        containerRef.current &&
        !containerRef.current.contains(target) &&
        (!menuRef.current || !menuRef.current.contains(target))
      ) {
        setIsOpen(false)
      }
    }

    const handleReposition = () => updateMenuPosition()

    document.addEventListener('mousedown', handleOutsideClick)
    window.addEventListener('resize', handleReposition)
    window.addEventListener('scroll', handleReposition, true)
    return () => {
      document.removeEventListener('mousedown', handleOutsideClick)
      window.removeEventListener('resize', handleReposition)
      window.removeEventListener('scroll', handleReposition, true)
    }
  }, [isOpen, updateMenuPosition])

  const commitSelection = (opt: SelectOption) => {
    if (opt.disabled) return
    onChange(opt.id)
    setIsOpen(false)
    triggerRef.current?.focus()
  }

  const moveKeyboardFocus = (direction: 1 | -1) => {
    const start =
      keyboardIndex >= 0
        ? keyboardIndex
        : Math.max(
            0,
            options.findIndex((opt) => opt.id === value)
          )
    for (let i = 1; i <= options.length; i += 1) {
      const next = (start + direction * i + options.length) % options.length
      if (!options[next]?.disabled) {
        setKeyboardIndex(next)
        return
      }
    }
  }

  const handleKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>) => {
    if (disabled) return
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      if (!isOpen) {
        setIsOpen(true)
        const selectedIdx = options.findIndex((opt) => opt.id === value && !opt.disabled)
        setKeyboardIndex(selectedIdx >= 0 ? selectedIdx : 0)
        return
      }
      moveKeyboardFocus(1)
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      if (!isOpen) {
        setIsOpen(true)
        const selectedIdx = options.findIndex((opt) => opt.id === value && !opt.disabled)
        setKeyboardIndex(selectedIdx >= 0 ? selectedIdx : Math.max(0, options.length - 1))
        return
      }
      moveKeyboardFocus(-1)
    } else if (e.key === 'Home' && isOpen) {
      e.preventDefault()
      const firstEnabled = options.findIndex((opt) => !opt.disabled)
      if (firstEnabled >= 0) setKeyboardIndex(firstEnabled)
    } else if (e.key === 'End' && isOpen) {
      e.preventDefault()
      for (let i = options.length - 1; i >= 0; i -= 1) {
        if (!options[i]?.disabled) {
          setKeyboardIndex(i)
          break
        }
      }
    } else if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      if (!isOpen) {
        setIsOpen(true)
      } else {
        const activeIdx = keyboardIndex >= 0 ? keyboardIndex : hoveredIndex
        if (activeIdx >= 0 && options[activeIdx]) {
          commitSelection(options[activeIdx])
        }
      }
    } else if (e.key === 'Escape' && isOpen) {
      e.preventDefault()
      setIsOpen(false)
    }
  }

  const menuContent =
    isOpen && menuCoords ? (
      <div
        ref={menuRef}
        id={listboxId}
        role="listbox"
        aria-labelledby={selectId}
        data-theme={resolvedTheme}
        onMouseLeave={() => setHoveredIndex(-1)}
        style={{
          position: 'fixed',
          top: menuCoords.top,
          left: menuCoords.left,
          width: menuCoords.width,
          transform: menuCoords.openUpward ? 'translateY(-100%)' : undefined,
          backgroundColor: 'var(--color-dropdown)',
          borderColor: 'var(--color-input-border)',
          colorScheme: resolvedTheme,
        }}
        className={cn(
          resolvedTheme === 'dark' && 'dark',
          'devpilot-dropdown-menu z-[9999] max-h-60 overflow-y-auto rounded-input bg-dropdown border border-input-border p-1 shadow-overlay',
          'text-text-primary transition-colors duration-75'
        )}
      >
        {options.map((opt, idx) => {
          const isSelected = opt.id === value
          const isHovered = !opt.disabled && hoveredIndex === idx
          const isKeyboardFocused = !opt.disabled && keyboardIndex === idx
          return (
            <button
              key={opt.id}
              type="button"
              role="option"
              aria-selected={isSelected}
              data-selected={isSelected ? 'true' : 'false'}
              data-hovered={isHovered ? 'true' : 'false'}
              data-keyboard-focused={isKeyboardFocused ? 'true' : 'false'}
              disabled={opt.disabled}
              onMouseEnter={() => {
                if (opt.disabled) {
                  setHoveredIndex(-1)
                } else {
                  setHoveredIndex(idx)
                  setKeyboardIndex(-1)
                }
              }}
              onMouseMove={() => {
                if (!opt.disabled && hoveredIndex !== idx) {
                  setHoveredIndex(idx)
                  setKeyboardIndex(-1)
                }
              }}
              onMouseLeave={() => {
                if (hoveredIndex === idx) setHoveredIndex(-1)
              }}
              onClick={() => commitSelection(opt)}
              className={cn(
                'devpilot-select-option w-full flex items-center justify-between gap-2 rounded-[7px] px-2.5 py-1.5 text-xs text-left transition-colors duration-75 cursor-pointer',
                isHovered || isKeyboardFocused
                  ? 'bg-accent text-white dark:text-bg font-medium'
                  : isSelected
                    ? 'bg-accent-subtle text-accent font-semibold'
                    : 'bg-dropdown text-text-primary hover:bg-accent hover:text-white dark:hover:text-bg',
                isSelected && (isHovered || isKeyboardFocused) && 'font-semibold',
                opt.disabled && 'opacity-50 cursor-not-allowed pointer-events-none'
              )}
            >
              <span className="truncate">{opt.label}</span>
              {isSelected && <Check className="w-3.5 h-3.5 shrink-0" />}
            </button>
          )
        })}
      </div>
    ) : null

  return (
    <div ref={containerRef} className={cn('w-full space-y-1', className)}>
      {label && (
        <label htmlFor={selectId} className="block text-xs font-medium text-text-secondary">
          {label}
        </label>
      )}
      <button
        ref={triggerRef}
        id={selectId}
        type="button"
        role="combobox"
        aria-expanded={isOpen}
        aria-haspopup="listbox"
        aria-controls={listboxId}
        disabled={disabled}
        onClick={() => !disabled && setIsOpen((prev) => !prev)}
        onKeyDown={handleKeyDown}
        style={{
          backgroundColor: 'var(--color-input)',
          borderColor: error ? 'var(--color-error)' : 'var(--color-input-border)',
        }}
        className={cn(
          'w-full flex items-center justify-between gap-2 rounded-input bg-input border border-input-border px-2.5 text-xs text-left transition-colors duration-theme',
          size === 'sm' ? 'h-8' : 'h-9',
          selectedOption ? 'text-text-primary' : 'text-text-placeholder',
          'hover:border-accent/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:border-accent',
          'disabled:opacity-50 disabled:bg-bg-secondary disabled:cursor-not-allowed',
          error && 'border-status-error focus-visible:ring-status-error focus-visible:border-status-error',
          triggerClassName
        )}
      >
        <span className="truncate">{selectedOption ? selectedOption.label : placeholder}</span>
        <ChevronDown
          className={cn(
            'w-3.5 h-3.5 text-text-secondary shrink-0 transition-transform duration-150',
            isOpen && 'rotate-180 text-accent'
          )}
        />
      </button>

      {isOpen && typeof document !== 'undefined' ? createPortal(menuContent, document.body) : null}

      {error && <p className="text-xs text-status-error">{error}</p>}
      {hint && !error && <p className="text-[11px] text-text-muted">{hint}</p>}
    </div>
  )
}
