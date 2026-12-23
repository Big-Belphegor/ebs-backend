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


class UserUpdateIn(BaseModel):
    """编辑用户：密码留空表示不修改密码。"""
    username: Optional[str] = None
    password: Optional[str] = None
    real_name: Optional[str] = None
    role: Optional[str] = None
    project_ids: Optional[List[int]] = None
    status: Optional[int] = None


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
# 导入字段已固定为：物料编码、物料描述、生产批号、数量（米）、预计到货时间
# 模板配置功能已移除，不再支持自定义字段。


# ---------- 收货 / 质检 ----------
class NoticeItemIn(BaseModel):
    raw_code: Optional[str] = None
    spool_no: Optional[str] = None
    material_desc: Optional[str] = None
    customer_material_id: Optional[int] = None
    qty: Decimal
    unit: Optional[str] = "m"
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
    qty: Decimal = Field(..., description="实收长度（米）")


class ReceiveIn(BaseModel):
    items: List[ReceiveItemIn]
    receive_date: Optional[datetime] = None
    handler: Optional[str] = None


class InspectionIn(BaseModel):
    receipt_item_id: int = Field(..., description="盘ID（batch_id）")
    result: str
    checked_qty: Optional[Decimal] = None
    inspector: Optional[str] = None
    note: Optional[str] = None


# ---------- 库存 / 加工 ----------
class ShelveIn(BaseModel):
    """整盘上架：一盘只能位于一个库位，不支持按数量拆分。"""
    batch_id: int
    location_id: int


class MoveIn(BaseModel):
    """整盘移库。"""
    batch_id: int
    to_location_id: int


class WorkOrderSpoolIn(BaseModel):
    """整盘投入：投入长度固定为该盘当前全部可用长度，不支持只加工盘上部分长度。"""
    batch_id: int = Field(..., description="盘ID")


class WorkOrderIn(BaseModel):
    project_id: int
    process_route_id: int
    items: List[WorkOrderSpoolIn] = Field(..., min_length=1)
    handler: Optional[str] = None


class StepIn(BaseModel):
    step_name: str
    seq: int
    batch_id: Optional[int] = None
    qty_in: Optional[Decimal] = None
    qty_out: Optional[Decimal] = None
    operator: Optional[str] = None


class FinishSpoolIn(BaseModel):
    batch_id: int
    output_length: Decimal = Field(..., ge=0, description="加工后长度（米）")
    reason: Optional[str] = None


class FinishIn(BaseModel):
    items: List[FinishSpoolIn] = Field(..., min_length=1)


# ---------- 出库 ----------
class OutboundItemIn(BaseModel):
    """整盘出库：不存在一盘仅出库一部分的场景，出库长度固定为该盘全部可用长度。"""
    batch_id: int = Field(..., description="盘ID")


class OutboundIn(BaseModel):
    project_id: int
    customer_id: int
    type: str = "partial"
    items: List[OutboundItemIn] = Field(default_factory=list, description="type=full 时可为空")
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
