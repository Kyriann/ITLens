#!/usr/bin/env python3
"""
scan.py — endpoint CGI pour l'onglet "Rapports" du dashboard.

Actions (POST, corps JSON avec un champ "action") :
  - "start"  {computer_id, name, target}  -> cree un rapport "running" et
             lance le scan en arriere-plan (detache, ne bloque pas cette
             requete HTTP)
  - "rerun"  {id, target}                 -> remet un rapport existant a
             "running" et relance le scan
  - "delete" {id}                         -> supprime un rapport

Le scan lui-meme est fait par port_scan_worker.py, lance via
subprocess.Popen(..., start_new_session=True) pour survivre a la fin de ce
processus CGI (Apache termine sinon tout le groupe de processus une fois la
reponse envoyee).

Securite :
  - CSRF : toute requete doit porter l'en-tete X-Requested-With: dashboard
    (envoye par dashboard.js, impossible a poser depuis un formulaire d'un
    autre site) et, si le navigateur envoie Origin, venir du meme hote.
  - La cible doit ressembler a un nom de poste (lettres, chiffres, - et .,
    sans - en tete) ; port_scan_worker.py refuse en plus toute adresse hors
    des reseaux internes autorises (DASHBOARD_SCAN_ALLOWED_NETS).
  - "rerun" relance la cible enregistree dans le rapport, pas celle envoyee
    par le navigateur.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import uuid
from datetime import datetime, timezone

sys.path.insert(0, "/opt/itlens/python")
from reports_store import update_reports  # noqa: E402

WORKER = "/opt/itlens/python/port_scan_worker.py"
PYTHON = sys.executable or "/usr/bin/python3"

# Un seul scan a la fois : evite qu'un double-clic cote navigateur (ou
# plusieurs onglets) ne lance N processus de scan en parallele, chacun
# ouvrant des dizaines de connexions TCP simultanees.
MAX_CONCURRENT_SCANS = 1

MAX_BODY_BYTES = 4096
MAX_TEXT_LEN = 200
# Nom court GLPI (PC-123) ou FQDN (pc-123.corp.example.local) ; jamais de - en
# tete (serait lu comme une option), ni espace, ni caractere de controle.
TARGET_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,62})(?:\.[A-Za-z0-9-]{1,63})*\Z")


def send(status: str, body: dict) -> None:
    payload = json.dumps(body)
    sys.stdout.write(f"Status: {status}\n")
    sys.stdout.write("Content-Type: application/json\n")
    sys.stdout.write("Cache-Control: no-store\n\n")
    sys.stdout.write(payload)


def read_json_body() -> dict | None:
    """None si le corps est trop gros ou n'est pas un objet JSON."""
    try:
        length = int(os.environ.get("CONTENT_LENGTH", 0) or 0)
    except ValueError:
        length = 0
    if length > MAX_BODY_BYTES:
        return None
    raw = sys.stdin.read(length) if length else ""
    try:
        body = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return None
    return body if isinstance(body, dict) else None


def same_origin_request() -> bool:
    """Protection CSRF : en-tete personnalise obligatoire + Origin (quand le
    navigateur l'envoie) identique a l'hote demande."""
    if os.environ.get("HTTP_X_REQUESTED_WITH") != "dashboard":
        return False
    origin = os.environ.get("HTTP_ORIGIN")
    host = os.environ.get("HTTP_HOST", "")
    if origin and origin != f"https://{host}":
        return False
    return True


def clean_text(value) -> str | None:
    if value is None:
        return None
    return str(value).strip()[:MAX_TEXT_LEN] or None


def valid_target(target: str) -> bool:
    return len(target) <= 253 and bool(TARGET_RE.match(target))


def launch_worker(report_id: str, target: str) -> None:
    subprocess.Popen(
        [PYTHON, WORKER, "--id", report_id, f"--target={target}"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
        start_new_session=True,
    )


def main() -> None:
    if os.environ.get("REQUEST_METHOD", "GET") != "POST":
        return send("405 Method Not Allowed", {"error": "POST uniquement"})

    if not same_origin_request():
        return send("403 Forbidden", {"error": "requete refusee"})

    body = read_json_body()
    if body is None:
        return send("400 Bad Request", {"error": "corps JSON invalide"})
    action = body.get("action")

    if action == "start":
        target = str(body.get("target") or body.get("name") or "").strip()
        if not target:
            return send("400 Bad Request", {"error": "cible manquante"})
        if not valid_target(target):
            return send("400 Bad Request", {"error": "cible invalide (nom de poste attendu)"})
        computer_id = body.get("computer_id")
        if not isinstance(computer_id, int) or isinstance(computer_id, bool):
            computer_id = None

        report_id = uuid.uuid4().hex[:12]
        now = datetime.now(timezone.utc).isoformat()
        state = {"blocked": False}

        def add(data):
            running = sum(1 for r in data["reports"] if r.get("status") == "running")
            if running >= MAX_CONCURRENT_SCANS:
                state["blocked"] = True
                return
            data["reports"].insert(0, {
                "id": report_id,
                "computer_id": computer_id,
                "computer_name": clean_text(body.get("name")) or target,
                "computer_user": clean_text(body.get("assigned_user")),
                "target": target,
                "status": "running",
                "started_at": now,
                "finished_at": None,
                "open_ports": [],
                "error": None,
            })

        update_reports(add)
        if state["blocked"]:
            return send("429 Too Many Requests", {"error": "Un scan est déjà en cours, attends qu'il se termine."})
        launch_worker(report_id, target)
        return send("200 OK", {"id": report_id})

    if action == "rerun":
        report_id = body.get("id")
        if not isinstance(report_id, str) or not report_id:
            return send("400 Bad Request", {"error": "id manquant"})

        now = datetime.now(timezone.utc).isoformat()
        found = {"ok": False, "target": None}
        state = {"blocked": False}

        def reset(data):
            running = sum(1 for r in data["reports"] if r.get("status") == "running" and r.get("id") != report_id)
            if running >= MAX_CONCURRENT_SCANS:
                state["blocked"] = True
                return
            for r in data["reports"]:
                if r["id"] == report_id:
                    # Cible relue dans le rapport (celle du navigateur est
                    # ignoree) et revalidee : un ancien rapport enregistre
                    # avant ce controle peut contenir n'importe quoi.
                    target = str(r.get("target") or "")
                    if not valid_target(target):
                        break
                    found["target"] = target
                    r["status"] = "running"
                    r["started_at"] = now
                    r["finished_at"] = None
                    r["open_ports"] = []
                    r["error"] = None
                    found["ok"] = True
                    break

        update_reports(reset)
        if state["blocked"]:
            return send("429 Too Many Requests", {"error": "Un scan est déjà en cours, attends qu'il se termine."})
        if not found["ok"]:
            return send("404 Not Found", {"error": "rapport introuvable ou cible invalide"})
        launch_worker(report_id, found["target"])
        return send("200 OK", {"id": report_id})

    if action == "delete":
        report_id = body.get("id")
        if not isinstance(report_id, str) or not report_id:
            return send("400 Bad Request", {"error": "id manquant"})

        def remove(data):
            data["reports"] = [r for r in data["reports"] if r["id"] != report_id]

        update_reports(remove)
        return send("200 OK", {"ok": True})

    return send("400 Bad Request", {"error": "action inconnue"})


if __name__ == "__main__":
    main()
