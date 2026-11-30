import { useEffect, useState } from 'react'
import { ShieldCheck, Activity, Database } from 'lucide-react'
import { api } from './services/api'
import type { BusinessMetrics, HealthResponse } from './types/api'

function App() {
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [metrics, setMetrics] = useState<BusinessMetrics | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const controller = new AbortController()

    Promise.all([
      api.health(controller.signal),
      api.metrics(controller.signal),
    ])
      .then(([healthData, metricsData]) => {
        if (controller.signal.aborted) return

        setHealth(healthData)
        setMetrics(metricsData)
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return

        setError(err instanceof Error ? err.message : 'Connection failed')
      })

    return () => controller.abort()
  }, [])

  return (
    <main className="mx-auto max-w-7xl p-8">
      <header className="mb-8 flex items-center gap-4">
        <div className="rounded-xl border border-accent/30 bg-accent/10 p-3">
          <ShieldCheck className="h-8 w-8 text-accent" />
        </div>

        <div>
          <h1 className="text-2xl font-bold tracking-tight">
            ReconcilAI
          </h1>
          <p className="text-sm text-muted">
            Autonomous Business Transaction Recovery
          </p>
        </div>
      </header>

      {error ? (
        <div className="rounded-xl border border-danger/30 bg-danger/10 p-5 text-danger">
          {error}
        </div>
      ) : !health || !metrics ? (
        <p className="text-muted">Connecting to backend...</p>
      ) : (
        <div className="grid gap-4 md:grid-cols-3">
          <section className="rounded-xl border border-border bg-surface p-5">
            <Activity className="mb-4 text-success" />
            <p className="text-sm text-muted">Backend status</p>
            <p className="mt-2 text-xl font-semibold capitalize">
              {health.status}
            </p>
          </section>

          <section className="rounded-xl border border-border bg-surface p-5">
            <Database className="mb-4 text-accent" />
            <p className="text-sm text-muted">Completed orders</p>
            <p className="mt-2 text-2xl font-semibold">
              {metrics.orders.completed}/{metrics.orders.total}
            </p>
          </section>

          <section className="rounded-xl border border-border bg-surface p-5">
            <ShieldCheck className="mb-4 text-success" />
            <p className="text-sm text-muted">Duplicate transactions</p>
            <p className="mt-2 text-2xl font-semibold">
              {metrics.duplicate_transactions}
            </p>
          </section>
        </div>
      )}
    </main>
  )
}

export default App