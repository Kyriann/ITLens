#!/usr/bin/env python3
"""
refresh.py — endpoint CGI : POST /itlens/api/refresh

Relance generate_dashboard_data.py, generate_backups_data.py, scan_certs.py,
scan_pst.py et check_servers.py a la demande (bouton "Rafraichir" du dashboard), au lieu
d'attendre le prochain passage cron. Protege par la meme Basic Auth que les
.json (voir le bloc <Location /itlens/api/refresh> dans
itlens.conf) : quiconque peut declencher ce endpoint ne peut de toute
facon que RELIRE GLPI et les partages CIFS montes localement (lecture seule
partout), donc le risque est limite a une consommation de ressources, pas a
une modification de donnees.

Ne declenche PAS l'export AD sur SRV-GLPI (choix delibere : donner a ce
CGI un acces SSH sortant vers le serveur GLPI de production a ete ecarte).
L'export AD (export_ad_last_logon.py + rsync vers /opt/itlens/sync/)
reste uniquement pilote par le cron horaire sur SRV-GLPI, ou relance a
la main quand besoin. scan_certs.py et scan_pst.py, eux, ne lisent que des
partages deja montes localement sur srv-itlens (pas de saut vers un autre
serveur), donc rien ne s'oppose a les relancer depuis ce bouton.

Les 5 scripts tournent en parallele (ils ecrivent chacun leur propre .json)
: la duree totale est celle du plus lent, pas la somme des 4. Comme chaque
script est coupe a SCRIPT_TIMEOUT (150 s), la reponse part toujours avant le
Timeout 180 d'Apache, au lieu de pouvoir atteindre 4 x 150 s en sequentiel.

Securite :
  - CSRF : en-tete X-Requested-With: dashboard obligatoire (pose par
    dashboard.js) et Origin, s'il est present, identique a l'hote demande.
  - Un seul rafraichissement a la fois (verrou fichier non bloquant) : un
    deuxieme clic, ou un deuxieme utilisateur, recoit 429 au lieu de lancer
    4 scripts de plus sur la VM.
  - Les erreurs des scripts partent dans le journal d'erreurs d'Apache, pas
    dans la reponse HTTP (chemins, URL, traces Python).

Installation : voir docs/INSTALLATION.md.
"""

import concurrent.futures
import fcntl
import json
import os
import subprocess
import sys

ENV_FILE = "/opt/itlens/itlens.env"
SCRIPTS_DIR = "/opt/itlens/python"
DATA_OUT = "/opt/itlens/json/data.json"
BACKUPS_CONFIG = "/opt/itlens/json/backups_config.json"
BACKUPS_OUT = "/opt/itlens/json/backups.json"
CERTS_ROOT = "/mnt/certs"
CERTS_OUT = "/opt/itlens/json/certs.json"
PST_ROOT = "/mnt/pst-archives"
PST_OUT = "/opt/itlens/json/pst_archives.json"
SERVERS_OUT = "/opt/itlens/json/servers.json"
LOCK_FILE = "/opt/itlens/json/refresh.lock"
SCRIPT_TIMEOUT = 150  # secondes, par script (doit rester sous le Timeout 180 d'Apache)


def load_env(path):
    """Un CGI ne source pas itlens.env comme le fait le cron (set -a &&
    . itlens.env && set +a) : on le parse nous-memes."""
    env = dict(os.environ)
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def run(cmd, env):
    try:
        result = subprocess.run(
            cmd, cwd=SCRIPTS_DIR, env=env, capture_output=True,
            text=True, timeout=SCRIPT_TIMEOUT,
        )
        ok = result.returncode == 0
        detail = result.stderr[-2000:]
    except subprocess.TimeoutExpired:
        ok, detail = False, f"Timeout ({SCRIPT_TIMEOUT}s) depasse."
    except OSError as exc:
        ok, detail = False, str(exc)
    if not ok:
        # stderr d'un CGI = journal d'erreurs d'Apache (error.log)
        sys.stderr.write(f"refresh.py: {cmd[1]} en echec : {detail}\n")
    return {"ok": ok}


def same_origin_request():
    if os.environ.get("HTTP_X_REQUESTED_WITH") != "dashboard":
        return False
    origin = os.environ.get("HTTP_ORIGIN")
    host = os.environ.get("HTTP_HOST", "")
    return not origin or origin == f"https://{host}"


def run_all():
    env = load_env(ENV_FILE)
    commands = {
        "glpi": ["python3", "generate_dashboard_data.py", "--out", DATA_OUT],
        "backups": ["python3", "generate_backups_data.py", "--config", BACKUPS_CONFIG, "--out", BACKUPS_OUT, "--quick"],
        # CERTS_ROOT / PST_ROOT de itlens.env l'emportent sur les valeurs par defaut
        "certs": ["python3", "scan_certs.py", "--root", env.get("CERTS_ROOT", CERTS_ROOT), "--out", CERTS_OUT],
        "pst": ["python3", "scan_pst.py", "--root", env.get("PST_ROOT", PST_ROOT), "--out", PST_OUT],
        # ~5 s (tous les serveurs en parallele) ; lit SERVERS_CONFIG s'il est
        # defini dans itlens.env (sinon aucun serveur).
        "servers": ["python3", "check_servers.py", "--out", SERVERS_OUT],
    }
    # ITLENS_DISABLED (itlens.env) : modules a ne pas relancer, ex. "pst,certs"
    disabled = {m.strip() for m in env.get("ITLENS_DISABLED", "").split(",") if m.strip()}
    commands = {k: v for k, v in commands.items() if k not in disabled}
    if not commands:
        return {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(commands)) as executor:
        futures = {key: executor.submit(run, cmd, env) for key, cmd in commands.items()}
        return {key: f.result() for key, f in futures.items()}


def main():
    method = os.environ.get("REQUEST_METHOD", "GET")

    if method != "POST":
        status = "405 Method Not Allowed"
        body = {"error": "POST uniquement"}
    elif not same_origin_request():
        status = "403 Forbidden"
        body = {"error": "requete refusee"}
    else:
        with open(LOCK_FILE, "a+") as lockf:
            try:
                fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                status = "429 Too Many Requests"
                body = {"error": "Un rafraichissement est deja en cours."}
            else:
                try:
                    body = run_all()
                finally:
                    fcntl.flock(lockf, fcntl.LOCK_UN)
                status = "200 OK" if all(r["ok"] for r in body.values()) else "500 Internal Server Error"

    payload = json.dumps(body)
    sys.stdout.write(f"Status: {status}\n")
    sys.stdout.write("Content-Type: application/json\n")
    sys.stdout.write("Cache-Control: no-store\n")
    sys.stdout.write("\n")
    sys.stdout.write(payload)


if __name__ == "__main__":
    main()
