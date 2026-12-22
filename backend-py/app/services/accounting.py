from __future__ import annotations

import json
import sqlite3
from typing import Any

from app.db.connection import transaction
from app.domain.accounting_engine.engine import (
    AccountingError,
    AccountInfo,
    cash_leaf_codes,
    opening_raw,
    parse_account,
    period_end,
    split_raw,
    validate_date_and_period,
    validate_period,
    validate_voucher_lines,
)
from app.services.ledger_manager import utc_now


def rows(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def one(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row is not None else None


def insert_audit(
    conn: sqlite3.Connection,
    action: str,
    entity_type: str,
    entity_id: Any,
    period: str | None,
    actor: str,
    detail: Any = None,
) -> None:
    conn.execute(
        "INSERT INTO audit_logs(action, entity_type, entity_id, period, actor, detail) VALUES (?, ?, ?, ?, ?, ?)",
        (
            action,
            entity_type,
            str(entity_id),
            period,
            actor or "",
            json.dumps(detail if detail is not None else {}, ensure_ascii=False),
        ),
    )


def account_infos(conn: sqlite3.Connection) -> list[AccountInfo]:
    return [parse_account(row) for row in rows(conn, "SELECT * FROM accounts ORDER BY code")]


def aux_item_map(conn: sqlite3.Connection) -> dict[int, dict[str, Any]]:
    return {int(item["id"]): item for item in rows(conn, "SELECT * FROM aux_items")}


def cash_flow_codes(conn: sqlite3.Connection) -> set[str]:
    return {row["code"] for row in rows(conn, "SELECT code FROM cash_flow_items")}


def account_response(row: dict[str, Any]) -> dict[str, Any]:
    result = dict(row)
    result["is_leaf"] = bool(result["is_leaf"])
    result["is_active"] = bool(result["is_active"])
    result["aux_types"] = json.loads(result.get("aux_types") or "[]")
    return result


def list_accounts(
    conn: sqlite3.Connection, category: str | None = None, active_only: bool = True
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM accounts WHERE 1=1"
    params: list[Any] = []
    if category:
        sql += " AND category = ?"
        params.append(category)
    if active_only:
        sql += " AND is_active = 1"
    sql += " ORDER BY code"
    return [account_response(row) for row in rows(conn, sql, tuple(params))]


def get_account(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = one(conn, "SELECT * FROM accounts WHERE code = ?", (code,))
    if row is None:
        raise AccountingError("ACCOUNT_NOT_FOUND", f"科目 {code} 不存在", status_code=404)
    return account_response(row)


def create_account(conn: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    code = payload["code"]
    if one(conn, "SELECT code FROM accounts WHERE code = ?", (code,)):
        raise AccountingError("ACCOUNT_EXISTS", f"科目编码 {code} 已存在", status_code=409)
    parent_code = payload.get("parent_code")
    if parent_code:
        parent = one(conn, "SELECT * FROM accounts WHERE code = ?", (parent_code,))
        if parent is None:
            raise AccountingError("PARENT_ACCOUNT_NOT_FOUND", f"上级科目 {parent_code} 不存在")
        if not code.startswith(parent_code):
            raise AccountingError("ACCOUNT_CODE_PREFIX", "子科目编码必须以父科目编码开头")
        if parent["category"] != payload["category"]:
            raise AccountingError("ACCOUNT_CATEGORY_MISMATCH", "子科目类别必须与上级科目一致")
        if one(
            conn,
            "SELECT 1 FROM voucher_lines WHERE account_code = ? UNION ALL "
            "SELECT 1 FROM opening_balances WHERE account_code = ? LIMIT 1",
            (parent_code, parent_code),
        ):
            raise AccountingError("ACCOUNT_HAS_ACTIVITY", "上级科目已有凭证或期初余额，不能再新增下级科目", status_code=409)
        if one(conn, "SELECT 1 FROM voucher_template_lines WHERE account_code = ? LIMIT 1", (parent_code,)):
            raise AccountingError("ACCOUNT_HAS_ACTIVITY", "上级科目已被常用凭证模板引用，不能再新增下级科目", status_code=409)
    if payload.get("aux_types") and not payload.get("is_active", True):
        # Inactive accounts may retain their configuration; no extra restriction here.
        pass
    now = utc_now()
    with transaction(conn):
        conn.execute(
            "INSERT INTO accounts(code, name, parent_code, category, direction, is_leaf, aux_types, is_active, created_at) "
            "VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)",
            (
                code,
                payload["name"],
                parent_code,
                payload["category"],
                int(payload["direction"]),
                json.dumps(payload.get("aux_types") or [], ensure_ascii=False, separators=(",", ":")),
                int(payload.get("is_active", True)),
                now,
            ),
        )
        if parent_code:
            conn.execute("UPDATE accounts SET is_leaf = 0 WHERE code = ?", (parent_code,))
        insert_audit(conn, "ACCOUNT_CREATE", "account", code, None, "system", {"name": payload["name"]})
    return get_account(conn, code)


def update_account(conn: sqlite3.Connection, code: str, payload: dict[str, Any]) -> dict[str, Any]:
    account = get_account(conn, code)
    changes = {key: value for key, value in payload.items() if value is not None}
    if "aux_types" in changes and changes["aux_types"] != account["aux_types"]:
        has_activity = one(
            conn,
            "SELECT 1 FROM voucher_lines WHERE account_code = ? UNION ALL "
            "SELECT 1 FROM opening_balances WHERE account_code = ? LIMIT 1",
            (code, code),
        )
        if has_activity:
            raise AccountingError("ACCOUNT_HAS_ACTIVITY", "科目已有凭证或期初余额，不能修改辅助核算配置", status_code=409)
        if account["is_leaf"] is False and changes["aux_types"]:
            raise AccountingError("AUX_NOT_ALLOWED", "非末级科目不能启用辅助核算")
    with transaction(conn):
        conn.execute(
            "UPDATE accounts SET name = ?, aux_types = ?, is_active = ? WHERE code = ?",
            (
                changes.get("name", account["name"]),
                json.dumps(changes.get("aux_types", account["aux_types"]), ensure_ascii=False, separators=(",", ":")),
                int(changes.get("is_active", account["is_active"])),
                code,
            ),
        )
        insert_audit(conn, "ACCOUNT_UPDATE", "account", code, None, "system", changes)
    return get_account(conn, code)


def list_aux_items(
    conn: sqlite3.Connection, aux_type: str | None = None, active_only: bool = True
) -> list[dict[str, Any]]:
    sql = "SELECT id, aux_type, code, name, is_active, created_at FROM aux_items WHERE 1=1"
    params: list[Any] = []
    if aux_type:
        sql += " AND aux_type = ?"
        params.append(aux_type)
    if active_only:
        sql += " AND is_active = 1"
    sql += " ORDER BY aux_type, code, id"
    result = rows(conn, sql, tuple(params))
    for item in result:
        item["is_active"] = bool(item["is_active"])
    return result


def get_aux_item(conn: sqlite3.Connection, item_id: int) -> dict[str, Any]:
    row = one(conn, "SELECT id, aux_type, code, name, is_active, created_at FROM aux_items WHERE id = ?", (item_id,))
    if row is None:
        raise AccountingError("AUX_NOT_FOUND", f"辅助核算项 {item_id} 不存在", status_code=404)
    row["is_active"] = bool(row["is_active"])
    return row


def create_aux_item(conn: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    if one(
        conn,
        "SELECT 1 FROM aux_items WHERE aux_type = ? AND code = ?",
        (payload["aux_type"], payload["code"]),
    ):
        raise AccountingError("AUX_CODE_EXISTS", "同一辅助核算类型下编码已存在", status_code=409)
    with transaction(conn):
        cursor = conn.execute(
            "INSERT INTO aux_items(aux_type, code, name, is_active, created_at) VALUES (?, ?, ?, ?, ?)",
            (payload["aux_type"], payload["code"], payload["name"], int(payload.get("is_active", True)), utc_now()),
        )
        item_id = int(cursor.lastrowid)
        insert_audit(conn, "AUX_CREATE", "aux_item", item_id, None, "system", payload)
    return get_aux_item(conn, item_id)


def update_aux_item(conn: sqlite3.Connection, item_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    item = get_aux_item(conn, item_id)
    changes = {key: value for key, value in payload.items() if value is not None}
    with transaction(conn):
        conn.execute(
            "UPDATE aux_items SET name = ?, is_active = ? WHERE id = ?",
            (changes.get("name", item["name"]), int(changes.get("is_active", item["is_active"])), item_id),
        )
        insert_audit(conn, "AUX_UPDATE", "aux_item", item_id, None, "system", changes)
    return get_aux_item(conn, item_id)


def _check_aux_for_account(account: AccountInfo, aux_item_id: int | None, items: dict[int, dict[str, Any]]) -> None:
    if account.aux_types:
        if aux_item_id is None:
            raise AccountingError("AUX_REQUIRED", f"科目 {account.code} {account.name} 必须指定辅助核算项")
        item = items.get(int(aux_item_id))
        if item is None:
            raise AccountingError("AUX_NOT_FOUND", f"辅助核算项 {aux_item_id} 不存在")
        if not item["is_active"]:
            raise AccountingError("AUX_INACTIVE", f"辅助核算项 {item['name']} 已停用")
        if item["aux_type"] not in account.aux_types:
            raise AccountingError("AUX_TYPE_MISMATCH", "辅助核算类型与科目要求不一致")
    elif aux_item_id is not None:
        raise AccountingError("AUX_NOT_ALLOWED", f"科目 {account.code} 未启用辅助核算")


def _opening_view(conn: sqlite3.Connection, fiscal_year: int) -> dict[str, Any]:
    items = rows(
        conn,
        """
        SELECT ob.account_code, CASE WHEN ob.aux_item_id = 0 THEN NULL ELSE ob.aux_item_id END AS aux_item_id,
               ob.opening_cents, a.direction
        FROM opening_balances ob JOIN accounts a ON a.code = ob.account_code
        WHERE ob.fiscal_year = ? ORDER BY ob.account_code, ob.aux_item_id
        """,
        (fiscal_year,),
    )
    debit_total = 0
    credit_total = 0
    result_items = []
    for item in items:
        raw = opening_raw(int(item["opening_cents"]), int(item["direction"]))
        d, c = split_raw(raw)
        debit_total += d
        credit_total += c
        result_items.append(
            {
                "account_code": item["account_code"],
                "aux_item_id": item["aux_item_id"],
                "opening_cents": int(item["opening_cents"]),
            }
        )
    return {
        "fiscal_year": fiscal_year,
        "items": result_items,
        "summary": {
            "debit_total_cents": debit_total,
            "credit_total_cents": credit_total,
            "difference_cents": debit_total - credit_total,
            "balanced": debit_total == credit_total,
        },
    }


def get_opening_balances(conn: sqlite3.Connection, fiscal_year: int) -> dict[str, Any]:
    if not 2000 <= fiscal_year <= 9999:
        raise AccountingError("INVALID_FISCAL_YEAR", "会计年度超出有效范围")
    return _opening_view(conn, fiscal_year)


def replace_opening_balances(conn: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    fiscal_year = int(payload["fiscal_year"])
    if not 2000 <= fiscal_year <= 9999:
        raise AccountingError("INVALID_FISCAL_YEAR", "会计年度超出有效范围")
    if one(
        conn,
        "SELECT 1 FROM vouchers WHERE status = 'POSTED' AND period >= ? LIMIT 1",
        (f"{fiscal_year}-01",),
    ):
        raise AccountingError("OPENING_LOCKED", "该年度或更晚年度已有已过账凭证，不能再修改年度期初余额", status_code=409)
    infos, aux_map, _ = account_infos(conn), aux_item_map(conn), None
    accounts = {info.code: info for info in infos}
    normalized: dict[tuple[str, int], int] = {}
    for item in payload["items"]:
        code = item["account_code"]
        account = accounts.get(code)
        if account is None:
            raise AccountingError("ACCOUNT_NOT_FOUND", f"科目 {code} 不存在")
        if not account.is_leaf:
            raise AccountingError("ACCOUNT_NOT_LEAF", f"科目 {code} {account.name} 不是末级科目")
        if not account.is_active:
            raise AccountingError("ACCOUNT_INACTIVE", f"科目 {code} {account.name} 已停用")
        aux_id = item.get("aux_item_id")
        _check_aux_for_account(account, aux_id, aux_map)
        key = (code, int(aux_id) if aux_id is not None else 0)
        if key in normalized:
            raise AccountingError("DUPLICATE_OPENING_ROW", f"科目 {code} 的辅助项期初余额重复")
        if not isinstance(item.get("opening_cents"), int):
            raise AccountingError("INVALID_AMOUNT", "期初余额必须为整数分")
        normalized[key] = int(item["opening_cents"])
    now = utc_now()
    with transaction(conn):
        conn.execute("DELETE FROM opening_balances WHERE fiscal_year = ?", (fiscal_year,))
        for (code, aux_id), amount in normalized.items():
            conn.execute(
                "INSERT INTO opening_balances(fiscal_year, account_code, aux_item_id, opening_cents, updated_at) VALUES (?, ?, ?, ?, ?)",
                (fiscal_year, code, aux_id, amount, now),
            )
        # Annual openings are the source for monthly snapshots. Invalidate snapshots
        # of the edited year; they will be rebuilt from source next time.
        conn.execute("DELETE FROM monthly_opening_records WHERE fiscal_year = ?", (fiscal_year,))
        insert_audit(conn, "OPENING_REPLACE", "opening_balance", fiscal_year, None, "system", {"row_count": len(normalized)})
    return _opening_view(conn, fiscal_year)


def _monthly_view(conn: sqlite3.Connection, period: str) -> dict[str, Any] | None:
    record = one(conn, "SELECT MIN(recorded_at) AS recorded_at FROM monthly_opening_records WHERE period = ?", (period,))
    if record is None or record["recorded_at"] is None:
        return None
    items = rows(
        conn,
        """
        SELECT mr.account_code, CASE WHEN mr.aux_item_id = 0 THEN NULL ELSE mr.aux_item_id END AS aux_item_id,
               mr.opening_cents, a.direction
        FROM monthly_opening_records mr JOIN accounts a ON a.code = mr.account_code
        WHERE mr.period = ? ORDER BY mr.account_code, mr.aux_item_id
        """,
        (period,),
    )
    debit_total = 0
    credit_total = 0
    result_items = []
    for item in items:
        raw = opening_raw(int(item["opening_cents"]), int(item["direction"]))
        d, c = split_raw(raw)
        debit_total += d
        credit_total += c
        result_items.append(
            {"account_code": item["account_code"], "aux_item_id": item["aux_item_id"], "opening_cents": int(item["opening_cents"])}
        )
    return {
        "fiscal_year": int(period[:4]),
        "period": period,
        "items": result_items,
        "summary": {
            "debit_total_cents": debit_total,
            "credit_total_cents": credit_total,
            "difference_cents": debit_total - credit_total,
            "balanced": debit_total == credit_total,
        },
        "recorded_at": record["recorded_at"],
    }


def get_monthly_opening(conn: sqlite3.Connection, period: str) -> dict[str, Any]:
    validate_period(period)
    view = _monthly_view(conn, period)
    if view is None:
        raise AccountingError("MONTH_OPENING_NOT_FOUND", f"月度期初快照 {period} 尚未生成", status_code=404)
    return view


def rebuild_monthly_opening(conn: sqlite3.Connection, period: str) -> dict[str, Any]:
    validate_period(period)
    fiscal_year = int(period[:4])
    infos = account_infos(conn)
    accounts = {info.code: info for info in infos}
    annual_items = _opening_view(conn, fiscal_year)["items"]
    amounts: dict[tuple[str, int], int] = {}
    for item in annual_items:
        account = accounts[item["account_code"]]
        raw = opening_raw(int(item["opening_cents"]), account.direction)
        amounts[(item["account_code"], int(item["aux_item_id"] or 0))] = raw
    # Add posted movements from January through the day before the target month.
    movement_rows = rows(
        conn,
        """
        SELECT vl.account_code, COALESCE(vl.aux_item_id, 0) AS aux_item_id,
               SUM(vl.debit_cents - vl.credit_cents) AS raw
        FROM voucher_lines vl JOIN vouchers v ON v.id = vl.voucher_id
        WHERE v.status = 'POSTED' AND v.period >= ? AND v.period < ?
        GROUP BY vl.account_code, COALESCE(vl.aux_item_id, 0)
        """,
        (f"{fiscal_year}-01", period),
    )
    keys: set[tuple[str, int]] = set(amounts)
    for row in movement_rows:
        key = (row["account_code"], int(row["aux_item_id"]))
        keys.add(key)
    if period != f"{fiscal_year}-01":
        for code, aux_id in keys:
            amounts[(code, aux_id)] = amounts.get((code, aux_id), 0) + sum(
                int(r["raw"]) for r in movement_rows if r["account_code"] == code and int(r["aux_item_id"]) == aux_id
            )
    now = utc_now()
    with transaction(conn):
        conn.execute("DELETE FROM monthly_opening_records WHERE period = ?", (period,))
        for (code, aux_id), raw in amounts.items():
            natural = raw * accounts[code].direction
            if natural == 0:
                continue
            conn.execute(
                "INSERT INTO monthly_opening_records(period, fiscal_year, account_code, aux_item_id, opening_cents, recorded_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (period, fiscal_year, code, aux_id, natural, now),
            )
    view = _monthly_view(conn, period)
    assert view is not None
    return view


def _ensure_period(conn: sqlite3.Connection, period: str) -> None:
    conn.execute("INSERT OR IGNORE INTO accounting_periods(period, is_closed) VALUES (?, 0)", (period,))


def _period_locked(conn: sqlite3.Connection, period: str) -> bool:
    return one(conn, "SELECT 1 AS hit FROM accounting_periods WHERE is_closed = 1 AND period >= ? LIMIT 1", (period,)) is not None


def _require_open_period(conn: sqlite3.Connection, period: str) -> None:
    if _period_locked(conn, period):
        raise AccountingError("PERIOD_CLOSED", f"期间 {period} 已结账（或存在更晚已结账期间），禁止修改", status_code=409)


def list_periods(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    result = rows(conn, "SELECT period, is_closed, closed_at FROM accounting_periods ORDER BY period")
    for item in result:
        item["is_closed"] = bool(item["is_closed"])
    return result


def _trial_summary_for_year(conn: sqlite3.Connection, fiscal_year: int) -> dict[str, Any]:
    return _opening_view(conn, fiscal_year)["summary"]


def _normalize_lines(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "summary": line["summary"],
            "account_code": line["account_code"],
            "aux_item_id": line.get("aux_item_id"),
            "debit_cents": int(line.get("debit_cents", 0)),
            "credit_cents": int(line.get("credit_cents", 0)),
            "cash_flow_code": line.get("cash_flow_code"),
        }
        for line in lines
    ]


def _validate_voucher_payload(conn: sqlite3.Connection, payload: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    try:
        voucher_date, period = validate_date_and_period(payload["voucher_date"])
    except KeyError as exc:
        raise AccountingError("INVALID_DATE", "缺少凭证日期") from exc
    lines = _normalize_lines(payload["lines"])
    validate_voucher_lines(account_infos(conn), aux_item_map(conn), lines, cash_flow_codes(conn))
    return voucher_date, lines


def _voucher_summary(conn: sqlite3.Connection, voucher_id: int) -> dict[str, Any]:
    row = one(
        conn,
        """
        SELECT v.*, COUNT(vl.id) AS line_count,
               COALESCE(SUM(vl.debit_cents), 0) AS debit_total_cents,
               COALESCE(SUM(vl.credit_cents), 0) AS credit_total_cents,
               (SELECT vl2.summary FROM voucher_lines vl2 WHERE vl2.voucher_id = v.id ORDER BY vl2.line_no LIMIT 1) AS summary
        FROM vouchers v LEFT JOIN voucher_lines vl ON vl.voucher_id = v.id
        WHERE v.id = ? GROUP BY v.id
        """,
        (voucher_id,),
    )
    if row is None:
        raise AccountingError("VOUCHER_NOT_FOUND", f"凭证 {voucher_id} 不存在", status_code=404)
    return {
        "id": row["id"],
        "period": row["period"],
        "voucher_word": row["voucher_word"],
        "voucher_no": row["voucher_no"],
        "voucher_date": row["voucher_date"],
        "status": row["status"],
        "prepared_by": row["prepared_by"],
        "audited_by": row["audited_by"],
        "audited_at": row["audited_at"],
        "posted_at": row["posted_at"],
        "attachment_cnt": row["attachment_cnt"],
        "attachment_path": row["attachment_path"],
        "reversal_of_id": row["reversal_of_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "line_count": int(row["line_count"]),
        "debit_total_cents": int(row["debit_total_cents"]),
        "credit_total_cents": int(row["credit_total_cents"]),
        "summary": row["summary"] or "",
    }


def get_voucher(conn: sqlite3.Connection, voucher_id: int) -> dict[str, Any]:
    result = _voucher_summary(conn, voucher_id)
    result["lines"] = rows(
        conn,
        "SELECT id, voucher_id, line_no, summary, account_code, aux_item_id, debit_cents, credit_cents, cash_flow_code "
        "FROM voucher_lines WHERE voucher_id = ? ORDER BY line_no",
        (voucher_id,),
    )
    return result


def _next_voucher_no(conn: sqlite3.Connection, period: str, voucher_word: str) -> int:
    row = one(
        conn,
        "SELECT COALESCE(MAX(voucher_no), 0) + 1 AS next_no FROM vouchers WHERE period = ? AND voucher_word = ?",
        (period, voucher_word),
    )
    return int(row["next_no"]) if row else 1


def next_voucher_number(conn: sqlite3.Connection, period: str, voucher_word: str) -> dict[str, Any]:
    validate_period(period)
    return {"period": period, "voucher_word": voucher_word, "voucher_no": _next_voucher_no(conn, period, voucher_word)}


def _voucher_no_available(conn: sqlite3.Connection, period: str, word: str, number: int, exclude_id: int | None = None) -> bool:
    sql = "SELECT id FROM vouchers WHERE period = ? AND voucher_word = ? AND voucher_no = ?"
    params: list[Any] = [period, word, number]
    if exclude_id is not None:
        sql += " AND id <> ?"
        params.append(exclude_id)
    return one(conn, sql, tuple(params)) is None


def _insert_voucher_tx(
    conn: sqlite3.Connection,
    payload: dict[str, Any],
    *,
    source: str = "MANUAL",
    actor: str | None = None,
) -> int:
    """Validate and insert a DRAFT voucher inside the caller's open transaction."""
    voucher_date, lines = _validate_voucher_payload(conn, payload)
    period = voucher_date[:7]
    word = payload.get("voucher_word", "记")
    if word not in ("记", "收", "付", "转"):
        raise AccountingError("INVALID_VOUCHER_WORD", "凭证字只能为记、收、付、转")
    _require_open_period(conn, period)
    if payload.get("voucher_no") is None:
        number = _next_voucher_no(conn, period, word)
    else:
        number = int(payload["voucher_no"])
        if not _voucher_no_available(conn, period, word, number):
            raise AccountingError("VOUCHER_NO_EXISTS", f"{period} {word}字第 {number} 号已被占用", status_code=409)
    prepared_by = payload.get("prepared_by") or actor or ""
    now = utc_now()
    _ensure_period(conn, period)
    cursor = conn.execute(
        "INSERT INTO vouchers(period, voucher_word, voucher_no, voucher_date, status, source, prepared_by, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, 'DRAFT', ?, ?, ?, ?)",
        (period, word, number, voucher_date, source, prepared_by, now, now),
    )
    voucher_id = int(cursor.lastrowid)
    for line_no, line in enumerate(lines, start=1):
        conn.execute(
            "INSERT INTO voucher_lines(voucher_id, line_no, summary, account_code, aux_item_id, debit_cents, credit_cents, cash_flow_code) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                voucher_id,
                line_no,
                line["summary"],
                line["account_code"],
                line["aux_item_id"],
                line["debit_cents"],
                line["credit_cents"],
                line["cash_flow_code"],
            ),
        )
    insert_audit(conn, "VOUCHER_CREATE", "voucher", voucher_id, period, prepared_by, {"source": source, "number": number})
    return voucher_id


def create_voucher(
    conn: sqlite3.Connection,
    payload: dict[str, Any],
    *,
    source: str = "MANUAL",
    actor: str | None = None,
) -> dict[str, Any]:
    with transaction(conn):
        voucher_id = _insert_voucher_tx(conn, payload, source=source, actor=actor)
    return get_voucher(conn, voucher_id)


def update_voucher(conn: sqlite3.Connection, voucher_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    existing = _voucher_summary(conn, voucher_id)
    if existing["status"] != "DRAFT":
        raise AccountingError("VOUCHER_NOT_DRAFT", "仅草稿凭证允许修改", status_code=409)
    _require_open_period(conn, existing["period"])
    voucher_date, lines = _validate_voucher_payload(conn, payload)
    period = voucher_date[:7]
    _require_open_period(conn, period)
    word = payload["voucher_word"]
    number = int(payload["voucher_no"])
    if not _voucher_no_available(conn, period, word, number, exclude_id=voucher_id):
        raise AccountingError("VOUCHER_NO_EXISTS", f"{period} {word}字第 {number} 号已被占用", status_code=409)
    now = utc_now()
    with transaction(conn):
        _ensure_period(conn, period)
        conn.execute(
            "UPDATE vouchers SET period = ?, voucher_word = ?, voucher_no = ?, voucher_date = ?, prepared_by = ?, updated_at = ? WHERE id = ?",
            (period, word, number, voucher_date, payload.get("prepared_by") or "", now, voucher_id),
        )
        conn.execute("DELETE FROM voucher_lines WHERE voucher_id = ?", (voucher_id,))
        for line_no, line in enumerate(lines, start=1):
            conn.execute(
                "INSERT INTO voucher_lines(voucher_id, line_no, summary, account_code, aux_item_id, debit_cents, credit_cents, cash_flow_code) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    voucher_id,
                    line_no,
                    line["summary"],
                    line["account_code"],
                    line["aux_item_id"],
                    line["debit_cents"],
                    line["credit_cents"],
                    line["cash_flow_code"],
                ),
            )
        insert_audit(conn, "VOUCHER_UPDATE", "voucher", voucher_id, period, payload.get("prepared_by") or "system")
    return get_voucher(conn, voucher_id)


def delete_voucher(conn: sqlite3.Connection, voucher_id: int, actor: str = "system") -> None:
    existing = _voucher_summary(conn, voucher_id)
    if existing["status"] != "DRAFT":
        raise AccountingError("VOUCHER_NOT_DRAFT", "仅草稿凭证允许删除", status_code=409)
    _require_open_period(conn, existing["period"])
    with transaction(conn):
        conn.execute("DELETE FROM vouchers WHERE id = ?", (voucher_id,))
        insert_audit(conn, "VOUCHER_DELETE", "voucher", voucher_id, existing["period"], actor, {"voucher_no": existing["voucher_no"]})


def list_vouchers(
    conn: sqlite3.Connection,
    *,
    period: str | None = None,
    status: str | None = None,
    voucher_word: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    where = "1=1"
    params: list[Any] = []
    if period:
        validate_period(period)
        where += " AND v.period = ?"
        params.append(period)
    if status:
        where += " AND v.status = ?"
        params.append(status)
    if voucher_word:
        where += " AND v.voucher_word = ?"
        params.append(voucher_word)
    if keyword:
        where += " AND (v.prepared_by LIKE ? OR EXISTS (SELECT 1 FROM voucher_lines vl WHERE vl.voucher_id = v.id AND vl.summary LIKE ?))"
        like = f"%{keyword}%"
        params.extend([like, like])
    total = int(one(conn, f"SELECT COUNT(*) AS c FROM vouchers v WHERE {where}", tuple(params))["c"])
    offset = (page - 1) * page_size
    ids = [
        row["id"]
        for row in rows(
            conn,
            f"SELECT v.id FROM vouchers v WHERE {where} ORDER BY v.voucher_date DESC, v.voucher_no DESC, v.id DESC LIMIT ? OFFSET ?",
            tuple(params + [page_size, offset]),
        )
    ]
    return {
        "items": [_voucher_summary(conn, voucher_id) for voucher_id in ids],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def _get_voucher_row(conn: sqlite3.Connection, voucher_id: int) -> dict[str, Any]:
    row = one(conn, "SELECT * FROM vouchers WHERE id = ?", (voucher_id,))
    if row is None:
        raise AccountingError("VOUCHER_NOT_FOUND", f"凭证 {voucher_id} 不存在", status_code=404)
    return row


def audit_voucher(conn: sqlite3.Connection, voucher_id: int, actor: str) -> dict[str, Any]:
    voucher = _get_voucher_row(conn, voucher_id)
    if voucher["status"] != "DRAFT":
        raise AccountingError("VOUCHER_NOT_DRAFT", "只有草稿凭证可以审核", status_code=409)
    _require_open_period(conn, voucher["period"])
    fiscal_year = int(voucher["voucher_date"][:4])
    if not _trial_summary_for_year(conn, fiscal_year)["balanced"]:
        raise AccountingError("OPENING_UNBALANCED", "年度期初余额试算不平衡，不能审核凭证")
    now = utc_now()
    with transaction(conn):
        conn.execute(
            "UPDATE vouchers SET status = 'AUDITED', audited_by = ?, audited_at = ?, updated_at = ? WHERE id = ?",
            (actor, now, now, voucher_id),
        )
        insert_audit(conn, "VOUCHER_AUDIT", "voucher", voucher_id, voucher["period"], actor)
    return get_voucher(conn, voucher_id)


def unaudit_voucher(conn: sqlite3.Connection, voucher_id: int, actor: str) -> dict[str, Any]:
    voucher = _get_voucher_row(conn, voucher_id)
    if voucher["status"] != "AUDITED":
        raise AccountingError("VOUCHER_NOT_AUDITED", "只有已审核凭证可以反审核", status_code=409)
    _require_open_period(conn, voucher["period"])
    now = utc_now()
    with transaction(conn):
        conn.execute(
            "UPDATE vouchers SET status = 'DRAFT', audited_by = NULL, audited_at = NULL, updated_at = ? WHERE id = ?",
            (now, voucher_id),
        )
        insert_audit(conn, "VOUCHER_UNAUDIT", "voucher", voucher_id, voucher["period"], actor)
    return get_voucher(conn, voucher_id)


def post_voucher(conn: sqlite3.Connection, voucher_id: int, actor: str) -> dict[str, Any]:
    voucher = _get_voucher_row(conn, voucher_id)
    if voucher["status"] != "AUDITED":
        raise AccountingError("VOUCHER_NOT_AUDITED", "只有已审核凭证可以过账", status_code=409)
    _require_open_period(conn, voucher["period"])
    fiscal_year = int(voucher["voucher_date"][:4])
    if not _trial_summary_for_year(conn, fiscal_year)["balanced"]:
        raise AccountingError("OPENING_UNBALANCED", "年度期初余额试算不平衡，不能过账凭证")
    now = utc_now()
    with transaction(conn):
        conn.execute(
            "UPDATE vouchers SET status = 'POSTED', posted_at = ?, updated_at = ? WHERE id = ?",
            (now, now, voucher_id),
        )
        insert_audit(conn, "VOUCHER_POST", "voucher", voucher_id, voucher["period"], actor)
    return get_voucher(conn, voucher_id)


def reverse_voucher(conn: sqlite3.Connection, voucher_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    original = _get_voucher_row(conn, voucher_id)
    if original["status"] != "POSTED":
        raise AccountingError("VOUCHER_NOT_POSTED", "只有已过账凭证可以红字冲销", status_code=409)
    if one(conn, "SELECT 1 FROM vouchers WHERE reversal_of_id = ?", (voucher_id,)):
        raise AccountingError("ALREADY_REVERSED", "该凭证已经红字冲销过", status_code=409)
    original_lines = rows(conn, "SELECT * FROM voucher_lines WHERE voucher_id = ? ORDER BY line_no", (voucher_id,))
    new_date = payload.get("voucher_date") or original["voucher_date"]
    new_date, _ = validate_date_and_period(new_date)
    new_period = new_date[:7]
    _require_open_period(conn, new_period)
    word = payload.get("voucher_word") or original["voucher_word"]
    if isinstance(word, str) and len(word) != 0 and word not in ("记", "收", "付", "转"):
        raise AccountingError("INVALID_VOUCHER_WORD", "凭证字只能为记、收、付、转")
    actor = payload["actor"]
    summary_override = payload.get("summary")
    lines = []
    for index, line in enumerate(original_lines, start=1):
        lines.append(
            {
                "summary": summary_override or f"红字冲销：{line['summary']}",
                "account_code": line["account_code"],
                "aux_item_id": line["aux_item_id"],
                "debit_cents": int(line["credit_cents"]),
                "credit_cents": int(line["debit_cents"]),
                "cash_flow_code": line["cash_flow_code"],
            }
        )
    validate_voucher_lines(account_infos(conn), aux_item_map(conn), lines, cash_flow_codes(conn))
    number = _next_voucher_no(conn, new_period, word)
    now = utc_now()
    with transaction(conn):
        _ensure_period(conn, new_period)
        cursor = conn.execute(
            "INSERT INTO vouchers(period, voucher_word, voucher_no, voucher_date, status, source, prepared_by, reversal_of_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'DRAFT', 'REVERSAL', ?, ?, ?, ?)",
            (new_period, word, number, new_date, actor, voucher_id, now, now),
        )
        new_id = int(cursor.lastrowid)
        for line_no, line in enumerate(lines, start=1):
            conn.execute(
                "INSERT INTO voucher_lines(voucher_id, line_no, summary, account_code, aux_item_id, debit_cents, credit_cents, cash_flow_code) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    new_id,
                    line_no,
                    line["summary"],
                    line["account_code"],
                    line["aux_item_id"],
                    line["debit_cents"],
                    line["credit_cents"],
                    line["cash_flow_code"],
                ),
            )
        insert_audit(conn, "VOUCHER_REVERSE", "voucher", voucher_id, new_period, actor, {"reversal_voucher_id": new_id})
    return get_voucher(conn, new_id)


def _template_response(conn: sqlite3.Connection, template_id: int) -> dict[str, Any]:
    row = one(conn, "SELECT * FROM voucher_templates WHERE id = ?", (template_id,))
    if row is None:
        raise AccountingError("TEMPLATE_NOT_FOUND", f"常用凭证模板 {template_id} 不存在", status_code=404)
    row["is_active"] = bool(row["is_active"])
    row["lines"] = rows(
        conn,
        "SELECT id, line_no, summary, account_code, aux_item_id, debit_cents, credit_cents, cash_flow_code "
        "FROM voucher_template_lines WHERE template_id = ? ORDER BY line_no",
        (template_id,),
    )
    return row


def _validate_template_payload(conn: sqlite3.Connection, payload: dict[str, Any]) -> list[dict[str, Any]]:
    lines = _normalize_lines(payload["lines"])
    validate_voucher_lines(account_infos(conn), aux_item_map(conn), lines, cash_flow_codes(conn))
    return lines


def list_templates(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [_template_response(conn, row["id"]) for row in rows(conn, "SELECT id FROM voucher_templates ORDER BY id")]


def get_template(conn: sqlite3.Connection, template_id: int) -> dict[str, Any]:
    return _template_response(conn, template_id)


def create_template(conn: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    lines = _validate_template_payload(conn, payload)
    if one(conn, "SELECT 1 FROM voucher_templates WHERE name = ?", (payload["name"],)):
        raise AccountingError("TEMPLATE_NAME_EXISTS", "常用凭证模板名称已存在", status_code=409)
    now = utc_now()
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO voucher_templates(name, description, is_active, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (payload["name"], payload.get("description", ""), int(payload.get("is_active", True)), now, now),
        )
        template_id = int(cur.lastrowid)
        _replace_template_lines(conn, template_id, lines)
        insert_audit(conn, "TEMPLATE_CREATE", "voucher_template", template_id, None, "system")
    return _template_response(conn, template_id)


def _replace_template_lines(conn: sqlite3.Connection, template_id: int, lines: list[dict[str, Any]]) -> None:
    conn.execute("DELETE FROM voucher_template_lines WHERE template_id = ?", (template_id,))
    for line_no, line in enumerate(lines, start=1):
        conn.execute(
            "INSERT INTO voucher_template_lines(template_id, line_no, summary, account_code, aux_item_id, debit_cents, credit_cents, cash_flow_code) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                template_id,
                line_no,
                line["summary"],
                line["account_code"],
                line["aux_item_id"],
                line["debit_cents"],
                line["credit_cents"],
                line["cash_flow_code"],
            ),
        )


def update_template(conn: sqlite3.Connection, template_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    _template_response(conn, template_id)
    lines = _validate_template_payload(conn, payload)
    if one(conn, "SELECT 1 FROM voucher_templates WHERE name = ? AND id <> ?", (payload["name"], template_id)):
        raise AccountingError("TEMPLATE_NAME_EXISTS", "常用凭证模板名称已存在", status_code=409)
    now = utc_now()
    with transaction(conn):
        conn.execute(
            "UPDATE voucher_templates SET name = ?, description = ?, is_active = ?, updated_at = ? WHERE id = ?",
            (payload["name"], payload.get("description", ""), int(payload.get("is_active", True)), now, template_id),
        )
        _replace_template_lines(conn, template_id, lines)
        insert_audit(conn, "TEMPLATE_UPDATE", "voucher_template", template_id, None, "system")
    return _template_response(conn, template_id)


def delete_template(conn: sqlite3.Connection, template_id: int) -> None:
    _template_response(conn, template_id)
    with transaction(conn):
        conn.execute("DELETE FROM voucher_templates WHERE id = ?", (template_id,))
        insert_audit(conn, "TEMPLATE_DELETE", "voucher_template", template_id, None, "system")
