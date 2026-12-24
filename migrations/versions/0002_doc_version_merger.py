"""Document version merger: merges, their passages with decisions, and who did what."""

from alembic import op

revision = "doc_version_merger_01"
down_revision = "0001"

TABLES = ("doc_version_merger_merges", "doc_version_merger_segments", "doc_version_merger_history")


def upgrade() -> None:
    op.execute("""
    CREATE TABLE doc_version_merger_merges (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        title text NOT NULL,
        name_a text NOT NULL,
        name_b text NOT NULL,
        status text NOT NULL DEFAULT 'merging' CHECK (status IN ('merging', 'review', 'final', 'failed')),
        base_text text,
        a_text text,
        b_text text,
        explain boolean NOT NULL,
        error text,
        notice text NOT NULL DEFAULT '',
        pending int NOT NULL DEFAULT 0,
        created_by text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        finalized_by text,
        finalized_at timestamptz
    );
    CREATE INDEX ON doc_version_merger_merges (org_id, id DESC);
    CREATE TABLE doc_version_merger_segments (
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        merge_id uuid NOT NULL REFERENCES doc_version_merger_merges ON DELETE CASCADE,
        idx int NOT NULL,
        status text NOT NULL CHECK (status IN ('same', 'auto', 'combined', 'conflict')),
        kind text NOT NULL,
        section text NOT NULL,
        base text,
        a text,
        b text,
        proposal text,
        reason text NOT NULL,
        facts text[] NOT NULL,
        warnings text[] NOT NULL,
        diff_a jsonb NOT NULL,
        diff_b jsonb NOT NULL,
        needs_approval boolean NOT NULL,
        choice text CHECK (choice IN ('a', 'b', 'base', 'both', 'combined', 'custom')),
        text text,
        decided_by text,
        decided_at timestamptz,
        revision int NOT NULL DEFAULT 0,
        explain_status text NOT NULL DEFAULT 'none' CHECK (explain_status IN ('none', 'working', 'ready', 'failed')),
        explain_run int NOT NULL DEFAULT 0,
        explanation jsonb,
        explain_error text,
        PRIMARY KEY (merge_id, idx)
    );
    CREATE INDEX ON doc_version_merger_segments (org_id);
    CREATE TABLE doc_version_merger_history (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        merge_id uuid NOT NULL REFERENCES doc_version_merger_merges ON DELETE CASCADE,
        at timestamptz NOT NULL DEFAULT now(),
        who text NOT NULL,
        action text NOT NULL,
        detail text NOT NULL
    );
    CREATE INDEX ON doc_version_merger_history (merge_id, id DESC);
    CREATE INDEX ON doc_version_merger_history (org_id);
    """)
    for table in TABLES:
        op.execute(f"""
        ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
        CREATE POLICY own_organization ON {table} TO app
            USING (org_id = nullif(current_setting('app.org_id', true), '')::uuid)
            WITH CHECK (org_id = nullif(current_setting('app.org_id', true), '')::uuid);
        """)


def downgrade() -> None:
    op.execute(f"DROP TABLE {', '.join(reversed(TABLES))}")
