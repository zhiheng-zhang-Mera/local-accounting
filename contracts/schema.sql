-- local-accounting authoritative SQLite schema (schema_version = 1)
-- Shared unchanged by backend-py (SQLite) and backend-go (pure-Go SQLite).
-- Money is always stored as INTEGER cents. Tables are STRICT to reject REAL amounts.
-- Opening balance convention: opening_cents is signed in the account's normal
-- direction (direction = 1: debit-positive, direction = -1: credit-positive).

PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS schema_meta (
    key        TEXT NOT NULL PRIMARY KEY,
    value      TEXT NOT NULL
) STRICT;

INSERT OR IGNORE INTO schema_meta (key, value) VALUES
    ('schema_version', '1'),
    ('currency', 'CNY'),
    ('amount_unit', 'cent'),
    ('application', 'local-accounting');

CREATE TABLE IF NOT EXISTS accounts (
    id          INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    code        TEXT NOT NULL UNIQUE,
    name        TEXT NOT NULL,
    parent_code TEXT REFERENCES accounts(code) ON UPDATE RESTRICT ON DELETE RESTRICT,
    category    TEXT NOT NULL
                CHECK (category IN ('ASSET', 'LIABILITY', 'EQUITY', 'COST', 'PROFIT_LOSS')),
    direction   INTEGER NOT NULL CHECK (direction IN (1, -1)),
    is_leaf     INTEGER NOT NULL DEFAULT 1 CHECK (is_leaf IN (0, 1)),
    aux_types   TEXT NOT NULL DEFAULT '[]',
    is_active   INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK (parent_code IS NULL OR parent_code <> code)
) STRICT;

CREATE INDEX IF NOT EXISTS idx_accounts_parent_code ON accounts(parent_code);
CREATE INDEX IF NOT EXISTS idx_accounts_category ON accounts(category);

CREATE TABLE IF NOT EXISTS aux_items (
    id         INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    aux_type   TEXT NOT NULL
               CHECK (aux_type IN ('customer', 'supplier', 'department', 'project')),
    code       TEXT NOT NULL,
    name       TEXT NOT NULL,
    is_active  INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (aux_type, code)
) STRICT;

CREATE INDEX IF NOT EXISTS idx_aux_items_type_name ON aux_items(aux_type, name);

CREATE TABLE IF NOT EXISTS accounting_periods (
    period     TEXT NOT NULL PRIMARY KEY CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),
    is_closed  INTEGER NOT NULL DEFAULT 0 CHECK (is_closed IN (0, 1)),
    closed_at  TEXT,
    CHECK (
        (is_closed = 1 AND closed_at IS NOT NULL)
        OR (is_closed = 0 AND closed_at IS NULL)
    )
) STRICT;

CREATE TABLE IF NOT EXISTS cash_flow_items (
    code       TEXT NOT NULL PRIMARY KEY,
    name       TEXT NOT NULL,
    category   TEXT NOT NULL CHECK (category IN ('OPERATING', 'INVESTING', 'FINANCING')),
    direction  INTEGER NOT NULL CHECK (direction IN (1, -1)),
    sort_order INTEGER NOT NULL DEFAULT 0
) STRICT;

CREATE TABLE IF NOT EXISTS vouchers (
    id              INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    period          TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),
    voucher_word    TEXT NOT NULL DEFAULT '记' CHECK (voucher_word IN ('记', '收', '付', '转')),
    voucher_no      INTEGER NOT NULL CHECK (voucher_no > 0),
    voucher_date    TEXT NOT NULL CHECK (voucher_date GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]-[0-3][0-9]'),
    status          TEXT NOT NULL DEFAULT 'DRAFT'
                    CHECK (status IN ('DRAFT', 'AUDITED', 'POSTED')),
    prepared_by     TEXT NOT NULL DEFAULT '',
    audited_by      TEXT,
    audited_at      TEXT,
    posted_at       TEXT,
    attachment_cnt  INTEGER NOT NULL DEFAULT 0 CHECK (attachment_cnt >= 0),
    attachment_path TEXT,
    reversal_of_id  INTEGER REFERENCES vouchers(id) ON UPDATE RESTRICT ON DELETE RESTRICT,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (period, voucher_word, voucher_no),
    CHECK (period = substr(voucher_date, 1, 7)),
    CHECK (reversal_of_id IS NULL OR reversal_of_id <> id),
    CHECK (
        (status = 'DRAFT' AND audited_by IS NULL AND audited_at IS NULL AND posted_at IS NULL)
        OR (status = 'AUDITED' AND audited_by IS NOT NULL AND audited_at IS NOT NULL AND posted_at IS NULL)
        OR (status = 'POSTED' AND audited_by IS NOT NULL AND audited_at IS NOT NULL AND posted_at IS NOT NULL)
    )
) STRICT;

CREATE UNIQUE INDEX IF NOT EXISTS ux_vouchers_reversal_of
    ON vouchers(reversal_of_id) WHERE reversal_of_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_vouchers_period_status ON vouchers(period, status);
CREATE INDEX IF NOT EXISTS idx_vouchers_date ON vouchers(voucher_date);

CREATE TABLE IF NOT EXISTS voucher_lines (
    id             INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    voucher_id     INTEGER NOT NULL REFERENCES vouchers(id) ON UPDATE RESTRICT ON DELETE CASCADE,
    line_no        INTEGER NOT NULL CHECK (line_no > 0),
    summary        TEXT NOT NULL,
    account_code   TEXT NOT NULL REFERENCES accounts(code) ON UPDATE RESTRICT ON DELETE RESTRICT,
    aux_item_id    INTEGER REFERENCES aux_items(id) ON UPDATE RESTRICT ON DELETE RESTRICT,
    debit_cents    INTEGER NOT NULL DEFAULT 0 CHECK (debit_cents >= 0),
    credit_cents   INTEGER NOT NULL DEFAULT 0 CHECK (credit_cents >= 0),
    cash_flow_code TEXT REFERENCES cash_flow_items(code) ON UPDATE RESTRICT ON DELETE RESTRICT,
    CHECK (
        (debit_cents > 0 AND credit_cents = 0)
        OR (credit_cents > 0 AND debit_cents = 0)
    ),
    UNIQUE (voucher_id, line_no)
) STRICT;

CREATE INDEX IF NOT EXISTS idx_voucher_lines_voucher ON voucher_lines(voucher_id, line_no);
CREATE INDEX IF NOT EXISTS idx_voucher_lines_account ON voucher_lines(account_code);
CREATE INDEX IF NOT EXISTS idx_voucher_lines_aux ON voucher_lines(aux_item_id);
CREATE INDEX IF NOT EXISTS idx_voucher_lines_cash_flow ON voucher_lines(cash_flow_code);

CREATE TABLE IF NOT EXISTS opening_balances (
    account_code  TEXT NOT NULL REFERENCES accounts(code) ON UPDATE RESTRICT ON DELETE RESTRICT,
    aux_item_id   INTEGER NOT NULL DEFAULT 0 CHECK (aux_item_id >= 0),
    opening_cents INTEGER NOT NULL,
    PRIMARY KEY (account_code, aux_item_id)
) STRICT;

CREATE TABLE IF NOT EXISTS voucher_templates (
    id          INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    is_active   INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
) STRICT;

CREATE TABLE IF NOT EXISTS voucher_template_lines (
    id             INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    template_id    INTEGER NOT NULL REFERENCES voucher_templates(id) ON UPDATE RESTRICT ON DELETE CASCADE,
    line_no        INTEGER NOT NULL CHECK (line_no > 0),
    summary        TEXT NOT NULL,
    account_code   TEXT NOT NULL REFERENCES accounts(code) ON UPDATE RESTRICT ON DELETE RESTRICT,
    aux_item_id    INTEGER REFERENCES aux_items(id) ON UPDATE RESTRICT ON DELETE RESTRICT,
    debit_cents    INTEGER NOT NULL DEFAULT 0 CHECK (debit_cents >= 0),
    credit_cents   INTEGER NOT NULL DEFAULT 0 CHECK (credit_cents >= 0),
    cash_flow_code TEXT REFERENCES cash_flow_items(code) ON UPDATE RESTRICT ON DELETE RESTRICT,
    CHECK (
        (debit_cents > 0 AND credit_cents = 0)
        OR (credit_cents > 0 AND debit_cents = 0)
    ),
    UNIQUE (template_id, line_no)
) STRICT;

CREATE INDEX IF NOT EXISTS idx_template_lines_template ON voucher_template_lines(template_id, line_no);

CREATE TABLE IF NOT EXISTS audit_logs (
    id          INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    occurred_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    action      TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id   TEXT NOT NULL,
    period      TEXT,
    actor       TEXT NOT NULL DEFAULT '',
    detail      TEXT NOT NULL DEFAULT '{}'
) STRICT;

CREATE INDEX IF NOT EXISTS idx_audit_logs_occurred ON audit_logs(occurred_at);
CREATE INDEX IF NOT EXISTS idx_audit_logs_entity ON audit_logs(entity_type, entity_id);
CREATE INDEX IF NOT EXISTS idx_audit_logs_period ON audit_logs(period);

CREATE TABLE IF NOT EXISTS bank_import_batches (
    id          INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    file_name   TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    account_code TEXT NOT NULL REFERENCES accounts(code) ON UPDATE RESTRICT ON DELETE RESTRICT,
    total_rows  INTEGER NOT NULL CHECK (total_rows >= 0),
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
) STRICT;

CREATE TABLE IF NOT EXISTS bank_statements (
    id                INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    account_code      TEXT NOT NULL REFERENCES accounts(code) ON UPDATE RESTRICT ON DELETE RESTRICT,
    tx_date           TEXT NOT NULL CHECK (tx_date GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]-[0-3][0-9]'),
    counterparty      TEXT NOT NULL DEFAULT '',
    summary           TEXT NOT NULL DEFAULT '',
    amount_cents      INTEGER NOT NULL CHECK (amount_cents <> 0),
    linked_voucher_id INTEGER REFERENCES vouchers(id) ON UPDATE RESTRICT ON DELETE SET NULL,
    import_batch_id   INTEGER REFERENCES bank_import_batches(id) ON UPDATE RESTRICT ON DELETE SET NULL,
    created_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
) STRICT;

CREATE INDEX IF NOT EXISTS idx_bank_statements_account_date ON bank_statements(account_code, tx_date);
CREATE INDEX IF NOT EXISTS idx_bank_statements_batch ON bank_statements(import_batch_id);
CREATE INDEX IF NOT EXISTS idx_bank_statements_voucher ON bank_statements(linked_voucher_id);

-- A voucher starts as DRAFT and can only enter a period that is not locked.
CREATE TRIGGER IF NOT EXISTS trg_vouchers_insert_guard
BEFORE INSERT ON vouchers
WHEN NEW.status <> 'DRAFT'
     OR EXISTS (
         SELECT 1 FROM accounting_periods
         WHERE is_closed = 1 AND period >= NEW.period
     )
BEGIN
    SELECT RAISE(ABORT, 'voucher must start as draft in an open period');
END;

-- Allowed state transitions only:
-- DRAFT -> DRAFT, DRAFT -> AUDITED, AUDITED -> DRAFT, AUDITED -> POSTED.
-- A closed period locks itself and every earlier period.
CREATE TRIGGER IF NOT EXISTS trg_vouchers_update_guard
BEFORE UPDATE ON vouchers
WHEN EXISTS (
         SELECT 1 FROM accounting_periods
         WHERE is_closed = 1 AND period >= OLD.period
     )
     OR EXISTS (
         SELECT 1 FROM accounting_periods
         WHERE is_closed = 1 AND period >= NEW.period
     )
     OR NOT (
         (OLD.status = 'DRAFT' AND NEW.status IN ('DRAFT', 'AUDITED'))
         OR (OLD.status = 'AUDITED' AND NEW.status IN ('DRAFT', 'POSTED'))
     )
BEGIN
    SELECT RAISE(ABORT, 'voucher state transition or period is locked');
END;

-- Defence in depth: an audit or posting transition re-checks the complete voucher.
CREATE TRIGGER IF NOT EXISTS trg_vouchers_audit_balance_guard
BEFORE UPDATE OF status ON vouchers
WHEN NEW.status IN ('AUDITED', 'POSTED') AND OLD.status <> NEW.status
BEGIN
    SELECT CASE
        WHEN (SELECT COUNT(*) FROM voucher_lines WHERE voucher_id = NEW.id) < 2
        THEN RAISE(ABORT, 'voucher requires at least two lines')
    END;
    SELECT CASE
        WHEN (SELECT COALESCE(SUM(debit_cents), 0) FROM voucher_lines WHERE voucher_id = NEW.id)
             <> (SELECT COALESCE(SUM(credit_cents), 0) FROM voucher_lines WHERE voucher_id = NEW.id)
        THEN RAISE(ABORT, 'voucher debit and credit totals must match')
    END;
    SELECT CASE
        WHEN EXISTS (
            SELECT 1
            FROM voucher_lines vl
            JOIN accounts a ON a.code = vl.account_code
            WHERE vl.voucher_id = NEW.id
              AND (a.is_leaf <> 1 OR a.is_active <> 1)
        )
        THEN RAISE(ABORT, 'voucher lines require active leaf accounts')
    END;
END;

CREATE TRIGGER IF NOT EXISTS trg_vouchers_delete_guard
BEFORE DELETE ON vouchers
WHEN OLD.status <> 'DRAFT'
     OR EXISTS (
         SELECT 1 FROM accounting_periods
         WHERE is_closed = 1 AND period >= OLD.period
     )
BEGIN
    SELECT RAISE(ABORT, 'only draft vouchers in an open period can be deleted');
END;

-- Lines are mutable only while their parent voucher is DRAFT in an open period.
CREATE TRIGGER IF NOT EXISTS trg_voucher_lines_insert_guard
BEFORE INSERT ON voucher_lines
WHEN NOT EXISTS (
         SELECT 1 FROM vouchers v
         WHERE v.id = NEW.voucher_id AND v.status = 'DRAFT'
     )
     OR EXISTS (
         SELECT 1
         FROM vouchers v
         JOIN accounting_periods ap ON ap.is_closed = 1 AND ap.period >= v.period
         WHERE v.id = NEW.voucher_id
     )
     OR NOT EXISTS (
         SELECT 1 FROM accounts
         WHERE code = NEW.account_code AND is_leaf = 1 AND is_active = 1
     )
BEGIN
    SELECT RAISE(ABORT, 'line requires a draft voucher in an open period and an active leaf account');
END;

CREATE TRIGGER IF NOT EXISTS trg_voucher_lines_update_guard
BEFORE UPDATE ON voucher_lines
WHEN NEW.voucher_id <> OLD.voucher_id
     OR EXISTS (
         SELECT 1 FROM vouchers v
         WHERE v.id = OLD.voucher_id
           AND (
               v.status <> 'DRAFT'
               OR EXISTS (
                   SELECT 1 FROM accounting_periods ap
                   WHERE ap.is_closed = 1 AND ap.period >= v.period
               )
           )
     )
     OR NOT EXISTS (
         SELECT 1 FROM accounts
         WHERE code = NEW.account_code AND is_leaf = 1 AND is_active = 1
     )
BEGIN
    SELECT RAISE(ABORT, 'line update requires a draft voucher in an open period and an active leaf account');
END;

CREATE TRIGGER IF NOT EXISTS trg_voucher_lines_delete_guard
BEFORE DELETE ON voucher_lines
WHEN EXISTS (
         SELECT 1 FROM vouchers v
         WHERE v.id = OLD.voucher_id
           AND (
               v.status <> 'DRAFT'
               OR EXISTS (
                   SELECT 1 FROM accounting_periods ap
                   WHERE ap.is_closed = 1 AND ap.period >= v.period
               )
           )
     )
BEGIN
    SELECT RAISE(ABORT, 'line deletion requires a draft voucher in an open period');
END;

-- Periods close only after every voucher in that period is posted.
CREATE TRIGGER IF NOT EXISTS trg_period_close_guard
BEFORE UPDATE OF is_closed ON accounting_periods
WHEN OLD.is_closed = 0 AND NEW.is_closed = 1
     AND EXISTS (
         SELECT 1 FROM vouchers
         WHERE period = OLD.period AND status <> 'POSTED'
     )
BEGIN
    SELECT RAISE(ABORT, 'period contains unposted vouchers');
END;

-- Reopening is strictly reverse-order: no later closed period may exist.
CREATE TRIGGER IF NOT EXISTS trg_period_reopen_order_guard
BEFORE UPDATE OF is_closed ON accounting_periods
WHEN OLD.is_closed = 1 AND NEW.is_closed = 0
     AND EXISTS (
         SELECT 1 FROM accounting_periods
         WHERE period > OLD.period AND is_closed = 1
     )
BEGIN
    SELECT RAISE(ABORT, 'only the latest closed period can be reopened');
END;

COMMIT;
