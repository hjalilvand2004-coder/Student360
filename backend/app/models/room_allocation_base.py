from sqlalchemy import Column, Integer, String, DateTime, Text
from sqlalchemy.sql import func
from app.core.database import Base


class RoomAllocationBase(Base):
    """[v2.1.0] عکس‌العمل (Snapshot) مبنا برای تخصیص اتاق.
    پس از اولین «درج به‌عنوان مبنای اولیهٔ تخصیص»، اثر انگشت زمان‌بندی استاد
    ذخیره می‌شود؛ دفعات بعد فقط اگر زمان‌بندی تغییر کرده باشد از کاربر پرسیده می‌شود
    (و در آن صورت فقط برای کلاس‌های تغییرکرده تخصیص انجام می‌گیرد)."""
    __tablename__ = "room_allocation_base"

    id = Column(Integer, primary_key=True, index=True)
    scenario_id = Column(Integer, index=True, nullable=False, unique=True)

    # اثر انگشت زمان‌بندی در لحظهٔ ثبت مبنا (بدون ستون اتاق)
    base_hash = Column(String(64), nullable=False)
    # آخرین اثر انگشتی که کاربر «خیر، مبنای قبلی بماند» را برای آن انتخاب کرده است
    dismissed_hash = Column(String(64), nullable=True)

    # فهرست کلاس‌ها در لحظهٔ ثبت مبنا (JSON) برای محاسبهٔ تفاوت‌ها
    classes_json = Column(Text, nullable=True)
    classes_count = Column(Integer, nullable=True)

    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, onupdate=func.now())
