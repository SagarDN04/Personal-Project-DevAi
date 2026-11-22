import React from 'react'
import { cn } from '@/lib/utils'

export interface SkeletonProps extends React.HTMLAttributes<HTMLDivElement> {
  variant?: 'rectangular' | 'circular' | 'text'
}

export const Skeleton: React.FC<SkeletonProps> = ({
  className,
  variant = 'rectangular',
  ...props
}) => {
  return (
    <div
      className={cn(
        'animate-pulse bg-border/60',
        variant === 'rectangular' && 'rounded-card',
        variant === 'circular' && 'rounded-full',
        variant === 'text' && 'rounded h-3.5 w-full',
        className
      )}
      {...props}
    />
  )
}
