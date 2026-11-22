import React from 'react'
import { useTheme } from '@/hooks/useTheme'
import { ThemeSwitcher } from '@/components/ui/ThemeSwitcher'
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from '@/components/ui/Card'
import { Badge } from '@/components/ui/Badge'
import { useQuery } from '@tanstack/react-query'
import { api } from '@/services/apiClient'
import { Shield, Server } from 'lucide-react'

export const SettingsPage: React.FC = () => {
  const { preference, resolvedTheme } = useTheme()

  const { data: health } = useQuery({
    queryKey: ['system-health'],
    queryFn: api.getHealth,
  })

  return (
    <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8 py-8 space-y-8 animate-in fade-in duration-150">
      {/* Heading */}
      <div className="border-b border-border/60 pb-6">
        <h1 className="text-2xl font-bold font-heading text-text-primary tracking-tight">
          Application Settings
        </h1>
        <p className="text-sm text-text-secondary mt-1">
          Configure appearance, visual identity, and inspect backend AI service integration.
        </p>
      </div>

      {/* Theme Preference Section */}
      <Card>
        <CardHeader>
          <CardTitle>Appearance & Theme</CardTitle>
          <CardDescription>
            DevPilot AI visual identity is Soft Charcoal + Muted Terracotta. Choose your preferred appearance.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 p-4 rounded-input bg-bg-secondary border border-border/70">
            <div>
              <h4 className="text-xs font-semibold text-text-primary">Theme Mode</h4>
              <p className="text-[11px] text-text-secondary mt-0.5">
                Current preference: <span className="font-mono text-accent font-semibold">{preference}</span> (Active: {resolvedTheme})
              </p>
            </div>
            <ThemeSwitcher showLabels />
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 pt-2 text-xs">
            <div className="p-3 rounded-card bg-surface border border-border space-y-1">
              <span className="text-text-muted text-[10px] uppercase tracking-wider block">Palette</span>
              <span className="font-medium text-text-primary">Muted Terracotta</span>
              <div className="w-5 h-5 rounded bg-accent border border-accent/20" />
            </div>
            <div className="p-3 rounded-card bg-surface border border-border space-y-1">
              <span className="text-text-muted text-[10px] uppercase tracking-wider block">Background</span>
              <span className="font-medium text-text-primary">Warm Charcoal / Off-white</span>
              <div className="w-5 h-5 rounded bg-bg border border-border" />
            </div>
            <div className="p-3 rounded-card bg-surface border border-border space-y-1">
              <span className="text-text-muted text-[10px] uppercase tracking-wider block">Typography</span>
              <span className="font-medium text-text-primary">Inter + JetBrains Mono</span>
              <span className="font-mono text-[10px] text-text-secondary">Code font</span>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Backend Integration Diagnostics Section */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Server className="w-4 h-4 text-accent" />
            Backend & Multi-Agent Diagnostics
          </CardTitle>
          <CardDescription>
            Real-time status of FastAPI service endpoints and Groq LLM configuration.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
            <div className="p-3.5 rounded-card bg-bg-secondary border border-border/70 space-y-1">
              <span className="text-text-muted text-[10px] uppercase tracking-wider block">API Service</span>
              <div className="flex items-center space-x-2">
                <span className="font-semibold text-text-primary">
                  {health?.app || 'DevPilot AI Backend'}
                </span>
                <Badge variant={health ? 'success' : 'default'} size="sm">
                  {health ? 'Online' : 'Connecting...'}
                </Badge>
              </div>
              <span className="text-[11px] text-text-secondary block font-mono">
                Version: {health?.version || '0.1.0'}
              </span>
            </div>

            <div className="p-3.5 rounded-card bg-bg-secondary border border-border/70 space-y-1">
              <span className="text-text-muted text-[10px] uppercase tracking-wider block">Groq AI Engine</span>
              <div className="flex items-center space-x-2">
                <span className="font-semibold text-text-primary">
                  {health?.groq_model || 'openai/gpt-oss-120b'}
                </span>
                <Badge variant={health?.groq_configured ? 'accent' : 'warning'} size="sm">
                  {health?.groq_configured ? 'Configured' : 'Standby'}
                </Badge>
              </div>
              <span className="text-[11px] text-text-secondary block">
                {health?.groq_configured
                  ? 'Key authenticated; live chat active.'
                  : 'Placeholder key; mock responses enabled.'}
              </span>
            </div>
          </div>

          <div className="p-3 rounded-card bg-surface-elevated border border-border/60 text-xs text-text-secondary space-y-1">
            <div className="flex items-center gap-1.5 font-medium text-text-primary">
              <Shield className="w-3.5 h-3.5 text-status-success" />
              Security Architecture
            </div>
            <p className="text-[11px] leading-relaxed">
              Docker sandbox isolation, path traversal checks, non-root execution, and rollback snapshotting are active.
            </p>
          </div>
        </CardContent>
      </Card>
    </div>
  )
}
