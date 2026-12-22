from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class APIModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LedgerCreate(APIModel):
    name: str = Field(min_length=1, max_length=80)
    company_name: str = Field(default="", max_length=120)


class LedgerUpdate(APIModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    company_name: str | None = Field(default=None, max_length=120)


class AccountCreate(APIModel):
    code: str = Field(pattern=r"^[0-9]{4,12}$")
    name: str = Field(min_length=1, max_length=120)
    parent_code: str | None = Field(default=None, pattern=r"^[0-9]{4,12}$")
    category: Literal["ASSET", "LIABILITY", "EQUITY", "COST", "PROFIT_LOSS"]
    direction: Literal[1, -1]
    aux_types: list[Literal["customer", "supplier", "department", "project"]] = Field(default_factory=list)
    is_active: bool = True


class AccountUpdate(APIModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    aux_types: list[Literal["customer", "supplier", "department", "project"]] | None = None
    is_active: bool | None = None


class AuxItemCreate(APIModel):
    aux_type: Literal["customer", "supplier", "department", "project"]
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=120)
    is_active: bool = True


class AuxItemUpdate(APIModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    is_active: bool | None = None


class OpeningItemInput(APIModel):
    account_code: str = Field(pattern=r"^[0-9]{4,12}$")
    aux_item_id: int | None = Field(default=None, ge=1)
    opening_cents: int


class OpeningReplace(APIModel):
    fiscal_year: int = Field(ge=2000, le=9999)
    items: list[OpeningItemInput]


class PeriodRequest(APIModel):
    period: str = Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")


class VoucherLineInput(APIModel):
    summary: str = Field(min_length=1, max_length=300)
    account_code: str = Field(pattern=r"^[0-9]{4,12}$")
    aux_item_id: int | None = Field(default=None, ge=1)
    debit_cents: int = Field(default=0, ge=0)
    credit_cents: int = Field(default=0, ge=0)
    cash_flow_code: str | None = Field(default=None, pattern=r"^[0-9]{2}$")


class VoucherCreate(APIModel):
    voucher_date: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    voucher_word: Literal["记", "收", "付", "转"] = "记"
    voucher_no: int | None = Field(default=None, ge=1)
    prepared_by: str = Field(default="", max_length=80)
    lines: list[VoucherLineInput] = Field(min_length=2)


class VoucherUpdate(APIModel):
    voucher_date: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    voucher_word: Literal["记", "收", "付", "转"]
    voucher_no: int = Field(ge=1)
    prepared_by: str = Field(default="", max_length=80)
    lines: list[VoucherLineInput] = Field(min_length=2)


class ActorRequest(APIModel):
    actor: str = Field(min_length=1, max_length=80)


class VoucherReverseRequest(APIModel):
    actor: str = Field(min_length=1, max_length=80)
    voucher_date: str | None = Field(default=None, pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    voucher_word: Literal["记", "收", "付", "转"] | None = None
    summary: str | None = Field(default=None, max_length=300)


class CarryForwardRequest(APIModel):
    actor: str = Field(min_length=1, max_length=80)
    voucher_date: str | None = Field(default=None, pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    voucher_word: Literal["记", "收", "付", "转"] = "记"


class TemplateCreate(APIModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    is_active: bool = True
    lines: list[VoucherLineInput] = Field(min_length=2)


class TemplateUpdate(APIModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    is_active: bool = True
    lines: list[VoucherLineInput] = Field(min_length=2)


class CustomerCompanyCreate(APIModel):
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=120)
    contact_name: str = Field(default="", max_length=80)
    phone: str = Field(default="", max_length=40)
    remark: str = Field(default="", max_length=500)
    is_active: bool = True


class CustomerCompanyUpdate(APIModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    contact_name: str | None = Field(default=None, max_length=80)
    phone: str | None = Field(default=None, max_length=40)
    remark: str | None = Field(default=None, max_length=500)
    is_active: bool | None = None


class CustomerTradeCreate(APIModel):
    trade_date: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    trade_type: Literal["BUY", "SELL"]
    product_code: str = Field(default="", max_length=40)
    product_name: str = Field(min_length=1, max_length=160)
    unit: str = Field(default="", max_length=20)
    quantity: int = Field(ge=1)
    unit_price_cents: int = Field(ge=0)
    freight_cents: int = Field(default=0, ge=0)
    cost_cents: int = Field(default=0, ge=0)
    note: str = Field(default="", max_length=500)


class CustomerTradeUpdate(APIModel):
    trade_date: str | None = Field(default=None, pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    trade_type: Literal["BUY", "SELL"] | None = None
    product_code: str | None = Field(default=None, max_length=40)
    product_name: str | None = Field(default=None, min_length=1, max_length=160)
    unit: str | None = Field(default=None, max_length=20)
    quantity: int | None = Field(default=None, ge=1)
    unit_price_cents: int | None = Field(default=None, ge=0)
    freight_cents: int | None = Field(default=None, ge=0)
    cost_cents: int | None = Field(default=None, ge=0)
    note: str | None = Field(default=None, max_length=500)


class CustomerCashFlowCreate(APIModel):
    trade_id: int | None = Field(default=None, ge=1)
    flow_date: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    direction: Literal["IN", "OUT"]
    amount_cents: int = Field(ge=1)
    flow_type: Literal["PAYMENT", "REFUND", "ADJUSTMENT", "OTHER"] = "PAYMENT"
    note: str = Field(default="", max_length=500)


class CustomerCashFlowUpdate(APIModel):
    trade_id: int | None = Field(default=None, ge=1)
    flow_date: str | None = Field(default=None, pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    direction: Literal["IN", "OUT"] | None = None
    amount_cents: int | None = Field(default=None, ge=1)
    flow_type: Literal["PAYMENT", "REFUND", "ADJUSTMENT", "OTHER"] | None = None
    note: str | None = Field(default=None, max_length=500)


class BankVoucherMapping(APIModel):
    statement_id: int = Field(ge=1)
    counter_account_code: str = Field(pattern=r"^[0-9]{4,12}$")
    counter_aux_item_id: int | None = Field(default=None, ge=1)
    cash_flow_code: str | None = Field(default=None, pattern=r"^[0-9]{2}$")
    summary: str | None = Field(default=None, max_length=300)


class GenerateBankVouchersRequest(APIModel):
    actor: str = Field(min_length=1, max_length=80)
    items: list[BankVoucherMapping] = Field(min_length=1)
