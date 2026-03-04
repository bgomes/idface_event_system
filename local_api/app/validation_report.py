import csv
import os
from typing import List, Dict, Any

def write_validation_report(path: str, rows: List[Dict[str, Any]]):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(
            f,
            fieldnames=["cpf", "name", "photo_path", "valid", "reason", "width", "height", "format", "faces_detected"],
        )
        w.writeheader()
        for r in rows:
            w.writerow(r)
    print(f"Relatório de validação gerado: {path} ({len(rows)} linhas)")
