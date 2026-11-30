import { useState } from 'react'
import {
  ShieldCheck,
  RefreshCw,
  Activity,
  Terminal,
  AlertTriangle,
  LoaderCircle,
} from 'lucide-react'

import { useDashboard } from './hooks/useDashboard'
import { BusinessOverview } from './components/dashboard/BusinessOverview'
import { SystemHealth } from './components/dashboard/SystemHealth'
import { IncidentControls } from './components/dashboard/IncidentControls'
import { RunHistory } from './components/agent/RunHistory'
import { Panel } from './components/ui/Panel'
import { StatusBadge } from './components/ui/StatusBadge'

function App() {
  const {
    data,
    error,
    loading,
    connected,
    lastUpdated,
    refresh,
  } = useDashboard()

  const [selectedRunId, setSelectedRunId] = useState<string | null>(null)
  const displayedRunId = selectedRunId ?? data?.activeRun.run?.id ?? data?.runs[0]?.id ?? null
  const displayedRun = data?.runs.find((run) => run.id === displayedRunId) ?? (data?.activeRun.run?.id === displayedRunId
                    ? data?.activeRun.run : null)

  return (
    <div className="min-h-screen bg-background">
      <header className="sticky top-0 z-20 border-b border-border bg-background/95 backdrop-blur">
        <div className="mx-auto flex max-w-[1800px] flex-wrap items-center justify-between gap-4 px-5 py-4 lg:px-8">
          <div className="flex items-center gap-3">
            <div className="rounded-xl border border-accent/25 bg-accent/10 p-2.5">
              <ShieldCheck className="h-7 w-7 text-accent" />
            </div>

            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-xl font-bold tracking-tight">
                  Reconcil<span className="text-accent">AI</span>
                </h1>

                <span className="rounded border border-border px-1.5 py-0.5 font-mono text-[10px] text-muted">
                  v0.4.0
                </span>
              </div>

              <p className="text-xs text-muted">
                Recovery Command Center
              </p>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <StatusBadge
              label={
                loading
                  ? 'Connecting' : !connected
                  ? 'Disconnected' : data?.safety.kill_switch
                  ? 'Emergency stop' : 'Connected'
              }
              tone={
                !connected
                  ? 'neutral' : data?.safety.kill_switch
                  ? 'danger' : 'success'
              }
            />

            <button
              type="button"
              aria-label="Refresh dashboard"
              onClick={refresh}
              className="rounded-lg border border-border bg-surface p-2 text-muted hover:text-primary"
            >
              <RefreshCw className="h-4 w-4" />
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-[1800px] space-y-6 px-5 py-6 lg:px-8">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 className="text-2xl font-semibold tracking-tight">
              Operations overview
            </h2>

            <p className="mt-1 text-sm text-muted">
              Recover operations. Preserve integrity. Prove every outcome.
            </p>
          </div>

          <div className="flex items-center gap-2 text-xs text-muted">
            <Activity className="h-3.5 w-3.5" />
            {lastUpdated
              ? `Last updated ${lastUpdated.toLocaleTimeString()}`
              : 'Awaiting system data'}
          </div>
        </div>

        {error && (
          <div
            role="alert"
            className="flex items-center gap-3 rounded-xl border border-danger/30 bg-danger/10 p-4 text-sm text-danger"
          >
            <AlertTriangle className="h-5 w-5 shrink-0" />

            <span>
              {error}. {data && 'Displayed data may be stale.'}
            </span>
          </div>
        )}

        {loading && (
          <div className="flex items-center justify-center gap-3 py-24 text-muted">
            <LoaderCircle className="h-5 w-5 animate-spin" />
            Connecting to transaction environment...
          </div>
        )}

        {data && (
          <>
            <BusinessOverview metrics={data.metrics} />

            <div className="grid items-start gap-5 xl:grid-cols-[340px_minmax(0,1fr)_340px]">
              <IncidentControls
                data={data}
                connected={connected}
                onRefresh={refresh}
                onRunStarted={setSelectedRunId}
              />

              <div className="min-w-0 space-y-5">
                <Panel
                  title="Autonomous execution"
                  subtitle="Selected recovery run"
                  icon={Terminal}
                  action={
                    displayedRun && (
                      <StatusBadge
                        label={displayedRun.status}
                        tone={
                          displayedRun.status === 'succeeded'
                            ? 'success'
                            : displayedRun.status === 'running'
                              ? 'info'
                              : 'neutral'
                        }
                      />
                    )
                  }
                >
                  {displayedRun ? (
                    <div className="space-y-5">
                      <div>
                        <p className="text-xs text-muted">Run ID</p>

                        <p className="mt-1 break-all font-mono text-xs">
                          {displayedRun.id}
                        </p>
                      </div>

                      <div className="grid grid-cols-2 gap-3">
                        <div className="rounded-lg border border-border bg-background p-4">
                          <p className="text-xs text-muted">Tool calls</p>

                          <p className="mt-2 font-mono text-2xl">
                            {displayedRun.step_count}
                          </p>
                        </div>

                        <div className="rounded-lg border border-border bg-background p-4">
                          <p className="text-xs text-muted">
                            Recovery actions
                          </p>

                          <p className="mt-2 font-mono text-2xl">
                            {displayedRun.recovery_count}
                          </p>
                        </div>
                      </div>
                    </div>
                  ) : (
                    <div className="flex flex-col items-center py-12 text-center">
                      <Terminal className="mb-3 h-8 w-8 text-muted" />

                      <p className="text-sm text-muted">
                        No execution selected
                      </p>
                    </div>
                  )}

                  <div className="mt-5 rounded-lg border border-dashed border-border p-4 text-xs text-muted">
                    Live execution trace integration pending.
                  </div>
                </Panel>

                <Panel
                  title="Independent verification"
                  subtitle="Business integrity verification"
                  icon={ShieldCheck}
                >
                  <p className="text-xs text-muted">
                    Detailed verification report integration pending.
                  </p>
                </Panel>
              </div>

              <div className="space-y-5">
                <SystemHealth
                  data={data}
                  connected={connected}
                />

                <RunHistory
                  runs={data.runs}
                  selectedRunId={displayedRunId}
                  onSelect={setSelectedRunId}
                />
              </div>
            </div>
          </>
        )}

        <footer className="flex flex-wrap justify-between gap-3 border-t border-border pt-5 text-xs text-muted">
          <span>ReconcilAI · Agentware 2026</span>

          <span>
            Controlled sandbox · No real financial transactions
          </span>
        </footer>
      </main>
    </div>
  )
}

export default App