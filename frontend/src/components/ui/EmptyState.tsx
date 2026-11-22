import React from 'react'
import { cn } from '@/lib/utils'

export interface EmptyStateProps {
  icon?: React.ReactNode
  title: string
  description?: string
  action?: React.ReactNode
  className?: string
}

export const EmptyState: React.FC<EmptyStateProps> = ({
  icon,
  title,
  description,
  action,
  className,
}) => {
  return (
    <div
      className={cn(
        'flex flex-col items-center justify-center p-8 text-center rounded-card border border-dashed border-border/80 bg-surface/50',
        className
      )}
    >
      {icon && (
        <div className="w-12 h-12 rounded-full bg-bg-secondary text-text-secondary flex items-center justify-center mb-3.5 border border-border/60">
          {icon}
        </div>
      )}
      <h3 className="text-sm font-semibold text-text-primary tracking-tight">{title}</h3>
      {description && (
        <p className="text-xs text-text-secondary max-w-sm mt-1.5 leading-relaxed">
          {description}
        </p>
      )}
      {action && <div className="mt-4">{action}</div>}
    </div>
  )
}
