from sqlalchemy import Column, BigInteger, Integer, String, Text, DateTime, Date, Numeric, JSON, SmallInteger
from sqlalchemy.sql import func
from .database import Base

# MySQL 用 BIGINT，SQLite 用 INTEGER（SQLite 只有 INTEGER 主键才能自增）
PK = BigInteger().with_variant(Integer, "sqlite")


class TimestampMixin:
    created_at = Column(DateTime, server_default=func.now(), comment="创建时间")
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), comment="更新时间")
    is_deleted = Column(SmallInteger, default=0, comment="是否删除 0否 1是")


class Project(Base, TimestampMixin):
    __tablename__ = "project"
    id = Column(PK, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False, comment="项目名称")
    code = Column(String(50), nullable=False, unique=True, comment="项目编码")
    description = Column(Text, comment="项目描述")
    status = Column(SmallInteger, default=1, comment="1在线/启用 0下线/停用")
    customer_id = Column(BigInteger, comment="关联甲方ID（一个项目只关联一个甲方）")


class Customer(Base, TimestampMixin):
    __tablename__ = "customer"
    id = Column(PK, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False, comment="甲方名称")
    code = Column(String(50), nullable=False, unique=True, comment="甲方编码")
    contact = Column(String(50), comment="联系人")
    phone = Column(String(20), comment="联系电话")
    status = Column(SmallInteger, default=1)
    project_ids = Column(JSON, comment="关联项目ID数组（一个甲方可关联多个项目）")


class User(Base, TimestampMixin):
    __tablename__ = "user"
    id = Column(PK, primary_key=True, autoincrement=True)
    username = Column(String(50), nullable=False, unique=True, comment="登录账号")
    password_hash = Column(String(255), nullable=False, comment="密码哈希")
    real_name = Column(String(50), comment="姓名")
    role = Column(String(20), nullable=False, comment="admin/warehouse/processor/viewer")
    project_ids = Column(JSON, comment="可访问项目ID数组，NULL表示全部")
    status = Column(SmallInteger, default=1)


class CustomerMaterial(Base, TimestampMixin):
    __tablename__ = "customer_material"
    id = Column(PK, primary_key=True, autoincrement=True)
    customer_id = Column(BigInteger, nullable=False, index=True, comment="甲方ID")
    code = Column(String(100), nullable=False, comment="客户物料编码")
    name = Column(String(200), nullable=False, comment="客户物料名称")
    spec = Column(String(200), comment="规格型号")
    unit = Column(String(20), comment="计量单位")
    attrs = Column(JSON, comment="自定义属性")
    status = Column(SmallInteger, default=1)


class InternalMaterial(Base, TimestampMixin):
    __tablename__ = "internal_material"
    id = Column(PK, primary_key=True, autoincrement=True)
    code = Column(String(50), nullable=False, unique=True, comment="我方内部编码")
    name = Column(String(200), nullable=False, comment="内部名称")
    category = Column(String(100), index=True, comment="物料类别（用于工艺匹配）")
    spec = Column(String(200), comment="规格")
    unit = Column(String(20), comment="单位")
    process_route_id = Column(BigInteger, comment="默认工艺路线ID")
    price_base = Column(Numeric(12, 2), comment="报价基准价")
    status = Column(SmallInteger, default=1)


class MaterialMapping(Base, TimestampMixin):
    __tablename__ = "material_mapping"
    id = Column(PK, primary_key=True, autoincrement=True)
    customer_material_id = Column(BigInteger, nullable=False, index=True, comment="客户物料ID")
    internal_material_id = Column(BigInteger, nullable=False, index=True, comment="内部物料ID")
    coefficient = Column(Numeric(12, 4), nullable=False, default=1, comment="换算系数")
    mapping_type = Column(String(20), nullable=False, comment="one2one / many2one")
    group_key = Column(String(100), index=True, comment="多对一分组键")
    status = Column(SmallInteger, default=1)


class ProcessRoute(Base, TimestampMixin):
    __tablename__ = "process_route"
    id = Column(PK, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False, comment="工艺路线名称")
    internal_material_id = Column(BigInteger, comment="绑定内部物料，NULL表示按类别匹配")
    category = Column(String(100), comment="适用类别")
    steps = Column(JSON, nullable=False, comment="工序列表")
    status = Column(SmallInteger, default=1)


class ImportTemplate(Base, TimestampMixin):
    __tablename__ = "import_template"
    id = Column(PK, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False, comment="模板名称")
    scene = Column(String(50), nullable=False, index=True, comment="inbound_notice / material / mapping")
    fields = Column(JSON, nullable=False, comment="字段定义数组")
    status = Column(SmallInteger, default=1)
    created_by = Column(BigInteger)


class ImportRecord(Base, TimestampMixin):
    __tablename__ = "import_record"
    id = Column(PK, primary_key=True, autoincrement=True)
    template_id = Column(BigInteger, nullable=False, index=True, comment="模板ID")
    file_url = Column(String(255), nullable=False, comment="文件地址")
    status = Column(String(20), default="pending", comment="pending/processing/success/failed")
    total_rows = Column(Integer, default=0)
    success_rows = Column(Integer, default=0)
    error_log = Column(Text, comment="错误日志")


class InboundNotice(Base, TimestampMixin):
    __tablename__ = "inbound_notice"
    id = Column(PK, primary_key=True, autoincrement=True)
    notice_no = Column(String(50), nullable=False, unique=True, comment="待接收清单号")
    project_id = Column(BigInteger, nullable=False, index=True)
    customer_id = Column(BigInteger, nullable=False, index=True)
    source = Column(String(20), nullable=False, comment="import / manual")
    import_record_id = Column(BigInteger)
    expected_date = Column(Date, comment="预计到货日")
    status = Column(String(20), default="pending", comment="pending/partial/received")
    remark = Column(Text)


class InboundNoticeItem(Base, TimestampMixin):
    __tablename__ = "inbound_notice_item"
    id = Column(PK, primary_key=True, autoincrement=True)
    notice_id = Column(BigInteger, nullable=False, index=True)
    item_no = Column(String(50), unique=True, index=True, comment="明细标识号：INI+日期+行序号+随机串")
    raw_code = Column(String(100), comment="Excel原始客户物料编码")
    customer_material_id = Column(BigInteger, comment="匹配到的客户物料ID")
    qty = Column(Numeric(12, 3), nullable=False)
    unit = Column(String(20))
    expected_date = Column(DateTime, comment="预计到货时间（明细级，精确到秒）")
    attrs = Column(JSON, comment="自定义字段值")
    status = Column(String(20), default="pending", comment="pending/matched")


class GoodsReceipt(Base, TimestampMixin):
    __tablename__ = "goods_receipt"
    id = Column(PK, primary_key=True, autoincrement=True)
    receipt_no = Column(String(50), nullable=False, unique=True, comment="收货单号")
    notice_id = Column(BigInteger, nullable=False, index=True)
    project_id = Column(BigInteger, nullable=False)
    customer_id = Column(BigInteger, nullable=False)
    receive_date = Column(DateTime, nullable=False, comment="实际到货时间")
    total_qty = Column(Numeric(12, 3))
    handler = Column(String(50))
    status = Column(String(20), default="created", comment="created/inspected/stored")


class QualityInspection(Base, TimestampMixin):
    __tablename__ = "quality_inspection"
    id = Column(PK, primary_key=True, autoincrement=True)
    receipt_id = Column(BigInteger, nullable=False, index=True)
    receipt_item_id = Column(BigInteger, nullable=False, index=True)
    result = Column(String(20), nullable=False, comment="pass/reject/concession")
    checked_qty = Column(Numeric(12, 3))
    inspector = Column(String(50))
    note = Column(Text)


class Batch(Base, TimestampMixin):
    __tablename__ = "batch"
    id = Column(PK, primary_key=True, autoincrement=True)
    batch_no = Column(String(50), nullable=False, unique=True, comment="收货批次号")
    receipt_id = Column(BigInteger, nullable=False, index=True)
    customer_id = Column(BigInteger, nullable=False, index=True)
    project_id = Column(BigInteger, nullable=False, index=True)
    customer_material_id = Column(BigInteger, nullable=False)
    internal_material_id = Column(BigInteger, nullable=False, index=True)
    receive_date = Column(Date)
    qty = Column(Numeric(12, 3), comment="批次数量")
    status = Column(String(20), default="stored", comment="stored/processing/shipped")


class Location(Base, TimestampMixin):
    __tablename__ = "location"
    id = Column(PK, primary_key=True, autoincrement=True)
    code = Column(String(50), nullable=False, unique=True, comment="库位编码")
    zone = Column(String(50))
    rack = Column(String(50))
    level = Column(String(20))
    position = Column(String(20))
    status = Column(SmallInteger, default=1)


class Inventory(Base, TimestampMixin):
    __tablename__ = "inventory"
    id = Column(PK, primary_key=True, autoincrement=True)
    batch_id = Column(BigInteger, nullable=False, index=True)
    internal_material_id = Column(BigInteger, nullable=False, index=True)
    customer_id = Column(BigInteger, nullable=False, index=True)
    project_id = Column(BigInteger, nullable=False, index=True)
    location_id = Column(BigInteger, nullable=False)
    qty = Column(Numeric(12, 3), nullable=False, comment="在库数量")
    available_qty = Column(Numeric(12, 3), nullable=False, comment="可用数量")
    locked_qty = Column(Numeric(12, 3), default=0, comment="锁定数量")


class WorkOrder(Base, TimestampMixin):
    __tablename__ = "work_order"
    id = Column(PK, primary_key=True, autoincrement=True)
    order_no = Column(String(50), nullable=False, unique=True, comment="工单号")
    project_id = Column(BigInteger, nullable=False)
    internal_material_id = Column(BigInteger, nullable=False)
    process_route_id = Column(BigInteger, nullable=False)
    source_batch_ids = Column(JSON, comment="来源批次ID数组")
    qty = Column(Numeric(12, 3))
    output_qty = Column(Numeric(12, 3), comment="产出数量（归原批次）")
    status = Column(String(20), default="created", comment="created/processing/done")
    handler = Column(String(50))
    start_time = Column(DateTime)
    end_time = Column(DateTime)


class WorkOrderStep(Base, TimestampMixin):
    __tablename__ = "work_order_step"
    id = Column(PK, primary_key=True, autoincrement=True)
    work_order_id = Column(BigInteger, nullable=False, index=True)
    step_name = Column(String(100), nullable=False)
    seq = Column(Integer, nullable=False)
    qty_in = Column(Numeric(12, 3))
    qty_out = Column(Numeric(12, 3))
    operator = Column(String(50))
    operated_at = Column(DateTime)


class LossRecord(Base, TimestampMixin):
    __tablename__ = "loss_record"
    id = Column(PK, primary_key=True, autoincrement=True)
    work_order_id = Column(BigInteger, nullable=False, index=True)
    batch_id = Column(BigInteger, nullable=False)
    qty = Column(Numeric(12, 3), nullable=False)
    reason = Column(String(200))


class OutboundOrder(Base, TimestampMixin):
    __tablename__ = "outbound_order"
    id = Column(PK, primary_key=True, autoincrement=True)
    outbound_no = Column(String(50), nullable=False, unique=True, comment="出库单号")
    project_id = Column(BigInteger, nullable=False)
    customer_id = Column(BigInteger, nullable=False)
    type = Column(String(20), nullable=False, comment="partial / full")
    status = Column(String(20), default="created", comment="created/picking/checked/shipped/withdrawn")
    remark = Column(Text)


class OutboundDetail(Base, TimestampMixin):
    __tablename__ = "outbound_detail"
    id = Column(PK, primary_key=True, autoincrement=True)
    outbound_id = Column(BigInteger, nullable=False, index=True)
    batch_id = Column(BigInteger, nullable=False, index=True, comment="来源批次（混拣追溯）")
    internal_material_id = Column(BigInteger, nullable=False)
    location_id = Column(BigInteger, nullable=False)
    qty = Column(Numeric(12, 3), nullable=False)


class Quotation(Base, TimestampMixin):
    __tablename__ = "quotation"
    id = Column(PK, primary_key=True, autoincrement=True)
    quote_no = Column(String(50), nullable=False, unique=True, comment="报价单号")
    notice_id = Column(BigInteger, nullable=False, index=True)
    project_id = Column(BigInteger, nullable=False)
    customer_id = Column(BigInteger, nullable=False)
    status = Column(String(20), default="draft", comment="draft/confirmed")
    total_amount = Column(Numeric(14, 2))


class QuotationItem(Base, TimestampMixin):
    __tablename__ = "quotation_item"
    id = Column(PK, primary_key=True, autoincrement=True)
    quotation_id = Column(BigInteger, nullable=False, index=True)
    item_type = Column(String(50), nullable=False, comment="process_fee/material_fee/...可扩展")
    description = Column(String(200))
    qty = Column(Numeric(12, 3))
    unit_price = Column(Numeric(12, 2))
    amount = Column(Numeric(14, 2))
    extensible = Column(SmallInteger, default=1)


class ScanRecord(Base, TimestampMixin):
    __tablename__ = "scan_record"
    id = Column(PK, primary_key=True, autoincrement=True)
    raw_code = Column(String(200), nullable=False, index=True, comment="扫码原始码值")
    scene = Column(String(50), nullable=False, comment="receive/shelve/pick/outbound")
    photo_url = Column(String(255))
    note = Column(String(500))
    parsed = Column(SmallInteger, default=0)
    related_id = Column(BigInteger)
    status = Column(String(20), default="pending", comment="pending/resolved")
    created_by = Column(BigInteger)


class OperationLog(Base, TimestampMixin):
    __tablename__ = "operation_log"
    id = Column(PK, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger)
    module = Column(String(50))
    action = Column(String(100))
    detail = Column(JSON)
