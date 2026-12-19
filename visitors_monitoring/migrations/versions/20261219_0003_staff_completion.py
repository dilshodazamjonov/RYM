"""Stage 7: staff completion ("Mark as cleaned") on cleaning incidents.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-19 22:30:00+00:00

Additive for existing rows: `incident_actions` gains the nullable column
`verification_grace_ms` (set only on `staff_completed` actions) and its action-type
check accepts `staff_completed`. Existing acknowledge / still_in_use rows satisfy both
constraints unchanged; no other table changes. Mirrors
`delever_visitors.infrastructure.database.models.IncidentActionRecord`.

Downgrade removes the completions first (they are the only rows the old schema
cannot hold), then restores the 0002 constraint and drops the column.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "incident_actions"
_TYPE_CHECK = "ck_incident_actions_action_type_valid"
_GRACE_CHECK = "ck_incident_actions_verification_grace_ms_valid"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("verification_grace_ms", sa.BigInteger(), nullable=True))
    op.drop_constraint(op.f(_TYPE_CHECK), _TABLE, type_="check")
    op.create_check_constraint(
        op.f(_TYPE_CHECK),
        _TABLE,
        "action_type IN ('acknowledge', 'still_in_use', 'staff_completed')",
    )
    op.create_check_constraint(
        op.f(_GRACE_CHECK),
        _TABLE,
        "(action_type = 'staff_completed') = (verification_grace_ms IS NOT NULL) "
        "AND (verification_grace_ms IS NULL OR verification_grace_ms >= 0)",
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM incident_actions WHERE action_type = 'staff_completed'"))
    op.drop_constraint(op.f(_GRACE_CHECK), _TABLE, type_="check")
    op.drop_constraint(op.f(_TYPE_CHECK), _TABLE, type_="check")
    op.create_check_constraint(
        op.f(_TYPE_CHECK), _TABLE, "action_type IN ('acknowledge', 'still_in_use')"
    )
    op.drop_column(_TABLE, "verification_grace_ms")
