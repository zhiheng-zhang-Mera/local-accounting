-- local-accounting authoritative SQLite schema (schema_version = 3)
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

INSERT INTO schema_meta (key, value) VALUES ('schema_version', '3')
ON CONFLICT(key) DO UPDATE SET value = excluded.value;

INSERT OR IGNORE INTO schema_meta (key, value) VALUES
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
    source          TEXT NOT NULL DEFAULT 'MANUAL'
                    CHECK (source IN ('MANUAL', 'BANK_IMPORT', 'PROFIT_CARRY_FORWARD', 'REVERSAL')),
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
CREATE INDEX IF NOT EXISTS idx_vouchers_period_source ON vouchers(period, source);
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
    fiscal_year   INTEGER NOT NULL CHECK (fiscal_year BETWEEN 2000 AND 9999),
    account_code  TEXT NOT NULL REFERENCES accounts(code) ON UPDATE RESTRICT ON DELETE RESTRICT,
    aux_item_id   INTEGER NOT NULL DEFAULT 0 CHECK (aux_item_id >= 0),
    opening_cents INTEGER NOT NULL,
    updated_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (fiscal_year, account_code, aux_item_id)
) STRICT;

-- Read-only monthly opening snapshots. They are always recomputed from the
-- fiscal-year opening_balances row plus POSTED vouchers before the month.
CREATE TABLE IF NOT EXISTS monthly_opening_records (
    period        TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),
    fiscal_year   INTEGER NOT NULL CHECK (fiscal_year BETWEEN 2000 AND 9999),
    account_code  TEXT NOT NULL REFERENCES accounts(code) ON UPDATE RESTRICT ON DELETE RESTRICT,
    aux_item_id   INTEGER NOT NULL DEFAULT 0 CHECK (aux_item_id >= 0),
    opening_cents INTEGER NOT NULL,
    recorded_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (period, account_code, aux_item_id),
    CHECK (fiscal_year = CAST(substr(period, 1, 4) AS INTEGER))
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

-- M10 customer-company trading ledger. Customer identity is shared with
-- aux_items(aux_type='customer') so vouchers and the trading ledger use one
-- customer master file; this table stores the extra profile fields.
CREATE TABLE IF NOT EXISTS customer_companies (
    aux_item_id  INTEGER NOT NULL PRIMARY KEY
                 REFERENCES aux_items(id) ON UPDATE RESTRICT ON DELETE RESTRICT,
    contact_name TEXT NOT NULL DEFAULT '',
    phone        TEXT NOT NULL DEFAULT '',
    remark       TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
) STRICT;

-- One persistent lifetime record per customer company. It never resets at a
-- month or fiscal-year boundary. Triggers below keep it exactly equal to the
-- sum of customer_trades and customer_cash_flows in the same transaction.
CREATE TABLE IF NOT EXISTS customer_company_totals (
    customer_id           INTEGER NOT NULL PRIMARY KEY
                          REFERENCES customer_companies(aux_item_id) ON UPDATE RESTRICT ON DELETE RESTRICT,
    continuous_total_cents INTEGER NOT NULL DEFAULT 0 CHECK (continuous_total_cents >= 0),
    total_sales_cents     INTEGER NOT NULL DEFAULT 0 CHECK (total_sales_cents >= 0),
    total_purchases_cents INTEGER NOT NULL DEFAULT 0 CHECK (total_purchases_cents >= 0),
    total_freight_cents   INTEGER NOT NULL DEFAULT 0 CHECK (total_freight_cents >= 0),
    total_cost_cents      INTEGER NOT NULL DEFAULT 0 CHECK (total_cost_cents >= 0),
    total_profit_cents    INTEGER NOT NULL DEFAULT 0,
    total_cash_in_cents   INTEGER NOT NULL DEFAULT 0 CHECK (total_cash_in_cents >= 0),
    total_cash_out_cents  INTEGER NOT NULL DEFAULT 0 CHECK (total_cash_out_cents >= 0),
    receivable_cents      INTEGER NOT NULL DEFAULT 0,
    payable_cents         INTEGER NOT NULL DEFAULT 0,
    updated_at            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK (continuous_total_cents = total_sales_cents + total_purchases_cents),
    CHECK (receivable_cents = total_sales_cents - total_cash_in_cents),
    CHECK (payable_cents = total_purchases_cents - total_cash_out_cents)
) STRICT;

CREATE TABLE IF NOT EXISTS customer_trades (
    id                INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    customer_id       INTEGER NOT NULL REFERENCES customer_companies(aux_item_id) ON UPDATE RESTRICT ON DELETE RESTRICT,
    fiscal_year       INTEGER NOT NULL CHECK (fiscal_year BETWEEN 2000 AND 9999),
    period            TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),
    trade_date        TEXT NOT NULL CHECK (trade_date GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]-[0-3][0-9]'),
    trade_type        TEXT NOT NULL CHECK (trade_type IN ('BUY', 'SELL')),
    product_code      TEXT NOT NULL DEFAULT '',
    product_name      TEXT NOT NULL CHECK (length(trim(product_name)) > 0),
    unit              TEXT NOT NULL DEFAULT '',
    quantity          INTEGER NOT NULL CHECK (quantity > 0),
    unit_price_cents  INTEGER NOT NULL CHECK (unit_price_cents >= 0),
    total_amount_cents INTEGER NOT NULL CHECK (total_amount_cents = quantity * unit_price_cents),
    freight_cents     INTEGER NOT NULL DEFAULT 0 CHECK (freight_cents >= 0),
    cost_cents        INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    profit_cents      INTEGER NOT NULL CHECK (
                          profit_cents = CASE
                              WHEN trade_type = 'SELL' THEN total_amount_cents - cost_cents - freight_cents
                              ELSE 0
                          END
                      ),
    note              TEXT NOT NULL DEFAULT '',
    created_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK (period = substr(trade_date, 1, 7)),
    CHECK (fiscal_year = CAST(substr(trade_date, 1, 4) AS INTEGER)),
    CHECK (trade_type = 'SELL' OR cost_cents = 0)
) STRICT;

CREATE INDEX IF NOT EXISTS idx_customer_trades_customer_date
    ON customer_trades(customer_id, trade_date, id);
CREATE INDEX IF NOT EXISTS idx_customer_trades_period
    ON customer_trades(period, customer_id);

CREATE TABLE IF NOT EXISTS inventory_opening (
    product_name TEXT NOT NULL CHECK (length(trim(product_name)) > 0),
    unit TEXT NOT NULL DEFAULT '',
    quantity INTEGER NOT NULL CHECK (quantity >= 0),
    PRIMARY KEY (product_name, unit)
) STRICT;

CREATE TABLE IF NOT EXISTS customer_cash_flows (
    id           INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    customer_id  INTEGER NOT NULL REFERENCES customer_companies(aux_item_id) ON UPDATE RESTRICT ON DELETE RESTRICT,
    trade_id     INTEGER REFERENCES customer_trades(id) ON UPDATE RESTRICT ON DELETE SET NULL,
    fiscal_year  INTEGER NOT NULL CHECK (fiscal_year BETWEEN 2000 AND 9999),
    period       TEXT NOT NULL CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),
    flow_date    TEXT NOT NULL CHECK (flow_date GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]-[0-3][0-9]'),
    direction    TEXT NOT NULL CHECK (direction IN ('IN', 'OUT')),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    flow_type    TEXT NOT NULL DEFAULT 'PAYMENT'
                 CHECK (flow_type IN ('PAYMENT', 'REFUND', 'ADJUSTMENT', 'OTHER')),
    note         TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK (period = substr(flow_date, 1, 7)),
    CHECK (fiscal_year = CAST(substr(flow_date, 1, 4) AS INTEGER))
) STRICT;

CREATE INDEX IF NOT EXISTS idx_customer_cash_flows_customer_date
    ON customer_cash_flows(customer_id, flow_date, id);
CREATE INDEX IF NOT EXISTS idx_customer_cash_flows_period
    ON customer_cash_flows(period, customer_id);
CREATE INDEX IF NOT EXISTS idx_customer_cash_flows_trade
    ON customer_cash_flows(trade_id);

-- Every customer auxiliary archive automatically gets a company profile and a
-- zero-valued lifetime totals row.
CREATE TRIGGER IF NOT EXISTS trg_aux_items_customer_company
AFTER INSERT ON aux_items
WHEN NEW.aux_type = 'customer'
BEGIN
    INSERT INTO customer_companies (aux_item_id) VALUES (NEW.id);
    INSERT INTO customer_company_totals (customer_id) VALUES (NEW.id);
END;

-- Lifetime totals: trade inserts add, deletes subtract, updates move deltas.
CREATE TRIGGER IF NOT EXISTS trg_customer_trades_totals_ai
AFTER INSERT ON customer_trades
BEGIN
    UPDATE customer_company_totals
    SET continuous_total_cents = continuous_total_cents + NEW.total_amount_cents,
        total_sales_cents = total_sales_cents
            + CASE WHEN NEW.trade_type = 'SELL' THEN NEW.total_amount_cents ELSE 0 END,
        total_purchases_cents = total_purchases_cents
            + CASE WHEN NEW.trade_type = 'BUY' THEN NEW.total_amount_cents ELSE 0 END,
        total_freight_cents = total_freight_cents + NEW.freight_cents,
        total_cost_cents = total_cost_cents
            + CASE WHEN NEW.trade_type = 'SELL' THEN NEW.cost_cents ELSE 0 END,
        total_profit_cents = total_profit_cents + NEW.profit_cents,
        receivable_cents = receivable_cents
            + CASE WHEN NEW.trade_type = 'SELL' THEN NEW.total_amount_cents ELSE 0 END,
        payable_cents = payable_cents
            + CASE WHEN NEW.trade_type = 'BUY' THEN NEW.total_amount_cents ELSE 0 END,
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE customer_id = NEW.customer_id;
END;

CREATE TRIGGER IF NOT EXISTS trg_customer_trades_totals_ad
AFTER DELETE ON customer_trades
BEGIN
    UPDATE customer_company_totals
    SET continuous_total_cents = continuous_total_cents - OLD.total_amount_cents,
        total_sales_cents = total_sales_cents
            - CASE WHEN OLD.trade_type = 'SELL' THEN OLD.total_amount_cents ELSE 0 END,
        total_purchases_cents = total_purchases_cents
            - CASE WHEN OLD.trade_type = 'BUY' THEN OLD.total_amount_cents ELSE 0 END,
        total_freight_cents = total_freight_cents - OLD.freight_cents,
        total_cost_cents = total_cost_cents
            - CASE WHEN OLD.trade_type = 'SELL' THEN OLD.cost_cents ELSE 0 END,
        total_profit_cents = total_profit_cents - OLD.profit_cents,
        receivable_cents = receivable_cents
            - CASE WHEN OLD.trade_type = 'SELL' THEN OLD.total_amount_cents ELSE 0 END,
        payable_cents = payable_cents
            - CASE WHEN OLD.trade_type = 'BUY' THEN OLD.total_amount_cents ELSE 0 END,
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE customer_id = OLD.customer_id;
END;

CREATE TRIGGER IF NOT EXISTS trg_customer_trades_totals_au
AFTER UPDATE ON customer_trades
BEGIN
    UPDATE customer_company_totals
    SET continuous_total_cents = continuous_total_cents - OLD.total_amount_cents,
        total_sales_cents = total_sales_cents
            - CASE WHEN OLD.trade_type = 'SELL' THEN OLD.total_amount_cents ELSE 0 END,
        total_purchases_cents = total_purchases_cents
            - CASE WHEN OLD.trade_type = 'BUY' THEN OLD.total_amount_cents ELSE 0 END,
        total_freight_cents = total_freight_cents - OLD.freight_cents,
        total_cost_cents = total_cost_cents
            - CASE WHEN OLD.trade_type = 'SELL' THEN OLD.cost_cents ELSE 0 END,
        total_profit_cents = total_profit_cents - OLD.profit_cents,
        receivable_cents = receivable_cents
            - CASE WHEN OLD.trade_type = 'SELL' THEN OLD.total_amount_cents ELSE 0 END,
        payable_cents = payable_cents
            - CASE WHEN OLD.trade_type = 'BUY' THEN OLD.total_amount_cents ELSE 0 END,
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE customer_id = OLD.customer_id;

    UPDATE customer_company_totals
    SET continuous_total_cents = continuous_total_cents + NEW.total_amount_cents,
        total_sales_cents = total_sales_cents
            + CASE WHEN NEW.trade_type = 'SELL' THEN NEW.total_amount_cents ELSE 0 END,
        total_purchases_cents = total_purchases_cents
            + CASE WHEN NEW.trade_type = 'BUY' THEN NEW.total_amount_cents ELSE 0 END,
        total_freight_cents = total_freight_cents + NEW.freight_cents,
        total_cost_cents = total_cost_cents
            + CASE WHEN NEW.trade_type = 'SELL' THEN NEW.cost_cents ELSE 0 END,
        total_profit_cents = total_profit_cents + NEW.profit_cents,
        receivable_cents = receivable_cents
            + CASE WHEN NEW.trade_type = 'SELL' THEN NEW.total_amount_cents ELSE 0 END,
        payable_cents = payable_cents
            + CASE WHEN NEW.trade_type = 'BUY' THEN NEW.total_amount_cents ELSE 0 END,
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE customer_id = NEW.customer_id;
END;

-- Lifetime totals: customer receipts (IN) reduce receivable; payments (OUT)
-- reduce payable. Overpayments naturally leave a negative balance.
CREATE TRIGGER IF NOT EXISTS trg_customer_cash_flows_totals_ai
AFTER INSERT ON customer_cash_flows
BEGIN
    UPDATE customer_company_totals
    SET total_cash_in_cents = total_cash_in_cents
            + CASE WHEN NEW.direction = 'IN' THEN NEW.amount_cents ELSE 0 END,
        total_cash_out_cents = total_cash_out_cents
            + CASE WHEN NEW.direction = 'OUT' THEN NEW.amount_cents ELSE 0 END,
        receivable_cents = receivable_cents
            - CASE WHEN NEW.direction = 'IN' THEN NEW.amount_cents ELSE 0 END,
        payable_cents = payable_cents
            - CASE WHEN NEW.direction = 'OUT' THEN NEW.amount_cents ELSE 0 END,
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE customer_id = NEW.customer_id;
END;

CREATE TRIGGER IF NOT EXISTS trg_customer_cash_flows_totals_ad
AFTER DELETE ON customer_cash_flows
BEGIN
    UPDATE customer_company_totals
    SET total_cash_in_cents = total_cash_in_cents
            - CASE WHEN OLD.direction = 'IN' THEN OLD.amount_cents ELSE 0 END,
        total_cash_out_cents = total_cash_out_cents
            - CASE WHEN OLD.direction = 'OUT' THEN OLD.amount_cents ELSE 0 END,
        receivable_cents = receivable_cents
            + CASE WHEN OLD.direction = 'IN' THEN OLD.amount_cents ELSE 0 END,
        payable_cents = payable_cents
            + CASE WHEN OLD.direction = 'OUT' THEN OLD.amount_cents ELSE 0 END,
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE customer_id = OLD.customer_id;
END;

CREATE TRIGGER IF NOT EXISTS trg_customer_cash_flows_totals_au
AFTER UPDATE ON customer_cash_flows
BEGIN
    UPDATE customer_company_totals
    SET total_cash_in_cents = total_cash_in_cents
            - CASE WHEN OLD.direction = 'IN' THEN OLD.amount_cents ELSE 0 END,
        total_cash_out_cents = total_cash_out_cents
            - CASE WHEN OLD.direction = 'OUT' THEN OLD.amount_cents ELSE 0 END,
        receivable_cents = receivable_cents
            + CASE WHEN OLD.direction = 'IN' THEN OLD.amount_cents ELSE 0 END,
        payable_cents = payable_cents
            + CASE WHEN OLD.direction = 'OUT' THEN OLD.amount_cents ELSE 0 END,
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE customer_id = OLD.customer_id;

    UPDATE customer_company_totals
    SET total_cash_in_cents = total_cash_in_cents
            + CASE WHEN NEW.direction = 'IN' THEN NEW.amount_cents ELSE 0 END,
        total_cash_out_cents = total_cash_out_cents
            + CASE WHEN NEW.direction = 'OUT' THEN NEW.amount_cents ELSE 0 END,
        receivable_cents = receivable_cents
            - CASE WHEN NEW.direction = 'IN' THEN NEW.amount_cents ELSE 0 END,
        payable_cents = payable_cents
            - CASE WHEN NEW.direction = 'OUT' THEN NEW.amount_cents ELSE 0 END,
        updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE customer_id = NEW.customer_id;
END;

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
