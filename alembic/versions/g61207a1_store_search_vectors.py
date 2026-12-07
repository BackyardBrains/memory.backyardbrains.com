"""Store search vectors without rewriting or exclusively locking whole tables.

Setup is one short transaction. Backfill batches and concurrent index builds
commit independently, so an interrupted upgrade can safely be run again.
Deploy the query code only after this migration has completed successfully.
"""
from contextlib import contextmanager

import sqlalchemy as sa
from alembic import context, op


revision = "g61207a1"
down_revision = "e61015b1"
branch_labels = depends_on = None

BATCH_SIZE = 1000
COLUMN = "simple_search_vector"
TABLES = (
    ("capture", "raw_content", "coalesce(raw_content, '')",
     "coalesce(NEW.raw_content, '')"),
    ("memoryfactcard", "content, aliases_text",
     "coalesce(content, '') || ' ' || coalesce(aliases_text, '')",
     "coalesce(NEW.content, '') || ' ' || coalesce(NEW.aliases_text, '')"),
)


def _online_only():
    if context.is_offline_mode():
        raise RuntimeError("Search-vector backfill requires an online migration")


def _set_timeout(connection, setting, value, *, local=False):
    connection.execute(
        sa.text("SELECT set_config(:setting, :value, :local)"),
        {"setting": setting, "value": value, "local": local},
    )


def _short_transaction_limits(connection):
    _set_timeout(connection, "lock_timeout", "3s", local=True)
    _set_timeout(connection, "statement_timeout", "30s", local=True)


@contextmanager
def _autocommit_limits():
    # Entering this block commits the preceding short setup transaction.
    # Each backfill statement below is then its own committed transaction.
    with op.get_context().autocommit_block():
        connection = op.get_bind()
        previous = {
            setting: connection.execute(sa.text("SHOW " + setting)).scalar_one()
            for setting in ("lock_timeout", "statement_timeout")
        }
        try:
            _set_timeout(connection, "lock_timeout", "3s")
            _set_timeout(connection, "statement_timeout", "30s")
            yield connection
        finally:
            for setting, value in previous.items():
                _set_timeout(connection, setting, value)


def _install_column_and_trigger(connection, table, source_columns, new_source):
    function = f"{table}_set_simple_search_vector"
    trigger = f"trg_{table}_simple_search_vector"
    connection.execute(sa.text(
        f"ALTER TABLE public.{table} ADD COLUMN IF NOT EXISTS {COLUMN} tsvector"
    ))
    compatible = connection.execute(sa.text("""
        SELECT atttypid = 'pg_catalog.tsvector'::regtype AND attgenerated = ''
        FROM pg_attribute
        WHERE attrelid = to_regclass(:table) AND attname = :column
          AND NOT attisdropped
    """), {"table": f"public.{table}", "column": COLUMN}).scalar_one()
    if not compatible:
        raise RuntimeError(f"Unexpected existing public.{table}.{COLUMN} definition")
    connection.execute(sa.text(f"""
        CREATE OR REPLACE FUNCTION public.{function}() RETURNS trigger
        LANGUAGE plpgsql AS $search_vector$
        BEGIN
            NEW.{COLUMN} := pg_catalog.to_tsvector(
                'pg_catalog.simple'::regconfig, {new_source});
            RETURN NEW;
        END;
        $search_vector$
    """))
    # Reinstalling our own trigger is atomic with the column/function setup.
    connection.execute(sa.text(f"DROP TRIGGER IF EXISTS {trigger} ON public.{table}"))
    connection.execute(sa.text(f"""
        CREATE TRIGGER {trigger}
        BEFORE INSERT OR UPDATE OF {source_columns} ON public.{table}
        FOR EACH ROW EXECUTE FUNCTION public.{function}()
    """))


def _backfill(connection, table, source):
    after_id = None
    while True:
        # Lock only this batch. A writer changing source text runs the trigger;
        # locked rows are skipped and explicitly checked before completion.
        row = connection.execute(sa.text(f"""
            WITH batch AS (
                SELECT id FROM public.{table}
                WHERE {COLUMN} IS NULL
                  AND (CAST(:after_id AS bigint) IS NULL OR id > :after_id)
                ORDER BY id LIMIT :batch_size
                FOR UPDATE SKIP LOCKED
            ), filled AS (
                UPDATE public.{table} AS target
                SET {COLUMN} = pg_catalog.to_tsvector(
                    'pg_catalog.simple'::regconfig, {source})
                FROM batch
                WHERE target.id = batch.id AND target.{COLUMN} IS NULL
                RETURNING target.id
            )
            SELECT count(*) AS filled_count, max(id) AS last_id FROM filled
        """), {"after_id": after_id, "batch_size": BATCH_SIZE}).mappings().one()
        if not row["filled_count"]:
            break
        after_id = row["last_id"]

    if connection.execute(sa.text(
        f"SELECT EXISTS (SELECT 1 FROM public.{table} WHERE {COLUMN} IS NULL)"
    )).scalar_one():
        raise RuntimeError(
            f"Search-vector backfill for {table} skipped locked rows; "
            "retry the migration after their transactions finish"
        )


def _create_index(connection, table):
    index = f"idx_{table}_simple_search_vector"
    existing = connection.execute(sa.text("""
        SELECT i.indisvalid, i.indisready,
               i.indrelid = to_regclass(:table) AS right_table,
               am.amname = 'gin' AND i.indnatts = 1
                 AND i.indexprs IS NULL AND i.indpred IS NULL
                 AND pg_get_indexdef(i.indexrelid, 1, true) = :column AS right_definition
        FROM pg_index AS i
        JOIN pg_class AS idx ON idx.oid = i.indexrelid
        JOIN pg_am AS am ON am.oid = idx.relam
        WHERE i.indexrelid = to_regclass(:index)
    """), {"table": f"public.{table}", "column": COLUMN,
            "index": f"public.{index}"}).mappings().one_or_none()
    if existing:
        if not (existing["right_table"] and existing["right_definition"]):
            raise RuntimeError(f"Refusing to replace unrelated index public.{index}")
        if existing["indisvalid"] and existing["indisready"]:
            return
        # PostgreSQL leaves an invalid index after an interrupted concurrent
        # build. IF NOT EXISTS alone would silently retain that broken index.
        connection.execute(sa.text(f"DROP INDEX CONCURRENTLY public.{index}"))
    connection.execute(sa.text(
        f"CREATE INDEX CONCURRENTLY {index} ON public.{table} USING gin ({COLUMN})"
    ))


def upgrade():
    _online_only()
    connection = op.get_bind()
    _short_transaction_limits(connection)
    for table, source_columns, _, new_source in TABLES:
        _install_column_and_trigger(connection, table, source_columns, new_source)

    with _autocommit_limits() as connection:
        for table, _, source, _ in TABLES:
            _backfill(connection, table, source)
        _set_timeout(connection, "statement_timeout", "120s")
        for table, _, _, _ in TABLES:
            _create_index(connection, table)
            connection.execute(sa.text(f"ANALYZE public.{table} ({COLUMN})"))


def downgrade():
    _online_only()
    # Revert query code before downgrading. Only this migration's indexes,
    # triggers, functions and columns are removed; source records are untouched.
    with _autocommit_limits() as connection:
        _set_timeout(connection, "statement_timeout", "120s")
        for table, _, _, _ in TABLES:
            connection.execute(sa.text(
                f"DROP INDEX CONCURRENTLY IF EXISTS public.idx_{table}_simple_search_vector"
            ))
    connection = op.get_bind()
    _short_transaction_limits(connection)
    for table, _, _, _ in TABLES:
        connection.execute(sa.text(
            f"DROP TRIGGER IF EXISTS trg_{table}_simple_search_vector ON public.{table}"
        ))
        connection.execute(sa.text(f"DROP FUNCTION IF EXISTS public.{table}_set_simple_search_vector()"))
        connection.execute(sa.text(f"ALTER TABLE public.{table} DROP COLUMN IF EXISTS {COLUMN}"))
