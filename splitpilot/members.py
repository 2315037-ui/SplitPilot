import csv
import io

from .models import Member


def load_members(text: str) -> list:
    rows = csv.DictReader(io.StringIO(text))
    return [Member(r["name"].strip(), (r.get("email") or "").strip(), (r.get("upi_id") or "").strip()) for r in rows if r.get("name")]
