import React, { useId, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  AlertCircle,
  FileArchive,
  FolderOpen,
  Upload,
  X,
} from 'lucide-react'
import { Button } from '@/components/ui/Button'
import { Input } from '@/components/ui/Input'
import { Modal } from '@/components/ui/Modal'
import { useToast } from '@/components/ui/Toast'
import {
  ingestAndIndexFolder,
  ingestAndIndexRepository,
  type IngestResult,
} from '@/features/projects/projectFixtures'
import {
  extractFilesFromWebkitFileList,
  FolderImportError,
  formatBytes,
  pickDirectoryWithFSAccess,
  supportsDirectoryPicker,
  validateFolderImportSelection,
  type FolderSelectionSummary,
} from '@/features/projects/folderImportHelpers'
import {
  saveInitialProjectSetup,
  saveLocalDirectoryHandle,
} from '@/features/projects/localDirectoryStore'

export type IngestMode = 'zip' | 'folder'

export interface IngestRepositoryModalProps {
  isOpen: boolean
  onClose: () => void
  title?: string
  description?: string
  initialMode?: IngestMode
}

export const IngestRepositoryModal: React.FC<IngestRepositoryModalProps> = ({
  isOpen,
  onClose,
  title = 'Ingest New Repository',
  description = 'Upload a ZIP archive or open a local project folder to scan AST symbols and initialize DevPilot AI.',
  initialMode = 'zip',
}) => {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { addToast } = useToast()
  const zipInputId = useId()
  const folderInputId = useId()
  const folderFallbackRef = useRef<HTMLInputElement | null>(null)

  const [mode, setMode] = useState<IngestMode>(initialMode)
  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [folderSelection, setFolderSelection] = useState<FolderSelectionSummary | null>(null)
  const [folderError, setFolderError] = useState<string | null>(null)
  const [isScanningFolder, setIsScanningFolder] = useState(false)
  const [scannedCount, setScannedCount] = useState(0)
  const [uploadProgress, setUploadProgress] = useState<number>(0)
  const [emptyTargetDirectory, setEmptyTargetDirectory] = useState('')

  const nativePickerSupported = supportsDirectoryPicker()

  const handleSuccess = ({ repository, indexedOk, indexError }: IngestResult) => {
    const effectiveCount = repository.imported_file_count ?? repository.file_count
    const isEmptyWorkspace = effectiveCount === 0 || repository.project_mode === 'empty_project'
    if (folderSelection?.directoryHandle) {
      saveLocalDirectoryHandle(repository.repository_id, folderSelection.directoryHandle)
    }
    if (isEmptyWorkspace && emptyTargetDirectory.trim()) {
      saveInitialProjectSetup(repository.repository_id, {
        requirements: '',
        selectedStack: 'auto',
        targetDirectory: emptyTargetDirectory.trim(),
      })
    }
    queryClient.invalidateQueries({ queryKey: ['repositories'] })
    addToast({
      title: isEmptyWorkspace
        ? 'Empty Project Initialized'
        : indexedOk
          ? 'Repository Ingested & AST Indexed'
          : 'Repository Imported',
      message: isEmptyWorkspace
        ? `Initialized empty workspace '${
            repository.repository_name || repository.name || 'project'
          }'. Declare your instructions in the Planning Council to start building.`
        : indexedOk
          ? `Imported ${effectiveCount} files (indexed ${
              repository.indexed_file_count ?? effectiveCount
            }${
              repository.excluded_file_count ? `, excluded ${repository.excluded_file_count}` : ''
            }) for ${repository.repository_name || repository.name || 'repository'}.`
          : `Imported ${effectiveCount} files (${indexError}).`,
      type: indexedOk ? 'success' : 'warning',
    })
    resetState()
    onClose()
    const targetUrl = isEmptyWorkspace
      ? `/projects/${repository.repository_id}/workspace?tab=planning`
      : `/projects/${repository.repository_id}/workspace`
    navigate(targetUrl)
  }

  const zipMutation = useMutation({
    mutationFn: (file: File) => ingestAndIndexRepository(file),
    onSuccess: handleSuccess,
    onError: (err: any) => {
      addToast({
        title: 'Upload Failed',
        message: err?.response?.data?.detail || 'Could not analyze repository archive.',
        type: 'error',
      })
    },
  })

  const folderMutation = useMutation({
    mutationFn: (selection: FolderSelectionSummary) =>
      ingestAndIndexFolder(
        selection.folderName,
        selection.files,
        (percent) => {
          setUploadProgress(percent)
        },
        selection.skippedIgnoredCount,
        selection.files.length === 0 && emptyTargetDirectory.trim()
          ? {
              targetDirectory: emptyTargetDirectory.trim(),
            }
          : undefined
      ),
    onSuccess: handleSuccess,
    onError: (err: any) => {
      const detail = err?.response?.data?.detail || 'Could not import the selected local folder.'
      setFolderError(detail)
      setUploadProgress(0)
      addToast({
        title: 'Folder Import Failed',
        message: detail,
        type: 'error',
      })
    },
  })

  const isBusy =
    zipMutation.isPending ||
    folderMutation.isPending ||
    isScanningFolder

  const resetState = () => {
    setSelectedFile(null)
    setFolderSelection(null)
    setFolderError(null)
    setIsScanningFolder(false)
    setScannedCount(0)
    setUploadProgress(0)
    setEmptyTargetDirectory('')
  }

  const handleClose = () => {
    if (isBusy) return
    resetState()
    onClose()
  }

  const handleChooseFolder = async () => {
    if (isBusy) return
    setFolderError(null)

    if (!nativePickerSupported) {
      folderFallbackRef.current?.click()
      return
    }

    setIsScanningFolder(true)
    setScannedCount(0)
    try {
      const result = await pickDirectoryWithFSAccess({
        onScanProgress: (count) => setScannedCount(count),
      })
      if (result.status === 'cancelled') {
        return
      }
      const validationMsg = validateFolderImportSelection(result.selection)
      if (validationMsg) {
        setFolderSelection(null)
        setFolderError(validationMsg)
        return
      }
      setFolderSelection(result.selection)
    } catch (err: any) {
      if (err instanceof FolderImportError && err.code === 'unsupported') {
        folderFallbackRef.current?.click()
        return
      }
      setFolderSelection(null)
      setFolderError(err?.message || 'Unable to access the selected folder.')
    } finally {
      setIsScanningFolder(false)
    }
  }

  const handleFallbackFolderChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    setFolderError(null)
    const fileList = e.target.files
    if (!fileList || fileList.length === 0) {
      // Fallback browsers (<input webkitdirectory>) do not expose empty folder names in FileList
      setFolderSelection({
        folderName: 'new-project',
        files: [],
        totalSizeBytes: 0,
        skippedIgnoredCount: 0,
        source: 'webkitdirectory',
      })
      e.target.value = ''
      return
    }

    try {
      const selection = extractFilesFromWebkitFileList(fileList)
      const validationMsg = validateFolderImportSelection(selection)
      if (validationMsg) {
        setFolderSelection(null)
        setFolderError(validationMsg)
        return
      }
      setFolderSelection(selection)
    } catch (err: any) {
      setFolderSelection(null)
      setFolderError(err?.message || 'Failed to read files from the selected folder.')
    } finally {
      e.target.value = ''
    }
  }

  return (
    <Modal isOpen={isOpen} onClose={handleClose} title={title} description={description}>
      <div className="space-y-4 py-1">
        {/* Option Switcher: Upload ZIP vs Open Local Folder */}
        <div
          role="tablist"
          aria-label="Repository import method"
          className="grid grid-cols-2 gap-1.5 p-1 rounded-input bg-bg-secondary border border-border/70"
        >
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'zip'}
            disabled={isBusy}
            onClick={() => {
              setMode('zip')
              setFolderError(null)
            }}
            className={
              mode === 'zip'
                ? 'flex items-center justify-center gap-1.5 py-2 px-2 rounded-[7px] text-xs font-semibold bg-surface text-text-primary border border-accent/40 shadow-subtle transition-colors'
                : 'flex items-center justify-center gap-1.5 py-2 px-2 rounded-[7px] text-xs font-medium text-text-secondary hover:text-text-primary transition-colors'
            }
          >
            <FileArchive className="w-3.5 h-3.5 text-accent shrink-0" />
            <span className="truncate">Upload ZIP</span>
          </button>

          <button
            type="button"
            role="tab"
            aria-selected={mode === 'folder'}
            disabled={isBusy}
            onClick={() => {
              setMode('folder')
            }}
            className={
              mode === 'folder'
                ? 'flex items-center justify-center gap-1.5 py-2 px-2 rounded-[7px] text-xs font-semibold bg-surface text-text-primary border border-accent/40 shadow-subtle transition-colors'
                : 'flex items-center justify-center gap-1.5 py-2 px-2 rounded-[7px] text-xs font-medium text-text-secondary hover:text-text-primary transition-colors'
            }
          >
            <FolderOpen className="w-3.5 h-3.5 text-accent shrink-0" />
            <span className="truncate">Open Local Folder</span>
          </button>
        </div>

        {/* Option A: ZIP Upload */}
        {mode === 'zip' && (
          <>
            <div
              className="border-2 border-dashed border-border hover:border-accent/60 rounded-card p-6 flex flex-col items-center justify-center text-center cursor-pointer bg-bg-secondary/30 transition-colors"
              onClick={() => document.getElementById(zipInputId)?.click()}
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
                id={zipInputId}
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
                onClick={handleClose}
                disabled={zipMutation.isPending}
              >
                Cancel
              </Button>
              <Button
                variant="primary"
                size="sm"
                disabled={!selectedFile || zipMutation.isPending}
                isLoading={zipMutation.isPending}
                onClick={() => {
                  if (selectedFile) zipMutation.mutate(selectedFile)
                }}
              >
                Analyze & Open
              </Button>
            </div>
          </>
        )}

        {/* Option B: Open Local Folder */}
        {mode === 'folder' && (
          <>
            <input
              ref={folderFallbackRef}
              id={folderInputId}
              type="file"
              multiple
              {...({ webkitdirectory: '', directory: '' } as React.InputHTMLAttributes<HTMLInputElement>)}
              className="hidden"
              onChange={handleFallbackFolderChange}
            />

            <div
              className="border-2 border-dashed border-border hover:border-accent/60 rounded-card p-6 flex flex-col items-center justify-center text-center cursor-pointer bg-bg-secondary/30 transition-colors"
              onClick={handleChooseFolder}
            >
              <FolderOpen className="w-8 h-8 text-accent mb-2" />
              {isScanningFolder ? (
                <>
                  <span className="text-xs font-semibold text-text-primary">
                    Scanning local folder…
                  </span>
                  <span className="text-[11px] text-text-muted mt-1">
                    {scannedCount} project files collected (skipping node_modules, .git, venv)
                  </span>
                </>
              ) : folderSelection ? (
                <>
                  <span className="text-xs font-semibold text-text-primary">
                    {folderSelection.folderName}
                  </span>
                  <span className="text-[11px] text-text-secondary mt-1">
                    {folderSelection.files.length === 0
                      ? 'Empty folder (0 files) • Ready to initialize workspace'
                      : `${folderSelection.files.length} ${
                          folderSelection.files.length === 1 ? 'file' : 'files'
                        } • ${formatBytes(folderSelection.totalSizeBytes)}`}
                    {folderSelection.skippedIgnoredCount > 0
                      ? ` • ${folderSelection.skippedIgnoredCount} ignored entries skipped`
                      : ''}
                  </span>
                  <span className="text-[11px] text-accent mt-1.5">
                    Click to choose a different folder
                  </span>
                </>
              ) : (
                <>
                  <span className="text-xs font-semibold text-text-primary">
                    Choose local project folder
                  </span>
                  <span className="text-[11px] text-text-muted mt-1">
                    {nativePickerSupported
                      ? 'Uses browser File System Access (skips node_modules, .git, .venv; max 50 MB)'
                      : 'Uses folder upload selector (skips node_modules, .git, .venv; max 50 MB)'}
                  </span>
                </>
              )}
            </div>

            {folderSelection && !folderMutation.isPending && (
              <div className="space-y-2 rounded-input border border-border bg-bg-secondary/50 px-3 py-2.5 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <div className="min-w-0">
                    <p className="font-medium text-text-primary truncate">
                      {folderSelection.files.length === 0
                        ? `Ready to initialize empty workspace: ${folderSelection.folderName}`
                        : `Ready to import: ${folderSelection.folderName}`}
                    </p>
                    <p className="text-[11px] text-text-muted">
                      {folderSelection.files.length === 0
                        ? 'Opens Planning Council so you can generate code from instructions'
                        : 'Relative paths preserved • Max 5,000 files / 50 MB'}
                    </p>
                  </div>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      setFolderSelection(null)
                      setFolderError(null)
                    }}
                    leftIcon={<X className="w-3.5 h-3.5" />}
                  >
                    Clear
                  </Button>
                </div>

                {folderSelection.files.length === 0 && (
                  <div className="space-y-2.5 pt-2 border-t border-border/60">
                    {folderSelection.source === 'webkitdirectory' && (
                      <Input
                        label="Folder Workspace Name"
                        value={folderSelection.folderName}
                        onChange={(e) =>
                          setFolderSelection({
                            ...folderSelection,
                            folderName: e.target.value,
                          })
                        }
                        placeholder="my-local-folder"
                        className="h-8 text-xs"
                      />
                    )}

                    <Input
                      label="Local Destination Path (optional)"
                      value={emptyTargetDirectory}
                      onChange={(e) => setEmptyTargetDirectory(e.target.value)}
                      placeholder="Exact local folder path on host (if different)"
                      className="h-8 text-xs"
                    />
                  </div>
                )}
              </div>
            )}

            {folderMutation.isPending && (
              <div className="space-y-1.5 rounded-input border border-accent/30 bg-accent-subtle/20 p-3">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-medium text-text-primary">
                    {uploadProgress < 100
                      ? `Uploading folder files (${uploadProgress}%)…`
                      : 'Analyzing repository & building AST index…'}
                  </span>
                  <span className="font-mono text-[11px] text-text-secondary">
                    {uploadProgress}%
                  </span>
                </div>
                <div className="w-full h-1.5 rounded-full bg-bg-secondary overflow-hidden">
                  <div
                    className="h-full bg-accent transition-all duration-150"
                    style={{ width: `${Math.max(8, uploadProgress)}%` }}
                  />
                </div>
              </div>
            )}

            {folderError && (
              <div
                role="alert"
                className="rounded-input border border-status-error/40 bg-status-error/10 p-3 flex items-start gap-2 text-xs text-status-error"
              >
                <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                <span>{folderError}</span>
              </div>
            )}

            <div className="flex items-center justify-end space-x-2.5 pt-2">
              <Button
                variant="outline"
                size="sm"
                onClick={handleClose}
                disabled={isBusy}
              >
                Cancel
              </Button>
              <Button
                variant="primary"
                size="sm"
                disabled={
                  !folderSelection ||
                  Boolean(validateFolderImportSelection(folderSelection)) ||
                  isBusy
                }
                isLoading={folderMutation.isPending}
                onClick={() => {
                  if (folderSelection) folderMutation.mutate(folderSelection)
                }}
              >
                {folderSelection?.files.length === 0 ? 'Initialize & Open' : 'Import & Open'}
              </Button>
            </div>
          </>
        )}
      </div>
    </Modal>
  )
}
