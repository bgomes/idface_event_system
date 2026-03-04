from sqlalchemy import Column, Integer, DateTime, String, JSON, func, Index
from sqlalchemy.orm import declarative_base

Base = declarative_base()

class CloudAccessEvent(Base):
    __tablename__ = "cloud_access_events"
    id = Column(Integer, primary_key=True)
    cpf = Column(String(11), nullable=True)
    payload = Column(JSON, nullable=False)
    occurred_at = Column(String(40), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_cloud_access_events_cpf", "cpf"),
    )
