#!/usr/bin/env python3
"""
spares.py — endpoint CGI : POST /itlens/api/spares

Onglet « Disques spares » : boutons + / − (ajoute ou retire UN disque sur
une ligne), formulaire « Ajouter un disque » (nouvelle ligne en stock ou sur
un serveur) et suppression d'une ligne vide, dans
/opt/itlens/json/spares.json, puis renvoie le fichier mis a jour.

Corps JSON attendu :
  {"list": "spares", "pn": "100001", "delta": 1}
  {"list": "prod", "server": "SRV-TEST", "pn": "123456", "delta": -1}
  {"action": "add", "list": "prod", "server": "SRV-NEW", "pn": "123457",
   "brand": "HP", "capacity": "300 GB", "count": 4}      (formulaire « Ajouter »)
  {"action": "delete", "list": "spares", "pn": "123458"} (ligne a 0 uniquement)

La ligne est retrouvee par son P/N (et son serveur pour la prod), jamais par
sa position : deux onglets ouverts en meme temps ne peuvent pas modifier la
mauvaise ligne. Un nombre ne descend jamais sous 0.

Securite (memes regles que refresh.py et scan.py) :
  - Basic auth + Require ip dans le <Location /itlens/api/spares>.
  - CSRF : en-tete X-Requested-With: dashboard obligatoire, Origin (s'il est
    present) identique a l'hote.
  - Delta limite a +1 / -1, corps limite a 4 Ko. Une nouvelle ligne est
    validee (P/N, serveur, marque, capacite : caracteres limites ; nombre
    0-999) et refusee si elle existe deja. Suppression d'une ligne seulement
    quand son nombre est a 0.
  - Ecriture sous verrou puis remplacement atomique (fichier temporaire +
    os.replace) : jamais de spares.json a moitie ecrit.
  - Chaque modification est tracee dans spares_history.jsonl (date, compte
    Basic auth, ligne, ancien et nouveau nombre).
"""

import datetime
import fcntl
import json
import os
import re
import sys
import tempfile

SPARES_FILE = "/opt/itlens/json/spares.json"
HISTORY_FILE = "/opt/itlens/json/spares_history.jsonl"
LOCK_FILE = "/opt/itlens/json/spares.lock"
MAX_BODY = 4096
MAX_COUNT = 999


def same_origin_request():
    if os.environ.get("HTTP_X_REQUESTED_WITH") != "dashboard":
        return False
    origin = os.environ.get("HTTP_ORIGIN")
    host = os.environ.get("HTTP_HOST", "")
    return not origin or origin == f"https://{host}"


def read_body():
    try:
        length = int(os.environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        return None
    if length <= 0 or length > MAX_BODY:
        return None
    try:
        return json.loads(sys.stdin.read(length))
    except (ValueError, UnicodeDecodeError):
        return None


def find_row(data, req):
    lst = req.get("list")
    pn = str(req.get("pn") or "").strip()
    if lst == "spares":
        rows = [r for r in data.get("spares", []) if str(r.get("pn", "")).strip() == pn]
    elif lst == "prod":
        server = str(req.get("server") or "").strip().lower()
        rows = [r for r in data.get("prod", [])
                if str(r.get("pn", "")).strip() == pn
                and str(r.get("server", "")).strip().lower() == server]
    else:
        return None
    return rows[0] if len(rows) == 1 else None


def write_atomic(path, data):
    directory = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(prefix=".spares-", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.chmod(tmp, 0o640)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


PN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,39}$")
SERVER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
TEXT_RE = re.compile(r"^[\w .,/+()-]{0,32}$", re.UNICODE)


def clean_new_line(req):
    """Valide une ligne a creer. Retourne (ligne, erreur)."""
    lst = req.get("list")
    pn = str(req.get("pn") or "").strip()
    brand = str(req.get("brand") or "").strip()
    capacity = str(req.get("capacity") or "").strip()
    count = req.get("count")
    if lst not in ("spares", "prod"):
        return None, "destination invalide"
    if not PN_RE.match(pn):
        return None, "P/N invalide (lettres, chiffres, - . / _)"
    if not TEXT_RE.match(brand) or not TEXT_RE.match(capacity):
        return None, "marque ou capacite invalide (32 caracteres max)"
    if not isinstance(count, int) or isinstance(count, bool) or not 0 <= count <= MAX_COUNT:
        return None, f"nombre invalide (0 a {MAX_COUNT})"
    if lst == "prod":
        server = str(req.get("server") or "").strip().upper()
        if not SERVER_RE.match(server):
            return None, "nom de serveur invalide"
        return {"server": server, "count": count, "brand": brand, "capacity": capacity, "pn": pn}, None
    return {"pn": pn, "brand": brand, "capacity": capacity, "count": count}, None


def apply_change(req):
    """Retourne (status, body). Actions : adjust (+1 / -1, par defaut),
    add (nouvelle ligne), delete (ligne a 0 uniquement)."""
    action = req.get("action", "adjust")
    if action not in ("adjust", "add", "delete"):
        return "400 Bad Request", {"error": "action inconnue"}
    if action == "adjust" and req.get("delta") not in (1, -1):
        return "400 Bad Request", {"error": "delta doit valoir 1 ou -1"}
    new_line = None
    if action == "add":
        new_line, err = clean_new_line(req)
        if err:
            return "400 Bad Request", {"error": err}

    with open(LOCK_FILE, "a+") as lockf:
        fcntl.flock(lockf, fcntl.LOCK_EX)
        try:
            with open(SPARES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            lst = req.get("list")
            if action == "add":
                if find_row(data, new_line | {"list": lst}) is not None:
                    return "409 Conflict", {"error": "cette ligne existe deja, utiliser les boutons + / -"}
                data.setdefault(lst, []).append(new_line)
                row, old, new = new_line, None, new_line["count"]
            else:
                row = find_row(data, req)
                if row is None:
                    return "404 Not Found", {"error": "ligne introuvable (recharger la page)"}
                try:
                    old = int(row.get("count", 0))
                except (TypeError, ValueError):
                    old = 0
                if action == "delete":
                    if old != 0:
                        return "409 Conflict", {"error": "ramener d'abord le nombre a 0"}
                    data[lst].remove(row)
                    new = None
                else:
                    new = max(0, min(MAX_COUNT, old + req["delta"]))
                    if new == old:
                        return "200 OK", {"ok": True, "unchanged": True, "data": data}
                    row["count"] = new
            now = datetime.datetime.now().astimezone()
            user = os.environ.get("REMOTE_USER", "") or "inconnu"
            data["updated_at"] = now.isoformat(timespec="seconds")
            data["updated_by"] = user
            write_atomic(SPARES_FILE, data)
            entry = {
                "at": data["updated_at"], "user": user, "action": action, "list": lst,
                "pn": row.get("pn"), "server": row.get("server"), "from": old, "to": new,
            }
            if action == "add":
                entry.update(brand=row.get("brand"), capacity=row.get("capacity"))
            try:
                with open(HISTORY_FILE, "a", encoding="utf-8") as h:
                    h.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except OSError as exc:
                sys.stderr.write(f"spares.py: historique non ecrit : {exc}\n")
            return "200 OK", {"ok": True, "data": data}
        finally:
            fcntl.flock(lockf, fcntl.LOCK_UN)


def main():
    method = os.environ.get("REQUEST_METHOD", "GET")
    if method != "POST":
        status, body = "405 Method Not Allowed", {"error": "POST uniquement"}
    elif not same_origin_request():
        status, body = "403 Forbidden", {"error": "requete refusee"}
    else:
        req = read_body()
        if not isinstance(req, dict):
            status, body = "400 Bad Request", {"error": "corps JSON invalide"}
        else:
            try:
                status, body = apply_change(req)
            except FileNotFoundError:
                status, body = "500 Internal Server Error", {"error": "spares.json introuvable"}
            except (OSError, ValueError) as exc:
                # Detail dans le journal d'erreurs d'Apache, pas dans la reponse.
                sys.stderr.write(f"spares.py: {exc}\n")
                status, body = "500 Internal Server Error", {"error": "ecriture impossible (voir journal Apache)"}

    sys.stdout.write(f"Status: {status}\n")
    sys.stdout.write("Content-Type: application/json\n")
    sys.stdout.write("Cache-Control: no-store\n")
    sys.stdout.write("\n")
    sys.stdout.write(json.dumps(body, ensure_ascii=False))


if __name__ == "__main__":
    main()
