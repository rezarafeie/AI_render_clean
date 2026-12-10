"""users: mobile number, verified flags, picture, random-password flag (Direct-style sign-in)

Revision ID: a1c5e7b93d20
Revises: 0c42e16b873a
"""
from alembic import op
import sqlalchemy as sa

revision = "a1c5e7b93d20"
down_revision = "0c42e16b873a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("phone", sa.String(20), nullable=True))
    op.add_column("users", sa.Column("phone_verified", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("users", sa.Column("email_verified", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("users", sa.Column("avatar", sa.String(300), nullable=True))
    op.add_column("users", sa.Column("random_password", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_index("ix_users_phone", "users", ["phone"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_users_phone", table_name="users")
    for column in ("random_password", "avatar", "email_verified", "phone_verified", "phone"):
        op.drop_column("users", column)
