import React, { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { FolderGit2, Search, Plus, ArrowRight, Upload } from 'lucide-react'
import { Button } from '@/components/ui/Button'
import { Input } from '@/components/ui/Input'
import { Card } from '@/components/ui/Card'
import { Badge } from '@/components/ui/Badge'
import { EmptyState } from '@/components/ui/EmptyState'
import { Modal } from '@/components/ui/Modal'
import { useToast } from '@/components/ui/Toast'
import { api } from '@/services/apiClient'
import { useMutation } from '@tanstack/react-query'

interface Project {
  id: string
  name: string
  description: string
  languages: string[]
  frameworks: string[]
  updatedAt: string
  status: 'active' | 'completed' | 'indexed'
}

const INITIAL_PROJECTS: Project[] = [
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

export const ProjectsPage: React.FC = () => {
  const navigate = useNavigate()
  const { addToast } = useToast()
  const [search, setSearch] = useState('')
  const [isUploadModalOpen, setIsUploadModalOpen] = useState(false)
  const [selectedFile, setSelectedFile] = useState<File | null>(null)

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

  const filteredProjects = INITIAL_PROJECTS.filter(
    (p) =>
      p.name.toLowerCase().includes(search.toLowerCase()) ||
      p.description.toLowerCase().includes(search.toLowerCase()) ||
      p.languages.some((l) => l.toLowerCase().includes(search.toLowerCase()))
  )

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8 space-y-6 animate-in fade-in duration-150">
      {/* Page Heading */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-b border-border/60 pb-6">
        <div>
          <h1 className="text-2xl font-bold font-heading text-text-primary tracking-tight">
            Repository Workspaces
          </h1>
          <p className="text-sm text-text-secondary mt-1">
            Manage and open isolated developer workspaces analyzed by DevPilot AI.
          </p>
        </div>

        <Button
          variant="primary"
          size="sm"
          onClick={() => setIsUploadModalOpen(true)}
          leftIcon={<Plus className="w-4 h-4" />}
        >
          Ingest Repository
        </Button>
      </div>

      {/* Filter / Search Bar */}
      <div className="flex items-center space-x-3">
        <div className="max-w-md w-full">
          <Input
            placeholder="Search projects by name, language, or topic..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            leftIcon={<Search className="w-4 h-4" />}
          />
        </div>
      </div>

      {/* Projects List */}
      {filteredProjects.length === 0 ? (
        <EmptyState
          icon={<FolderGit2 className="w-6 h-6" />}
          title="No projects match your filter"
          description="Try adjusting your search criteria or ingest a new repository archive."
          action={
            <Button variant="secondary" size="sm" onClick={() => setSearch('')}>
              Clear Filter
            </Button>
          }
        />
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {filteredProjects.map((proj) => (
            <Card
              key={proj.id}
              interactive
              onClick={() => navigate(`/projects/${proj.id}/workspace`)}
              className="flex flex-col justify-between group h-full"
            >
              <div className="space-y-2">
                <div className="flex items-start justify-between gap-2">
                  <div className="p-2 rounded-input bg-bg-secondary text-accent group-hover:bg-accent-subtle transition-colors">
                    <FolderGit2 className="w-4 h-4" />
                  </div>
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

                <h3 className="font-heading font-semibold text-sm text-text-primary group-hover:text-accent transition-colors pt-1">
                  {proj.name}
                </h3>
                <p className="text-xs text-text-secondary line-clamp-2 leading-relaxed">
                  {proj.description}
                </p>
              </div>

              <div className="pt-4 border-t border-border/60 mt-4 flex items-center justify-between text-xs text-text-muted">
                <div className="flex items-center gap-1.5 font-mono text-[11px]">
                  <span>{proj.languages.join('/')}</span>
                </div>
                <span className="flex items-center text-accent font-medium group-hover:translate-x-0.5 transition-transform">
                  Workspace <ArrowRight className="w-3.5 h-3.5 ml-1" />
                </span>
              </div>
            </Card>
          ))}
        </div>
      )}

      {/* Upload Modal */}
      <Modal
        isOpen={isUploadModalOpen}
        onClose={() => setIsUploadModalOpen(false)}
        title="Ingest Repository ZIP"
        description="Select a zip file to upload to the FastAPI backend for AST indexing."
      >
        <div className="space-y-4 py-2">
          <div
            className="border-2 border-dashed border-border hover:border-accent/60 rounded-card p-6 flex flex-col items-center justify-center text-center cursor-pointer bg-bg-secondary/30 transition-colors"
            onClick={() => document.getElementById('project-file-input')?.click()}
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
              id="project-file-input"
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
