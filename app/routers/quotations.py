from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from ..database import get_db
from ..schemas import QuotationItemIn, Resp
from ..auth import get_current_user, require_access, ROLE_VIEWER
from .. import models
from ..utils import to_dict, to_list, gen_no, resolve_internal_material

# 报价管理仅管理员可操作；查看角色只读（供首页看板统计草稿报价数）
router = APIRouter(
    prefix="/quotations", tags=["报价"],
    dependencies=[Depends(require_access(read_roles={ROLE_VIEWER}))],
)


@router.get("", response_model=Resp)
def list_quotations(project_id: int = None, customer_id: int = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.Quotation).filter(models.Quotation.is_deleted == 0)
    if project_id:
        q = q.filter(models.Quotation.project_id == project_id)
    if customer_id:
        q = q.filter(models.Quotation.customer_id == customer_id)
    quotations = q.order_by(models.Quotation.id.desc()).all()
    data = to_list(quotations)
    # 批量补齐展示用名称，避免逐条查询
    project_ids = {x.project_id for x in quotations if x.project_id}
    customer_ids = {x.customer_id for x in quotations if x.customer_id}
    notice_ids = {x.notice_id for x in quotations if x.notice_id}
    project_names = {p.id: p.name for p in db.query(models.Project).filter(models.Project.id.in_(project_ids)).all()} if project_ids else {}
    customer_names = {c.id: c.name for c in db.query(models.Customer).filter(models.Customer.id.in_(customer_ids)).all()} if customer_ids else {}
    notice_nos = {n.id: n.notice_no for n in db.query(models.InboundNotice).filter(models.InboundNotice.id.in_(notice_ids)).all()} if notice_ids else {}
    for d in data:
        d["project_name"] = project_names.get(d["project_id"])
        d["customer_name"] = customer_names.get(d["customer_id"])
        d["notice_no"] = notice_nos.get(d["notice_id"])
    return Resp(data=data)


@router.get("/{qid}", response_model=Resp)
def get_quotation(qid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.Quotation).filter(models.Quotation.id == qid).first()
    if not q:
        raise HTTPException(status_code=404, detail="报价单不存在")
    data = to_dict(q)
    data["items"] = to_list(db.query(models.QuotationItem).filter(models.QuotationItem.quotation_id == qid).all())
    _attach_names(db, data)
    return Resp(data=data)


@router.post("/from-notice/{notice_id}", response_model=Resp)
def from_notice(notice_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """从待接收清单生成报价单：加工费 + 物料货款两项（可插拔扩展）。"""
    notice = db.query(models.InboundNotice).filter(models.InboundNotice.id == notice_id, models.InboundNotice.is_deleted == 0).first()
    if not notice:
        raise HTTPException(status_code=404, detail="待接收清单不存在")

    items = db.query(models.InboundNoticeItem).filter(models.InboundNoticeItem.notice_id == notice_id).all()
    if not items:
        raise HTTPException(status_code=400, detail="清单无明细，无法生成报价")

    quotation = models.Quotation(
        quote_no=gen_no(db, models.Quotation, "Q", "quote_no"),
        notice_id=notice_id, project_id=notice.project_id, customer_id=notice.customer_id,
        status="draft", total_amount=0,
    )
    db.add(quotation); db.flush()

    agg = {}
    for it in items:
        if it.customer_material_id is None:
            continue
        internal, coeff = resolve_internal_material(db, it.customer_material_id)
        key = internal.id if internal else 0
        if key not in agg:
            agg[key] = {"internal": internal, "qty": Decimal("0")}
        agg[key]["qty"] += (it.qty or 0) * coeff

    total = Decimal("0")
    for key, val in agg.items():
        internal = val["internal"]
        qty = val["qty"]
        price_base = internal.price_base if internal and internal.price_base is not None else Decimal("0")
        process_fee = (price_base * qty).quantize(Decimal("0.01"))
        db.add(models.QuotationItem(
            quotation_id=quotation.id, item_type="process_fee",
            description=f"加工费-{internal.name if internal else '未映射'}",
            qty=qty, unit_price=price_base, amount=process_fee, extensible=1,
        ))
        # 物料货款默认占位 0，用户可按实际再补充/编辑
        db.add(models.QuotationItem(
            quotation_id=quotation.id, item_type="material_fee",
            description=f"物料货款-{internal.name if internal else '未映射'}",
            qty=qty, unit_price=Decimal("0"), amount=Decimal("0"), extensible=1,
        ))
        total += process_fee

    quotation.total_amount = total
    db.commit(); db.refresh(quotation)
    return Resp(data={"id": quotation.id, "quote_no": quotation.quote_no, "total_amount": float(total)})


@router.post("/{qid}/items", response_model=Resp)
def add_item(qid: int, payload: QuotationItemIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _ensure_editable(db, qid)
    item = models.QuotationItem(
        quotation_id=qid, item_type=payload.item_type, description=payload.description,
        qty=payload.qty, unit_price=payload.unit_price,
        amount=payload.amount if payload.amount is not None else ((payload.unit_price or 0) * (payload.qty or 0)),
        extensible=1,
    )
    db.add(item); db.commit(); db.refresh(item)
    _recalc_total(db, qid)
    return Resp(data=to_dict(item))


@router.put("/{qid}/items/{iid}", response_model=Resp)
def update_item(qid: int, iid: int, payload: QuotationItemIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    item = db.query(models.QuotationItem).filter(models.QuotationItem.id == iid, models.QuotationItem.quotation_id == qid).first()
    if not item:
        raise HTTPException(status_code=404, detail="报价项不存在")
    _ensure_editable(db, qid)
    item.item_type = payload.item_type
    item.description = payload.description
    item.qty = payload.qty
    item.unit_price = payload.unit_price
    item.amount = payload.amount if payload.amount is not None else ((payload.unit_price or 0) * (payload.qty or 0))
    db.commit()
    _recalc_total(db, qid)
    return Resp(data=to_dict(item))


@router.delete("/{qid}/items/{iid}", response_model=Resp)
def delete_item(qid: int, iid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    item = db.query(models.QuotationItem).filter(models.QuotationItem.id == iid, models.QuotationItem.quotation_id == qid).first()
    if not item:
        raise HTTPException(status_code=404, detail="报价项不存在")
    _ensure_editable(db, qid)
    db.delete(item); db.commit()
    _recalc_total(db, qid)
    return Resp()


@router.post("/{qid}/confirm", response_model=Resp)
def confirm(qid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.Quotation).filter(models.Quotation.id == qid).first()
    if not q:
        raise HTTPException(status_code=404, detail="报价单不存在")
    if q.status != "draft":
        raise HTTPException(status_code=400, detail="仅待确认的报价单可确认")
    q.status = "confirmed"
    db.commit()
    return Resp(data={"status": q.status})


@router.post("/{qid}/withdraw", response_model=Resp)
def withdraw(qid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """撤回报价：仅 draft（待确认）状态可撤回，确认后不可撤回。"""
    q = db.query(models.Quotation).filter(models.Quotation.id == qid).first()
    if not q:
        raise HTTPException(status_code=404, detail="报价单不存在")
    if q.status != "draft":
        raise HTTPException(status_code=400, detail="仅待确认的报价单可撤回")
    q.status = "withdrawn"
    db.commit()
    return Resp(data={"status": q.status})


def _ensure_editable(db: Session, qid: int):
    """仅 draft（待确认）状态允许编辑明细，确认/撤回后锁定。"""
    q = db.query(models.Quotation).filter(models.Quotation.id == qid).first()
    if not q:
        raise HTTPException(status_code=404, detail="报价单不存在")
    if q.status != "draft":
        raise HTTPException(status_code=400, detail="报价单已确认或已撤回，明细已锁定不可编辑")
    return q


def _attach_names(db: Session, data: dict):
    """为单张报价单补充项目名称、甲方名称、清单号。"""
    project = db.query(models.Project).filter(models.Project.id == data.get("project_id")).first()
    customer = db.query(models.Customer).filter(models.Customer.id == data.get("customer_id")).first()
    notice = db.query(models.InboundNotice).filter(models.InboundNotice.id == data.get("notice_id")).first()
    data["project_name"] = project.name if project else None
    data["customer_name"] = customer.name if customer else None
    data["notice_no"] = notice.notice_no if notice else None
    return data


def _recalc_total(db: Session, qid: int):
    items = db.query(models.QuotationItem).filter(models.QuotationItem.quotation_id == qid).all()
    total = sum((i.amount or 0) for i in items)
    q = db.query(models.Quotation).filter(models.Quotation.id == qid).first()
    if q:
        q.total_amount = total
        db.commit()
