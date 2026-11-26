"""orders: личный прогноз на 2027 год — тип forecast_2027, данные и PDF

Revision ID: e5b9d1f4a8c2
Revises: a3f6c9e2b71d
Create Date: 2026-11-26

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e5b9d1f4a8c2"
down_revision: str | Sequence[str] | None = "a3f6c9e2b71d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Значения ReportType текстом, а не из app/models: миграция описывает базу
# на момент написания.
OLD_TYPES = (
    "free_natal",
    "full_natal",
    "pair_free",
    "pair_full",
    "vip_natal",
    "vip_pair",
    "matrix",
    "eastern",
)
TYPES = OLD_TYPES + ("forecast_2027",)

# Имя без префикса: "ck_<таблица>_" дописывает naming_convention из app/db.py.
CK_TYPE = "report_type"

# CHECK на тип живёт в двух таблицах с разными именами колонки.
TYPE_TABLES = (("reports", "type"), ("orders", "report_type"))


def _values(items: Sequence[str]) -> str:
    return ", ".join(f"'{i}'" for i in items)


def _set_type_check(allowed: Sequence[str]) -> None:
    for table, column in TYPE_TABLES:
        op.drop_constraint(CK_TYPE, table, type_="check")
        op.create_check_constraint(CK_TYPE, table, f"{column} IN ({_values(allowed)})")


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("orders", sa.Column("forecast_data", postgresql.JSONB(), nullable=True))
    op.add_column("orders", sa.Column("forecast_pdf", sa.LargeBinary(), nullable=True))
    _set_type_check(TYPES)


def downgrade() -> None:
    """Downgrade schema."""
    # Оплаченный заказ — денежный факт: старый CHECK его не примет, а удалять нельзя.
    paid = op.get_bind().execute(
        sa.text(
            "SELECT count(*) FROM orders WHERE report_type = 'forecast_2027' AND status <> 'pending'"
        )
    ).scalar_one()
    if paid:
        raise RuntimeError(
            f"Откат невозможен: {paid} заказ(ов) forecast_2027 уже не в статусе pending. "
            "Историю платежей стирать нельзя — разбирайтесь с ними руками."
        )

    op.execute("DELETE FROM orders WHERE report_type = 'forecast_2027'")
    op.execute("DELETE FROM reports WHERE type = 'forecast_2027'")
    _set_type_check(OLD_TYPES)
    op.drop_column("orders", "forecast_pdf")
    op.drop_column("orders", "forecast_data")
