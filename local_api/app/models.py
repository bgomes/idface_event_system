from __future__ import annotations

from sqlalchemy import (
    Column, Integer, String, DateTime, Text, JSON, ForeignKey, BigInteger,
    func, Index, UniqueConstraint
)
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()

class Device(Base):
    __tablename__ = "devices"
    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)
    ip = Column(String(45), nullable=False, unique=True)
    direction = Column(String(3), nullable=False)  # IN or OUT
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class Attendee(Base):
    __tablename__ = "attendees"
    id = Column(Integer, primary_key=True)
    registration = Column(String(11), unique=True, nullable=False)  # CPF digits-only
    name = Column(String(200), nullable=False)
    doc = Column(String(64), nullable=True)
    photo_path = Column(Text, nullable=True)
    idface_user_id = Column(Integer, nullable=True)  # bridge for monitor user_id -> CPF
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class Enrollment(Base):
    __tablename__ = "enrollments"
    id = Column(Integer, primary_key=True)
    attendee_id = Column(Integer, ForeignKey("attendees.id"), nullable=False)
    device_id = Column(Integer, ForeignKey("devices.id"), nullable=False)
    idface_user_id = Column(Integer, nullable=True)
    status = Column(String(16), nullable=False, default="pending")  # pending/ok/error
    last_error = Column(Text, nullable=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    attendee = relationship("Attendee")
    device = relationship("Device")

    __table_args__ = (
        UniqueConstraint("attendee_id", "device_id", name="ux_enrollments_attendee_device"),
        Index("ix_enrollments_status", "status"),
    )

class AccessEventMap(Base):
    __tablename__ = "access_event_map"
    id = Column(Integer, primary_key=True)
    event_code = Column(Integer, nullable=False)
    log_type_id = Column(Integer, nullable=True)
    result = Column(String(10), nullable=False)  # GRANTED/DENIED

    __table_args__ = (
        UniqueConstraint("event_code", "log_type_id", name="ux_event_map_event_logtype"),
        Index("ix_event_map_event", "event_code"),
    )

class AccessEvent(Base):
    __tablename__ = "access_events"
    id = Column(Integer, primary_key=True)
    device_id = Column(Integer, ForeignKey("devices.id"), nullable=False)
    attendee_id = Column(Integer, ForeignKey("attendees.id"), nullable=True)

    occurred_at = Column(DateTime(timezone=True), nullable=False)
    direction = Column(String(3), nullable=False)  # IN/OUT from device
    result = Column(String(10), nullable=False)    # GRANTED/DENIED

    access_log_id = Column(BigInteger, nullable=True)
    idface_user_id = Column(Integer, nullable=True)
    event_code = Column(Integer, nullable=True)
    log_type_id = Column(Integer, nullable=True)
    portal_id = Column(Integer, nullable=True)

    external_ref = Column(String(128), nullable=True)
    raw = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    device = relationship("Device")
    attendee = relationship("Attendee")

    __table_args__ = (
        UniqueConstraint("device_id", "access_log_id", name="ux_access_events_device_log"),
        Index("ix_access_events_occurred_at", "occurred_at"),
        Index("ix_access_events_attendee", "attendee_id"),
    )

class AccessPhoto(Base):
    __tablename__ = "access_photos"
    id = Column(Integer, primary_key=True)
    device_id = Column(Integer, ForeignKey("devices.id"), nullable=False)
    access_log_id = Column(BigInteger, nullable=True)
    idface_user_id = Column(Integer, nullable=True)
    occurred_at = Column(DateTime(timezone=True), nullable=False)
    portal_id = Column(Integer, nullable=True)
    event_code = Column(Integer, nullable=True)
    photo_base64 = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    device = relationship("Device")

    __table_args__ = (
        Index("ix_access_photos_dev_time", "device_id", "occurred_at"),
    )

class Outbox(Base):
    __tablename__ = "outbox"
    id = Column(Integer, primary_key=True)
    payload = Column(JSON, nullable=False)
    status = Column(String(16), nullable=False, default="pending")  # pending/sent
    tries = Column(Integer, nullable=False, default=0)
    last_error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    sent_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_outbox_status", "status"),
    )
