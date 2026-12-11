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
  ToastProvider,
  helpers,
  fixtures,
  PlanningTab,
  ExecutionTab,
  CodeEditor,
} = await import(pathToFileURL(bundleOut).href)

function renderWithProviders(element) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return renderToStaticMarkup(
    React.createElement(
      QueryClientProvider,
      { client: qc },
      React.createElement(ToastProvider, null, element)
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

test('projectFixtures maps persisted backend repositories ahead of demo projects', () => {
  const merged = fixtures.mergeUploadedAndDemoProjects([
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
  assert.equal(merged[0].id, 'uuid-123')
  assert.equal(merged[0].isDemo, false)
  assert.equal(merged.length, fixtures.DEMO_PROJECTS.length + 1)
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

test.after(() => {
  fs.rmSync(tmpBundleDir, { recursive: true, force: true })
})
