from __future__ import annotations

from datetime import datetime, timezone
from fastapi import APIRouter, Request, Response
from sqlalchemy import text
from app.db import SessionLocal

router = APIRouter(prefix="/api/notifications", tags=["monitor"])

def _dt_from_any(v) -> datetime:
    if v is None:
        return datetime.now(tz=timezone.utc)
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v, tz=timezone.utc)
    if isinstance(v, str):
        s = v.strip()
        if s.isdigit():
            return datetime.fromtimestamp(int(s), tz=timezone.utc)
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:
            pass
    return datetime.now(tz=timezone.utc)

def _infer_device_by_ip(db, request: Request):
    ip = request.client.host if request.client else None
    if not ip:
        raise ValueError("Sem IP de origem.")
    row = db.execute(
        text("select id, name, ip, direction from devices where ip=:ip"),
        {"ip": ip},
    ).mappings().first()
    if not row:
        raise ValueError(f"Device não encontrado para IP {ip}. Cadastre devices.ip com o IP real.")
    return row

def _map_result(db, event_code: int | None, log_type_id: int | None) -> str:
    if event_code is None:
        return "DENIED"
    row = db.execute(text(
        "select result from access_event_map where event_code=:e and log_type_id=:l limit 1"
    ), {"e": event_code, "l": log_type_id}).fetchone()
    if row:
        return row[0]
    row = db.execute(text(
        "select result from access_event_map where event_code=:e and log_type_id is null limit 1"
    ), {"e": event_code}).fetchone()
    if row:
        return row[0]
    return "DENIED"

def _resolve_attendee_by_user_id(db, user_id: int | None):
    if user_id is None:
        return {"attendee_id": None, "cpf": None}
    row = db.execute(text(
        "select id as attendee_id, registration as cpf from attendees where idface_user_id=:uid limit 1"
    ), {"uid": user_id}).mappings().first()
    if row:
        return {"attendee_id": int(row["attendee_id"]), "cpf": row["cpf"]}
    row = db.execute(text(
        "select a.id as attendee_id, a.registration as cpf "
        "from enrollments e join attendees a on a.id=e.attendee_id "
        "where e.idface_user_id=:uid limit 1"
    ), {"uid": user_id}).mappings().first()
    if row:
        return {"attendee_id": int(row["attendee_id"]), "cpf": row["cpf"]}
    return {"attendee_id": None, "cpf": None}

@router.post("/dao")
async def monitor_dao(request: Request):
    payload = await request.json()
    db = SessionLocal()
    try:
        device = _infer_device_by_ip(db, request)
        changes = payload.get("object_changes") or []
        inserted = [c for c in changes if c.get("object") == "access_logs" and c.get("type") in ("inserted", "insert")]
        if not inserted:
            return {"ok": True, "ignored": True}

        processed = 0

        def _int(x):
            try:
                return int(x)
            except Exception:
                return None

        for ch in inserted:
            v = ch.get("values") or {}
            access_log_id = _int(v.get("id"))
            user_id = _int(v.get("user_id"))
            event_code = _int(v.get("event"))
            log_type_id = _int(v.get("log_type_id"))
            portal_id = _int(v.get("portal_id"))
            occurred_at = _dt_from_any(v.get("time"))

            if access_log_id is not None:
                exists = db.execute(text(
                    "select 1 from access_events where device_id=:d and access_log_id=:lid limit 1"
                ), {"d": device["id"], "lid": access_log_id}).fetchone()
                if exists:
                    continue

            result = _map_result(db, event_code, log_type_id)
            identity = _resolve_attendee_by_user_id(db, user_id)

            raw_compact = {"device_id": payload.get("device_id"), "object_change": ch}

            ev_id = db.execute(text(
                "insert into access_events "
                "(device_id, attendee_id, occurred_at, direction, result, external_ref, raw, "
                " access_log_id, idface_user_id, event_code, log_type_id, portal_id) "
                "values "
                "(:device_id, :attendee_id, :occurred_at, :direction, :result, :external_ref, :raw::jsonb, "
                " :access_log_id, :idface_user_id, :event_code, :log_type_id, :portal_id) "
                "returning id"
            ), {
                "device_id": device["id"],
                "attendee_id": identity["attendee_id"],
                "occurred_at": occurred_at,
                "direction": device["direction"],
                "result": result,
                "external_ref": str(access_log_id) if access_log_id is not None else None,
                "raw": raw_compact,
                "access_log_id": access_log_id,
                "idface_user_id": user_id,
                "event_code": event_code,
                "log_type_id": log_type_id,
                "portal_id": portal_id,
            }).fetchone()[0]

            out_payload = {
                "local_event_id": int(ev_id),
                "cpf": identity["cpf"],
                "idface_user_id": user_id,
                "device": {"id": device["id"], "name": device["name"], "ip": device["ip"], "direction": device["direction"]},
                "occurred_at": occurred_at.isoformat(),
                "direction": device["direction"],
                "result": result,
                "access_log_id": access_log_id,
                "event_code": event_code,
                "log_type_id": log_type_id,
                "portal_id": portal_id,
                "raw": raw_compact,
            }

            db.execute(text(
                "insert into outbox(payload, status, tries) values (:payload::jsonb, 'pending', 0)"
            ), {"payload": out_payload})

            processed += 1

        db.commit()
        return {"ok": True, "processed": processed}
    except Exception as e:
        db.rollback()
        return {"ok": False, "error": str(e)}
    finally:
        db.close()

@router.post("/access_photo")
async def monitor_access_photo(request: Request):
    payload = await request.json()
    db = SessionLocal()
    try:
        device = _infer_device_by_ip(db, request)
        occurred_at = _dt_from_any(payload.get("time"))
        photo_b64 = payload.get("access_photo")
        if not photo_b64:
            return {"ok": True, "ignored": True}

        def _int(x):
            try:
                return int(x)
            except Exception:
                return None

        user_id = _int(payload.get("user_id"))
        event_code = _int(payload.get("event"))
        portal_id = _int(payload.get("portal_id"))

        access_log_id = None
        if user_id is not None:
            row = db.execute(text(
                "select access_log_id from access_events "
                "where device_id=:d and idface_user_id=:uid "
                "and occurred_at between (:t - interval '5 seconds') and (:t + interval '5 seconds') "
                "order by abs(extract(epoch from (occurred_at - :t))) asc limit 1"
            ), {"d": device["id"], "uid": user_id, "t": occurred_at}).fetchone()
            if row and row[0] is not None:
                access_log_id = int(row[0])

        db.execute(text(
            "insert into access_photos(device_id, access_log_id, idface_user_id, occurred_at, portal_id, event_code, photo_base64) "
            "values (:d, :lid, :uid, :t, :p, :e, :b64)"
        ), {"d": device["id"], "lid": access_log_id, "uid": user_id, "t": occurred_at, "p": portal_id, "e": event_code, "b64": photo_b64})

        db.commit()
        return {"ok": True}
    except Exception as e:
        db.rollback()
        return {"ok": False, "error": str(e)}
    finally:
        db.close()

@router.post("/device_is_alive")
async def device_is_alive():
    return Response(content="OK", media_type="text/plain")
