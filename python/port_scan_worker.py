#!/usr/bin/env python3
"""
port_scan_worker.py

Lance en arriere-plan par scan.py (cgi-bin), jamais appele directement par
Apache. Scanne une liste de ports TCP courants sur une cible (nom ou IP) et
ecrit le resultat dans reports.json via reports_store.update_reports
(ecriture protegee par verrou, voir ce fichier).

Usage :
    python3 port_scan_worker.py --id <id_rapport> --target <hote>
"""
from __future__ import annotations

import argparse
import concurrent.futures
import ipaddress
import os
import socket
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from reports_store import update_reports  # noqa: E402

# Meme logique de suffixe de domaine que generate_dashboard_data.py : les
# noms de postes GLPI sont des noms courts, non resolvables tels quels.
PING_DOMAIN_SUFFIX = os.environ.get("DASHBOARD_PING_DOMAIN", "corp.example.local")


# Reseaux que le dashboard a le droit de scanner (liste separee par des
# virgules). Par defaut les plages privees : un scan vers Internet ou vers
# une adresse speciale (127.0.0.1, 169.254.x.x...) est refuse.
ALLOWED_NETS = [
    ipaddress.ip_network(n.strip())
    for n in os.environ.get(
        "DASHBOARD_SCAN_ALLOWED_NETS", "192.168.0.0/16,10.0.0.0/8,172.16.0.0/12"
    ).split(",")
    if n.strip()
]


def resolve_allowed_ip(host: str) -> str:
    """Resout host en IPv4 et verifie qu'elle est dans ALLOWED_NETS. On
    scanne ensuite cette IP (et non plus le nom) : le resultat du controle
    est bien celui qui sert, meme si le DNS change entre-temps."""
    ip = socket.gethostbyname(host)
    if not any(ipaddress.ip_address(ip) in net for net in ALLOWED_NETS):
        raise PermissionError(f"{host} ({ip}) est hors des reseaux autorises")
    return ip


def resolve_target(name: str) -> str:
    if PING_DOMAIN_SUFFIX and "." not in name:
        return f"{name}.{PING_DOMAIN_SUFFIX}"
    return name


# Ports courants a verifier — pas un scan exhaustif (65535 ports serait bien
# trop lent poste par poste), mais les services les plus significatifs pour
# un audit rapide de poste de travail / serveur.
COMMON_PORTS = {
    21: "ftp", 22: "ssh", 23: "telnet", 25: "smtp", 53: "dns",
    80: "http", 88: "kerberos", 110: "pop3", 111: "rpcbind",
    135: "msrpc", 137: "netbios-ns", 138: "netbios-dgm", 139: "netbios-ssn",
    143: "imap", 161: "snmp", 389: "ldap", 443: "https", 445: "microsoft-ds",
    464: "kpasswd", 465: "smtps", 500: "ipsec/isakmp", 515: "lpd",
    587: "smtp-submission", 631: "ipp", 636: "ldaps", 902: "vmware-auth",
    903: "vmware-auth", 993: "imaps", 995: "pop3s", 1433: "mssql",
    1521: "oracle", 1723: "pptp", 2049: "nfs", 3128: "squid",
    3268: "ldap-gc", 3269: "ldap-gc-ssl", 3306: "mysql", 3389: "rdp",
    4500: "ipsec-nat-t", 5060: "sip", 5432: "postgresql", 5900: "vnc",
    5985: "winrm-http", 5986: "winrm-https", 6379: "redis", 8000: "http-alt",
    8080: "http-proxy", 8443: "https-alt", 9100: "jetdirect", 27017: "mongodb",
}

CONNECT_TIMEOUT = 1.0
MAX_WORKERS = 10  # VM a faibles ressources (~1 Go de RAM) : marge de securite
WAVE_COUNT = 5    # ports repartis en 5 salves successives plutot qu'un seul
                  # gros paquet de connexions simultanees


def check_port(target: str, port: int) -> bool:
    try:
        with socket.create_connection((target, port), timeout=CONNECT_TIMEOUT):
            return True
    except OSError:
        return False


def chunk(items: list, n: int) -> list[list]:
    """Decoupe items en n morceaux aussi egaux que possible."""
    k, m = divmod(len(items), n)
    return [items[i * k + min(i, m):(i + 1) * k + min(i + 1, m)] for i in range(n)]


def scan(target: str) -> list[dict]:
    open_ports = []
    ports = list(COMMON_PORTS)
    waves = [w for w in chunk(ports, WAVE_COUNT) if w]

    for wave in waves:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(wave))) as executor:
            future_map = {executor.submit(check_port, target, port): port for port in wave}
            for future in concurrent.futures.as_completed(future_map):
                port = future_map[future]
                try:
                    if future.result():
                        open_ports.append({"port": port, "service": COMMON_PORTS[port]})
                except Exception:
                    continue

    open_ports.sort(key=lambda p: p["port"])
    return open_ports


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--id", required=True)
    p.add_argument("--target", required=True)
    args = p.parse_args()

    resolved = resolve_target(args.target)
    error = None
    open_ports: list[dict] = []
    try:
        ip = resolve_allowed_ip(resolved)  # echoue vite et clairement si le nom ne resout pas
        open_ports = scan(ip)
    except socket.gaierror as exc:
        error = f"Résolution DNS impossible pour {resolved} : {exc}"
    except PermissionError as exc:
        error = f"Scan refusé : {exc}"
    except Exception as exc:
        error = str(exc)

    now = datetime.now(timezone.utc).isoformat()

    def finish(data):
        for r in data["reports"]:
            if r["id"] == args.id:
                r["status"] = "error" if error else "done"
                r["finished_at"] = now
                r["open_ports"] = open_ports
                r["error"] = error
                break

    update_reports(finish)


if __name__ == "__main__":
    main()
