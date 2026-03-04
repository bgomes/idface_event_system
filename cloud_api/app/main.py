import os
from fastapi import FastAPI, Header, HTTPException
from app.db import engine, SessionLocal
from app.models import Base, CloudAccessEvent

API_KEY = os.environ.get("CLOUD_API_KEY", "")

app = FastAPI(title="Event Cloud Ingest (Railway)")

@app.on_event("startup")
def startup():
    if engine is None:
        return
    Base.metadata.create_all(bind=engine)

@app.get("/health")
def health():
    return {"ok": True}

@app.post("/ingest/access-events")
def ingest_access_event(payload: dict, authorization: str | None = Header(default=None)):
    if API_KEY:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Missing bearer token")
        token = authorization.split(" ", 1)[1].strip()
        if token != API_KEY:
            raise HTTPException(status_code=403, detail="Invalid token")

    if SessionLocal is None:
        return {"ok": True, "stored": False}

    db = SessionLocal()
    try:
        cpf = payload.get("cpf")
        occurred_at = payload.get("occurred_at")
        row = CloudAccessEvent(cpf=cpf, payload=payload, occurred_at=occurred_at)
        db.add(row)
        db.commit()
        return {"ok": True, "stored": True}
    finally:
        db.close()
