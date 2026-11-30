"""enforce immutable transaction ledger

Revision ID: 381162f362fe
Revises: 04cb1293417b
Create Date: 2026-11-29 20:00:32.787015

"""

# pylint: disable=no-member,invalid-name

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "381162f362fe"
down_revision: str | Sequence[str] | None = "04cb1293417b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Prevent modification and deletion of committed transactions."""

    op.execute(
        """
        CREATE TRIGGER prevent_transaction_update
        BEFORE UPDATE ON transactions
        FOR EACH ROW
        BEGIN
            SELECT RAISE(
                ABORT,
                'Committed transaction ledger is immutable'
            );
        END;
        """
    )

    op.execute(
        """
        CREATE TRIGGER prevent_transaction_delete
        BEFORE DELETE ON transactions
        FOR EACH ROW
        BEGIN
            SELECT RAISE(
                ABORT,
                'Committed transaction ledger cannot be deleted'
            );
        END;
        """
    )


def downgrade() -> None:
    """Remove ledger immutability triggers."""

    op.execute("DROP TRIGGER IF EXISTS prevent_transaction_delete")
    op.execute("DROP TRIGGER IF EXISTS prevent_transaction_update")
