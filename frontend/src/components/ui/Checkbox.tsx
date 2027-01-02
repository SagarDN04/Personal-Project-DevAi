import React from 'react'
import { Check } from 'lucide-react'
import { cn } from '@/lib/utils'

export interface CheckboxProps
  extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'type' | 'onChange'> {
  checked: boolean
  onCheckedChange?: (checked: boolean) => void
  onChange?: React.ChangeEventHandler<HTMLInputElement>
  label?: string
}

export const Checkbox = React.forwardRef<HTMLInputElement, CheckboxProps>(
  ({ className, checked, onCheckedChange, onChange, disabled, label, id, ...props }, ref) => {
    return (
      <label
        htmlFor={id}
        className={cn(
          'inline-flex items-center gap-2 select-none',
          disabled ? 'cursor-not-allowed opacity-50' : 'cursor-pointer',
          className
        )}
        onClick={(e) => e.stopPropagation()}
      >
        <span className="relative inline-flex items-center justify-center w-4 h-4 shrink-0">
          <input
            ref={ref}
            id={id}
            type="checkbox"
            checked={checked}
            disabled={disabled}
            onChange={(e) => {
              onChange?.(e)
              onCheckedChange?.(e.target.checked)
            }}
            className="peer sr-only"
            {...props}
          />
          <span
            aria-hidden="true"
            className={cn(
              'w-4 h-4 rounded-[5px] border transition-colors flex items-center justify-center',
              'peer-focus-visible:ring-2 peer-focus-visible:ring-accent peer-focus-visible:ring-offset-1 peer-focus-visible:ring-offset-bg',
              checked
                ? 'bg-accent border-accent text-white'
                : 'bg-bg-secondary border-border hover:border-accent/60 text-transparent'
            )}
          >
            <Check className="w-3 h-3 stroke-[2.75]" />
          </span>
        </span>
        {label && <span className="text-xs text-text-secondary">{label}</span>}
      </label>
    )
  }
)

Checkbox.displayName = 'Checkbox'
