# app/api/routes_room_allocation_base.py — [v2.1.0]
# مدیریت «مبنای اولیهٔ تخصیص اتاق»: ثبت یک‌باره + تشخیص تغییرات زمان‌بندی استاد
# و تخصیص اتاق فقط برای کلاس‌های تغییرکرده.
# این روتر کاملاً «افزودنی» است و هیچ مسیر موجودی را بازنویسی نمی‌کند.
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import Dict, Any, List, Optional
import hashlib
import json
import logging

from app.core.database import get_db
from app.models.schedule import ScheduledClass
from app.models.room import Room
from app.models.room_allocation_base import RoomAllocationBase
from app.services.room_allocation_service import RoomAllocationService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/room-allocation-base", tags=["Room Allocation Base"])


def _class_signature(cls: ScheduledClass) -> Dict[str, Any]:
    """امضای یک کلاس برای مقایسهٔ نسخه‌ها (اتاق عمداً نادیده گرفته می‌شود)."""
    return {
        "id": cls.id,
        "course_code": cls.course_code or "",
        "course_title": cls.course_title or "",
        "group_number": cls.group_number or 1,
        "instructor_code": cls.instructor_code or "",
        "day": cls.day,
        "start": cls.start_time or "",
        "end": cls.end_time or "",
    }


def _hash_signatures(sigs: List[Dict[str, Any]]) -> str:
    payload = json.dumps(sorted(sigs, key=lambda s: (s["id"] is None, s["id"])), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _get_scenario_classes(db: Session, scenario_id: int) -> List[ScheduledClass]:
    return db.query(ScheduledClass).filter(ScheduledClass.scenario_id == scenario_id).all()


def _compute_state(db: Session, scenario_id: int) -> Dict[str, Any]:
    """وضعیت مبنا نسبت به زمان‌بندی فعلی: unchanged / changed / no_base / no_classes."""
    classes = _get_scenario_classes(db, scenario_id)
    if not classes:
        return {"has_base": False, "status": "no_classes", "message": "کلاسی برای این سناریو ثبت نشده است."}

    current_sigs = [_class_signature(c) for c in classes]
    current_hash = _hash_signatures(current_sigs)

    base = db.query(RoomAllocationBase).filter(RoomAllocationBase.scenario_id == scenario_id).first()
    if not base:
        return {"has_base": False, "status": "no_base", "schedule_hash": current_hash,
                "classes_count": len(classes)}

    if base.base_hash == current_hash:
        return {"has_base": True, "status": "unchanged", "base_hash": base.base_hash,
                "classes_count": len(classes)}

    # مقایسهٔ جزئی برای نمایش میزان تغییرات
    base_sigs = json.loads(base.classes_json or "[]")
    base_by_id = {s["id"]: s for s in base_sigs}
    current_by_id = {s["id"]: s for s in current_sigs}

    added_ids = [i for i in current_by_id if i not in base_by_id]
    removed_ids = [i for i in base_by_id if i not in current_by_id]
    updated_ids = [i for i in current_by_id
                   if i in base_by_id and json.dumps(base_by_id[i], sort_keys=True, ensure_ascii=False)
                   != json.dumps(current_by_id[i], sort_keys=True, ensure_ascii=False)]

    summary = {"added": len(added_ids), "removed": len(removed_ids),
               "updated": len(updated_ids), "total_changed": len(added_ids) + len(removed_ids) + len(updated_ids)}

    # اگر کاربر قبلاً برای همین نسخه «خیر» گفته، دوباره نپرس
    if base.dismissed_hash and base.dismissed_hash == current_hash:
        return {"has_base": True, "status": "dismissed", "base_hash": base.base_hash,
                "classes_count": len(classes)}

    return {"has_base": True, "status": "changed", "base_hash": base.base_hash,
            "schedule_hash": current_hash, "summary": summary,
            "changed_ids": added_ids + removed_ids + updated_ids,
            "added_ids": added_ids, "removed_ids": removed_ids, "updated_ids": updated_ids,
            "classes_count": len(classes)}


@router.get("/state/{scenario_id}")
def get_base_state(scenario_id: int, db: Session = Depends(get_db)):
    """[v2.1.0] وضعیت مبنا: اگر مبنا ثبت نشده → no_base؛ اگر زمان‌بندی تغییر کرده →
    changed همراه با خلاصهٔ تعداد تغییرات؛ در غیر این صورت unchanged (دیگر پرسیده نمی‌شود)."""
    return _compute_state(db, scenario_id)


@router.post("/apply")
def apply_base(payload: Dict[str, Any], db: Session = Depends(get_db)):
    """[v2.1.0] ثبت/به‌روزرسانی مبنا. بعد از درج موفق «مبنای اولیه» (یا یک تخصیص کامل)
    صدا زده می‌شود تا تا زمان تغییر زمان‌بندی، دوباره پرسش نشود."""
    scenario_id = payload.get("scenario_id")
    if not scenario_id:
        raise HTTPException(400, "scenario_id الزامی است")

    classes = _get_scenario_classes(db, scenario_id)
    sigs = [_class_signature(c) for c in classes]
    h = _hash_signatures(sigs)

    base = db.query(RoomAllocationBase).filter(RoomAllocationBase.scenario_id == scenario_id).first()
    if not base:
        base = RoomAllocationBase(scenario_id=scenario_id)
        db.add(base)
    base.base_hash = h
    base.classes_json = json.dumps(sigs, ensure_ascii=False)
    base.classes_count = len(classes)
    base.dismissed_hash = None
    db.commit()
    logger.info(f"📌 مبنای تخصیص اتاق برای scenario {scenario_id} ثبت شد ({len(classes)} کلاس).")
    return {"ok": True, "status": "applied", "classes_count": len(classes)}


@router.post("/dismiss")
def dismiss_base(payload: Dict[str, Any], db: Session = Depends(get_db)):
    """[v2.1.0] کاربر گفت «خیر، مبنای قبلی بماند» → برای همین نسخهٔ زمان‌بندی دیگر پرسیده نمی‌شود؛
    با تغییر بعدی زمان‌بندی، دوباره پرسش مطرح می‌شود."""
    scenario_id = payload.get("scenario_id")
    if not scenario_id:
        raise HTTPException(400, "scenario_id الزامی است")

    classes = _get_scenario_classes(db, scenario_id)
    current_hash = _hash_signatures([_class_signature(c) for c in classes])

    base = db.query(RoomAllocationBase).filter(RoomAllocationBase.scenario_id == scenario_id).first()
    if not base:
        raise HTTPException(404, "مبنایی برای این سناریو ثبت نشده است")
    base.dismissed_hash = current_hash
    db.commit()
    return {"ok": True, "status": "dismissed"}


@router.post("/apply-changes")
def apply_changes(payload: Dict[str, Any], db: Session = Depends(get_db)):
    """[v2.1.0] تخصیص اتاق فقط برای کلاس‌های تغییرکرده.
    برای کلاس‌هایی که ستون اتاق در زمان‌بندی استاد دارند، همان اتاق مبنا می‌شود؛
    بقیه با موتور اکتشافی (بدون تداخل با تخصیص‌های موجود) اتاق می‌گیرند.
    در پایان مبنا با نسخهٔ جدید زمان‌بندی همگام می‌شود."""
    scenario_id = payload.get("scenario_id")
    class_ids = payload.get("class_ids") or []
    if not scenario_id:
        raise HTTPException(400, "scenario_id الزامی است")
    if not class_ids:
        raise HTTPException(400, "class_ids خالی است")

    classes = _get_scenario_classes(db, scenario_id)
    by_id = {c.id: c for c in classes}

    # کلاس‌های حذف‌شده از زمان‌بندی در سناریو وجود ندارند → رد می‌شوند (نه خطا)
    targets = []
    skipped = []
    for cid in class_ids:
        cls = by_id.get(int(cid))
        if cls is None:
            skipped.append(cid)
        else:
            targets.append(cls)
    if not targets:
        raise HTTPException(400, "هیچ‌یک از کلاس‌های ارسالی در سناریو موجود نیست (همه حذف شده‌اند)")

    # --- ۱) کلاس‌هایی که ستون اتاق معتبری در زمان‌بندی دارند → همان اتاق
    rooms = db.query(Room).all()
    room_by_name = {r.name.strip(): r for r in rooms}
    applied_column = []
    remaining = []
    for cls in targets:
        room_name = (cls.room_name or "").strip()
        if room_name and room_name != "بدون اتاق" and room_name in room_by_name:
            room = room_by_name[room_name]
            cls.room_id = room.id
            cls.room_name = room.name
            cls.room_capacity = room.capacity
            applied_column.append(cls.id)
        else:
            remaining.append(cls)

    # --- ۲) بقیه → موتور اکتشافی فقط برای همین کلاس‌ها (اشغال‌های موجود نادیده از خودشان)
    allocated_count = len(applied_column)
    if remaining:
        schedule_payload = [{
            "id": c.id,
            "course_name": c.course_title or "",
            "group_number": c.group_number or 1,
            "day": c.day,
            "start": c.start_time,
            "end": c.end_time,
            "estimated_capacity": c.room_capacity or c.predicted_students or 30,
            "type": None,
        } for c in remaining]
        service = RoomAllocationService(db)
        allocated = service.process(schedule_payload, scenario_id=scenario_id)
        saved = service.save_allocated_classes(allocated, scenario_id, semester="semester_1", year="1403")
        allocated_count += sum(1 for s in saved if s.room_id)

    # --- ۳) همگام‌سازی مبنا با نسخهٔ جدید
    sigs = [_class_signature(c) for c in _get_scenario_classes(db, scenario_id)]
    h = _hash_signatures(sigs)
    base = db.query(RoomAllocationBase).filter(RoomAllocationBase.scenario_id == scenario_id).first()
    if not base:
        base = RoomAllocationBase(scenario_id=scenario_id)
        db.add(base)
    base.base_hash = h
    base.classes_json = json.dumps(sigs, ensure_ascii=False)
    base.classes_count = len(sigs)
    base.dismissed_hash = None
    db.commit()

    logger.info(f"✅ تخصیص تغییرات: {allocated_count} کلاس اتاق گرفت (از ستون زمان‌بندی: {len(applied_column)}؛ رد‌شده/حذف‌شده: {len(skipped)}).")
    return {
        "ok": True,
        "status": "applied_changes",
        "allocated_count": allocated_count,
        "from_column": len(applied_column),
        "heuristic": allocated_count - len(applied_column),
        "requested": len(class_ids),
        "skipped_missing": len(skipped),
        "message": f"تخصیص اتاق برای {len(targets)} کلاسِ تغییرکرده انجام شد" + (f" ({len(skipped)} کلاس حذف‌شده رد شد)." if skipped else "."),
    }
