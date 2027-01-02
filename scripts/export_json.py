"""Export DB (data/railways.db) -> Routes/*.json + Trains/categorized_trains.json.

Preserves each existing file's formatting style (compact vs indent, CRLF).
Lossless: reconstructed entries come from src.services.db.RailDB (modeled
fields + raw_extra), zero-diff vs source JSONs was verified in Phase 1.
"""
import argparse, json, pathlib, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.services.db import RailDB  # noqa: E402
try:
    from src.scrapers.audit_log import record_operation  # noqa: E402
except Exception:  # logging must never break an export
    def record_operation(*a, **k):
        return None

FILE2CAT = {"Amrit_Bharat": "Amrit Bharat", "Duronto": "Duronto", "Express_Mail": "Express/Mail",
            "Garib_Rath": "Garib Rath", "Humsafar": "Humsafar", "Jan_Shatabdi": "Jan Shatabdi",
            "Namo_Bharat": "Namo Bharat RRTS", "Passenger_Local": "Passenger/Local",
            "Rajdhani": "Rajdhani", "Shatabdi": "Shatabdi", "Superfast": "Superfast",
            "Suvidha": "Suvidha", "Vande_Bharat": "Vande Bharat"}


def detect_style(path: pathlib.Path):
    if not path.exists():
        return False, 2, False, False
    raw = path.read_bytes()
    compact = raw[:2] == b'{"'
    crlf = b"\r\n" in raw[:4000]
    ascii_esc = b"\\u00" in raw[:2_000_000]
    indent = 2
    if not compact:
        for ln in raw.decode("utf-8", "replace").splitlines()[1:4]:
            if ln.strip():
                indent = max(1, len(ln) - len(ln.lstrip()))
                break
    return compact, indent, crlf, ascii_esc


def write_styled(path: pathlib.Path, obj, style=None):
    compact, indent, crlf, ascii_esc = style or detect_style(path)
    txt = json.dumps(obj, separators=(",", ":"), ensure_ascii=ascii_esc) if compact \
        else json.dumps(obj, indent=indent, ensure_ascii=ascii_esc)
    if crlf:
        txt = txt.replace("\n", "\r\n")
    path.write_bytes(txt.encode("utf-8"))


def export_routes(db: RailDB, routes_dir: pathlib.Path) -> dict:
    counts = {}
    for stem, cat in FILE2CAT.items():
        data = db.load_timetable(cat)
        write_styled(routes_dir / f"{stem}.json", data)
        counts[stem] = len(data)
    return counts


def export_categorized(db: RailDB, out_path: pathlib.Path) -> int:
    cats = db.categories()
    doc = {}
    if out_path.exists():
        try:
            doc = json.load(open(out_path, encoding="utf-8"))
        except Exception:
            doc = {}
    meta = doc.get("metadata") or {}
    total = sum(len(v) for v in cats["categories"].values())
    meta["category_counts"] = {k: len(v) for k, v in cats["categories"].items()}
    meta["total_categorized"] = total
    meta["total_trains"] = total
    doc = {"metadata": meta, "categories": cats["categories"]}
    write_styled(out_path, doc)
    return total


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default=str(ROOT / "data" / "railways.db"))
    ap.add_argument("--routes-dir", default=str(ROOT / "data" / "processed" / "Routes"))
    ap.add_argument("--categorized", default=str(ROOT / "data" / "processed" / "Trains" / "categorized_trains.json"))
    args = ap.parse_args()
    db = RailDB(args.db)
    counts = export_routes(db, pathlib.Path(args.routes_dir))
    total = export_categorized(db, pathlib.Path(args.categorized))
    print(f"exported Routes: {counts}")
    print(f"exported categorized_trains.json: total={total}")
    record_operation(
        kind="updation",
        title="export_json: Routes + categorized exported from DB",
        summary=f"Exported {sum(counts.values())} trains across {len(counts)} Routes files; "
                f"categorized total={total}.",
        artifacts=[str(pathlib.Path(args.routes_dir)), str(pathlib.Path(args.categorized))],
        details={"routes": counts, "total_trains": total},
    )


if __name__ == "__main__":
    main()
