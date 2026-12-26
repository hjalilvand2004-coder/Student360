# backend/tests/test_v210_changes.py — [v2.1.0]
# آزمون‌های تغییرات نسخهٔ ۲.۱.۰:
# ۱) ویرایش کلاس بدون نیاز به تطبیق UniqueCourse (رفع باگ «درس یافت نشد»)
# ۲) تطبیق نرم نام درس در مسیر افزودن
# ۳) حذف کلاس → بازگشت به لیست تخصیص‌نیافته‌ها
# ۴) مبنای تخصیص اتاق: ثبت یک‌بار + تشخیص تغییرات + تخصیص فقط تغییرات
import json

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.models.basket import Basket
from app.models.course import UniqueCourse, OfferedCourse
from app.models.room import Room
from app.models.schedule import ScheduledClass
from app.models.unassigned_class import UnassignedClass
from app.models.workflow import ScheduleWorkflow

from app.api.routes_workflow import (
    ManualAssignRequest,
    ManualAssignmentItem,
    manual_assign_instructors,
    delete_scheduled_class,
    _norm_fa,
)
from app.api.routes_room_allocation_base import (
    apply_base,
    apply_changes,
    dismiss_base,
    get_base_state,
)


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()


@pytest.fixture()
def seeded_db(db):
    """سبد + جلسه + درس یکتا + دو کلاس زمان‌بندی‌شده + اتاق‌ها.
    عنوان کلاس‌ها عمداً با نیم‌فاصله/فاصلهٔ متفاوت از عنوان درس یکتا ذخیره می‌شود."""
    basket = Basket(title="سبد آزمایشی", semester="semester_1", year="1404")
    db.add(basket)
    db.flush()

    wf = ScheduleWorkflow(semester="semester_1", levels=json.dumps(["کارشناسی"]), year="1404")
    db.add(wf)
    db.flush()

    # درس یکتا: «داده‌کاوی» با نیم‌فاصلهٔ استاندارد
    db.add(UniqueCourse(code="1038", title="داده‌کاوی", status="active"))
    db.flush()
    offered = OfferedCourse(
        offered_title="داده‌کاوی",
        unique_code="1038",
        unique_title="داده‌کاوی",
        year="1404",
    )
    db.add(offered)
    db.flush()

    # کلاس ۱: عنوان با «فاصله + نیم‌فاصله» متفاوت (همان حالت خطای کاربر) — در UniqueCourse تطبیق مستقیم ندارد
    db.add(ScheduledClass(
        course_id=offered.id, course_code="1038", course_title="داده ‌کاوی",
        group_number=1, instructor_code="10003", instructor_name="استاد الف",
        day=0, start_time="07:30", end_time="09:15",
        semester="semester_1", year="1404", scenario_id=wf.id, basket_id=basket.id,
        predicted_students=40,
    ))
    # کلاس ۲: عنوان «شبکه‌های کامپیوتری» اصلاً در UniqueCourse نیست
    db.add(ScheduledClass(
        course_id=offered.id, course_code="1050", course_title="شبکه‌های کامپیوتری",
        group_number=1, instructor_code="10004", instructor_name="استاد ب",
        day=1, start_time="09:30", end_time="11:15",
        semester="semester_1", year="1404", scenario_id=wf.id, basket_id=basket.id,
        predicted_students=35,
    ))
    db.flush()

    db.add(Room(code="R1", name="A101", capacity=50, place_type="نظری"))
    db.add(Room(code="R2", name="A202", capacity=60, place_type="نظری"))
    db.commit()
    return {"basket_id": basket.id, "workflow_id": wf.id}


# ============================================================
# ۱) باگ ویرایش کلاس: «درس یافت نشد»
# ============================================================
def test_norm_fa_variants():
    assert _norm_fa("داده ‌کاوی") == _norm_fa("داده‌کاوی")
    assert _norm_fa("داده کاوی") == _norm_fa("داده‌کاوی")
    assert _norm_fa("شبكة کامپیوتری") == _norm_fa("شبکه کامپیوتری")


def test_edit_class_without_matching_unique_course(seeded_db, db):
    """ویرایش کلاسِ موجود نباید به تطبیق عنوان در UniqueCourse نیاز داشته باشد."""
    wf_id = seeded_db["workflow_id"]
    basket_id = seeded_db["basket_id"]
    cls = db.query(ScheduledClass).filter(ScheduledClass.course_title == "داده ‌کاوی").first()
    assert cls is not None

    req = ManualAssignRequest(
        assignments=[ManualAssignmentItem(
            id=cls.id,
            course_name="داده ‌کاوی",  # عنوان ناهمسان — قبلاً خطای «یافت نشد» می‌داد
            group_number=1, level="کارشناسی", term="semester_1",
            instructor_code="10003", day=2, start="13:00", end="14:45",
        )],
        basket_id=basket_id, workflow_id=wf_id,
    )
    res = manual_assign_instructors(req=req, db=db)
    assert res["success_count"] == 1
    db.refresh(cls)
    assert cls.day == 2 and cls.start_time == "13:00"


def test_edit_class_with_course_missing_from_unique_table(seeded_db, db):
    """کلاسی که درسش اصلاً در فهرست دروس یکتا نیست هم باید ویرایش شود."""
    wf_id = seeded_db["workflow_id"]
    basket_id = seeded_db["basket_id"]
    cls = db.query(ScheduledClass).filter(ScheduledClass.course_title == "شبکه‌های کامپیوتری").first()
    req = ManualAssignRequest(
        assignments=[ManualAssignmentItem(
            id=cls.id, course_name="شبکه‌های کامپیوتری", group_number=1,
            level="کارشناسی", term="semester_1",
            instructor_code="10004", day=3, start="09:30", end="11:15",
        )],
        basket_id=basket_id, workflow_id=wf_id,
    )
    res = manual_assign_instructors(req=req, db=db)
    assert res["success_count"] == 1


# ============================================================
# ۲) مسیر افزودن: تطبیق نرم + خطای درس ناشناخته
# ============================================================
def test_add_class_with_normalized_course_name(seeded_db, db):
    """افزودن با «داده کاوی» (بدون نیم‌فاصله) باید درس یکتای «داده‌کاوی» را پیدا کند."""
    wf_id = seeded_db["workflow_id"]
    basket_id = seeded_db["basket_id"]
    req = ManualAssignRequest(
        assignments=[ManualAssignmentItem(
            id=None, course_name="داده کاوی", group_number=2,
            level="کارشناسی", term="semester_1",
            instructor_code="10003", day=2, start="13:00", end="14:45",
        )],
        basket_id=basket_id, workflow_id=wf_id,
    )
    res = manual_assign_instructors(req=req, db=db)
    assert res["success_count"] == 1
    added = db.query(ScheduledClass).filter(ScheduledClass.group_number == 2).first()
    assert added is not None and added.course_code == "1038"


def test_add_class_with_unknown_course_still_fails(seeded_db, db):
    wf_id = seeded_db["workflow_id"]
    basket_id = seeded_db["basket_id"]
    req = ManualAssignRequest(
        assignments=[ManualAssignmentItem(
            id=None, course_name="درس کاملاً ناموجود", group_number=1,
            level="کارشناسی", term="semester_1",
            instructor_code="10003", day=0, start="07:30", end="09:15",
        )],
        basket_id=basket_id, workflow_id=wf_id,
    )
    with pytest.raises(HTTPException) as exc:
        manual_assign_instructors(req=req, db=db)
    assert "درس کاملاً ناموجود" in str(exc.value.detail)


# ============================================================
# ۳) حذف کلاس → بازگشت به تخصیص‌نیافته‌ها
# ============================================================
def test_delete_class_moves_to_unassigned(seeded_db, db):
    wf_id = seeded_db["workflow_id"]
    basket_id = seeded_db["basket_id"]
    cls = db.query(ScheduledClass).filter(ScheduledClass.course_title == "داده ‌کاوی").first()

    res = delete_scheduled_class(class_id=cls.id, basket_id=basket_id, workflow_id=wf_id, db=db)
    assert res["deleted_id"] == cls.id
    assert db.query(ScheduledClass).filter(ScheduledClass.id == cls.id).first() is None
    una = db.query(UnassignedClass).filter(
        UnassignedClass.scenario_id == wf_id,
        UnassignedClass.course_code == "1038",
    ).first()
    assert una is not None and una.group_number == 1

    # حذف دوباره همان کلاس → 404
    with pytest.raises(HTTPException):
        delete_scheduled_class(class_id=cls.id, basket_id=basket_id, workflow_id=wf_id, db=db)


# ============================================================
# ۴) مبنای تخصیص اتاق
# ============================================================
def test_base_state_full_flow(seeded_db, db):
    wf_id = seeded_db["workflow_id"]

    # ابتدا: مبنا ثبت نشده
    st = get_base_state(scenario_id=wf_id, db=db)
    assert st["status"] == "no_base"

    # ثبت مبنا → unchanged
    ap = apply_base({"scenario_id": wf_id}, db=db)
    assert ap["ok"] is True
    st = get_base_state(scenario_id=wf_id, db=db)
    assert st["status"] == "unchanged"

    # تغییر زمان‌بندی (ویرایش یک کلاس) → changed با خلاصهٔ تغییرات
    cls = db.query(ScheduledClass).filter(ScheduledClass.course_title == "داده ‌کاوی").first()
    cls.day = 4
    db.commit()
    st = get_base_state(scenario_id=wf_id, db=db)
    assert st["status"] == "changed"
    assert st["summary"]["updated"] == 1
    assert st["summary"]["total_changed"] == 1
    changed_ids = st["changed_ids"]
    assert cls.id in changed_ids

    # انصراف کاربر → dismissed (دیگر پرسش نمی‌شود)
    dm = dismiss_base({"scenario_id": wf_id}, db=db)
    assert dm["ok"] is True
    st = get_base_state(scenario_id=wf_id, db=db)
    assert st["status"] == "dismissed"

    # تغییر دوباره → دوباره changed
    cls2 = db.query(ScheduledClass).filter(ScheduledClass.course_title == "شبکه‌های کامپیوتری").first()
    cls2.day = 5
    db.commit()
    st = get_base_state(scenario_id=wf_id, db=db)
    assert st["status"] == "changed"
    assert st["summary"]["updated"] == 2


def test_apply_changes_allocates_only_changed(seeded_db, db):
    wf_id = seeded_db["workflow_id"]

    apply_base({"scenario_id": wf_id}, db=db)

    # یک کلاس را زمان/روزش تغییر می‌کند (کلاس ۱) — کلاس ۲ دست‌نخورده می‌ماند
    cls1 = db.query(ScheduledClass).filter(ScheduledClass.course_title == "داده ‌کاوی").first()
    untouched_room = "B900"  # اتاقِ ثبت‌شدهٔ کلاس ۲ — نباید تغییر کند
    cls2 = db.query(ScheduledClass).filter(ScheduledClass.course_title == "شبکه‌های کامپیوتری").first()
    cls2.room_name = untouched_room
    db.commit()

    cls1.day = 2
    cls1.room_name = None  # ستون اتاق ندارد → باید اکتشافی تخصیص یابد
    db.commit()

    res = apply_changes({"scenario_id": wf_id, "class_ids": [cls1.id]}, db=db)
    assert res["ok"] is True
    assert res["requested"] == 1
    assert res["allocated_count"] == 1  # فقط کلاس تغییرکرده اتاق گرفت

    db.refresh(cls1)
    db.refresh(cls2)
    assert cls1.room_id is not None and cls1.room_name not in (None, "بدون اتاق")
    # کلاس دست‌نخورده همان اتاق قبلی را دارد (تخصیصِ فقط تغییرات)
    assert cls2.room_name == untouched_room
    assert cls2.room_id is None  # از ستون اتاق مبدأ فقط نام بود؛ room_id دست‌نخورده ماند

    # پس از apply-changes مبنا همگام شده → unchanged
    st = get_base_state(scenario_id=wf_id, db=db)
    assert st["status"] == "unchanged"


def test_apply_changes_skips_removed_classes(seeded_db, db):
    wf_id = seeded_db["workflow_id"]
    apply_base({"scenario_id": wf_id}, db=db)
    cls = db.query(ScheduledClass).first()
    real_id = cls.id
    db.delete(cls)
    db.commit()
    # id حذف‌شده + id ناموجود → فقط رد می‌شوند
    with pytest.raises(HTTPException):
        apply_changes({"scenario_id": wf_id, "class_ids": [real_id, 99999]}, db=db)
    # حالا فقط id واقعی موجود در سناریو: هیچ کلاسی نمانده؟ کلاس دوم موجود است
    other = db.query(ScheduledClass).filter(ScheduledClass.scenario_id == wf_id).first()
    res = apply_changes({"scenario_id": wf_id, "class_ids": [other.id]}, db=db)
    assert res["ok"] is True
