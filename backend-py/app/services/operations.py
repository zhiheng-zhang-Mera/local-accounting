from __future__ import annotations

import io
import sqlite3
import tempfile
import uuid
import zipfile
from pathlib import Path
from typing import Any

from app.domain.accounting_engine.engine import AccountingError
from app.services.accounting import _voucher_summary, one, rows
from app.services.ledger_manager import LedgerManager, utc_now


def list_audit_logs(
    conn,
    *,
    action: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    where = "1=1"
    params: list[Any] = []
    if action:
        where += " AND action = ?"
        params.append(action)
    if entity_type:
        where += " AND entity_type = ?"
        params.append(entity_type)
    if entity_id:
        where += " AND entity_id = ?"
        params.append(entity_id)
    total = int(one(conn, f"SELECT COUNT(*) AS c FROM audit_logs WHERE {where}", tuple(params))["c"])
    offset = (page - 1) * page_size
    data = rows(conn, f"SELECT * FROM audit_logs WHERE {where} ORDER BY occurred_at DESC, id DESC LIMIT ? OFFSET ?", tuple(params + [page_size, offset]))
    for item in data:
        import json

        try:
            item["detail"] = json.loads(item["detail"] or "{}")
        except Exception:
            item["detail"] = {"raw": item["detail"]}
    return {"items": data, "total": total, "page": page, "page_size": page_size}


def _issue(code: str, entity_type: str, entity_id: Any, message: str, severity: str = "ERROR") -> dict[str, Any]:
    return {"code": code, "severity": severity, "entity_type": entity_type, "entity_id": str(entity_id), "message": message}


def verify_ledger(conn, ledger_id: str) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        issues.append(_issue("INTEGRITY_CHECK", "database", ledger_id, f"SQLite integrity_check: {integrity}"))
    for row in conn.execute("PRAGMA foreign_key_check").fetchall():
        issues.append(_issue("FOREIGN_KEY", "database", ledger_id, f"外键异常：{tuple(row)}"))
    for voucher in rows(conn, "SELECT * FROM vouchers ORDER BY id"):
        lines = rows(conn, "SELECT * FROM voucher_lines WHERE voucher_id = ?", (voucher["id"],))
        if len(lines) < 2:
            issues.append(_issue("VOUCHER_LINE_COUNT", "voucher", voucher["id"], "凭证分录少于两行"))
        debit = sum(int(line["debit_cents"]) for line in lines)
        credit = sum(int(line["credit_cents"]) for line in lines)
        if debit != credit:
            issues.append(_issue("UNBALANCED_VOUCHER", "voucher", voucher["id"], f"借贷不平衡：借 {debit} / 贷 {credit}"))
        for line in lines:
            account = one(conn, "SELECT is_leaf, is_active FROM accounts WHERE code = ?", (line["account_code"],))
            if account is None or not account["is_leaf"] or not account["is_active"]:
                issues.append(_issue("INVALID_ACCOUNT", "voucher_line", line["id"], "分录使用了非末级或停用科目"))
            if (int(line["debit_cents"]) > 0) == (int(line["credit_cents"]) > 0):
                issues.append(_issue("INVALID_LINE_AMOUNT", "voucher_line", line["id"], "分录金额不是恰好单边大于 0"))
    # Customer lifetime totals must equal the sum of all trade/cash-flow rows.
    totals_expected = rows(
        conn,
        """
        SELECT c.aux_item_id AS customer_id,
          COALESCE((SELECT SUM(CASE WHEN trade_type='SELL' THEN total_amount_cents ELSE 0 END) FROM customer_trades WHERE customer_id=c.aux_item_id),0) AS sales,
          COALESCE((SELECT SUM(CASE WHEN trade_type='BUY' THEN total_amount_cents ELSE 0 END) FROM customer_trades WHERE customer_id=c.aux_item_id),0) AS purchases,
          COALESCE((SELECT SUM(freight_cents) FROM customer_trades WHERE customer_id=c.aux_item_id),0) AS freight,
          COALESCE((SELECT SUM(CASE WHEN trade_type='SELL' THEN cost_cents ELSE 0 END) FROM customer_trades WHERE customer_id=c.aux_item_id),0) AS cost,
          COALESCE((SELECT SUM(profit_cents) FROM customer_trades WHERE customer_id=c.aux_item_id),0) AS profit,
          COALESCE((SELECT SUM(CASE WHEN direction='IN' THEN amount_cents ELSE 0 END) FROM customer_cash_flows WHERE customer_id=c.aux_item_id),0) AS cash_in,
          COALESCE((SELECT SUM(CASE WHEN direction='OUT' THEN amount_cents ELSE 0 END) FROM customer_cash_flows WHERE customer_id=c.aux_item_id),0) AS cash_out
        FROM customer_companies c
        """,
    )
    actual_totals = {row["customer_id"]: row for row in rows(conn, "SELECT * FROM customer_company_totals")}
    for expected in totals_expected:
        cid = expected["customer_id"]
        actual = actual_totals.get(cid)
        if actual is None:
            issues.append(_issue("CUSTOMER_TOTAL_MISSING", "customer_company", cid, "缺少客户持续总额记录"))
            continue
        checks = {
            "total_sales_cents": expected["sales"],
            "total_purchases_cents": expected["purchases"],
            "continuous_total_cents": expected["sales"] + expected["purchases"],
            "total_freight_cents": expected["freight"],
            "total_cost_cents": expected["cost"],
            "total_profit_cents": expected["profit"],
            "total_cash_in_cents": expected["cash_in"],
            "total_cash_out_cents": expected["cash_out"],
            "receivable_cents": expected["sales"] - expected["cash_in"],
            "payable_cents": expected["purchases"] - expected["cash_out"],
        }
        for field, value in checks.items():
            if int(actual[field]) != int(value):
                issues.append(_issue("CUSTOMER_TOTAL_MISMATCH", "customer_company", cid, f"{field} 应为 {value}，实际为 {actual[field]}"))
    return {"ledger_id": ledger_id, "checked_at": utc_now(), "ok": len(issues) == 0, "issues": issues}


def export_backup_zip(conn, manager: LedgerManager, ledger_id: str) -> bytes:
    buffer = io.BytesIO()
    with tempfile.TemporaryDirectory(prefix="hengzhang-backup-") as temp_dir:
        snapshot = Path(temp_dir) / f"{ledger_id}.db"
        destination = sqlite3.connect(str(snapshot))
        try:
            conn.backup(destination)
        finally:
            destination.close()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(snapshot, f"ledger/{ledger_id}.db")
            attachments = manager.attachments_dir / ledger_id
            if attachments.exists():
                for file in sorted(attachments.rglob("*")):
                    if file.is_file():
                        archive.write(file, file.relative_to(manager.data_dir).as_posix())
    return buffer.getvalue()


def restore_backup_zip(manager: LedgerManager, data: bytes, *, name: str | None = None) -> dict[str, Any]:
    """Validate a backup archive and restore it as a brand-new ledger (never overwrite)."""
    with manager._lock:
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise AccountingError("BACKUP_INVALID", "上传的文件不是有效的 ZIP 备份包") from exc
        with archive:
            names = archive.namelist()
            for item in names:
                normalized = item.replace("\\", "/")
                if normalized.startswith("/") or ".." in normalized.split("/"):
                    raise AccountingError("BACKUP_INVALID", "备份包包含不安全的路径")
            db_entries = [item for item in names if item.lower().endswith(".db") and not item.endswith("/")]
            if len(db_entries) != 1:
                raise AccountingError("BACKUP_INVALID", "备份包必须且只能包含一个账套 .db 文件")
            db_entry = db_entries[0]
            old_ledger_id = Path(db_entry).stem
            new_ledger_id = str(uuid.uuid4())
            new_db_path = manager.ledgers_dir / f"{new_ledger_id}.db"
            db_bytes = archive.read(db_entry)
            with tempfile.TemporaryDirectory(prefix="hengzhang-restore-") as temp_dir:
                probe = Path(temp_dir) / "restore.db"
                probe.write_bytes(db_bytes)
                conn = sqlite3.connect(str(probe))
                try:
                    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
                    if integrity != "ok":
                        raise AccountingError("BACKUP_INVALID", f"备份数据库完整性检查失败：{integrity}")
                    foreign_keys = conn.execute("PRAGMA foreign_key_check").fetchall()
                    if foreign_keys:
                        raise AccountingError("BACKUP_INVALID", "备份数据库存在外键异常，拒绝恢复")
                    version_row = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
                    if version_row is None or str(version_row[0]) != "3":
                        raise AccountingError("BACKUP_VERSION_UNSUPPORTED", f"备份 schema_version 不受支持（需要 3，实际为 {version_row[0] if version_row else '未知'}）")
                    conn.execute(
                        "UPDATE vouchers SET attachment_path = replace(attachment_path, ?, ?) WHERE attachment_path LIKE ?",
                        (f"attachments/{old_ledger_id}/", f"attachments/{new_ledger_id}/", f"attachments/{old_ledger_id}/%"),
                    )
                    conn.commit()
                finally:
                    conn.close()
                restored_bytes = probe.read_bytes()
            try:
                new_db_path.write_bytes(restored_bytes)
                attachment_prefix = f"attachments/{old_ledger_id}/"
                for item in names:
                    normalized = item.replace("\\", "/")
                    if not normalized.startswith(attachment_prefix) or normalized.endswith("/"):
                        continue
                    relative = normalized[len(attachment_prefix):]
                    target = manager.attachments_dir / new_ledger_id / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(archive.read(item))
                now = utc_now()
                ledger_name = (name or "").strip() or f"恢复账套-{new_ledger_id[:8]}"
                ledger = {
                    "id": new_ledger_id,
                    "name": ledger_name,
                    "company_name": ledger_name,
                    "created_at": now,
                    "updated_at": now,
                }
                rows = manager._read_registry()
                rows.append(ledger)
                manager._write_registry(rows)
                return ledger
            except Exception:
                for suffix in ("", "-wal", "-shm"):
                    try:
                        Path(str(new_db_path) + suffix).unlink()
                    except OSError:
                        pass
                raise


ALLOWED_ATTACHMENT_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".pdf"}


def _attachment_dir(manager: LedgerManager, ledger_id: str, period: str, voucher_id: int) -> Path:
    return manager.attachments_dir / ledger_id / period / str(voucher_id)


def list_attachments(conn, manager: LedgerManager, ledger_id: str, voucher_id: int) -> dict[str, Any]:
    voucher = _voucher_summary(conn, voucher_id)
    directory = _attachment_dir(manager, ledger_id, voucher["period"], voucher_id)
    items = []
    if directory.exists():
        for file in sorted(directory.iterdir(), key=lambda p: p.name):
            if file.is_file():
                suffix = file.suffix.lower()
                content_type = {
                    ".png": "image/png",
                    ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg",
                    ".webp": "image/webp",
                    ".pdf": "application/pdf",
                }.get(suffix, "application/octet-stream")
                items.append(
                    {
                        "name": file.name,
                        "relative_path": file.relative_to(manager.data_dir).as_posix(),
                        "size_bytes": file.stat().st_size,
                        "content_type": content_type,
                    }
                )
    rel_dir = directory.relative_to(manager.data_dir).as_posix() if items else None
    if items:
        conn.execute("UPDATE vouchers SET attachment_cnt = ?, attachment_path = ? WHERE id = ?", (len(items), rel_dir, voucher_id))
    else:
        conn.execute("UPDATE vouchers SET attachment_cnt = 0, attachment_path = NULL WHERE id = ?", (voucher_id,))
    return {"voucher_id": voucher_id, "directory": rel_dir, "items": items}


def save_attachment(conn, manager: LedgerManager, ledger_id: str, voucher_id: int, filename: str, data: bytes) -> dict[str, Any]:
    from app.services.accounting import _require_open_period, _voucher_summary as voucher_summary

    voucher = voucher_summary(conn, voucher_id)
    if voucher["status"] != "DRAFT":
        raise AccountingError("VOUCHER_NOT_DRAFT", "仅草稿凭证可以增删附件", status_code=409)
    _require_open_period(conn, voucher["period"])
    name = Path(filename or "").name.strip()
    suffix = Path(name).suffix.lower()
    if not name or suffix not in ALLOWED_ATTACHMENT_SUFFIXES:
        raise AccountingError("ATTACHMENT_TYPE_NOT_ALLOWED", "仅支持 PNG、JPEG、WebP 图片或 PDF 附件")
    directory = _attachment_dir(manager, ledger_id, voucher["period"], voucher_id)
    directory.mkdir(parents=True, exist_ok=True)
    safe_name = name
    target = directory / safe_name
    if target.exists():
        target = directory / f"{target.stem}-{utc_now().replace(':', '').replace('-', '')}{suffix}"
    target.write_bytes(data)
    return list_attachments(conn, manager, ledger_id, voucher_id)


def delete_attachment(conn, manager: LedgerManager, ledger_id: str, voucher_id: int, filename: str) -> None:
    from app.services.accounting import _require_open_period, _voucher_summary as voucher_summary

    voucher = voucher_summary(conn, voucher_id)
    if voucher["status"] != "DRAFT":
        raise AccountingError("VOUCHER_NOT_DRAFT", "仅草稿凭证可以增删附件", status_code=409)
    _require_open_period(conn, voucher["period"])
    name = Path(filename).name
    target = _attachment_dir(manager, ledger_id, voucher["period"], voucher_id) / name
    if target.is_file():
        target.unlink()
    list_attachments(conn, manager, ledger_id, voucher_id)


def get_attachment_file(manager: LedgerManager, ledger_id: str, period: str, voucher_id: int, filename: str) -> Path:
    name = Path(filename).name
    target = _attachment_dir(manager, ledger_id, period, voucher_id) / name
    if not target.is_file():
        raise AccountingError("ATTACHMENT_NOT_FOUND", "附件不存在", status_code=404)
    return target
