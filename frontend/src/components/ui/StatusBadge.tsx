type Tone = 'success' | 'warning' | 'danger' | 'neutral' | 'info'

const styles: Record<Tone, string> = {
    success: 'border-success/20 bg-success/10 text-success',
    warning: 'border-warning/20 bg-warning/10 text-warning',
    danger: 'border-danger/20 bg-danger/10 text-danger',
    neutral: 'border-border bg-surface-raised text-muted',
    info: 'border-accent/20 bg-accent/10 text-accent',
}

interface StatusBadgeProps {
    label: string
    tone?: Tone
}

export function StatusBadge({ label, tone = 'neutral' }: StatusBadgeProps) {
    return (
        <span className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-1 text-xs font-medium ${styles[tone]}`}>
            <span className="h-1.5 w-1.5 rounded-full bg-current" />
            {label}
        </span>
    )
}