import React, { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  FolderGit2,
  CheckCircle2,
  Clock,
  ArrowRight,
  Code2,
  ShieldCheck,
  Upload,
} from 'lucide-react'
import { Button } from '@/components/ui/Button'
import { Card } from '@/components/ui/Card'
import { Badge } from '@/components/ui/Badge'
import { EmptyState } from '@/components/ui/EmptyState'
import { Skeleton } from '@/components/ui/Skeleton'
import { api } from '@/services/apiClient'
import { useQuery } from '@tanstack/react-query'
import { mapRepositoriesToProjectCards } from '@/features/projects/projectFixtures'
import { IngestRepositoryModal } from '@/features/projects/IngestRepositoryModal'

export const DashboardPage: React.FC = () => {
  const navigate = useNavigate()
  const [isUploadModalOpen, setIsUploadModalOpen] = useState(false)

  // Fetch uploaded repositories persisted in backend workspace
  const {
    data: uploadedRepos,
    isLoading,
    isError,
    refetch,
  } = useQuery({
    queryKey: ['repositories'],
    queryFn: api.listRepositories,
  })

  const projects = mapRepositoriesToProjectCards(uploadedRepos)

  const recentActivities = [
    {
      id: 'act-1',
      title: 'Docker Sandbox Test Pass',
      description: 'Test runner evaluated QualityGate: PASSED (60 tests verified).',
      time: '14 mins ago',
      icon: <ShieldCheck className="w-4 h-4 text-status-success" />,
    },
    {
      id: 'act-2',
      title: 'Multi-Agent Plan Approved',
      description: 'Supervisor coordinated 4 tasks for JWT authentication addition.',
      time: '1 hour ago',
      icon: <CheckCircle2 className="w-4 h-4 text-accent" />,
    },
    {
      id: 'act-3',
      title: 'Safe Patch Applied & Snapshot Taken',
      description: 'Pre-execution snapshot stored safely in _rollback manifest.',
      time: '3 hours ago',
      icon: <Code2 className="w-4 h-4 text-status-info" />,
    },
    {
      id: 'act-4',
      title: 'AST Dependency Graph Built',
      description: 'Extracted 14 module symbols with zero circular dependency loops.',
      time: 'Yesterday',
      icon: <Clock className="w-4 h-4 text-text-muted" />,
    },
  ]

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8 space-y-8 animate-in fade-in duration-150">
      {/* 1. Welcome Header */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 border-b border-border/60 pb-6">
        <div>
          <h1 className="text-2xl sm:text-3xl font-bold font-heading text-text-primary tracking-tight">
            Good morning! What would you like to build today?
          </h1>
          <p className="text-sm text-text-secondary mt-1 max-w-2xl leading-relaxed">
            Welcome to DevPilot AI. Your autonomous engineering council is ready to inspect, plan, write, and safely test your codebase.
          </p>
        </div>

        {/* Quick Actions */}
        <div className="flex items-center space-x-3 shrink-0">
          <Button
            variant="outline"
            size="sm"
            onClick={() => navigate('/projects')}
            leftIcon={<FolderGit2 className="w-4 h-4" />}
          >
            All Projects
          </Button>
          <Button
            variant="primary"
            size="sm"
            onClick={() => setIsUploadModalOpen(true)}
            leftIcon={<Upload className="w-4 h-4" />}
          >
            Ingest Repository
          </Button>
        </div>
      </div>

      {/* 2. Main Content: Projects & Activity */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
        {/* Left 2 Cols: Recent Projects */}
        <div className="lg:col-span-2 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold text-text-primary flex items-center gap-2">
              <FolderGit2 className="w-4 h-4 text-accent" />
              Recent Projects
            </h2>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => navigate('/projects')}
              rightIcon={<ArrowRight className="w-3.5 h-3.5" />}
            >
              View all
            </Button>
          </div>

          <div className="space-y-3">
            {isLoading ? (
              <div className="space-y-3">
                {[0, 1, 2].map((idx) => (
                  <Card key={idx} className="space-y-2">
                    <Skeleton className="h-4 w-1/3 rounded" />
                    <Skeleton className="h-3 w-2/3 rounded" />
                    <Skeleton className="h-3 w-1/4 rounded" />
                  </Card>
                ))}
              </div>
            ) : isError ? (
              <EmptyState
                icon={<FolderGit2 className="w-6 h-6" />}
                title="Could not load projects"
                description="Ensure the DevPilot AI backend is running and try refreshing."
                action={
                  <Button variant="secondary" size="sm" onClick={() => refetch()}>
                    Retry
                  </Button>
                }
              />
            ) : projects.length === 0 ? (
              <EmptyState
                icon={<FolderGit2 className="w-6 h-6" />}
                title="No projects yet"
                description="Upload a ZIP archive or open a local folder to initialize your first workspace."
                action={
                  <Button
                    variant="primary"
                    size="sm"
                    onClick={() => setIsUploadModalOpen(true)}
                    leftIcon={<Upload className="w-4 h-4" />}
                  >
                    Ingest Repository
                  </Button>
                }
              />
            ) : (
              projects.slice(0, 6).map((proj) => (
                <Card
                  key={proj.id}
                  interactive
                  onClick={() => navigate(`/projects/${proj.id}/workspace`)}
                  className="group"
                >
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                    <div className="space-y-1">
                      <div className="flex items-center space-x-2">
                        <span className="font-heading font-semibold text-sm text-text-primary group-hover:text-accent transition-colors">
                          {proj.name}
                        </span>
                        <Badge
                          variant={
                            proj.status === 'active'
                              ? 'accent'
                              : proj.status === 'completed'
                              ? 'success'
                              : 'default'
                          }
                          size="sm"
                        >
                          {proj.status}
                        </Badge>
                      </div>
                      <p className="text-xs text-text-secondary line-clamp-1">
                        {proj.description}
                      </p>
                      <div className="flex items-center space-x-2 pt-1 text-[11px] text-text-muted">
                        <span>Updated {proj.updatedAt}</span>
                        <span>•</span>
                        <span>{proj.languages.join(', ')}</span>
                        <span>•</span>
                        <span>{proj.frameworks.join(', ')}</span>
                      </div>
                    </div>

                    <Button
                      variant="secondary"
                      size="sm"
                      className="shrink-0 group-hover:border-accent/40"
                      rightIcon={<ArrowRight className="w-3.5 h-3.5" />}
                    >
                      Open Workspace
                    </Button>
                  </div>
                </Card>
              ))
            )}
          </div>
        </div>

        {/* Right Col: Activity Feed */}
        <div className="space-y-4">
          <h2 className="text-lg font-semibold text-text-primary flex items-center gap-2">
            <Clock className="w-4 h-4 text-accent" />
            Autonomous Activity
          </h2>

          <Card className="divide-y divide-border/60 p-0 overflow-hidden">
            {recentActivities.map((act) => (
              <div key={act.id} className="p-4 flex items-start space-x-3 hover:bg-bg-secondary/40 transition-colors">
                <div className="mt-0.5 p-1 rounded-full bg-bg-secondary shrink-0 border border-border/80">
                  {act.icon}
                </div>
                <div className="space-y-0.5 flex-1 min-w-0">
                  <h4 className="text-xs font-semibold text-text-primary leading-tight">
                    {act.title}
                  </h4>
                  <p className="text-[11px] text-text-secondary leading-relaxed">
                    {act.description}
                  </p>
                  <span className="text-[10px] text-text-muted block pt-1 font-mono">
                    {act.time}
                  </span>
                </div>
              </div>
            ))}
          </Card>
        </div>
      </div>

      {/* Ingest Repository Modal (Upload ZIP or Open Local Folder) */}
      <IngestRepositoryModal
        isOpen={isUploadModalOpen}
        onClose={() => setIsUploadModalOpen(false)}
        title="Ingest New Repository"
        description="Upload a ZIP archive or open a local project folder to scan for AST symbols and initialize DevPilot AI."
      />
    </div>
  )
}
