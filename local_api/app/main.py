import os
from fastapi import FastAPI
from app.db import engine
from app.models import Base
from app.ingest import router as ingest_router


app = FastAPI(title="Local API")


@app.on_event("startup")
def startup():
	if engine is None:
		return
	Base.metadata.create_all(bind=engine)


app.include_router(ingest_router)


@app.get("/health")
def health():
	return {"ok": True}

