
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { VerificationPanel } from '../components/verification/VerificationPanel'
import type { AuditEvent } from '../types/api'

const names = [
    'order_conservation',
    'transaction_uniqueness',
    'financial_integrity',
    'state_consistency',
    'processing_progress',
    'policy_compliance',
]

function event(id: number, eventType: string, payload: Record<string, unknown>): AuditEvent {
    return {
        id,
        run_id: 'test-run',
        event_type: eventType,
        timestamp: '2026-11-30T12:00:00Z',
        payload,
    }
}

function report(passed = true, duplicate = false) {
    return {
        incident_id: 'test-incident',
        run_id: 'test-run',
        verified_at: '2026-11-30T12:00:00Z',
        passed,
        passed_checks: passed ? 6 : 5,
        failed_checks: passed ? 0 : 1,
        total_checks: 6,
        checks: names.map((name, index) => ({
            name: duplicate ? names[0] : name,
            passed: passed || index !== 0,
            summary: `Check ${index + 1}`,
            evidence: {},
        })),
    }
}

function verification(passed = true, duplicate = false) {
    return event(1, 'final_verification_completed', {
        report: report(passed, duplicate),
    })
}

function finalized(success = true) {
    return event(2, 'agent_run_finalized', {
        verified_success: success,
        run_status: success ? 'succeeded' : 'escalated',
    })
}

describe('VerificationPanel', () => {
    it('shows pending before verification', () => {
        render(<VerificationPanel events={[]} />)

        expect(screen.getByText('Pending')).toBeInTheDocument()
    })

    it('requires all six invariants and finalization', () => {
        render(
            <VerificationPanel
                events={[verification(), finalized()]}
            />,
        )

        expect(screen.getByText('Verified')).toBeInTheDocument()
        expect(screen.getByText('Recovery independently verified and finalized.')).toBeInTheDocument()
    })

    it('does not verify a preliminary passing report', () => {
        render(
            <VerificationPanel events={[verification()]} />,
        )

        expect(screen.queryByText('Verified')).not.toBeInTheDocument()
    })

    it('rejects failed business invariants', () => {
        render(
            <VerificationPanel
                events={[verification(false), finalized()]}
            />,
        )

        expect(screen.getByText('Failed')).toBeInTheDocument()
        expect(screen.queryByText('Verified')).not.toBeInTheDocument()
    })

    it('rejects success without independent verification', () => {
        render(
            <VerificationPanel events={[finalized()]} />,
        )

        expect(screen.getByText('Not verified')).toBeInTheDocument()
    })

    it('rejects unsuccessful finalization', () => {
        render(
            <VerificationPanel
                events={[verification(), finalized(false)]}
            />,
        )

        expect(screen.getByText('Not verified')).toBeInTheDocument()
    })

    it('rejects duplicate invariant names', () => {
        render(
            <VerificationPanel
                events={[verification(true, true), finalized()]}
            />,
        )

        expect(screen.queryByText('Verified')).not.toBeInTheDocument()
    })
})
