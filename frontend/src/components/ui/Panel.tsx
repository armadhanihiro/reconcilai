import type { ReactNode } from 'react'
import type { LucideIcon } from 'lucide-react'

interface PanelProps {
    title: string
    subtitle?: string
    icon?: LucideIcon
    action?: ReactNode
    children: ReactNode
    className?: string
}

export function Panel({ title, subtitle, icon: Icon, action, children, className = '' }: PanelProps) {
    return (
        <section className={`min-w-0 rounded-xl border border-border bg-surface ${className}`}>
            <header className="flex items-start justify-between gap-3 border-b border-border px-5 py-4">
                <div className="flex items-start gap-3">
                    {Icon && (
                        <Icon className="mt-0.5 h-5 w-5 shrink-0 text-accent" />
                    )}

                    <div>
                        <h2 className="text-sm font-semibold">{title}</h2>

                        {subtitle && (
                            <p className="mt-1 text-xs text-muted">{subtitle}</p>
                        )}
                    </div>
                </div>

                {action}
            </header>

            <div className="p-5">{children}</div>
        </section>
    )
}