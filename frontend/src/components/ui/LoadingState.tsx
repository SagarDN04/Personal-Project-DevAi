import React from 'react'
import { cn } from '@/lib/utils'

export interface LoadingStateProps {
  message?: string
  className?: string
}

export const LoadingState: React.FC<LoadingStateProps> = ({
  message = 'Loading...',
  className,
}) => {
  return (
    <div
      className={cn(
        'flex flex-col items-center justify-center py-12 px-4 space-y-3',
        className
      )}
    >
      <div className="w-7 h-7 border-2 border-accent/20 border-t-accent rounded-full animate-spin" />
      <p className="text-xs font-medium text-text-secondary animate-pulse">{message}</p>
    </div>
  )
}
