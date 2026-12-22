from pydantic import BaseModel, Field
from typing import Optional, List, Any
from datetime import datetime, date
from decimal import Decimal


# ---------- 通用 ----------
class Resp(BaseModel):
    code: int = 0
    message: str = "ok"
    data: Any = None


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: dict


class LoginIn(BaseModel):
    username: str
    password: str


# ---------- 项目 / 客户 / 用户 ----------
class ProjectIn(BaseModel):
    name: str
    code: str
    description: Optional[str] = None
    status: int = 1
    customer_id: Optional[int] = None


class CustomerIn(BaseModel):
    name: str
    code: str
    contact: Optional[str] = None
    phone: Optional[str] = None
    status: int = 1
    project_ids: Optional[List[int]] = None


class UserIn(BaseModel):
    username: str
    password: str
    real_name: Optional[str] = None
    role: str = "viewer"
    project_ids: Optional[List[int]] = None
    status: int = 1


# ---------- 物料 / 映射 / 工艺 ----------
class CustomerMaterialIn(BaseModel):
    customer_id: int
    code: str
    name: str
    spec: Optional[str] = None
    unit: Optional[str] = None
    attrs: Optional[dict] = None
    status: int = 1


class InternalMaterialIn(BaseModel):
    code: str
    name: str
    category: Optional[str] = None
    spec: Optional[str] = None
    unit: Optional[str] = None
    process_route_id: Optional[int] = None
    price_base: Optional[Decimal] = None
    status: int = 1


class MappingIn(BaseModel):
    customer_material_id: int
    internal_material_id: int
    coefficient: Decimal = Decimal("1")
    mapping_type: str = "one2one"
    group_key: Optional[str] = None
    status: int = 1


class MappingBatchIn(BaseModel):
    items: List[MappingIn]


class ProcessRouteIn(BaseModel):
    name: str
    internal_material_id: Optional[int] = None
    category: Optional[str] = None
    steps: List[dict]
    status: int = 1


# ---------- 模板 / 导入 ----------
class TemplateField(BaseModel):
    key: str
    label: str
    type: str = "string"
    required: bool = False
    column_index: int = 0
    rule: Optional[str] = None


class TemplateIn(BaseModel):
    name: str
    scene: str
    fields: List[TemplateField]
    status: int = 1


# ---------- 收货 / 质检 ----------
class NoticeItemIn(BaseModel):
    raw_code: Optional[str] = None
    customer_material_id: Optional[int] = None
    qty: Decimal
    unit: Optional[str] = None
    attrs: Optional[dict] = None
    expected_date: Optional[datetime] = None


class NoticeIn(BaseModel):
    project_id: int
    customer_id: int
    expected_date: Optional[date] = None
    items: List[NoticeItemIn]
    remark: Optional[str] = None


class ReceiveItemIn(BaseModel):
    notice_item_id: int
    qty: Decimal


class ReceiveIn(BaseModel):
    items: List[ReceiveItemIn]
    receive_date: Optional[datetime] = None
    handler: Optional[str] = None


class InspectionIn(BaseModel):
    receipt_item_id: int
    result: str
    checked_qty: Optional[Decimal] = None
    inspector: Optional[str] = None
    note: Optional[str] = None


# ---------- 库存 / 加工 ----------
class ShelveIn(BaseModel):
    batch_id: int
    location_id: int
    qty: Decimal


class WorkOrderIn(BaseModel):
    project_id: int
    internal_material_id: int
    process_route_id: int
    source_batch_ids: List[int]
    qty: Decimal
    handler: Optional[str] = None


class StepIn(BaseModel):
    step_name: str
    seq: int
    qty_in: Optional[Decimal] = None
    qty_out: Optional[Decimal] = None
    operator: Optional[str] = None


class FinishIn(BaseModel):
    output_qty: Decimal


class LossIn(BaseModel):
    batch_id: int
    qty: Decimal
    reason: Optional[str] = None


# ---------- 出库 ----------
class OutboundItemIn(BaseModel):
    internal_material_id: int
    qty: Decimal


class OutboundIn(BaseModel):
    project_id: int
    customer_id: int
    type: str = "partial"
    items: List[OutboundItemIn]
    remark: Optional[str] = None


# ---------- 报价 ----------
class QuotationItemIn(BaseModel):
    item_type: str
    description: Optional[str] = None
    qty: Optional[Decimal] = None
    unit_price: Optional[Decimal] = None
    amount: Optional[Decimal] = None


# ---------- 扫码 ----------
class ScanParseIn(BaseModel):
    raw_code: str
    scene: str


class ScanRecordIn(BaseModel):
    raw_code: str
    scene: str
    photo_url: Optional[str] = None
    note: Optional[str] = None


class ScanResolveIn(BaseModel):
    customer_material_id: int
    internal_material_id: int
    project_id: int
    coefficient: Decimal = Decimal("1")
