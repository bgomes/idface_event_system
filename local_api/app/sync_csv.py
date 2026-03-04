import os
import csv
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional, List

import pandas as pd
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.idface_client import IDFaceClient
from app.image_validate import validate_image_bytes
from app.validation_report import write_validation_report

IDFACE_LOGIN = os.getenv("IDFACE_LOGIN", "admin")
IDFACE_PASSWORD = os.getenv("IDFACE_PASSWORD", "admin")

REQUIRED_COLS = {"registration", "name", "photo_path"}  # registration = CPF


def load_devices(db: Session):
    rows = db.execute(text("select id, name, ip, direction from devices order by id")).mappings().all()
    if not rows:
        raise RuntimeError("Nenhum device cadastrado. Preencha a tabela devices com IP e direction.")
    return rows


def upsert_attendee(db: Session, registration: str, name: str, photo_path: Optional[str], doc: Optional[str] = None) -> int:
    row = db.execute(text("select id from attendees where registration=:r"), {"r": registration}).fetchone()
    if row:
        db.execute(text("""
            update attendees
               set name=:n,
                   doc=coalesce(:d, doc),
                   photo_path=coalesce(:p, photo_path)
             where id=:id
        """), {"n": name, "d": doc, "p": photo_path, "id": row[0]})
        return int(row[0])

    res = db.execute(text("""
        insert into attendees (registration, name, doc, photo_path)
        values (:r,:n,:d,:p)
        returning id
    """), {"r": registration, "n": name, "d": doc, "p": photo_path}).fetchone()
    return int(res[0])


def enrollment_status(db: Session, attendee_id: int, device_id: int) -> Optional[str]:
    row = db.execute(
        text("select status from enrollments where attendee_id=:a and device_id=:d"),
        {"a": attendee_id, "d": device_id},
    ).fetchone()
    return row[0] if row else None


def attendee_ok_all_devices(db: Session, attendee_id: int, device_ids: List[int]) -> bool:
    rows = db.execute(text("select device_id, status from enrollments where attendee_id=:a"), {"a": attendee_id}).fetchall()
    status_map = {int(r[0]): r[1] for r in rows}
    return all(status_map.get(did) == "ok" for did in device_ids)


def upsert_enrollment(db: Session, attendee_id: int, device_id: int, status: str, idface_user_id: Optional[int], last_error: Optional[str]):
    db.execute(text("""
        insert into enrollments (attendee_id, device_id, idface_user_id, status, last_error, updated_at)
        values (:a, :d, :u, :s, :e, now())
        on conflict (attendee_id, device_id)
        do update set idface_user_id=excluded.idface_user_id,
                      status=excluded.status,
                      last_error=excluded.last_error,
                      updated_at=now()
    """), {"a": attendee_id, "d": device_id, "u": idface_user_id, "s": status, "e": last_error})


def read_image_bytes(photo_path: str) -> bytes:
    if not os.path.exists(photo_path):
        raise FileNotFoundError(f"Foto não encontrada: {photo_path}")
    size = os.path.getsize(photo_path)
    if size > 2 * 1024 * 1024:
        raise ValueError(f"Foto maior que 2MB: {photo_path} ({size} bytes)")
    with open(photo_path, "rb") as f:
        return f.read()


@retry(
    stop=stop_after_attempt(4),
    wait=wait_exponential(multiplier=0.6, min=0.6, max=6),
    retry=retry_if_exception_type(Exception),
)
def enroll_one_on_device(device_ip: str, cpf: str, name: str, photo_bytes: bytes) -> int:
    client = IDFaceClient(f"http://{device_ip}", login=IDFACE_LOGIN, password=IDFACE_PASSWORD, timeout=20)
    user_id = client.ensure_user(registration=cpf, name=name)
    result = client.set_user_image(user_id=user_id, image_bytes=photo_bytes)
    if isinstance(result, dict) and result.get("success") is False:
        raise RuntimeError(f"Falha no cadastro facial: {result.get('errors') or result}")
    return user_id


def export_report(db: Session, report_path: str):
    rows = db.execute(text("""
        select a.registration as cpf,
               d.name as device_name,
               d.ip as device_ip,
               d.direction as direction,
               e.status as status,
               e.last_error as last_error,
               e.updated_at as updated_at
          from enrollments e
          join attendees a on a.id = e.attendee_id
          join devices d on d.id = e.device_id
         order by a.registration, d.id
    """)).mappings().all()

    os.makedirs(os.path.dirname(report_path) or ".", exist_ok=True)
    with open(report_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(
            f,
            fieldnames=["cpf", "device_name", "device_ip", "direction", "status", "last_error", "updated_at"],
        )
        w.writeheader()
        for r in rows:
            w.writerow({
                "cpf": r["cpf"],
                "device_name": r["device_name"],
                "device_ip": r["device_ip"],
                "direction": r["direction"],
                "status": r["status"],
                "last_error": r["last_error"] or "",
                "updated_at": str(r["updated_at"]) if r["updated_at"] else "",
            })
    print(f"Relatório gerado: {report_path} ({len(rows)} linhas)")


def _cpf_digits(cpf: str) -> Optional[str]:
    digits = "".join([c for c in (cpf or "") if c.isdigit()])
    return digits if len(digits) == 11 else None


def sync_from_csv(db: Session, devices, csv_path: str, only_missing: bool, validate_faces: bool,
                  max_workers_devices: int, dry_run: bool, validation_report_path: str):
    df = pd.read_csv(csv_path, dtype=str).fillna("")
    missing = REQUIRED_COLS - set(df.columns)
    if missing:
        raise RuntimeError(f"CSV faltando colunas: {missing}. Precisa de {sorted(REQUIRED_COLS)}")

    device_ids = [d["id"] for d in devices]
    rows = df.to_dict(orient="records")
    total = len(rows)

    validation_rows = []

    for i, r in enumerate(rows, start=1):
        raw_cpf = r["registration"].strip()
        cpf = _cpf_digits(raw_cpf)
        name = r["name"].strip()
        photo_path = r["photo_path"].strip()
        doc = (r.get("doc", "") or "").strip() or None

        if not cpf or not name or not photo_path:
            validation_rows.append({
                "cpf": raw_cpf,
                "name": name,
                "photo_path": photo_path,
                "valid": "no",
                "reason": "cpf_invalido_ou_dados_faltando",
                "width": "",
                "height": "",
                "format": "",
                "faces_detected": "",
            })
            print(f"[{i}/{total}] PULANDO linha inválida: cpf={raw_cpf} name={bool(name)} photo={bool(photo_path)}")
            continue

        attendee_id = None
        if not dry_run:
            attendee_id = upsert_attendee(db, cpf, name, photo_path, doc)
            db.commit()
            if only_missing and attendee_ok_all_devices(db, attendee_id, device_ids):
                print(f"[{i}/{total}] OK (já estava em todos): {cpf}")
                continue

        try:
            photo_bytes = read_image_bytes(photo_path)
            v = validate_image_bytes(photo_bytes, detect_face=validate_faces)

            validation_rows.append({
                "cpf": cpf,
                "name": name,
                "photo_path": photo_path,
                "valid": "yes" if v.ok else "no",
                "reason": "" if v.ok else (v.reason or "imagem_invalida"),
                "width": v.width or "",
                "height": v.height or "",
                "format": v.format or "",
                "faces_detected": "" if v.faces_detected is None else v.faces_detected,
            })

            if not v.ok:
                raise ValueError(v.reason or "Imagem inválida")
        except Exception as e:
            print(f"[{i}/{total}] ERRO foto ({cpf}): {e}")
            if not dry_run:
                for d in devices:
                    if only_missing and enrollment_status(db, attendee_id, d["id"]) == "ok":
                        continue
                    upsert_enrollment(db, attendee_id, d["id"], "error", None, f"foto: {e}")
                db.commit()
            continue

        if dry_run:
            print(f"[{i}/{total}] DRY-RUN OK (foto válida): {cpf}")
            continue

        target_devices = []
        for d in devices:
            if only_missing and enrollment_status(db, attendee_id, d["id"]) == "ok":
                continue
            target_devices.append(d)

        if not target_devices:
            print(f"[{i}/{total}] OK (já estava em todos): {cpf}")
            continue

        futures = {}
        with ThreadPoolExecutor(max_workers=min(max_workers_devices, len(target_devices))) as ex:
            for d in target_devices:
                fut = ex.submit(enroll_one_on_device, d["ip"], cpf, name, photo_bytes)
                futures[fut] = d

            for fut in as_completed(futures):
                d = futures[fut]
                try:
                    idface_user_id = fut.result()
                    upsert_enrollment(db, attendee_id, d["id"], "ok", idface_user_id, None)

                    # Bridge for monitor: resolve attendee via CPF using user_id later
                    db.execute(text("""
                        update attendees
                           set idface_user_id = coalesce(idface_user_id, :uid)
                         where id = :id
                    """), {"uid": idface_user_id, "id": attendee_id})

                    db.commit()
                    print(f"[{i}/{total}] OK {cpf} -> {d['name']} ({d['ip']}) user_id={idface_user_id}")
                except Exception as e:
                    upsert_enrollment(db, attendee_id, d["id"], "error", None, str(e))
                    db.commit()
                    print(f"[{i}/{total}] ERRO {cpf} -> {d['name']} ({d['ip']}): {e}")

    if dry_run:
        write_validation_report(validation_report_path, validation_rows)


def resume_from_db(db: Session, devices, validate_faces: bool, max_workers_devices: int):
    device_ids = [d["id"] for d in devices]
    attendees = db.execute(text("""
        select id, registration, name, photo_path
          from attendees
         where photo_path is not null and photo_path <> ''
         order by registration
    """)).mappings().all()

    total = len(attendees)
    print(f"Resume: attendees com photo_path no banco: {total}")

    for i, a in enumerate(attendees, start=1):
        attendee_id = int(a["id"])
        cpf = a["registration"]
        name = a["name"] or ""
        photo_path = a["photo_path"]

        if attendee_ok_all_devices(db, attendee_id, device_ids):
            continue

        try:
            photo_bytes = read_image_bytes(photo_path)
            v = validate_image_bytes(photo_bytes, detect_face=validate_faces)
            if not v.ok:
                raise ValueError(v.reason or "Imagem inválida")
        except Exception as e:
            for d in devices:
                if enrollment_status(db, attendee_id, d["id"]) == "ok":
                    continue
                upsert_enrollment(db, attendee_id, d["id"], "error", None, f"foto: {e}")
            db.commit()
            print(f"[{i}/{total}] ERRO foto ({cpf}): {e}")
            continue

        target_devices = [d for d in devices if enrollment_status(db, attendee_id, d["id"]) != "ok"]
        if not target_devices:
            continue

        futures = {}
        with ThreadPoolExecutor(max_workers=min(max_workers_devices, len(target_devices))) as ex:
            for d in target_devices:
                fut = ex.submit(enroll_one_on_device, d["ip"], cpf, name, photo_bytes)
                futures[fut] = d

            for fut in as_completed(futures):
                d = futures[fut]
                try:
                    idface_user_id = fut.result()
                    upsert_enrollment(db, attendee_id, d["id"], "ok", idface_user_id, None)

                    db.execute(text("""
                        update attendees
                           set idface_user_id = coalesce(idface_user_id, :uid)
                         where id = :id
                    """), {"uid": idface_user_id, "id": attendee_id})

                    db.commit()
                    print(f"[{i}/{total}] OK {cpf} -> {d['name']} ({d['ip']}) user_id={idface_user_id}")
                except Exception as e:
                    upsert_enrollment(db, attendee_id, d["id"], "error", None, str(e))
                    db.commit()
                    print(f"[{i}/{total}] ERRO {cpf} -> {d['name']} ({d['ip']}): {e}")


def main():
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--csv", help="Caminho do CSV (obrigatório se não usar --resume)")
    p.add_argument("--resume", action="store_true", help="Ignora CSV e tenta completar usando o banco local")
    p.add_argument("--workers", type=int, default=6, help="Threads (devices em paralelo)")
    p.add_argument("--only-missing", action="store_true", help="Cadastra só onde enrollments.status != ok")
    p.add_argument("--validate-faces", action="store_true", help="Pré-validação com detecção simples de rosto (OpenCV)")
    p.add_argument("--report", default="/data/reports/enrollments_report.csv", help="Caminho do relatório CSV final")
    p.add_argument("--dry-run", action="store_true", help="Valida CSV/fotos e NÃO chama iDFace (não grava no banco)")
    p.add_argument("--validation-report", default="/data/reports/validation_report.csv", help="CSV com validação das fotos (dry-run)")
    args = p.parse_args()

    if not args.resume and not args.csv:
        raise SystemExit("Você precisa informar --csv OU usar --resume.")

    db = SessionLocal()
    try:
        devices = load_devices(db)
        db.commit()

        print("Devices:")
        for d in devices:
            print(f" - {d['name']} ({d['ip']}) direction={d['direction']}")

        if args.resume:
            if args.dry_run:
                raise SystemExit("--resume não combina com --dry-run (resume usa o banco).")
            resume_from_db(db, devices, validate_faces=args.validate_faces, max_workers_devices=args.workers)
        else:
            sync_from_csv(
                db, devices, args.csv,
                only_missing=args.only_missing,
                validate_faces=args.validate_faces,
                max_workers_devices=args.workers,
                dry_run=args.dry_run,
                validation_report_path=args.validation_report
            )

        if not args.dry_run:
            export_report(db, args.report)

        print("Finalizado.")
    finally:
        db.close()

if __name__ == "__main__":
    main()
