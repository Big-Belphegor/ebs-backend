from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from ..database import get_db
from ..schemas import QuotationItemIn, Resp
from ..auth import get_current_user
from .. import models
from ..utils import to_dict, to_list, gen_no, resolve_internal_material

router = APIRouter(prefix="/quotations", tags=["报价"])


@router.get("", response_model=Resp)
def list_quotations(project_id: int = None, customer_id: int = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.Quotation).filter(models.Quotation.is_deleted == 0)
    if project_id:
        q = q.filter(models.Quotation.project_id == project_id)
    if customer_id:
        q = q.filter(models.Quotation.customer_id == customer_id)
    return Resp(data=to_list(q.order_by(models.Quotation.id.desc()).all()))


@router.get("/{qid}", response_model=Resp)
def get_quotation(qid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.Quotation).filter(models.Quotation.id == qid).first()
    if not q:
        raise HTTPException(status_code=404, detail="报价单不存在")
    data = to_dict(q)
    data["items"] = to_list(db.query(models.QuotationItem).filter(models.QuotationItem.quotation_id == qid).all())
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
    q = db.query(models.Quotation).filter(models.Quotation.id == qid).first()
    if not q:
        raise HTTPException(status_code=404, detail="报价单不存在")
    item = models.QuotationItem(
        quotation_id=qid, item_type=payload.item_type, description=payload.description,
        qty=payload.qty, unit_price=payload.unit_price,
        amount=payload.amount if payload.amount is not None else ((payload.unit_price or 0) * (payload.qty or 0)),
        extensible=1,
    )
    db.add(item); db.commit(); db.refresh(item)
    return Resp(data=to_dict(item))


@router.put("/{qid}/items/{iid}", response_model=Resp)
def update_item(qid: int, iid: int, payload: QuotationItemIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    item = db.query(models.QuotationItem).filter(models.QuotationItem.id == iid, models.QuotationItem.quotation_id == qid).first()
    if not item:
        raise HTTPException(status_code=404, detail="报价项不存在")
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
    db.delete(item); db.commit()
    _recalc_total(db, qid)
    return Resp()


@router.post("/{qid}/confirm", response_model=Resp)
def confirm(qid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.Quotation).filter(models.Quotation.id == qid).first()
    if not q:
        raise HTTPException(status_code=404, detail="报价单不存在")
    q.status = "confirmed"
    db.commit()
    return Resp(data={"status": q.status})


def _recalc_total(db: Session, qid: int):
    items = db.query(models.QuotationItem).filter(models.QuotationItem.quotation_id == qid).all()
    total = sum((i.amount or 0) for i in items)
    q = db.query(models.Quotation).filter(models.Quotation.id == qid).first()
    if q:
        q.total_amount = total
        db.commit()
