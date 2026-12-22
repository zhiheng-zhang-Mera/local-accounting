from __future__ import annotations

from app.db.connection import transaction
from app.domain.accounting_engine.engine import (
    AccountingError,
    account_tree,
    period_end,
    validate_period,
)
from app.services.accounting import (
    _ensure_period,
    _period_locked,
    _require_open_period,
    _trial_summary_for_year,
    account_infos,
    create_voucher,
    insert_audit,
    one,
    rows,
)
from app.services.books import _movement_by_key
from app.services.ledger_manager import utc_now


def _profit_loss_movements(conn, period: str) -> dict[str, int]:
    accounts = {item.code: item for item in account_infos(conn)}
    _, leaf_map = account_tree(accounts.values())
    pnl_leaves = {
        leaf
        for code, account in accounts.items()
        if account.category == "PROFIT_LOSS"
        for leaf in leaf_map.get(code, [])
    }
    movement = _movement_by_key(conn, period, period, exclude_pnl_carry_forward=True)
    result: dict[str, int] = {}
    for (code, _aux), raw in movement.items():
        if code in pnl_leaves and raw != 0:
            result[code] = result.get(code, 0) + raw
    return result


def carry_forward_profit(conn, period: str, payload: dict) -> dict:
    validate_period(period)
    _require_open_period(conn, period)
    if one(
        conn,
        "SELECT 1 FROM vouchers WHERE period = ? AND source = 'PROFIT_CARRY_FORWARD' LIMIT 1",
        (period,),
    ):
        raise AccountingError("ALREADY_CARRIED_FORWARD", f"期间 {period} 已存在结转损益凭证", status_code=409)
    movements = _profit_loss_movements(conn, period)
    if not movements:
        raise AccountingError("NOTHING_TO_CARRY_FORWARD", f"期间 {period} 没有可结转的损益发生额")
    accounts = {item.code: item for item in account_infos(conn)}
    if "3103" not in accounts or not accounts["3103"].is_leaf or not accounts["3103"].is_active:
        raise AccountingError("ACCOUNT_NOT_LEAF", "本年利润科目 3103 不可用，无法结转损益")
    lines: list[dict] = []
    net_raw = 0
    for code, raw in sorted(movements.items()):
        account = accounts[code]
        if raw > 0:
            lines.append(
                {
                    "summary": "结转本期损益",
                    "account_code": code,
                    "aux_item_id": None,
                    "debit_cents": 0,
                    "credit_cents": raw,
                    "cash_flow_code": None,
                }
            )
        else:
            lines.append(
                {
                    "summary": "结转本期损益",
                    "account_code": code,
                    "aux_item_id": None,
                    "debit_cents": -raw,
                    "credit_cents": 0,
                    "cash_flow_code": None,
                }
            )
        net_raw += raw
    # net_raw = expense debits - revenue credits. Profit is negative net_raw.
    if net_raw > 0:
        lines.append(
            {
                "summary": "结转本期损益",
                "account_code": "3103",
                "aux_item_id": None,
                "debit_cents": net_raw,
                "credit_cents": 0,
                "cash_flow_code": None,
            }
        )
    elif net_raw < 0:
        lines.append(
            {
                "summary": "结转本期损益",
                "account_code": "3103",
                "aux_item_id": None,
                "debit_cents": 0,
                "credit_cents": -net_raw,
                "cash_flow_code": None,
            }
        )
    actor = payload["actor"]
    voucher_payload = {
        "voucher_date": payload.get("voucher_date") or period_end(period),
        "voucher_word": payload.get("voucher_word") or "记",
        "prepared_by": actor,
        "lines": lines,
    }
    return create_voucher(conn, voucher_payload, source="PROFIT_CARRY_FORWARD", actor=actor)


def close_period(conn, period: str, actor: str = "system") -> dict:
    validate_period(period)
    _ensure_period(conn, period)
    current = one(conn, "SELECT * FROM accounting_periods WHERE period = ?", (period,))
    if current is None:
        raise AccountingError("PERIOD_NOT_FOUND", f"期间 {period} 不存在", status_code=404)
    if current["is_closed"]:
        raise AccountingError("PERIOD_ALREADY_CLOSED", f"期间 {period} 已经结账", status_code=409)
    fiscal_year = int(period[:4])
    if not _trial_summary_for_year(conn, fiscal_year)["balanced"]:
        raise AccountingError("OPENING_UNBALANCED", "年度期初余额试算不平衡，不能结账")
    unposted = rows(
        conn,
        "SELECT id, voucher_no, status FROM vouchers WHERE period = ? AND status <> 'POSTED' ORDER BY voucher_no",
        (period,),
    )
    if unposted:
        raise AccountingError(
            "PERIOD_HAS_UNPOSTED_VOUCHERS",
            f"期间 {period} 仍有未过账凭证，不能结账",
            {"vouchers": unposted},
            status_code=409,
        )
    earlier_open = one(
        conn,
        """
        SELECT ap.period FROM accounting_periods ap
        WHERE ap.period < ? AND ap.is_closed = 0
          AND EXISTS (SELECT 1 FROM vouchers v WHERE v.period = ap.period)
        ORDER BY ap.period LIMIT 1
        """,
        (period,),
    )
    if earlier_open:
        raise AccountingError(
            "PERIOD_CLOSE_ORDER",
            f"请先结账更早期间 {earlier_open['period']}，再结账 {period}",
            status_code=409,
        )
    movements = _profit_loss_movements(conn, period)
    if movements:
        carried = one(
            conn,
            "SELECT id FROM vouchers WHERE period = ? AND source = 'PROFIT_CARRY_FORWARD' AND status = 'POSTED' LIMIT 1",
            (period,),
        )
        if carried is None:
            raise AccountingError(
                "CARRY_FORWARD_REQUIRED",
                f"期间 {period} 有损益发生额，请先生成并过账结转损益凭证",
                status_code=422,
            )
    now = utc_now()
    with transaction(conn):
        conn.execute("UPDATE accounting_periods SET is_closed = 1, closed_at = ? WHERE period = ?", (now, period))
        insert_audit(conn, "PERIOD_CLOSE", "accounting_period", period, period, actor)
    return {"period": period, "is_closed": True, "closed_at": now}


def reopen_period(conn, period: str, actor: str = "system") -> dict:
    validate_period(period)
    current = one(conn, "SELECT * FROM accounting_periods WHERE period = ?", (period,))
    if current is None:
        raise AccountingError("PERIOD_NOT_FOUND", f"期间 {period} 不存在", status_code=404)
    if not current["is_closed"]:
        raise AccountingError("PERIOD_NOT_CLOSED", f"期间 {period} 尚未结账", status_code=409)
    later = one(conn, "SELECT period FROM accounting_periods WHERE period > ? AND is_closed = 1 ORDER BY period DESC LIMIT 1", (period,))
    if later:
        raise AccountingError(
            "PERIOD_REOPEN_ORDER",
            f"必须先反结账更晚期间 {later['period']}，再反结账 {period}",
            status_code=409,
        )
    with transaction(conn):
        conn.execute("UPDATE accounting_periods SET is_closed = 0, closed_at = NULL WHERE period = ?", (period,))
        insert_audit(conn, "PERIOD_REOPEN", "accounting_period", period, period, actor)
    return {"period": period, "is_closed": False, "closed_at": None}
