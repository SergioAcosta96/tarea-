#!/usr/bin/env python3
"""
Genera un reporte de avance de recepción de importaciones desde un CSV.

Entrada: CSV con columnas (nombres flexibles/sinónimos admitidos):
- id_importacion (opcional pero recomendado): ej. id, importacion_id, bl, shipment_id, oc
- fecha_estimada_recepcion: ej. eta, fecha_estimada
- fecha_hora_ingreso_importacion: ej. fecha_ingreso, fecha_recepcion, arrival
- estado_control (opcional): ej. estado, status, control_status
- control_finalizado (opcional): booleano (si/no, true/false, 1/0)
- fecha_control_fin (opcional): fecha de término del control

Salida: CSV con columnas normalizadas:
- id_importacion
- fecha_estimada_recepcion (YYYY-MM-DD)
- fecha_hora_ingreso_importacion (YYYY-MM-DD HH:MM)
- estado ("finalizado" | "en proceso de control")

Uso:
  python scripts/generar_reporte_importaciones.py \
    --input data/importaciones_ejemplo.csv \
    --output output/reporte_avance_importaciones.csv

Opciones útiles:
  --delimiter-in=","  (auto-sniff por defecto)
  --delimiter-out="," (coma por defecto)
  --encoding-in="utf-8" / --encoding-out="utf-8-sig"
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import sys
import unicodedata
from datetime import datetime, date
from typing import Dict, List, Optional, Tuple


CANONICAL_FIELDS = {
    "id_importacion": [
        "id_importacion",
        "importacion_id",
        "id",
        "nro_bl",
        "bl",
        "numero_bl",
        "num_bl",
        "bl_number",
        "shipment_id",
        "orden_compra",
        "orden compra",
        "oc",
        "referencia",
        "reference",
    ],
    "fecha_estimada_recepcion": [
        "fecha_estimada_recepcion",
        "fecha_estimada",
        "eta",
        "fecha_eta",
        "estimada_recepcion",
        "estimada",
        "fecha_estim_recepcion",
        "estimated_reception_date",
        "estimated_date",
    ],
    "fecha_hora_ingreso_importacion": [
        "fecha_hora_ingreso_importacion",
        "fecha_ingreso",
        "fecha_hora_ingreso",
        "ingreso_importacion",
        "fecha_recepcion",
        "fecha_arribo",
        "arribo",
        "arrival_datetime",
        "arrival",
        "actual_reception_datetime",
        "fecha_real_recepcion",
        "fhi",
    ],
    "estado_control": [
        "estado_control",
        "estado",
        "status",
        "control_status",
    ],
    "control_finalizado": [
        "control_finalizado",
        "finalizado",
        "finalizada",
        "es_finalizado",
        "finalized",
        "completed",
        "done",
    ],
    "fecha_control_fin": [
        "fecha_control_fin",
        "fin_control",
        "control_fin",
        "fecha_fin_control",
        "fecha_termino_control",
        "fecha_termino",
        "control_end_date",
    ],
}

# Aceptaremos varios formatos comunes de fechas y datetimes
DATE_PATTERNS = [
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%Y/%m/%d",
    "%d.%m.%Y",
    "%Y.%m.%d",
]
DATETIME_PATTERNS = [
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
    "%d-%m-%Y %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M:%SZ",
]


def normalize_text(value: str) -> str:
    value = value.strip().lower()
    # quita acentos
    value = unicodedata.normalize("NFKD", value)
    value = "".join([ch for ch in value if not unicodedata.combining(ch)])
    # reemplaza separadores por guion bajo y elimina no alfanum
    value = re.sub(r"[^a-z0-9]+", "_", value)
    value = re.sub(r"_+", "_", value).strip("_")
    return value


def build_header_mapping(headers: List[str]) -> Dict[str, str]:
    normalized_to_original: Dict[str, str] = {
        normalize_text(h): h for h in headers
    }
    # Pre-compute normalized alias lists
    normalized_aliases: Dict[str, List[str]] = {
        canonical: [normalize_text(a) for a in aliases]
        for canonical, aliases in CANONICAL_FIELDS.items()
    }

    mapping: Dict[str, str] = {}
    for canonical, aliases in normalized_aliases.items():
        for alias in aliases:
            if alias in normalized_to_original:
                mapping[canonical] = normalized_to_original[alias]
                break
    return mapping


def parse_bool(value: str) -> Optional[bool]:
    if value is None:
        return None
    txt = normalize_text(str(value))
    if txt in {"1", "true", "si", "sí", "yes", "y", "finalizado", "finalizada", "ok", "done"}:
        return True
    if txt in {"0", "false", "no", "n", "pendiente", "en_proceso"}:
        return False
    return None


def try_parse_datetime(value: str) -> Optional[datetime]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    # try datetime patterns first
    for pattern in DATETIME_PATTERNS:
        try:
            return datetime.strptime(text, pattern)
        except ValueError:
            pass
    # fallback: try date-only and set 00:00
    for pattern in DATE_PATTERNS:
        try:
            d = datetime.strptime(text, pattern).date()
            return datetime.combine(d, datetime.min.time())
        except ValueError:
            pass
    return None


def try_parse_date(value: str) -> Optional[date]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    for pattern in DATE_PATTERNS:
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            pass
    # allow datetime strings and extract date
    for pattern in DATETIME_PATTERNS:
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            pass
    return None


def derive_estado(row: Dict[str, str], header_map: Dict[str, str]) -> str:
    # Prioridad: si hay evidencia de finalización, marcar finalizado.
    # 1) fecha_control_fin presente
    fin_fecha_field = header_map.get("fecha_control_fin")
    if fin_fecha_field:
        fin_fecha = try_parse_datetime(row.get(fin_fecha_field, ""))
        if fin_fecha is not None:
            return "finalizado"

    # 2) booleano control_finalizado
    fin_field = header_map.get("control_finalizado")
    if fin_field:
        fin_val = parse_bool(row.get(fin_field, ""))
        if fin_val is True:
            return "finalizado"

    # 3) estado_control textual
    estado_field = header_map.get("estado_control")
    if estado_field:
        estado_val = row.get(estado_field, "")
        est_norm = normalize_text(str(estado_val))
        if est_norm in {"finalizado", "finalizada", "completado", "completada", "done"}:
            return "finalizado"
        # si está vacío o cualquier otro valor explícito: en proceso
        return "en proceso de control"

    # 4) por defecto
    return "en proceso de control"


def read_rows(input_path: str, encoding: str, delimiter: Optional[str]) -> Tuple[List[Dict[str, str]], List[str], str]:
    with open(input_path, "r", encoding=encoding, newline="") as f:
        sample = f.read(4096)
        f.seek(0)
        if delimiter:
            dialect_delim = delimiter
        else:
            try:
                sniff = csv.Sniffer().sniff(sample)
                dialect_delim = sniff.delimiter
            except Exception:
                dialect_delim = ","
        reader = csv.DictReader(f, delimiter=dialect_delim)
        rows = list(reader)
        headers = reader.fieldnames or []
    return rows, headers, dialect_delim


def write_rows(output_path: str, rows: List[Dict[str, str]], encoding: str, delimiter: str) -> None:
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding=encoding, newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "id_importacion",
                "fecha_estimada_recepcion",
                "fecha_hora_ingreso_importacion",
                "estado",
            ],
            delimiter=delimiter,
        )
        writer.writeheader()
        writer.writerows(rows)


def process_file(
    input_path: str,
    output_path: str,
    encoding_in: str = "utf-8",
    encoding_out: str = "utf-8-sig",
    delimiter_in: Optional[str] = None,
    delimiter_out: str = ",",
) -> None:
    raw_rows, headers, detected_delim = read_rows(input_path, encoding_in, delimiter_in)
    header_map = build_header_mapping(headers)

    if "fecha_estimada_recepcion" not in header_map:
        raise SystemExit(
            "No se encontró columna de fecha estimada de recepción (p.ej. 'eta', 'fecha_estimada')."
        )

    output_rows: List[Dict[str, str]] = []

    for idx, raw in enumerate(raw_rows, start=1):
        # id_importacion (opcional)
        id_field = header_map.get("id_importacion")
        id_val = (raw.get(id_field) if id_field else None) or f"ROW_{idx}"

        # fecha estimada (date)
        eta_field = header_map["fecha_estimada_recepcion"]
        eta_date = try_parse_date(raw.get(eta_field, ""))
        eta_out = eta_date.strftime("%Y-%m-%d") if eta_date else ""

        # fecha/hora ingreso (datetime)
        fhi_field = header_map.get("fecha_hora_ingreso_importacion")
        ingreso_dt = try_parse_datetime(raw.get(fhi_field, "")) if fhi_field else None
        ingreso_out = ingreso_dt.strftime("%Y-%m-%d %H:%M") if ingreso_dt else ""

        estado = derive_estado(raw, header_map)

        output_rows.append(
            {
                "id_importacion": str(id_val).strip(),
                "fecha_estimada_recepcion": eta_out,
                "fecha_hora_ingreso_importacion": ingreso_out,
                "estado": estado,
            }
        )

    write_rows(output_path, output_rows, encoding_out, delimiter_out)


def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Genera reporte de avance de recepción de importaciones desde un CSV",
    )
    parser.add_argument("--input", required=True, help="Ruta del CSV de entrada")
    parser.add_argument(
        "--output",
        required=False,
        default=os.path.join("output", "reporte_avance_importaciones.csv"),
        help="Ruta del CSV de salida (por defecto: output/reporte_avance_importaciones.csv)",
    )
    parser.add_argument("--encoding-in", default="utf-8", help="Encoding del archivo de entrada")
    parser.add_argument("--encoding-out", default="utf-8-sig", help="Encoding del archivo de salida")
    parser.add_argument("--delimiter-in", default=None, help="Delimitador del CSV de entrada (auto si vacío)")
    parser.add_argument("--delimiter-out", default=",", help="Delimitador del CSV de salida")
    return parser.parse_args(argv)


def main(argv: List[str]) -> int:
    args = parse_args(argv)
    try:
        process_file(
            input_path=args.input,
            output_path=args.output,
            encoding_in=args.encoding_in,
            encoding_out=args.encoding_out,
            delimiter_in=args.delimiter_in,
            delimiter_out=args.delimiter_out,
        )
    except FileNotFoundError as exc:
        print(f"Archivo no encontrado: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
