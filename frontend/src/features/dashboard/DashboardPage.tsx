import React, { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  FolderGit2,
  Plus,
  Bot,
  CheckCircle2,
  Clock,
  ArrowRight,
  Upload,
  Code2,
  ShieldCheck,
  Sparkles,
} from 'lucide-react'
import { Button } from '@/components/ui/Button'
import { Card } from '@/components/ui/Card'
import { Badge } from '@/components/ui/Badge'
import { Modal } from '@/components/ui/Modal'
import { useToast } from '@/components/ui/Toast'
import { api } from '@/services/apiClient'
import { useQuery, useMutation } from '@tanstack/react-query'

interface DemonstrationProject {
  id: string
  name: string
  description: string
  languages: string[]
  frameworks: string[]
  updatedAt: string
  status: 'active' | 'completed' | 'indexed'
}

// Initial demonstration projects (isolated demo fixtures)
const DEMO_PROJECTS: DemonstrationProject[] = [
  {
    id: 'demo-auth-service',
    name: 'micro-auth-service',
    description: 'FastAPI authentication & token lifecycle service with JWT and Redis blacklist.',
    languages: ['Python'],
    frameworks: ['FastAPI', 'Pytest'],
    updatedAt: '12 mins ago',
    status: 'active',
  },
  {
    id: 'demo-ecommerce-api',
    name: 'ecommerce-cart-engine',
    description: 'High-throughput inventory and shopping cart state machine with AST indexing.',
    languages: ['TypeScript', 'Python'],
    frameworks: ['Node.js', 'Express', 'Jest'],
    updatedAt: '2 hours ago',
    status: 'indexed',
  },
  {
    id: 'demo-analytics-worker',
    name: 'event-stream-analyzer',
    description: 'Batch event processor with circular dependency analysis & quality gate checks.',
    languages: ['Python'],
    frameworks: ['FastAPI', 'Pytest'],
    updatedAt: 'Yesterday',
    status: 'completed',
  },
]

export const DashboardPage: React.FC = () => {
  const navigate = useNavigate()
  const { addToast } = useToast()
  const [isUploadModalOpen, setIsUploadModalOpen] = useState(false)
  const [selectedFile, setSelectedFile] = useState<File | null>(null)

  // Fetch backend health for live verification indicator
  const { data: health } = useQuery({
    queryKey: ['system-health'],
    queryFn: api.getHealth,
  })

  // Upload mutation targeting real backend endpoint: POST /api/repository/upload
  const uploadMutation = useMutation({
    mutationFn: (file: File) => api.uploadRepository(file),
    onSuccess: (data) => {
      addToast({
        title: 'Repository Ingested & Analyzed',
        message: `Indexed ${data.file_count} files for ${data.repository_name || data.name || 'repository'}.`,
        type: 'success',
      })
      setIsUploadModalOpen(false)
      setSelectedFile(null)
      // Navigate straight to the project workspace
      navigate(`/projects/${data.repository_id}/workspace`)
    },
    onError: (err: any) => {
      addToast({
        title: 'Upload Failed',
        message: err.response?.data?.detail || 'Could not analyze repository archive.',
        type: 'error',
      })
    },
  })

  const stats = [
    {
      title: 'Total Projects',
      value: '3',
      subtext: '+1 this week',
      icon: <FolderGit2 className="w-5 h-5 text-accent" />,
      badge: 'Portfolio',
    },
    {
      title: 'Active Agents',
      value: '5',
      subtext: 'Supervisor, Analyst, Planner, Executor, Gate',
      icon: <Bot className="w-5 h-5 text-palette-sage" />,
      badge: 'Operational',
    },
    {
      title: 'Verified Tests',
      value: '150',
      subtext: 'Across all Day 1–6 suites',
      icon: <ShieldCheck className="w-5 h-5 text-status-success" />,
      badge: '100% Passing',
    },
    {
      title: 'AI Groq Model',
      value: health?.groq_model || 'gpt-oss-120b',
      subtext: health?.groq_configured ? 'API Connected' : 'Mock/Standby Mode',
      icon: <Sparkles className="w-5 h-5 text-status-warning" />,
      badge: health?.groq_configured ? 'Online' : 'Standby',
    },
  ]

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
            leftIcon={<Plus className="w-4 h-4" />}
          >
            New Project
          </Button>
        </div>
      </div>

      {/* 2. Statistics Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {stats.map((stat, idx) => (
          <Card key={idx} className="relative overflow-hidden">
            <div className="flex items-start justify-between">
              <span className="text-xs font-medium text-text-secondary">{stat.title}</span>
              <div className="p-2 rounded-input bg-bg-secondary">{stat.icon}</div>
            </div>
            <div className="mt-2.5">
              <span className="text-2xl font-bold font-heading text-text-primary tracking-tight">
                {stat.value}
              </span>
              <div className="flex items-center justify-between mt-1.5">
                <p className="text-xs text-text-muted truncate">{stat.subtext}</p>
                <Badge variant="default" size="sm">
                  {stat.badge}
                </Badge>
              </div>
            </div>
          </Card>
        ))}
      </div>

      {/* 3. Main Content: Projects & Activity */}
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
            {DEMO_PROJECTS.map((proj) => (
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
            ))}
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

      {/* Upload Repository Modal */}
      <Modal
        isOpen={isUploadModalOpen}
        onClose={() => setIsUploadModalOpen(false)}
        title="Ingest New Repository"
        description="Upload a ZIP archive to safely unpack, scan for AST symbols, and initialize DevPilot AI."
      >
        <div className="space-y-4 py-2">
          <div
            className="border-2 border-dashed border-border hover:border-accent/60 rounded-card p-6 flex flex-col items-center justify-center text-center cursor-pointer bg-bg-secondary/30 transition-colors"
            onClick={() => document.getElementById('repo-file-input')?.click()}
          >
            <Upload className="w-8 h-8 text-accent mb-2" />
            <span className="text-xs font-semibold text-text-primary">
              {selectedFile ? selectedFile.name : 'Choose repository ZIP file'}
            </span>
            <span className="text-[11px] text-text-muted mt-1">
              {selectedFile
                ? `${(selectedFile.size / (1024 * 1024)).toFixed(2)} MB`
                : 'Max upload size 50 MB (Zip Slip protected)'}
            </span>
            <input
              id="repo-file-input"
              type="file"
              accept=".zip"
              className="hidden"
              onChange={(e) => {
                if (e.target.files?.[0]) setSelectedFile(e.target.files[0])
              }}
            />
          </div>

          <div className="flex items-center justify-end space-x-2.5 pt-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => setIsUploadModalOpen(false)}
              disabled={uploadMutation.isPending}
            >
              Cancel
            </Button>
            <Button
              variant="primary"
              size="sm"
              disabled={!selectedFile || uploadMutation.isPending}
              isLoading={uploadMutation.isPending}
              onClick={() => {
                if (selectedFile) uploadMutation.mutate(selectedFile)
              }}
            >
              Analyze & Open
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}
