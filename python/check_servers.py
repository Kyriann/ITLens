#!/usr/bin/env python3
"""Etat des serveurs pour l'onglet « Serveurs » du dashboard.

Pour chaque serveur du fichier --config (ou variable SERVERS_CONFIG) :
  - ping (ICMP, 3 paquets) : joignable ou non, latence moyenne et perte ;
  - ports TCP (simple connexion TCP, aucune donnee envoyee, aucun
    identifiant) : ouvert / ferme, temps de connexion. Deux sortes :
      * ports du role ("ports") : attendus ouverts, un port ferme passe le
        serveur en orange ;
      * ports communs (COMMON_PORTS : 22, 80, 443, 445, 3389 et bases de
        donnees) testes sur tous les serveurs sauf le groupe Reseau :
        simple releve ouvert / ferme, jamais d'alerte ;
  - espace disque, seulement pour les volumes vus depuis srv-itlens :
    le / local et les partages CIFS deja montes de SRV-FILES (df).
    Aucun agent ni compte n'est utilise sur les autres serveurs.

Etat calcule :
  - "down"  : aucune reponse (ni ping, ni aucun port) ;
  - "warn"  : joignable mais au moins un port attendu ferme, perte de
              paquets, latence > LATENCY_WARN_MS ou disque > DISK_WARN_PCT ;
  - "ok"    : tout repond.
Un serveur Windows qui bloque le ping mais repond sur ses ports reste
"ok" (ping note « bloqué »), c'est le cas courant du pare-feu Windows.

Le fichier precedent est relu pour garder, par serveur, depuis quand il
est dans son etat ("since") et la derniere fois qu'il a repondu
("last_seen_up").

Securite : seules des adresses privees (RFC 1918) sont contactees ; une
entree de --config hors reseau prive est ignoree et signalee.

Usage (cron toutes les 5 minutes sur srv-itlens, et bouton « Rafraichir ») :

    python3 check_servers.py --out /opt/itlens/json/servers.json
    python3 check_servers.py --config /opt/itlens/servers_config.json --out ...

Aucune dependance hors bibliotheque standard (utilise /bin/ping et /bin/df).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

TCP_TIMEOUT = 2.0        # secondes par port
PER_HOST_CONNECTIONS = 6 # connexions simultanees max vers un meme serveur
RETRY_TIMEOUT = 3.0      # 2e essai, seul, d'un port attendu trouve ferme
PING_COUNT = 3
PING_TIMEOUT = 1         # secondes d'attente par paquet
DF_TIMEOUT = 5           # un montage CIFS bloque ne doit pas figer le script
LATENCY_WARN_MS = 50.0   # LAN : au-dela, quelque chose ne va pas
DISK_WARN_PCT = 85      # au-dela : serveur en orange, barre orange
DISK_CRIT_PCT = 95      # au-dela : barre rouge

# Releve sur tous les serveurs (hors groupe Reseau), sans alerte si ferme.
# Un serveur peut avoir "common_ports": false pour ne pas etre releve.
COMMON_PORTS = [
    [22, "SSH"], [80, "HTTP"], [443, "HTTPS"], [445, "SMB"], [3389, "RDP"],
    [1433, "SQL Server"], [3306, "MySQL/MariaDB"], [5432, "PostgreSQL"], [1521, "Oracle"],
    # Securite : devraient etre fermes (clair, prise en main, bases sans mdp)
    [21, "FTP"], [23, "Telnet"], [139, "NetBIOS"], [5900, "VNC"],
    [6379, "Redis"], [27017, "MongoDB"], [9200, "Elasticsearch"],
    # Administration
    [5985, "WinRM"], [5986, "WinRM HTTPS"], [8080, "HTTP alt"], [8443, "HTTPS alt"],
    # Agent Checkmk : a passer en attendu ("ports") sur les serveurs qui l'ont
    [6556, "Agent Checkmk"],
]

# Ports d'un controleur de domaine (GC = catalogue global)
DC_PORTS = [
    [53, "DNS"], [88, "Kerberos"], [135, "RPC"], [389, "LDAP"], [445, "SMB"],
    [464, "Kpasswd"], [636, "LDAPS"], [3268, "GC"], [3269, "GC SSL"], [9389, "AD Web Services"],
]

# Les serveurs a surveiller sont decrits dans un fichier JSON (voir
# config/servers_config.example.json) passe par --config ou SERVERS_CONFIG.
# "ports" = ports du role, attendus ouverts : (numero, libelle). Un port
# absent du serveur sortirait en « fermé » et passerait le serveur en orange.
DEFAULT_SERVERS: list[dict] = []  # liste vide : aucun serveur contacte sans configuration

PING_RTT_RE = re.compile(r"=\s*[\d.]+/([\d.]+)/[\d.]+")
PING_LOSS_RE = re.compile(r"([\d.]+)% packet loss")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def is_private(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).is_private
    except ValueError:
        return False


def ping(ip: str) -> dict:
    cmd = ["ping", "-n", "-q", "-c", str(PING_COUNT), "-W", str(PING_TIMEOUT), "-i", "0.2", ip]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=PING_COUNT * (PING_TIMEOUT + 1) + 2)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {"ok": False, "rtt_ms": None, "loss_pct": 100,
                "error": "commande ping absente" if isinstance(exc, FileNotFoundError) else "ping impossible"}
    out = r.stdout
    loss = PING_LOSS_RE.search(out)
    rtt = PING_RTT_RE.search(out)
    loss_pct = float(loss.group(1)) if loss else 100.0
    res = {
        "ok": r.returncode == 0 and loss_pct < 100,
        "rtt_ms": round(float(rtt.group(1)), 1) if rtt else None,
        "loss_pct": round(loss_pct),
    }
    if r.returncode not in (0, 1):
        # 2 = erreur (ex. droit ICMP manquant) : on le dit, sans le detail
        res["error"] = "ping impossible (code %d)" % r.returncode
    return res


def tcp(ip: str, port: int, timeout: float = TCP_TIMEOUT) -> dict:
    start = time.monotonic()
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            pass
        return {"open": True, "ms": round((time.monotonic() - start) * 1000, 1)}
    except socket.timeout:
        return {"open": False, "error": "délai dépassé"}
    except ConnectionRefusedError:
        return {"open": False, "error": "refusé"}
    except OSError:
        return {"open": False, "error": "injoignable"}


def disk(path: str) -> dict:
    """df plutot que os.statvfs : un montage CIFS bloque ferait attendre
    statvfs indefiniment, alors qu'un sous-processus se coupe au timeout."""
    try:
        r = subprocess.run(["df", "-P", "-B1", path], capture_output=True,
                           text=True, timeout=DF_TIMEOUT)
        if r.returncode != 0:
            return {"error": "non monté ou illisible"}
        fields = r.stdout.strip().splitlines()[-1].split()
        total, used, avail = int(fields[1]), int(fields[2]), int(fields[3])
    except subprocess.TimeoutExpired:
        return {"error": "délai dépassé (montage bloqué ?)"}
    except (OSError, ValueError, IndexError):
        return {"error": "lecture impossible"}
    pct = round(used * 100 / (used + avail)) if (used + avail) else 0
    return {"total": total, "used": used, "free": avail, "used_pct": pct}


def check_server(srv: dict, pool: concurrent.futures.ThreadPoolExecutor) -> dict:
    ip = srv["ip"]
    ping_f = pool.submit(ping, ip)
    expected = [(int(p), label, True) for p, label in srv.get("ports", [])]
    seen = {p for p, _, _ in expected}
    common = []
    if srv.get("common_ports", srv.get("group") != "Réseau"):
        common = [(int(p), label, False) for p, label in COMMON_PORTS if int(p) not in seen]
    # Pas plus de PER_HOST_CONNECTIONS a la fois vers un meme serveur : une
    # salve de 30 SYN simultanes peut en voir quelques-uns ignores.
    host_sem = threading.Semaphore(PER_HOST_CONNECTIONS)

    def limited_tcp(port):
        with host_sem:
            return tcp(ip, port)

    port_fs = [(p, label, exp, pool.submit(limited_tcp, p)) for p, label, exp in expected + common]
    disk_fs = [(d, pool.submit(disk, d["path"])) for d in srv.get("disks", [])]

    p = ping_f.result()
    ports = [dict(port=port, label=label, expected=exp, **f.result()) for port, label, exp, f in port_fs]
    # Un port attendu trouve ferme pendant la salve parallele est reteste
    # seul, apres une courte pause : evite une fausse alerte quand le
    # serveur ignore un SYN parmi beaucoup de connexions simultanees
    # (cas vu sur le port RPC 135 d'un controleur de domaine).
    retry = [x for x in ports if x["expected"] and not x["open"]]
    if retry:
        time.sleep(0.5)
        for x in retry:
            r = tcp(ip, x["port"], RETRY_TIMEOUT)
            x.pop("error", None)
            x.update(r)
            x["retried"] = True
    disks = [dict(path=d["path"], label=d.get("label", d["path"]), **f.result()) for d, f in disk_fs]

    open_ports = [x for x in ports if x["open"]]
    reachable = p["ok"] or bool(open_ports)
    issues = []
    if not reachable:
        state = "down"
        issues.append("Aucune réponse (ping et ports)")
    else:
        closed = [x for x in ports if x["expected"] and not x["open"]]
        if closed:
            issues.append("Port(s) fermé(s) : " + ", ".join(f"{x['label']} ({x['port']})" for x in closed))
        if p["ok"] and p["loss_pct"] > 0:
            issues.append(f"Perte de paquets : {p['loss_pct']} %")
        if p["rtt_ms"] is not None and p["rtt_ms"] > LATENCY_WARN_MS:
            issues.append(f"Latence élevée : {p['rtt_ms']} ms")
        for d in disks:
            if "error" in d:
                issues.append(f"Disque {d['label']} : {d['error']}")
            elif d["used_pct"] >= DISK_WARN_PCT:
                issues.append(f"Disque {d['label']} plein à {d['used_pct']} %")
        state = "warn" if issues else "ok"

    # Latence affichee : ping si dispo, sinon connexion TCP la plus rapide
    latency_ms = p["rtt_ms"]
    latency_src = "ping"
    if latency_ms is None and open_ports:
        latency_ms = min(x["ms"] for x in open_ports)
        latency_src = "tcp"

    return {
        "name": srv["name"],
        "ip": ip,
        "group": srv.get("group", ""),
        "role": srv.get("role", ""),
        "state": state,
        "reachable": reachable,
        "ping": p,
        "latency_ms": latency_ms,
        "latency_source": latency_src if latency_ms is not None else None,
        "ports": ports,
        "disks": disks,
        "issues": issues,
    }


def load_servers(config: str | None) -> tuple[list, list]:
    servers = DEFAULT_SERVERS
    if config:
        with open(config, "r", encoding="utf-8") as f:
            servers = json.load(f)
            if isinstance(servers, dict):
                servers = servers.get("servers", [])
    kept, errors = [], []
    for s in servers:
        if not isinstance(s, dict) or not s.get("name") or not s.get("ip"):
            errors.append({"server": str(s.get("name", "?")) if isinstance(s, dict) else "?",
                           "error": "entrée invalide (name et ip obligatoires)"})
        elif not is_private(s["ip"]):
            errors.append({"server": s["name"], "error": "adresse hors réseau privé, ignorée"})
        else:
            kept.append(s)
    return kept, errors


def load_previous(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {s["ip"]: s for s in data.get("servers", []) if "ip" in s}
    except (OSError, ValueError, TypeError):
        return {}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, help="fichier JSON a ecrire (servers.json)")
    ap.add_argument("--config", default=os.environ.get("SERVERS_CONFIG"),
                    help="JSON optionnel remplacant la liste DEFAULT_SERVERS")
    args = ap.parse_args()

    out_path = Path(args.out)
    servers, errors = load_servers(args.config)
    previous = load_previous(out_path)
    checked_at = now_iso()

    jobs = sum(1 + len(s.get("ports", [])) + len(COMMON_PORTS) + len(s.get("disks", [])) for s in servers)
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(200, max(4, jobs))) as pool:
        # check_server attend ses propres sous-taches : pool separe pour
        # eviter qu'un serveur bloque les workers dont il a besoin.
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(servers))) as outer:
            results = list(outer.map(lambda s: check_server(s, pool), servers))

    for r in results:
        prev = previous.get(r["ip"], {})
        r["since"] = prev.get("since") if prev.get("state") == r["state"] and prev.get("since") else checked_at
        r["last_seen_up"] = checked_at if r["reachable"] else prev.get("last_seen_up")

    counts = {k: sum(1 for r in results if r["state"] == k) for k in ("ok", "warn", "down")}
    payload = {
        "generated_at": checked_at,
        "thresholds": {"latency_warn_ms": LATENCY_WARN_MS, "disk_warn_pct": DISK_WARN_PCT,
                       "disk_crit_pct": DISK_CRIT_PCT},
        "counts": counts,
        "servers": results,
        "errors": errors,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(out_path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, out_path)
    print(f"{len(results)} serveurs : {counts['ok']} OK, {counts['warn']} à surveiller, "
          f"{counts['down']} injoignable(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
