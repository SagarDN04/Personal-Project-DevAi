import React from 'react'
import { cn } from '@/lib/utils'

export interface TabItem {
  id: string
  label: string
  icon?: React.ReactNode
  badge?: string | number
}

export interface TabsProps {
  tabs: TabItem[]
  activeTab: string
  onChange: (tabId: string) => void
  variant?: 'underline' | 'pill'
  className?: string
}

export const Tabs: React.FC<TabsProps> = ({
  tabs,
  activeTab,
  onChange,
  variant = 'underline',
  className,
}) => {
  return (
    <div
      className={cn(
        'flex items-center space-x-1',
        variant === 'underline' && 'border-b border-border',
        variant === 'pill' && 'bg-bg-secondary p-1 rounded-card',
        className
      )}
      role="tablist"
    >
      {tabs.map((tab) => {
        const isActive = activeTab === tab.id

        if (variant === 'pill') {
          return (
            <button
              key={tab.id}
              role="tab"
              aria-selected={isActive}
              onClick={() => onChange(tab.id)}
              className={cn(
                'flex items-center space-x-2 px-3 py-1.5 text-xs font-medium rounded-input transition-all duration-theme select-none',
                isActive
                  ? 'bg-surface text-accent shadow-subtle font-semibold'
                  : 'text-text-secondary hover:text-text-primary'
              )}
            >
              {tab.icon && <span className="w-3.5 h-3.5">{tab.icon}</span>}
              <span>{tab.label}</span>
              {tab.badge !== undefined && (
                <span className="ml-1 text-[10px] px-1.5 py-0.2 rounded-full bg-bg-secondary text-text-muted">
                  {tab.badge}
                </span>
              )}
            </button>
          )
        }

        return (
          <button
            key={tab.id}
            role="tab"
            aria-selected={isActive}
            onClick={() => onChange(tab.id)}
            className={cn(
              'flex items-center space-x-2 px-3.5 py-2.5 text-xs font-medium border-b-2 -mb-px transition-colors duration-theme select-none',
              isActive
                ? 'border-accent text-accent font-semibold'
                : 'border-transparent text-text-secondary hover:text-text-primary hover:border-border'
            )}
          >
            {tab.icon && <span className="w-3.5 h-3.5">{tab.icon}</span>}
            <span>{tab.label}</span>
            {tab.badge !== undefined && (
              <span className="ml-1.5 text-[10px] px-1.5 py-0.5 rounded-full bg-accent-subtle text-accent font-medium">
                {tab.badge}
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}
