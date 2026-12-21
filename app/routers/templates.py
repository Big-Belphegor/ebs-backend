import os
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from sqlalchemy.orm import Session
from ..database import get_db
from ..schemas import TemplateIn, Resp
from ..auth import get_current_user
from .. import models
from ..utils import to_dict, to_list, gen_no

router = APIRouter(prefix="/templates", tags=["模板与导入"])

UPLOAD_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)


@router.get("", response_model=Resp)
def list_templates(scene: str = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.ImportTemplate).filter(models.ImportTemplate.is_deleted == 0)
    if scene:
        q = q.filter(models.ImportTemplate.scene == scene)
    return Resp(data=to_list(q.all()))


@router.post("", response_model=Resp)
def create_template(payload: TemplateIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    data = payload.model_dump()
    data["fields"] = [f if isinstance(f, dict) else f for f in data["fields"]]
    t = models.ImportTemplate(**data, created_by=user.id)
    db.add(t); db.commit(); db.refresh(t)
    return Resp(data=to_dict(t))


@router.put("/{tid}", response_model=Resp)
def update_template(tid: int, payload: TemplateIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    t = db.query(models.ImportTemplate).filter(models.ImportTemplate.id == tid, models.ImportTemplate.is_deleted == 0).first()
    if not t:
        raise HTTPException(status_code=404, detail="模板不存在")
    t.name = payload.name
    t.scene = payload.scene
    t.status = payload.status
    t.fields = [f.model_dump() if hasattr(f, "model_dump") else f for f in payload.fields]
    db.commit(); db.refresh(t)
    return Resp(data=to_dict(t))


@router.delete("/{tid}", response_model=Resp)
def delete_template(tid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    t = db.query(models.ImportTemplate).filter(models.ImportTemplate.id == tid).first()
    if not t:
        raise HTTPException(status_code=404, detail="模板不存在")
    t.is_deleted = 1
    db.commit()
    return Resp()


@router.get("/records/{rid}", response_model=Resp)
def get_record(rid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    r = db.query(models.ImportRecord).filter(models.ImportRecord.id == rid).first()
    if not r:
        raise HTTPException(status_code=404, detail="导入记录不存在")
    return Resp(data=to_dict(r))


@router.get("/records", response_model=Resp)
def list_records(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return Resp(data=to_list(db.query(models.ImportRecord).order_by(models.ImportRecord.id.desc()).all()))


@router.post("/import", response_model=Resp)
def import_excel(
    template_id: int = Form(...),
    project_id: int = Form(...),
    customer_id: int = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    """按自定义模板解析 Excel，生成待接收清单。字段映射失败的行记入错误日志。"""
    import openpyxl

    template = db.query(models.ImportTemplate).filter(models.ImportTemplate.id == template_id, models.ImportTemplate.is_deleted == 0).first()
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")

    # 保存文件
    ts = datetime.now().strftime("%Y%m%d%H%M%S")
    filename = f"import_{ts}_{file.filename}"
    filepath = os.path.join(UPLOAD_DIR, filename)
    with open(filepath, "wb") as f:
        f.write(file.file.read())

    record = models.ImportRecord(template_id=template_id, file_url=filepath, status="processing")
    db.add(record); db.commit(); db.refresh(record)

    fields = template.fields  # [{key,label,type,required,column_index,rule}]
    # 找到用作客户物料编码的字段
    code_field = next((f for f in fields if f.get("key") in ("material_code", "code", "customer_material_code")), None)
    if not code_field:
        code_field = next((f for f in fields if f.get("type") == "code"), None)

    errors = []
    success = 0
    items = []
    total_rows = 0
    try:
        wb = openpyxl.load_workbook(filepath, data_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(min_row=2, values_only=True))  # 跳过表头
        total_rows = len(rows)
        record.total_rows = total_rows

        for row_no, row in enumerate(rows, start=2):
            if all(cell is None or str(cell).strip() == "" for cell in row):
                continue
            values = {}
            for f in fields:
                idx = f.get("column_index", 0)
                values[f["key"]] = row[idx] if idx < len(row) else None

            # 必填校验
            missing = [f["label"] for f in fields if f.get("required") and (values.get(f["key"]) is None or str(values.get(f["key"])).strip() == "")]
            if missing:
                errors.append(f"第{row_no}行缺少必填字段：{','.join(missing)}")
                continue

            raw_code = str(values.get(code_field["key"], "")).strip() if code_field else ""
            cm = db.query(models.CustomerMaterial).filter(
                models.CustomerMaterial.customer_id == customer_id,
                models.CustomerMaterial.code == raw_code,
                models.CustomerMaterial.is_deleted == 0,
            ).first()
            if not cm:
                errors.append(f"第{row_no}行客户物料编码[{raw_code}]未匹配到客户物料主数据")
                continue

            qty_raw = values.get("qty") or values.get("quantity") or 0
            try:
                qty = float(qty_raw)
            except (ValueError, TypeError):
                errors.append(f"第{row_no}行数量格式错误：{qty_raw}")
                continue

            attrs = {k: str(v) for k, v in values.items() if k not in (code_field["key"] if code_field else "", "qty", "quantity")}
            items.append(models.InboundNoticeItem(
                notice_id=None, raw_code=raw_code, customer_material_id=cm.id,
                qty=qty, unit=values.get("unit"), attrs=attrs, status="matched",
            ))
            success += 1

        # 仅在存在成功转换的行时才生成待接收清单；全部失败时只记录日志，
        # 避免失败导入造成待接收清单数量自增。
        record.success_rows = success
        record.error_log = "\n".join(errors) if errors else None
        notice_id = None
        if success > 0:
            notice = models.InboundNotice(
                notice_no=gen_no(db, models.InboundNotice, "IN", "notice_no"),
                project_id=project_id, customer_id=customer_id, source="import",
                import_record_id=record.id, status="pending",
            )
            db.add(notice); db.flush()
            for it in items:
                it.notice_id = notice.id
                db.add(it)
            notice_id = notice.id

        record.status = "success" if success > 0 else "failed"
        db.commit()
        return Resp(data={"record_id": record.id, "notice_id": notice_id, "success": success, "errors": errors})
    except Exception as e:
        # 生成失败时回滚，避免残留的清单/明细被一并提交；仅保留导入日志
        db.rollback()
        record.total_rows = total_rows
        record.success_rows = success
        record.status = "failed"
        row_errors = "\n".join(errors)
        detail = f"生成待接收清单失败：{e}"
        record.error_log = (row_errors + "\n" + detail) if row_errors else detail
        db.commit()
        return Resp(code=1, message=f"解析失败：{e}", data={"record_id": record.id, "notice_id": None})
