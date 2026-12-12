#!/usr/bin/env python3
r"""Scan le dossier d'archives .pst des anciens collaborateurs (partage
\\srv-files\archives-pst monte en local sur srv-itlens) et produit un
pst_archives.json listant, pour chaque entree, le collaborateur, sa date de
depart (lue dans le nom du fichier/dossier) et la date a laquelle l'archive
doit etre supprimee (date de depart + duree de retention).

Convention de nommage attendue : <initiale>.<nom>-JJ-MM-AAAA, par exemple
"d.durand-01-01-1999" (fichier .pst ou dossier portant ce nom — les deux sont
geres). Toute entree qui ne correspond pas a ce format est ignoree (pas de
plantage, juste un avertissement sur stderr).

Usage type (cron mensuel sur srv-itlens, apres montage CIFS en lecture seule
du partage) :

    python3 scan_pst.py \
        --root /mnt/pst-archives \
        --out /opt/itlens/json/pst_archives.json \
        --retention-years 5 --warn-days 90
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

NAME_DATE_RE = re.compile(r"^(?P<name>.+?)-(?P<day>\d{2})[-.](?P<month>\d{2})[-.](?P<year>\d{4})$")


def format_display_name(raw: str) -> str:
    raw = raw.strip()
    if "." in raw:
        initial, _, rest = raw.partition(".")
        rest = rest.replace("_", " ").replace("-", " ").strip()
        return f"{initial.upper()}. {rest.title()}" if rest else raw
    return raw.replace("_", " ").replace("-", " ").title()


def parse_entry_name(base_name: str) -> tuple[str, datetime] | None:
    m = NAME_DATE_RE.match(base_name)
    if not m:
        return None
    try:
        departure = datetime(int(m.group("year")), int(m.group("month")), int(m.group("day")),
                              tzinfo=timezone.utc)
    except ValueError:
        return None
    return m.group("name"), departure


def add_years(d: datetime, years: int) -> datetime:
    try:
        return d.replace(year=d.year + years)
    except ValueError:
        # 29 fevrier sur une annee non bissextile -> repli au 28
        return d.replace(month=2, day=28, year=d.year + years)


def dir_size(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def classify(days_remaining: int, warn_days: int) -> str:
    if days_remaining < 0:
        return "crit"
    if days_remaining <= warn_days:
        return "warn"
    return "ok"


def scan(root: Path, retention_years: int, warn_days: int) -> dict:
    now = datetime.now(timezone.utc)
    entries = []
    for path in sorted(root.iterdir()):
        base_name = path.stem if path.is_file() else path.name
        parsed = parse_entry_name(base_name)
        if parsed is None:
            print(f"Ignore (format de nom non reconnu) : {path.name}", file=sys.stderr)
            continue
        raw_name, departure = parsed
        delete_due = add_years(departure, retention_years)
        days_remaining = (delete_due - now).days
        size_bytes = path.stat().st_size if path.is_file() else dir_size(path)

        entries.append({
            "path": path.name,
            "raw_name": raw_name,
            "display_name": format_display_name(raw_name),
            "is_directory": path.is_dir(),
            "departure_date": departure.date().isoformat(),
            "delete_due_date": delete_due.date().isoformat(),
            "days_remaining": days_remaining,
            "status": classify(days_remaining, warn_days),
            "size_bytes": size_bytes,
        })

    entries.sort(key=lambda e: e["days_remaining"])

    counts = {"ok": 0, "warn": 0, "crit": 0}
    for e in entries:
        counts[e["status"]] += 1

    return {
        "generated_at": now.isoformat(),
        "root": str(root),
        "retention_years": retention_years,
        "warn_days": warn_days,
        "total_entries": len(entries),
        "counts": counts,
        "entries": entries,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=os.environ.get("PST_ROOT", "/mnt/pst-archives"),
                         help="Dossier racine monte localement (defaut: $PST_ROOT ou /mnt/pst-archives)")
    parser.add_argument("--out", default=os.environ.get("PST_OUT", "/opt/itlens/json/pst_archives.json"),
                         help="Fichier JSON de sortie")
    parser.add_argument("--retention-years", type=int,
                         default=int(os.environ.get("PST_RETENTION_YEARS", "5")),
                         help="Duree de conservation en annees apres la date de depart")
    parser.add_argument("--warn-days", type=int, default=int(os.environ.get("PST_WARN_DAYS", "90")),
                         help="Seuil (jours restants) a partir duquel une archive passe en 'a surveiller'")
    args = parser.parse_args()

    root = Path(args.root)
    if not root.is_dir():
        print(f"Dossier racine introuvable ou pas monte : {root}", file=sys.stderr)
        sys.exit(1)

    result = scan(root, args.retention_years, args.warn_days)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"{result['total_entries']} archives scannees -> {out_path} "
          f"(ok={result['counts']['ok']} warn={result['counts']['warn']} crit={result['counts']['crit']})")


if __name__ == "__main__":
    main()
