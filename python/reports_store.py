#!/usr/bin/env python3
"""
reports_store.py — acces partage (importe par scan.py et
port_scan_worker.py) au fichier reports.json qui alimente l'onglet
"Rapports" du dashboard.

Un verrou fichier (fcntl.flock) protege la lecture-modification-ecriture :
sans lui, deux scans qui se terminent au meme instant pourraient s'ecraser
l'un l'autre (le second ecrivant une version de reports.json qui ne
contient pas encore le resultat du premier).

A chaque ecriture, un rapport reste "running" depuis plus de
STALE_AFTER_SECONDS est passe en "error" : si port_scan_worker.py plante ou
est tue (redemarrage d'Apache ou du serveur), il ne peut plus mettre son
rapport a jour, et sans ce nettoyage le rapport bloquerait pour toujours la
limite "un seul scan a la fois" de scan.py. Un scan normal dure ~5-10 s.
"""
from __future__ import annotations

import fcntl
import json
import os
from datetime import datetime, timezone

# Hors du dossier du front (/var/www/itlens), comme les autres .json :
# www-data n'a ainsi plus besoin d'ecrire a cote de index.html/dashboard.js.
REPORTS_FILE = os.environ.get("DASHBOARD_REPORTS_FILE", "/opt/itlens/json/reports.json")
LOCK_FILE = REPORTS_FILE + ".lock"
STALE_AFTER_SECONDS = 5 * 60


def _read() -> dict:
    if not os.path.exists(REPORTS_FILE):
        return {"generated_at": None, "reports": []}
    try:
        with open(REPORTS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {"generated_at": None, "reports": []}
    if not isinstance(data, dict):
        return {"generated_at": None, "reports": []}
    data.setdefault("reports", [])
    return data


def _write(data: dict) -> None:
    tmp = REPORTS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, REPORTS_FILE)


def _expire_stale(data: dict) -> None:
    now = datetime.now(timezone.utc)
    for r in data["reports"]:
        if r.get("status") != "running":
            continue
        try:
            started = datetime.fromisoformat(r.get("started_at") or "")
        except ValueError:
            started = None
        if started is not None and started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        if started is None or (now - started).total_seconds() > STALE_AFTER_SECONDS:
            r["status"] = "error"
            r["finished_at"] = now.isoformat()
            r["error"] = "Scan interrompu (aucun résultat après 5 min), relance-le."


def update_reports(mutate_fn) -> dict:
    """Ouvre reports.json sous verrou exclusif, expire les scans "running"
    trop anciens, applique mutate_fn(data)
    (qui modifie 'data' en place — data['reports'] est une liste de dicts),
    reecrit le fichier, et renvoie 'data'."""
    os.makedirs(os.path.dirname(REPORTS_FILE) or ".", exist_ok=True)
    with open(LOCK_FILE, "a+") as lockf:
        fcntl.flock(lockf, fcntl.LOCK_EX)
        try:
            data = _read()
            _expire_stale(data)
            mutate_fn(data)
            data["generated_at"] = datetime.now(timezone.utc).isoformat()
            _write(data)
            return data
        finally:
            fcntl.flock(lockf, fcntl.LOCK_UN)
