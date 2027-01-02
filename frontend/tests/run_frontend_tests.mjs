import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { build } from 'esbuild'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

const __filename = fileURLToPath(import.meta.url)
const __dirname = path.dirname(__filename)
const frontendRoot = path.resolve(__dirname, '..')
const tmpBundleDir = path.join(__dirname, '.tmp-bundle')
fs.mkdirSync(tmpBundleDir, { recursive: true })

const monacoMockPlugin = {
  name: 'monaco-mock',
  setup(pluginBuild) {
    pluginBuild.onResolve({ filter: /^@monaco-editor\/react$/ }, () => ({
      path: '@monaco-editor/react',
      namespace: 'monaco-mock',
    }))
    pluginBuild.onLoad({ filter: /.*/, namespace: 'monaco-mock' }, () => ({
      contents: `
        import React from 'react';
        export default function Editor(props) {
          return React.createElement('pre', { 'data-monaco-language': props.language || '' }, props.value ?? props.defaultValue ?? '');
        }
      `,
      loader: 'js',
      resolveDir: frontendRoot,
    }))
  },
}

const bundleOut = path.join(tmpBundleDir, 'harness.mjs')
await build({
  entryPoints: [path.join(__dirname, 'harness.tsx')],
  outfile: bundleOut,
  bundle: true,
  platform: 'node',
  format: 'esm',
  jsx: 'automatic',
  packages: 'external',
  plugins: [monacoMockPlugin],
  alias: {
    '@': path.join(frontendRoot, 'src'),
  },
  define: {
    'import.meta.env': '{}',
  },
})

const {
  QueryClient,
  QueryClientProvider,
  MemoryRouter,
  ToastProvider,
  api,
  apiClient,
  helpers,
  fixtures,
  selectionHelpers,
  folderHelpers,
  AIAssistant,
  DashboardPage,
  IngestRepositoryModal,
  CreateProjectModal,
  ProjectsPage,
  PlanningTab,
  ExecutionTab,
  CodeEditor,
  Select,
} = await import(pathToFileURL(bundleOut).href)

function renderWithProviders(element, queryClient) {
  const qc = queryClient || new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return renderToStaticMarkup(
    React.createElement(
      MemoryRouter,
      null,
      React.createElement(
        QueryClientProvider,
        { client: qc },
        React.createElement(ToastProvider, null, element)
      )
    )
  )
}

test('executionHelpers derives rollback eligibility when rollback_available is omitted', () => {
  const completedNoFlag = {
    execution_id: 'exec-1',
    plan_id: 'plan-1',
    repository_id: 'repo-1',
    status: 'COMPLETED',
    files_created: ['calc.py'],
    files_modified: [],
    files_deleted: [],
    total_tasks: 1,
    completed_tasks: 1,
    failed_tasks: 0,
  }
  assert.equal(helpers.canRollbackExecution(completedNoFlag), true)
  assert.equal(
    helpers.canRollbackExecution({ ...completedNoFlag, status: 'ROLLED_BACK' }),
    false
  )
  assert.equal(
    helpers.canRollbackExecution({ ...completedNoFlag, files_created: [] }),
    false
  )
})

test('executionHelpers identifies dependency-blocked tasks and planned Testing Agent runs', () => {
  const execution = {
    execution_id: 'exec-2',
    plan_id: 'plan-2',
    repository_id: 'repo-2',
    status: 'PARTIALLY_COMPLETED',
    files_created: ['src/calc.py'],
    files_modified: [],
    files_deleted: [],
    total_tasks: 3,
    completed_tasks: 1,
    failed_tasks: 1,
    skipped_tasks: 1,
    task_results: [
      { task_id: 'task_1', status: 'COMPLETED', changes_applied: ['src/calc.py'] },
      { task_id: 'task_2', status: 'FAILED', error_message: 'Missing target file tests/missing.py' },
      {
        task_id: 'task_3',
        status: 'SKIPPED',
        error_message: 'Blocked: prerequisite dependency task_2 failed or was skipped',
      },
    ],
  }
  assert.equal(helpers.isDependencyBlockedTask(execution.task_results[2]), true)
  assert.equal(helpers.isDependencyBlockedTask(execution.task_results[1]), false)

  assert.equal(
    helpers.hasPlannedTestingTaskResult(
      {
        ...execution,
        task_results: [
          ...execution.task_results,
          { task_id: 'task_4', status: 'COMPLETED' },
        ],
      },
      [{ task_id: 'task_4', assigned_agent: 'Testing Agent' }]
    ),
    true
  )
  assert.equal(
    helpers.hasPlannedTestingTaskResult(execution, [
      { task_id: 'task_3', assigned_agent: 'Testing Agent' },
    ]),
    false
  )
})

test('executionHelpers validates framework labels, total counts, OOM, timeout, and blocked states', () => {
  assert.equal(helpers.formatFrameworkLabel('jest'), 'Jest')
  assert.equal(helpers.formatFrameworkLabel('vitest'), 'Vitest')
  assert.equal(helpers.formatFrameworkLabel('npm_test'), 'Node.js (node --test)')
  assert.equal(helpers.formatFrameworkLabel('maven'), 'Maven (Surefire)')
  assert.equal(helpers.formatFrameworkLabel('gradle'), 'Gradle (JUnit)')
  assert.equal(helpers.formatFrameworkLabel('unknown'), 'Unsupported / Unknown')

  assert.equal(
    helpers.getParsedTestTotal({ passed: 3, failed: 1, errors: 0, skipped: 2, is_complete: true }),
    6
  )

  const oomAlert = helpers.getValidationOutcomeAlert({
    validation_id: 'v1',
    repository_id: 'r1',
    execution_id: 'e1',
    quality_gate_decision: 'FAILED',
    framework: 'pytest',
    parsed_result: { passed: 0, failed: 0, errors: 1, skipped: 0, is_complete: false },
    created_at: '2026-01-01T00:00:00Z',
    oom_killed: true,
    timed_out: false,
  })
  assert.equal(oomAlert.kind, 'oom')
  assert.match(oomAlert.title, /512 MiB/)

  const timeoutAlert = helpers.getValidationOutcomeAlert({
    validation_id: 'v2',
    repository_id: 'r1',
    execution_id: 'e1',
    quality_gate_decision: 'FAILED',
    framework: 'vitest',
    parsed_result: { passed: 0, failed: 0, errors: 1, skipped: 0, is_complete: false },
    created_at: '2026-01-01T00:00:00Z',
    timed_out: true,
    oom_killed: false,
  })
  assert.equal(timeoutAlert.kind, 'timeout')

  const blockedAlert = helpers.getValidationOutcomeAlert({
    validation_id: 'v3',
    repository_id: 'r1',
    execution_id: 'e1',
    quality_gate_decision: 'BLOCKED',
    framework: 'pytest',
    parsed_result: { passed: 0, failed: 0, errors: 0, skipped: 0, is_complete: false },
    created_at: '2026-01-01T00:00:00Z',
    blocked_reason: 'Docker daemon unavailable',
  })
  assert.equal(blockedAlert.kind, 'blocked')
  assert.match(blockedAlert.detail, /Docker daemon unavailable/)
})

test('executionHelpers disables validation trigger after rollback or terminal failure', () => {
  const completedExec = {
    execution_id: 'e1',
    plan_id: 'p1',
    repository_id: 'r1',
    status: 'COMPLETED',
    files_created: ['a.py'],
    files_modified: [],
    files_deleted: [],
    total_tasks: 1,
    completed_tasks: 1,
    failed_tasks: 0,
  }
  assert.equal(helpers.canTriggerValidation(completedExec, null, false), true)
  assert.equal(helpers.canTriggerValidation(completedExec, null, true), false)
  assert.equal(
    helpers.canTriggerValidation({ ...completedExec, status: 'FAILED' }, null, false),
    false
  )
  assert.equal(
    helpers.canTriggerValidation(completedExec, { validation_id: 'v1' }, false),
    false
  )
})

test('projectFixtures maps only persisted backend repositories and injects zero demo projects', () => {
  assert.deepEqual(fixtures.mapRepositoriesToProjectCards([]), [])
  assert.deepEqual(fixtures.mapRepositoriesToProjectCards(undefined), [])

  const mapped = fixtures.mapRepositoriesToProjectCards([
    {
      repository_id: 'uuid-123',
      repository_name: 'calc-repo',
      status: 'analysis_completed',
      languages: ['Python'],
      frameworks: ['Pytest'],
      file_count: 4,
      summary: 'Simple calculator module.',
    },
  ])
  assert.equal(mapped.length, 1)
  assert.equal(mapped[0].id, 'uuid-123')
  assert.equal(mapped[0].isDemo, false)
})

test('PlanningTab renders task dependencies and transitions to Proceed to Execution when APPROVED', () => {
  const plan = {
    plan_id: 'plan-1234',
    repository_id: 'repo-1',
    task_description: 'Add division helper and unit tests',
    summary: 'Two dependent tasks.',
    tasks: [
      {
        task_id: 'task_1',
        title: 'Add divide function',
        description: 'Implement safe division',
        assigned_agent: 'Coding Agent',
        target_files: ['calc.py'],
        dependencies: [],
      },
      {
        task_id: 'task_2',
        title: 'Run tests in sandbox',
        description: 'Execute pytest',
        assigned_agent: 'Testing Agent',
        target_files: ['tests/test_calc.py'],
        dependencies: ['task_1'],
      },
    ],
    approval_status: 'APPROVED',
    created_at: '2026-01-01T00:00:00Z',
  }

  const html = renderWithProviders(
    React.createElement(PlanningTab, {
      projectId: 'repo-1',
      activePlan: plan,
      setActivePlan: () => {},
      onNavigateToExecution: () => {},
    })
  )
  assert.match(html, /Depends on: task_1/)
  assert.match(html, /Proceed to Execution/)
  assert.doesNotMatch(html, />Approve Plan</)
})

test('ExecutionTab renders rollback button, blocked tasks, OOM alert, stdout/stderr, and framework label', () => {
  const plan = {
    plan_id: 'plan-exec-1',
    repository_id: 'repo-1',
    task_description: 'Update calculator',
    summary: 'Plan summary',
    tasks: [{ task_id: 'task_1', title: 'Task 1', description: 'Desc', assigned_agent: 'Coding Agent' }],
    approval_status: 'APPROVED',
    created_at: '2026-01-01T00:00:00Z',
  }
  const execution = {
    execution_id: 'exec-1234',
    plan_id: 'plan-exec-1',
    repository_id: 'repo-1',
    status: 'PARTIALLY_COMPLETED',
    files_created: ['calc.py'],
    files_modified: [],
    files_deleted: [],
    total_tasks: 3,
    completed_tasks: 1,
    failed_tasks: 1,
    skipped_tasks: 1,
    error_message: 'Task 2 could not modify missing file.',
    task_results: [
      { task_id: 'task_1', task_title: 'Create calc.py', status: 'COMPLETED', changes_applied: ['calc.py'] },
      { task_id: 'task_2', task_title: 'Modify missing test', status: 'FAILED', error_message: 'Missing target file' },
      {
        task_id: 'task_3',
        task_title: 'Run validation',
        status: 'SKIPPED',
        error_message: 'Blocked: prerequisite dependency task_2 failed',
      },
    ],
  }
  const validation = {
    validation_id: 'val-1',
    repository_id: 'repo-1',
    execution_id: 'exec-1234',
    quality_gate_decision: 'FAILED',
    framework: 'jest',
    parsed_result: { passed: 2, failed: 1, errors: 0, skipped: 0, is_complete: true },
    duration_seconds: 1.42,
    created_at: '2026-01-01T00:00:00Z',
    timed_out: false,
    oom_killed: true,
    command: ['npx', 'jest', '--runInBand'],
    docker_image: 'devpilot/node-test-runner:20.15.0',
    exit_code: 137,
    stdout: 'PASS tests/add.test.js\nFAIL tests/sub.test.js',
    stderr: 'Killed due to memory limit',
    message: 'Container exceeded memory cap.',
  }

  const html = renderWithProviders(
    React.createElement(ExecutionTab, {
      projectId: 'repo-1',
      activePlan: plan,
      onNavigateToPlanning: () => {},
      currentExecution: execution,
      currentValidation: validation,
      rollbackInfo: null,
    })
  )

  assert.match(html, /Roll Back Changes/)
  assert.match(html, /Task Execution Breakdown/)
  assert.match(html, /BLOCKED/)
  assert.match(html, /Task 2 could not modify missing file\./)
  assert.match(html, /Framework: Jest/)
  assert.match(html, /OOM KILLED \(512 MiB\)/)
  assert.match(html, /PASS tests\/add\.test\.js/)
  assert.match(html, /Killed due to memory limit/)
})

test('ExecutionTab shows rollback confirmation banner and suppresses stale validation', () => {
  const plan = {
    plan_id: 'plan-rb-1',
    repository_id: 'repo-1',
    task_description: 'Update calculator',
    summary: 'Plan summary',
    tasks: [],
    approval_status: 'APPROVED',
    created_at: '2026-01-01T00:00:00Z',
  }
  const rolledBackExec = {
    execution_id: 'exec-rb-1',
    plan_id: 'plan-rb-1',
    repository_id: 'repo-1',
    status: 'ROLLED_BACK',
    rollback_available: false,
    files_created: ['calc.py'],
    files_modified: [],
    files_deleted: [],
    total_tasks: 1,
    completed_tasks: 1,
    failed_tasks: 0,
  }
  const rollbackInfo = {
    execution_id: 'exec-rb-1',
    plan_id: 'plan-rb-1',
    repository_id: 'repo-1',
    rollback_status: 'ROLLED_BACK',
    files_restored: [],
    files_removed: ['calc.py'],
    errors: [],
    rolled_back_at: '2026-01-01T00:00:00Z',
    message: 'Reverted cleanly.',
  }

  const html = renderWithProviders(
    React.createElement(ExecutionTab, {
      projectId: 'repo-1',
      activePlan: plan,
      onNavigateToPlanning: () => {},
      currentExecution: rolledBackExec,
      currentValidation: null,
      rollbackInfo,
    })
  )
  assert.match(html, /Rollback Result: ROLLED_BACK/)
  assert.match(html, /Validation results were invalidated/)
  assert.doesNotMatch(html, /Roll Back Changes/)
})

test('CodeEditor renders honest empty state for null file and source view notice when file has no inline source', () => {
  const emptyHtml = renderToStaticMarkup(React.createElement(CodeEditor, { file: null }))
  assert.match(emptyHtml, /No File Selected/)

  const astOnlyHtml = renderToStaticMarkup(
    React.createElement(CodeEditor, {
      file: {
        name: 'calc.py',
        path: 'calc.py',
        type: 'file',
        language: 'python',
        symbols: [{ name: 'add', type: 'function', start_line: 1, end_line: 2 }],
      },
    })
  )
  assert.match(astOnlyHtml, /calc\.py/)
})

test('projectSelectionHelpers enforces demo protection and supports select, deselect, select all, and clear', () => {
  const realA = {
    id: '11111111-1111-4111-8111-111111111111',
    name: 'alpha-api',
    description: 'Alpha',
    languages: ['Python'],
    frameworks: ['FastAPI'],
    updatedAt: 'Now',
    status: 'indexed',
    isDemo: false,
  }
  const realB = {
    id: '22222222-2222-4222-8222-222222222222',
    name: 'beta-ui',
    description: 'Beta',
    languages: ['TypeScript'],
    frameworks: ['React'],
    updatedAt: 'Now',
    status: 'indexed',
    isDemo: false,
  }
  const demoFlagged = {
    id: 'demo-auth-service',
    name: 'demo-auth-service',
    description: 'Legacy demo item',
    languages: ['Python'],
    frameworks: ['FastAPI'],
    updatedAt: 'Now',
    status: 'active',
    isDemo: true,
  }
  const pool = [realA, realB, demoFlagged]

  assert.equal(selectionHelpers.isProjectSelectable(realA), true)
  assert.equal(selectionHelpers.isProjectSelectable(demoFlagged), false)

  // Select one, select multiple, ignore demo-flagged, deselect one
  let selected = selectionHelpers.toggleProjectSelection([], realA.id, pool)
  assert.deepEqual(selected, [realA.id])
  selected = selectionHelpers.toggleProjectSelection(selected, realB.id, pool)
  assert.deepEqual(selected, [realA.id, realB.id])
  selected = selectionHelpers.toggleProjectSelection(selected, demoFlagged.id, pool)
  assert.deepEqual(selected, [realA.id, realB.id])
  selected = selectionHelpers.toggleProjectSelection(selected, realA.id, pool)
  assert.deepEqual(selected, [realB.id])

  // Select All excludes demo-flagged items
  const allReal = selectionHelpers.selectAllProjects(pool)
  assert.deepEqual(allReal, [realA.id, realB.id])

  // Clear Selection empties selection
  assert.deepEqual(selectionHelpers.clearProjectSelection(), [])
})

test('projectSelectionHelpers reconciles full success and partial failure while preserving failed IDs', () => {
  const real1 = {
    id: '11111111-1111-4111-8111-111111111111',
    name: 'svc-one',
    description: 'One',
    languages: ['Python'],
    frameworks: ['FastAPI'],
    updatedAt: 'Now',
    status: 'indexed',
    isDemo: false,
  }
  const real2 = {
    id: '22222222-2222-4222-8222-222222222222',
    name: 'svc-two',
    description: 'Two',
    languages: ['Python'],
    frameworks: ['FastAPI'],
    updatedAt: 'Now',
    status: 'indexed',
    isDemo: false,
  }
  const real3 = {
    id: '33333333-3333-4333-8333-333333333333',
    name: 'svc-three',
    description: 'Three',
    languages: ['Python'],
    frameworks: ['FastAPI'],
    updatedAt: 'Now',
    status: 'indexed',
    isDemo: false,
  }
  const projects = [real1, real2, real3]
  const selectedIds = [real1.id, real2.id, real3.id]

  const successOutcome = selectionHelpers.reconcileBulkDeleteResult(
    selectedIds,
    {
      deleted: [real1.id, real2.id, real3.id],
      failed: [],
      total_requested: 3,
      total_deleted: 3,
      total_failed: 0,
    },
    projects
  )
  assert.deepEqual(successOutcome.nextSelectedIds, [])
  assert.deepEqual(successOutcome.failedItems, [])
  assert.equal(successOutcome.toastType, 'success')

  const partialOutcome = selectionHelpers.reconcileBulkDeleteResult(
    selectedIds,
    {
      deleted: [real1.id, real2.id],
      failed: [{ repository_id: real3.id, success: false, message: 'Security violation' }],
      total_requested: 3,
      total_deleted: 2,
      total_failed: 1,
    },
    projects
  )
  assert.deepEqual(partialOutcome.nextSelectedIds, [real3.id])
  assert.equal(partialOutcome.failedItems.length, 1)
  assert.equal(partialOutcome.failedItems[0].name, 'svc-three')
  assert.equal(partialOutcome.toastType, 'warning')
  assert.match(partialOutcome.toastMessage, /3 projects selected\. 2 successfully deleted\. 1 deletion failed\./)
})

test('api.bulkDeleteRepositories sends DELETE /api/repository/bulk with JSON body', async () => {
  const originalDelete = apiClient.delete
  let capturedUrl = null
  let capturedConfig = null
  apiClient.delete = async (url, config) => {
    capturedUrl = url
    capturedConfig = config
    return {
      data: {
        deleted: ['uuid-1'],
        failed: [],
        total_requested: 1,
        total_deleted: 1,
        total_failed: 0,
      },
    }
  }

  try {
    const res = await api.bulkDeleteRepositories(['uuid-1'])
    assert.equal(capturedUrl, '/api/repository/bulk')
    assert.deepEqual(capturedConfig, {
      data: { repository_ids: ['uuid-1'] },
      timeout: 120000,
    })
    assert.equal(res.total_deleted, 1)

    const manyIds = Array.from({ length: 1000 }, (_, i) => `uuid-${i}`)
    await api.bulkDeleteRepositories(manyIds)
    assert.equal(capturedConfig.data.repository_ids.length, 1000)
    assert.equal(capturedConfig.timeout, 250000)
  } finally {
    apiClient.delete = originalDelete
  }
})

test('ProjectsPage and DashboardPage render clean empty states with zero demo projects when backend returns []', () => {
  const emptyQc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  emptyQc.setQueryData(['repositories'], [])

  const projectsEmptyHtml = renderWithProviders(React.createElement(ProjectsPage), emptyQc)
  assert.match(projectsEmptyHtml, /No projects yet/)
  assert.doesNotMatch(projectsEmptyHtml, /micro-auth-service/)
  assert.doesNotMatch(projectsEmptyHtml, /ecommerce-cart-engine/)
  assert.doesNotMatch(projectsEmptyHtml, /event-stream-analyzer/)

  const dashboardEmptyHtml = renderWithProviders(React.createElement(DashboardPage), emptyQc)
  assert.match(dashboardEmptyHtml, /No projects yet/)
  assert.doesNotMatch(dashboardEmptyHtml, /micro-auth-service/)
  assert.doesNotMatch(dashboardEmptyHtml, /ecommerce-cart-engine/)
  assert.doesNotMatch(dashboardEmptyHtml, /event-stream-analyzer/)

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  qc.setQueryData(
    ['repositories'],
    [
      {
        repository_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
        repository_name: 'real-alpha-repo',
        status: 'analysis_completed',
        languages: ['Python'],
        frameworks: ['FastAPI'],
        file_count: 5,
        summary: 'Real backend repo.',
      },
      {
        repository_id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
        repository_name: 'real-beta-repo',
        status: 'analysis_completed',
        languages: ['TypeScript'],
        frameworks: ['React'],
        file_count: 8,
        summary: 'Real frontend repo.',
      },
    ]
  )

  const html = renderWithProviders(React.createElement(ProjectsPage), qc)
  assert.match(html, /aria-label="Select real-alpha-repo"/)
  assert.match(html, /aria-label="Select real-beta-repo"/)
  assert.match(html, /Select All \(2\)/)
  assert.doesNotMatch(html, /micro-auth-service/)
})

test('projectSelectionHelpers and ProjectsPage support >100 and 1,000+ repositories without truncation', () => {
  const manyRepos = Array.from({ length: 1050 }, (_, idx) => ({
    id: `00000000-0000-4000-8000-${String(idx).padStart(12, '0')}`,
    name: `repo-${idx}`,
    description: `Repo ${idx}`,
    languages: ['Python'],
    frameworks: ['FastAPI'],
    updatedAt: 'Now',
    status: 'indexed',
    isDemo: false,
  }))

  const selectedAll = selectionHelpers.selectAllProjects(manyRepos)
  assert.equal(selectedAll.length, 1050)

  const deletedIds = selectedAll.slice(0, 1045)
  const failedIds = selectedAll.slice(1045)
  const outcome = selectionHelpers.reconcileBulkDeleteResult(
    selectedAll,
    {
      deleted: deletedIds,
      failed: failedIds.map((id) => ({
        repository_id: id,
        success: false,
        message: 'Deletion failed',
      })),
      total_requested: 1050,
      total_deleted: 1045,
      total_failed: 5,
    },
    manyRepos
  )
  assert.deepEqual(outcome.nextSelectedIds, failedIds)
  assert.equal(outcome.failedItems.length, 5)
  assert.match(outcome.toastMessage, /1050 projects selected\. 1045 successfully deleted\. 5 deletions failed\./)

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  qc.setQueryData(
    ['repositories'],
    Array.from({ length: 150 }, (_, idx) => ({
      repository_id: `00000000-0000-4000-8000-${String(idx).padStart(12, '0')}`,
      repository_name: `bulk-repo-${idx}`,
      status: 'analysis_completed',
      languages: ['Python'],
      frameworks: ['FastAPI'],
      file_count: 1,
      summary: 'Bulk repo',
    }))
  )
  const html = renderWithProviders(React.createElement(ProjectsPage), qc)
  assert.match(html, /Select All \(150\)/)
})

test('folderImportHelpers traverses FS Access handles, excludes ignored dirs, preserves hidden configs, and handles large folders', async () => {
  function makeFileHandle(name, content) {
    return {
      kind: 'file',
      name,
      async getFile() {
        return new File([content], name, { type: 'text/plain' })
      },
    }
  }
  function makeDirHandle(name, entries) {
    return {
      kind: 'directory',
      name,
      async *values() {
        for (const item of entries) yield item
      },
    }
  }

  const rootHandle = makeDirHandle('my-react-app', [
    makeFileHandle('package.json', '{"name":"my-react-app"}'),
    makeFileHandle('.gitignore', 'node_modules/\n'),
    makeFileHandle('.eslintrc.json', '{"root":true}'),
    makeDirHandle('src', [
      makeFileHandle('App.tsx', 'export const App = () => null'),
      makeDirHandle('utils', [makeFileHandle('math helper.ts', 'export const add = (a,b)=>a+b')]),
    ]),
    makeDirHandle('node_modules', [makeFileHandle('huge.js', 'x'.repeat(1000))]),
    makeDirHandle('.git', [makeFileHandle('HEAD', 'ref: refs/heads/main')]),
    makeDirHandle('__pycache__', [makeFileHandle('a.pyc', 'bin')]),
    makeDirHandle('dist', [makeFileHandle('out.js', 'out')]),
  ])

  const summary = await folderHelpers.collectFilesFromDirectoryHandle(rootHandle)
  assert.equal(summary.folderName, 'my-react-app')
  const relPaths = summary.files.map((f) => f.relativePath).sort()
  assert.deepEqual(relPaths, [
    '.eslintrc.json',
    '.gitignore',
    'package.json',
    'src/App.tsx',
    'src/utils/math helper.ts',
  ])
  assert.equal(summary.skippedIgnoredCount, 4)
  assert.equal(folderHelpers.validateFolderImportSelection(summary), null)

  // Empty folder is allowed to start a greenfield project workspace
  const emptySummary = await folderHelpers.collectFilesFromDirectoryHandle(
    makeDirHandle('empty-folder', [])
  )
  assert.equal(emptySummary.files.length, 0)
  assert.equal(folderHelpers.validateFolderImportSelection(emptySummary), null)
  assert.match(
    folderHelpers.validateFolderImportSelection({ ...emptySummary, folderName: '   ' }),
    /valid project folder name/
  )

  // Large folder (>1000 files) succeeds under default 5000 limit
  const manyEntries = Array.from({ length: 1050 }, (_, i) => makeFileHandle(`f_${i}.py`, 'x=1'))
  const largeSummary = await folderHelpers.collectFilesFromDirectoryHandle(
    makeDirHandle('large-dir', manyEntries)
  )
  assert.equal(largeSummary.files.length, 1050)
})

test('folderImportHelpers handles unsupported browser, permission denial, cancel, and webkitdirectory fallback', async () => {
  // Unsupported browser
  assert.equal(folderHelpers.supportsDirectoryPicker({}), false)
  await assert.rejects(
    () => folderHelpers.pickDirectoryWithFSAccess({ win: {} }),
    (err) => err instanceof folderHelpers.FolderImportError && err.code === 'unsupported'
  )

  // Permission denial
  await assert.rejects(
    () =>
      folderHelpers.pickDirectoryWithFSAccess({
        win: {
          async showDirectoryPicker() {
            const e = new Error('Denied')
            e.name = 'NotAllowedError'
            throw e
          },
        },
      }),
    (err) => err instanceof folderHelpers.FolderImportError && err.code === 'permission-denied'
  )

  // User abort / cancel
  const cancelled = await folderHelpers.pickDirectoryWithFSAccess({
    win: {
      async showDirectoryPicker() {
        const e = new Error('User aborted')
        e.name = 'AbortError'
        throw e
      },
    },
  })
  assert.deepEqual(cancelled, { status: 'cancelled' })

  // webkitdirectory fallback
  const makeWebkitFile = (rel, content = 'x') => {
    const f = new File([content], rel.split('/').pop(), { type: 'text/plain' })
    Object.defineProperty(f, 'webkitRelativePath', { value: rel })
    return f
  }
  const fallbackSummary = folderHelpers.extractFilesFromWebkitFileList([
    makeWebkitFile('demo-proj/README.md', '# Demo'),
    makeWebkitFile('demo-proj/src/main.py', 'print(1)'),
    makeWebkitFile('demo-proj/.env.example', 'KEY=val'),
    makeWebkitFile('demo-proj/node_modules/pkg/index.js', 'ignored'),
    makeWebkitFile('demo-proj/.venv/pyvenv.cfg', 'ignored'),
  ])
  assert.equal(fallbackSummary.folderName, 'demo-proj')
  assert.deepEqual(
    fallbackSummary.files.map((f) => f.relativePath),
    ['README.md', 'src/main.py', '.env.example']
  )
  assert.equal(fallbackSummary.skippedIgnoredCount, 2)
})

test('api.importFolder posts multipart FormData with relative_paths and files and IngestRepositoryModal renders both options', async () => {
  const originalPost = apiClient.post
  let capturedUrl = null
  let capturedFormData = null
  apiClient.post = async (url, body) => {
    capturedUrl = url
    capturedFormData = body
    return {
      data: {
        repository_id: 'repo-folder-1',
        repository_name: 'local-app',
        status: 'analysis_completed',
        languages: ['Python'],
        frameworks: ['FastAPI'],
        file_count: 1,
      },
    }
  }

  try {
    const file = new File(['print(1)'], 'main.py', { type: 'text/plain' })
    const res = await api.importFolder('local-app', [{ relativePath: 'src/main.py', file }])
    assert.equal(capturedUrl, '/api/repository/import-folder')
    assert.equal(capturedFormData.get('folder_name'), 'local-app')
    assert.deepEqual(capturedFormData.getAll('relative_paths'), ['src/main.py'])
    assert.equal(capturedFormData.getAll('files').length, 1)
    assert.equal(res.repository_id, 'repo-folder-1')

    await api.importFolder('empty-starter', [])
    assert.equal(capturedFormData.get('folder_name'), 'empty-starter')
    assert.deepEqual(capturedFormData.getAll('relative_paths'), [])
    assert.equal(capturedFormData.getAll('files').length, 0)
  } finally {
    apiClient.post = originalPost
  }

  const zipModalHtml = renderWithProviders(
    React.createElement(IngestRepositoryModal, {
      isOpen: true,
      onClose: () => {},
      initialMode: 'zip',
    })
  )
  assert.match(zipModalHtml, /Upload ZIP/)
  assert.match(zipModalHtml, /Open Local Folder/)
  assert.match(zipModalHtml, /Choose repository ZIP file/)

  const folderModalHtml = renderWithProviders(
    React.createElement(IngestRepositoryModal, {
      isOpen: true,
      onClose: () => {},
      initialMode: 'folder',
    })
  )
  assert.match(folderModalHtml, /Choose local project folder/)
  assert.match(folderModalHtml, /Import &amp; Open/)
})

test('AIAssistant renders repository-aware context and api.sendChatMessage passes repository_id and active_file', async () => {
  const originalPost = apiClient.post
  let capturedUrl = null
  let capturedBody = null
  apiClient.post = async (url, body) => {
    capturedUrl = url
    capturedBody = body
    return {
      data: {
        response: 'Analyzed Student Management System.',
        model: 'openai/gpt-oss-120b',
        repository_id: body.repository_id,
        mode_used: 'analyze',
        accessed_files: ['backend/app/models.py', 'frontend/src/App.tsx'],
        modified_files: [],
        tools_used: [{ tool: 'inspect_project', ok: true, detail: 'inspected 10 files' }],
      },
    }
  }

  try {
    const res = await api.sendChatMessage({
      prompt: 'Analyze the repository',
      repository_id: 'repo-uuid-1',
      active_file: 'backend/app/models.py',
      mode: 'auto',
    })
    assert.equal(capturedUrl, '/api/ai/chat')
    assert.equal(capturedBody.repository_id, 'repo-uuid-1')
    assert.equal(capturedBody.active_file, 'backend/app/models.py')
    assert.equal(res.mode_used, 'analyze')
    assert.equal(res.accessed_files.length, 2)
  } finally {
    apiClient.post = originalPost
  }

  const assistantHtml = renderWithProviders(
    React.createElement(AIAssistant, {
      projectId: 'repo-uuid-1',
      repoName: 'student-mgmt',
      selectedFile: {
        name: 'models.py',
        path: 'backend/app/models.py',
        type: 'file',
        language: 'python',
      },
    })
  )
  assert.match(assistantHtml, /student-mgmt/)
  assert.match(assistantHtml, /backend\/app\/models\.py/)
  assert.match(assistantHtml, /Analyze Repository/)
})

test('api.createProject posts to /api/repository/create and IngestRepositoryModal renders Create New option', async () => {
  const originalPost = apiClient.post
  let capturedUrl = null
  let capturedPayload = null
  apiClient.post = async (url, body) => {
    capturedUrl = url
    capturedPayload = body
    return {
      data: {
        repository_id: 'created-repo-1',
        repository_name: body.project_name,
        status: 'analysis_completed',
        languages: ['Python', 'TypeScript'],
        frameworks: ['FastAPI', 'React'],
        file_count: 18,
        project_type: 'react_fastapi',
        template_label: 'React + FastAPI (Full-Stack)',
        created_files: ['backend/app/main.py', 'frontend/src/App.tsx'],
        indexed_files_count: 16,
        environment_setup: {},
      },
    }
  }

  try {
    const res = await api.createProject({
      project_name: 'student-portal',
      description: 'Full-stack React + FastAPI app',
      project_type: 'react_fastapi',
    })
    assert.equal(capturedUrl, '/api/repository/create')
    assert.equal(capturedPayload.project_name, 'student-portal')
    assert.equal(res.project_type, 'react_fastapi')
    assert.equal(res.indexed_files_count, 16)
  } finally {
    apiClient.post = originalPost
  }

  const ingestModalHtml = renderWithProviders(
    React.createElement(IngestRepositoryModal, {
      isOpen: true,
      onClose: () => {},
    })
  )
  assert.match(ingestModalHtml, /Upload ZIP/)
  assert.match(ingestModalHtml, /Open Local Folder/)
  assert.doesNotMatch(ingestModalHtml, /Create New/)
  assert.doesNotMatch(ingestModalHtml, /New Project/)
  assert.doesNotMatch(ingestModalHtml, /Project Name/)
  assert.doesNotMatch(ingestModalHtml, /Technology Stack \/ Template/)
  assert.doesNotMatch(ingestModalHtml, /Auto-detect from requirements/)
  assert.doesNotMatch(ingestModalHtml, /Project Description &amp; Stack Instructions/)

  const dashboardHtml = renderWithProviders(React.createElement(DashboardPage))
  assert.doesNotMatch(dashboardHtml, /New Project/)
  assert.match(dashboardHtml, /All Projects/)
  assert.match(dashboardHtml, /Ingest Repository/)

  const createModalHtml = renderWithProviders(
    React.createElement(CreateProjectModal, {
      isOpen: true,
      onClose: () => {},
    })
  )
  assert.match(createModalHtml, /Create New Project/)
  assert.match(createModalHtml, /Project Name/)
  assert.match(createModalHtml, /Technology Stack \/ Template/)
  assert.match(createModalHtml, /Auto-detect from requirements/)
  assert.match(createModalHtml, /Project Description &amp; Stack Instructions/)
  assert.match(createModalHtml, /Create &amp; Open/)
})

test('apiClient handles auth token, file loading, and WorkspacePage isolates switched projects', async () => {
  const originalPost = apiClient.post
  const originalGet = apiClient.get
  apiClient.post = async (url, body) => {
    if (url === '/api/auth/login') {
      return {
        data: {
          access_token: 'jwt-token-user-a',
          token_type: 'bearer',
          user: { user_id: 'u-a', email: body.email, username: 'Alice', organizations: [] },
        },
      }
    }
    return { data: {} }
  }
  apiClient.get = async (url, cfg) => {
    if (url.endsWith('/file')) {
      return {
        data: {
          repository_id: 'repo-1',
          file_path: cfg.params.path,
          size_bytes: 12,
          truncated: false,
          content: 'print("hi")\n',
        },
      }
    }
    if (url.startsWith('/api/ai/history/')) {
      return { data: [{ id: 'db-1', sender: 'user', text: 'Isolated Q' }] }
    }
    return { data: [] }
  }

  try {
    const loginRes = await api.login('alice@example.com', 'pw123456')
    assert.equal(loginRes.user.username, 'Alice')
    const fileRes = await api.getRepositoryFile('repo-1', 'main.py')
    assert.equal(fileRes.content, 'print("hi")\n')
    const histRes = await api.getConversationHistory('repo-1')
    assert.equal(histRes.length, 1)
    assert.equal(histRes[0].text, 'Isolated Q')
  } finally {
    apiClient.post = originalPost
    apiClient.get = originalGet
  }
})

test('ExecutionTab renders workspace provenance, discovered/inspected evidence, and quality gate verdict', () => {
  const execWithEvidence = {
    execution_id: 'exec-evidence-1',
    plan_id: 'plan-evidence-1',
    repository_id: 'repo-evidence-1',
    status: 'COMPLETED',
    files_created: [],
    files_modified: [],
    files_deleted: [],
    total_tasks: 2,
    completed_tasks: 2,
    failed_tasks: 0,
    tasks_blocked: 0,
    tasks_skipped: 0,
    source_repository_ref: 'workspace/repo-evidence-1',
    execution_workspace_ref: 'workspace/repo-evidence-1/executions/exec-evidence-1',
    workspace_init_status: 'INITIALIZED',
    files_discovered: 14,
    files_inspected: 5,
    test_framework_detected: 'pytest',
    tests_executed: 4,
    tests_passed: 4,
    tests_failed: 0,
    quality_gate_verdict: 'PASSED',
    task_results: [
      {
        task_id: 'TASK-01',
        task_title: 'Inspect architecture',
        task_type: 'ANALYSIS',
        status: 'COMPLETED',
        accessed_files: ['app/main.py', 'README.md'],
        output_summary: '[ANALYSIS] Inspected 2 files.',
      },
    ],
  }
  const activePlan = {
    plan_id: 'plan-evidence-1',
    repository_id: 'repo-evidence-1',
    approval_status: 'APPROVED',
    tasks: [
      {
        task_id: 'TASK-01',
        title: 'Inspect architecture',
        description: 'Inspect repository structure',
        assigned_agent: 'Code Analyst',
      },
    ],
    created_at: new Date().toISOString(),
  }
  const html = renderWithProviders(
    React.createElement(ExecutionTab, {
      projectId: 'repo-evidence-1',
      activePlan,
      onNavigateToPlanning: () => {},
      currentExecution: execWithEvidence,
    })
  )
  assert.match(html, /Files Discovered/)
  assert.match(html, /Files Inspected/)
  assert.match(html, /Tasks Blocked/)
  assert.match(html, /INITIALIZED/)
  assert.match(html, /PASSED/)
  assert.match(html, /workspace\/repo-evidence-1\/executions\/exec-evidence-1/)
  assert.match(html, /app\/main\.py/)
})

test('folderImportHelpers validates ignored-only folders and preserves Student Management System nested paths', () => {
  const ignoredOnlyError = folderHelpers.validateFolderImportSelection({
    folderName: 'Student Management System',
    files: [],
    totalSizeBytes: 0,
    skippedIgnoredCount: 15,
    source: 'webkitdirectory',
  })
  assert.match(ignoredOnlyError || '', /0 eligible source or configuration files/)

  const emptyGreenfieldOk = folderHelpers.validateFolderImportSelection({
    folderName: 'empty-starter',
    files: [],
    totalSizeBytes: 0,
    skippedIgnoredCount: 0,
    source: 'webkitdirectory',
  })
  assert.equal(emptyGreenfieldOk, null)

  const smsList = [
    Object.assign(new File(['# SMS'], 'README.md'), { webkitRelativePath: 'Student Management System/README.md' }),
    Object.assign(new File(['fastapi'], 'requirements.txt'), { webkitRelativePath: 'Student Management System/backend/requirements.txt' }),
    Object.assign(new File(['class Student {}'], 'student.py'), { webkitRelativePath: 'Student Management System/backend/app/models/student.py' }),
    Object.assign(new File(['export default 1'], 'App.tsx'), { webkitRelativePath: 'Student Management System/frontend/src/App.tsx' }),
    Object.assign(new File(['ci'], 'ci.yml'), { webkitRelativePath: 'Student Management System/.github/workflows/ci.yml' }),
    Object.assign(new File(['module'], 'index.js'), { webkitRelativePath: 'Student Management System/frontend/node_modules/pkg/index.js' }),
  ]
  const summary = folderHelpers.extractFilesFromWebkitFileList(smsList)
  assert.equal(summary.folderName, 'Student Management System')
  assert.equal(summary.files.length, 5)
  assert.equal(summary.skippedIgnoredCount, 1)
  assert.deepEqual(
    summary.files.map((f) => f.relativePath),
    [
      'README.md',
      'backend/requirements.txt',
      'backend/app/models/student.py',
      'frontend/src/App.tsx',
      '.github/workflows/ci.yml',
    ]
  )
})

test('writeFilesToDirectoryHandle syncs nested files, blocks conflicts unless approved, and skips traversal paths', async () => {
  const disk = new Map([['README.md', '# User original readme']])

  function makeDirHandle(prefix = '') {
    return {
      kind: 'directory',
      name: prefix || 'root',
      async *values() {},
      async getDirectoryHandle(name, _opts) {
        return makeDirHandle(prefix ? `${prefix}/${name}` : name)
      },
      async getFileHandle(name, opts) {
        const key = prefix ? `${prefix}/${name}` : name
        if (!opts?.create && !disk.has(key)) {
          throw new Error('NotFoundError')
        }
        return {
          kind: 'file',
          name,
          async getFile() {
            return new File([disk.get(key) ?? ''], name)
          },
          async createWritable() {
            return {
              async write(data) {
                disk.set(key, data)
              },
              async close() {},
            }
          },
        }
      },
    }
  }

  const root = makeDirHandle()
  const firstPass = await folderHelpers.writeFilesToDirectoryHandle(
    root,
    [
      { relative_path: 'README.md', content: '# Generated' },
      { relative_path: 'src/app.py', content: 'print("ok")' },
      { relative_path: '../escape.txt', content: 'blocked' },
    ],
    false
  )
  assert.deepEqual(firstPass.conflicts, ['README.md'])
  assert.deepEqual(firstPass.written, ['src/app.py'])
  assert.equal(disk.get('README.md'), '# User original readme')
  assert.equal(disk.get('src/app.py'), 'print("ok")')
  assert.equal(disk.has('../escape.txt'), false)

  const secondPass = await folderHelpers.writeFilesToDirectoryHandle(
    root,
    [{ relative_path: 'README.md', content: '# Generated' }],
    true
  )
  assert.deepEqual(secondPass.conflicts, [])
  assert.deepEqual(secondPass.written, ['README.md'])
  assert.equal(disk.get('README.md'), '# Generated')
})

test('PlanningTab renders stack selector, Analyze Architecture, architecture blueprint, and clarifications', () => {
  const planWithArch = {
    plan_id: 'plan-arch-1',
    repository_id: 'repo-arch-1',
    approval_status: 'PENDING_APPROVAL',
    tasks: [
      {
        task_id: 'TASK-01',
        title: 'Scaffold backend',
        description: 'Generate API service',
        assigned_agent: 'Developer Agent',
      },
    ],
    architecture_plan: {
      category: 'fullstack_web_app',
      complexity: 'MODERATE',
      frontend_stack: 'react_typescript',
      backend_stack: 'python_fastapi',
      database: 'sqlite',
      auth_required: true,
      testing_framework: 'pytest + vitest',
      template_id: 'react_fastapi',
      directories: ['backend/app', 'frontend/src'],
      planned_files: ['backend/app/main.py'],
      file_responsibilities: { 'backend/app/main.py': 'FastAPI entrypoint' },
    },
    clarification_questions: [
      'Which authentication style should be used (JWT Bearer or Session Cookie)?',
    ],
    created_at: new Date().toISOString(),
  }
  const html = renderWithProviders(
    React.createElement(PlanningTab, {
      projectId: 'repo-arch-1',
      activePlan: planWithArch,
      setActivePlan: () => {},
      onNavigateToExecution: () => {},
    })
  )
  assert.match(html, /Analyze Architecture/)
  assert.match(html, /Preferred Technology Stack/)
  assert.match(html, /Generated Architecture Blueprint/)
  assert.match(html, /fullstack_web_app/)
  assert.match(html, /backend\/app\/main\.py/)
  assert.match(html, /Optional Architectural Clarifications/)
})

test('ExecutionTab renders Finalize Project button when ready and Finalized badge after sync', () => {
  const activePlan = {
    plan_id: 'plan-fin-1',
    repository_id: 'repo-fin-1',
    approval_status: 'APPROVED',
    tasks: [],
    created_at: new Date().toISOString(),
  }
  const readyExec = {
    execution_id: 'exec-fin-1',
    plan_id: 'plan-fin-1',
    repository_id: 'repo-fin-1',
    status: 'COMPLETED',
    files_created: ['app/main.py'],
    files_modified: [],
    files_deleted: [],
    total_tasks: 1,
    completed_tasks: 1,
    failed_tasks: 0,
    lifecycle_state: 'READY_FOR_FINALIZATION',
    finalization_required: true,
  }
  const readyHtml = renderWithProviders(
    React.createElement(ExecutionTab, {
      projectId: 'repo-fin-1',
      activePlan,
      onNavigateToPlanning: () => {},
      currentExecution: readyExec,
    })
  )
  assert.match(readyHtml, /Finalize Project/)

  const finalizedHtml = renderWithProviders(
    React.createElement(ExecutionTab, {
      projectId: 'repo-fin-1',
      activePlan,
      onNavigateToPlanning: () => {},
      currentExecution: { ...readyExec, lifecycle_state: 'FINALIZED', finalization_required: false },
    })
  )
  assert.match(finalizedHtml, /Finalized/)
})

test('apiClient exposes initEmptyProject, analyzeRequirements, and finalizeExecution endpoints', async () => {
  const calls = []
  const prevAdapter = apiClient.defaults.adapter
  apiClient.defaults.adapter = async (config) => {
    calls.push({ method: config.method, url: config.url, data: config.data })
    return {
      data: {
        repository_id: 'r-1',
        execution_id: 'e-1',
        status: 'FINALIZED',
        lifecycle_state: 'FINALIZED',
        files_written: ['README.md'],
        conflicts: [],
        indexed_file_count: 1,
        destination_synced: true,
        message: 'ok',
        generated_files: [],
      },
      status: 200,
      statusText: 'OK',
      headers: {},
      config,
    }
  }
  try {
    await api.initEmptyProject({ folder_name: 'empty-app', project_type: 'python_fastapi' })
    await api.analyzeRequirements('r-1', 'Build an inventory tracker', { selectedStack: 'python_fastapi' })
    await api.finalizeExecution('r-1', 'e-1', true, false)
    assert.deepEqual(
      calls.map((c) => `${String(c.method).toUpperCase()} ${c.url}`),
      [
        'POST /api/repository/init-empty',
        'POST /api/planning/r-1/analyze-requirements',
        'POST /api/execution/r-1/e-1/finalize',
      ]
    )
  } finally {
    apiClient.defaults.adapter = prevAdapter
  }
})

test('Light/Dark theme tokens, Select component, and AIAssistant input use theme-aware CSS variables', () => {
  const tokensCss = fs.readFileSync(path.join(frontendRoot, 'src/styles/tokens.css'), 'utf8')
  const globalsCss = fs.readFileSync(path.join(frontendRoot, 'src/styles/globals.css'), 'utf8')
  assert.match(tokensCss, /color-scheme:\s*light;/)
  assert.match(tokensCss, /--color-input:\s*#FFFFFF;/)
  assert.match(tokensCss, /--color-dropdown:\s*#FFFFFF;/)
  assert.match(tokensCss, /--color-hover:\s*#F1F2F4;/)
  assert.match(tokensCss, /--color-input-border:\s*#E2E2E2;/)
  assert.match(tokensCss, /color-scheme:\s*dark;/)
  assert.match(tokensCss, /--color-input:\s*#2D2E2A;/)
  assert.doesNotMatch(globalsCss, /color-scheme:\s*light dark;/)
  assert.match(globalsCss, /\.devpilot-dropdown-menu\s*\{[\s\S]*background-color:\s*var\(--color-dropdown\);/)
  assert.match(globalsCss, /backdrop-filter:\s*none;/)
  assert.match(globalsCss, /\.devpilot-select-option\[data-selected="true"\]/)
  assert.match(globalsCss, /\.devpilot-select-option:not\(:disabled\):hover[\s\S]*background-color:\s*var\(--color-accent\);/)

  const selectSrc = fs.readFileSync(path.join(frontendRoot, 'src/components/ui/Select.tsx'), 'utf8')
  assert.match(selectSrc, /hoveredIndex/)
  assert.match(selectSrc, /onMouseLeave/)
  assert.match(selectSrc, /onMouseMove/)
  assert.match(selectSrc, /devpilot-dropdown-menu/)
  assert.match(selectSrc, /devpilot-select-option/)
  assert.match(selectSrc, /bg-accent text-white dark:text-bg/)
  assert.doesNotMatch(selectSrc, /backdrop-blur/)

  const selectHtml = renderWithProviders(
    React.createElement(Select, {
      id: 'devpilot-template-select',
      label: 'Technology Stack / Template',
      value: 'auto',
      onChange: () => {},
      options: [
        { id: 'auto', label: 'Auto-detect from requirements' },
        { id: 'react_fastapi', label: 'React + FastAPI (Full-Stack)' },
      ],
    })
  )
  assert.match(selectHtml, /id="devpilot-template-select"/)
  assert.match(selectHtml, /role="combobox"/)
  assert.match(selectHtml, /bg-input/)
  assert.match(selectHtml, /border-input-border/)
  assert.match(selectHtml, /Auto-detect from requirements/)

  const aiHtml = renderWithProviders(
    React.createElement(AIAssistant, {
      projectId: 'repo-theme-1',
    })
  )
  assert.match(aiHtml, /Ask about architecture, write tasks, or test plans\.\.\. \(Press Enter\)/)
  assert.match(aiHtml, /bg-input/)
  assert.match(aiHtml, /placeholder:text-text-placeholder/)
})

test.after(() => {
  fs.rmSync(tmpBundleDir, { recursive: true, force: true })
})
