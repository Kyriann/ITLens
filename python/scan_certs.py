#!/usr/bin/env python3
r"""Verifie la date d'expiration REELLE des certificats de l'infrastructure
corp.example.local / example.com et produit le certs.json de l'onglet
Certificats du dashboard. Lecture seule : rien n'est modifie, ni sur les
serveurs contactes, ni sur le partage.

La date vient toujours du champ notAfter du certificat lui-meme, jamais du
nom d'un dossier ou d'un fichier.

1. Certificats en service : connexion TLS a chaque service (fichier
   --services-file ou CERTS_SERVICES_FILE) et lecture du certificat
   reellement presente. Controles : nom utilise present dans le SAN,
   emetteur attendu (CA interne EXAMPLE-SRV-DC01-CA ou CA reconnue
   par le magasin systeme), cle d'au moins 2048 bits (256 pour une cle EC).
   Une connexion qui echoue est une erreur.

2. Certificats stockes : parcours du partage
   \\srv-files\partage\IT\Certs, monte en lecture seule sur
   srv-itlens (fstab -> /mnt/certs), en ignorant les dossiers
   "archive" et "_old". Pour chaque .cer/.crt/.pem (et .der) :
     - PEM ("BEGIN CERTIFICATE") : chaque certificat de la chaine est traite
       separement ;
     - sinon DER (certificat seul, ou PKCS#7) ;
     - une cle privee est ignoree, son contenu n'est jamais lu ni affiche ;
     - sinon "format non reconnu" (erreur).

3. Analyse : pour les fichiers, si plusieurs certificats ont le meme sujet
   et le meme emetteur, seul celui qui expire le plus tard est garde (un
   certificat sans sujet se distingue par son emplacement). Jours restants
   negatifs = expire. Alertes : expire, <= 30 jours, exactement 60 ou 90
   jours, plus les anomalies des services et toutes les erreurs.

Usage (cron sur srv-itlens, ou a la demande via "Rafraichir") :

    python3 scan_certs.py --root /mnt/certs \
        --out /opt/itlens/json/certs.json

Variables (environnement, ou lues dans /opt/itlens/itlens.env, que le
cron ne charge pas pour ce script) :
    CERTS_FTPS_HOST       hote du serveur FTPS (FTP explicite, port 21)
    CERTS_SERVICES_FILE   JSON optionnel remplacant la liste des services
    CERTS_INTERNAL_CA     CN de la CA interne (defaut EXAMPLE-SRV-DC01-CA)

Dependance : python3-cryptography (paquet Debian) ou pip install cryptography
"""

from __future__ import annotations

import argparse
import concurrent.futures
import ipaddress
import json
import os
import re
import socket
import ssl
import sys
from datetime import datetime, timezone
from pathlib import Path

try:
    from cryptography import x509
    from cryptography.hazmat.primitives.asymmetric import dsa, ec, rsa
    from cryptography.hazmat.primitives.serialization import load_der_private_key, pkcs7
    from cryptography.x509.oid import ExtensionOID, NameOID
except ImportError:
    print("Le module 'cryptography' est requis : apt install python3-cryptography",
          file=sys.stderr)
    sys.exit(1)

CERT_EXTENSIONS = {".pem", ".crt", ".cer", ".der"}
IGNORED_DIRS = {"archive", "archives", "_old"}
INTERNAL_CA_CN = os.environ.get("CERTS_INTERNAL_CA", "EXAMPLE-SRV-DC01-CA")
CONNECT_TIMEOUT = 15  # secondes, par service
CRIT_DAYS = 30
MILESTONE_DAYS = (60, 90)
MIN_RSA_BITS = 2048
MIN_EC_BITS = 256

# host = adresse de connexion, sni = nom DNS envoye et controle dans le SAN.
# Liste vide par defaut : les services a controler sont decrits dans le
# fichier CERTS_SERVICES_FILE (voir config/certs_services.example.json).
# Un hote "$CERTS_FTPS_HOST" y est remplace par la variable du meme nom.
DEFAULT_SERVICES: list[dict] = []

PEM_CERT_RE = re.compile(rb"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", re.S)
PEM_KEY_MARK = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----")


# ---------- Lecture d'un certificat ----------

def not_after_of(cert: "x509.Certificate") -> datetime:
    # cryptography >= 42 : *_utc ; Debian 12 (38.x) : naive UTC.
    try:
        return cert.not_valid_after_utc
    except AttributeError:
        return cert.not_valid_after.replace(tzinfo=timezone.utc)


def name_attr(name: "x509.Name", oid) -> str | None:
    attrs = name.get_attributes_for_oid(oid)
    return str(attrs[0].value) if attrs else None


def san_of(cert: "x509.Certificate") -> tuple[list[str], list[str]]:
    try:
        ext = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value
    except x509.ExtensionNotFound:
        return [], []
    dns = [str(v) for v in ext.get_values_for_type(x509.DNSName)]
    ips = [str(v) for v in ext.get_values_for_type(x509.IPAddress)]
    return dns, ips


def describe(cert: "x509.Certificate", now: datetime) -> dict:
    subject = cert.subject.rfc4514_string()
    issuer = cert.issuer.rfc4514_string()
    dns, ips = san_of(cert)
    cn = name_attr(cert.subject, NameOID.COMMON_NAME)
    not_after = not_after_of(cert)
    # timedelta.days arrondit vers le bas : expire depuis 2 h -> -1, jamais 0.
    days = (not_after - now).days
    return {
        "subject_cn": cn,
        "subject": subject,
        "issuer_cn": name_attr(cert.issuer, NameOID.COMMON_NAME) or issuer or None,
        "issuer": issuer,
        "san": dns + ips,
        "serial": format(cert.serial_number, "x"),
        "not_after": not_after.isoformat(),
        "days_remaining": days,
        "status": classify(days),
        "anomalies": [],
    }


def classify(days: int) -> str:
    if days < 0:
        return "expired"
    if days <= CRIT_DAYS:
        return "crit"
    if days in MILESTONE_DAYS:
        return "milestone"
    return "ok"


# ---------- 1. Certificats en service ----------

def _recv_ftp_reply(sock: socket.socket) -> str:
    data = b""
    while True:
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError("connexion FTP fermee par le serveur")
        data += chunk
        lines = data.decode("latin-1").split("\r\n")
        complete = [l for l in lines[:-1] if l]
        # Fin de reponse : une ligne "NNN " (les lignes "NNN-" continuent).
        if complete and re.match(r"^\d{3} ", complete[-1]):
            return complete[-1]


def tls_handshake(svc: dict, ctx: ssl.SSLContext) -> bytes:
    host, port = svc["host"], int(svc["port"])
    sni = svc.get("sni") or host
    sock = socket.create_connection((host, port), timeout=CONNECT_TIMEOUT)
    try:
        if svc.get("starttls") == "ftp":
            greet = _recv_ftp_reply(sock)
            if not greet.startswith("220"):
                raise ConnectionError(f"bannière FTP inattendue : {greet[:80]}")
            sock.sendall(b"AUTH TLS\r\n")
            resp = _recv_ftp_reply(sock)
            if not resp.startswith("234"):
                raise ConnectionError(f"AUTH TLS refusé : {resp[:80]}")
        server_name = None if _is_ip(sni) else sni
        with ctx.wrap_socket(sock, server_hostname=server_name) as tls:
            return tls.getpeercert(binary_form=True)
    finally:
        sock.close()


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def inspect_context() -> ssl.SSLContext:
    # Sert uniquement a LIRE le certificat presente, quel qu'il soit
    # (auto-signe, expire, cle faible) : aucune verification ici.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        ctx.set_ciphers("DEFAULT:@SECLEVEL=0")
    except ssl.SSLError:
        pass
    return ctx


def trusted_by_system(svc: dict) -> bool:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False  # le nom est controle a part, dans le SAN
    # Python >= 3.13 ajoute un mode strict absent d'openssl s_client.
    ctx.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)
    try:
        tls_handshake(svc, ctx)
        return True
    except Exception:
        return False


def name_in_san(name: str, dns: list[str], ips: list[str]) -> bool:
    if _is_ip(name):
        return any(ipaddress.ip_address(name) == ipaddress.ip_address(ip) for ip in ips)
    name = name.lower().rstrip(".")
    for entry in dns:
        entry = entry.lower().rstrip(".")
        if entry == name:
            return True
        if entry.startswith("*.") and "." in name and name.split(".", 1)[1] == entry[2:]:
            return True
    return False


def key_anomaly(cert: "x509.Certificate") -> str | None:
    key = cert.public_key()
    if isinstance(key, (rsa.RSAPublicKey, dsa.DSAPublicKey)):
        if key.key_size < MIN_RSA_BITS:
            return f"Clé trop courte : {key.key_size} bits (minimum {MIN_RSA_BITS})"
    elif isinstance(key, ec.EllipticCurvePublicKey):
        if key.key_size < MIN_EC_BITS:
            return f"Clé EC trop courte : {key.key_size} bits (minimum {MIN_EC_BITS})"
    return None


def check_service(svc: dict, now: datetime) -> tuple[dict | None, dict | None]:
    location = f"{svc['name']} ({svc.get('host') or '?'}:{svc['port']})"
    if not svc.get("host"):
        return None, {"location": location, "error": "Hôte non configuré (variable CERTS_FTPS_HOST)"}
    try:
        der = tls_handshake(svc, inspect_context())
    except Exception as exc:  # DNS, refus, timeout, pas de TLS sur ce port...
        return None, {"location": location, "error": f"Connexion TLS impossible : {exc}"}
    if not der:
        return None, {"location": location, "error": "Aucun certificat présenté"}
    cert = x509.load_der_x509_certificate(der)
    row = describe(cert, now)
    row.update({"source": "service", "location": location, "service": svc["name"]})

    name = svc.get("sni") or svc["host"]
    dns, ips = san_of(cert)
    if not name_in_san(name, dns, ips):
        row["anomalies"].append(f"{name} absent du SAN" + (f" ({', '.join(dns + ips)})" if dns or ips else " (pas de SAN)"))
    issuer_cn = name_attr(cert.issuer, NameOID.COMMON_NAME)
    if issuer_cn != INTERNAL_CA_CN and not trusted_by_system(svc):
        label = "auto-signé" if cert.issuer == cert.subject else f"émetteur inattendu : {issuer_cn or row['issuer']}"
        row["anomalies"].append(f"Émetteur non reconnu ({label})")
    weak = key_anomaly(cert)
    if weak:
        row["anomalies"].append(weak)
    return row, None


def check_services(services: list[dict], now: datetime) -> tuple[list[dict], list[dict]]:
    rows, errors = [], []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(services))) as pool:
        for row, err in pool.map(lambda s: check_service(s, now), services):
            if row:
                rows.append(row)
            if err:
                errors.append(dict(err, source="service"))
    return rows, errors


# ---------- 2. Certificats stockes ----------

def parse_file(data: bytes) -> tuple[list["x509.Certificate"], str | None]:
    """Renvoie (certificats, None), ([], "cle") ou ([], message d'erreur)."""
    if b"BEGIN CERTIFICATE" in data:
        certs, bad = [], 0
        for block in PEM_CERT_RE.findall(data):
            try:
                certs.append(x509.load_pem_x509_certificate(block))
            except ValueError:
                bad += 1
        if not certs:
            return [], "PEM illisible"
        return certs, (f"{bad} bloc(s) PEM illisible(s)" if bad else None)
    if PEM_KEY_MARK.search(data):
        return [], "cle"
    try:
        return [x509.load_der_x509_certificate(data)], None
    except ValueError:
        pass
    try:
        certs = pkcs7.load_der_pkcs7_certificates(data)
        if certs:
            return list(certs), None
    except Exception:
        pass
    if b"BEGIN PKCS7" in data:
        try:
            certs = pkcs7.load_pem_pkcs7_certificates(data)
            if certs:
                return list(certs), None
        except Exception:
            pass
    try:
        load_der_private_key(data, password=None)
        return [], "cle"
    except TypeError:
        return [], "cle"  # cle DER chiffree
    except Exception:
        pass
    return [], "Format non reconnu"


def scan_files(root: Path, now: datetime) -> tuple[list[dict], list[dict], int]:
    rows, errors, ignored_keys = [], [], 0

    def walk_error(exc: OSError):
        errors.append({"source": "fichier", "location": str(exc.filename or root),
                       "error": f"Dossier illisible : {exc.strerror or exc}"})

    for dirpath, dirnames, filenames in os.walk(root, onerror=walk_error):
        dirnames[:] = sorted(d for d in dirnames if d.lower() not in IGNORED_DIRS)
        for fn in sorted(filenames):
            path = Path(dirpath) / fn
            if path.suffix.lower() not in CERT_EXTENSIONS:
                continue
            rel = str(path.relative_to(root))
            try:
                data = path.read_bytes()
            except OSError as exc:
                errors.append({"source": "fichier", "location": rel, "error": f"Fichier illisible : {exc.strerror or exc}"})
                continue
            if not data.strip():
                errors.append({"source": "fichier", "location": rel, "error": "Fichier vide"})
                continue
            certs, problem = parse_file(data)
            if problem == "cle":
                ignored_keys += 1
                continue
            if problem:
                errors.append({"source": "fichier", "location": rel, "error": problem})
            parts = Path(rel).parts
            for i, cert in enumerate(certs, 1):
                row = describe(cert, now)
                row.update({
                    "source": "fichier",
                    "location": rel if len(certs) == 1 else f"{rel} (n° {i}/{len(certs)})",
                    "path": rel,
                    "category": parts[0] if len(parts) > 1 else "(racine)",
                })
                rows.append(row)
    return rows, errors, ignored_keys


def dedupe(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Meme sujet + meme emetteur -> on garde celui qui expire le plus tard.
    Sans sujet, l'emplacement (fichier) fait partie de la cle."""
    best: dict[tuple, dict] = {}
    dropped = []
    for row in rows:
        key = (row["subject"], row["issuer"]) if row["subject"] else ("", row["issuer"], row["path"])
        cur = best.get(key)
        if cur is None:
            best[key] = row
            continue
        keep, drop = (row, cur) if row["not_after"] > cur["not_after"] else (cur, row)
        best[key] = keep
        dropped.append(drop)
    kept = list(best.values())
    for d in dropped:
        key = (d["subject"], d["issuer"]) if d["subject"] else ("", d["issuer"], d["path"])
        d["replaced_by"] = best[key]["location"]
    return kept, dropped


# ---------- 3. Analyse et sortie ----------

def alerts_for(rows: list[dict]) -> list[dict]:
    out = []
    labels = {"expired": "Expiré", "crit": f"Expire dans {CRIT_DAYS} jours ou moins"}
    for r in rows:
        who = r["subject_cn"] or "(sans sujet)"
        if r["status"] in labels:
            out.append({"level": "crit", "location": r["location"], "cn": who, "message": labels[r["status"]]})
        elif r["status"] == "milestone":
            out.append({"level": "warn", "location": r["location"], "cn": who,
                        "message": f"Expire dans exactement {r['days_remaining']} jours"})
        for a in r.get("anomalies", []):
            out.append({"level": "warn", "location": r["location"], "cn": who, "message": a})
    return out


def load_env_file(path: str) -> None:
    """Charge les seules variables CERTS_* de itlens.env (sans ecraser
    l'environnement) : les autres (tokens GLPI...) ne sont pas lues."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if line.startswith("CERTS_") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def load_services(path: str) -> list[dict]:
    if path and Path(path).is_file():
        services = json.loads(Path(path).read_text(encoding="utf-8"))
    else:
        services = [dict(s) for s in DEFAULT_SERVICES]
    for s in services:
        if s.get("host") == "$CERTS_FTPS_HOST":
            s["host"] = os.environ.get("CERTS_FTPS_HOST", "")
    return services


def main() -> None:
    global INTERNAL_CA_CN
    load_env_file(os.environ.get("CERTS_ENV_FILE", "/opt/itlens/itlens.env"))
    INTERNAL_CA_CN = os.environ.get("CERTS_INTERNAL_CA", INTERNAL_CA_CN)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=os.environ.get("CERTS_ROOT", "/mnt/certs"),
                        help="Partage Certs monte localement (defaut: $CERTS_ROOT ou /mnt/certs)")
    parser.add_argument("--out", default=os.environ.get("CERTS_OUT", "/opt/itlens/json/certs.json"),
                        help="Fichier JSON de sortie")
    parser.add_argument("--services-file", default=os.environ.get("CERTS_SERVICES_FILE", ""),
                        help="JSON optionnel [{name, host, port, sni?, starttls?}] remplacant la liste par defaut")
    parser.add_argument("--no-services", action="store_true", help="Ne pas tester les services en direct")
    parser.add_argument("--no-mount-check", action="store_true",
                        help="Ne pas exiger que --root soit un point de montage (tests)")
    # Anciennes options, acceptees pour ne pas casser un cron existant.
    parser.add_argument("--warn-days", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--crit-days", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--passwords-file", help=argparse.SUPPRESS)
    args = parser.parse_args()

    now = datetime.now(timezone.utc)
    rows, errors, ignored_keys, duplicates = [], [], 0, []

    if not args.no_services:
        svc_rows, svc_errors = check_services(load_services(args.services_file), now)
        rows += svc_rows
        errors += svc_errors

    root = Path(args.root)
    if not root.is_dir():
        errors.append({"source": "montage", "location": str(root), "error": "Dossier introuvable : partage Certs non monté"})
    elif not args.no_mount_check and not os.path.ismount(root):
        errors.append({"source": "montage", "location": str(root),
                       "error": "Pas un point de montage : le partage Certs n'est pas monté (vérifier fstab / mount -a)"})
    else:
        file_rows, file_errors, ignored_keys = scan_files(root, now)
        file_rows, duplicates = dedupe(file_rows)
        rows += file_rows
        errors += file_errors

    rows.sort(key=lambda r: (r["days_remaining"], r["location"]))
    alerts = alerts_for(rows)
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in ("expired", "crit", "milestone", "ok")}
    counts["anomalies"] = sum(1 for r in rows if r.get("anomalies"))
    counts["errors"] = len(errors)

    result = {
        "generated_at": now.isoformat(),
        "root": str(root),
        "crit_days": CRIT_DAYS,
        "milestone_days": list(MILESTONE_DAYS),
        "internal_ca": INTERNAL_CA_CN,
        "total_certs": len(rows),
        "counts": counts,
        "certs": rows,
        "alerts": alerts,
        "errors": errors,
        "duplicates": [{"location": d["location"], "subject_cn": d["subject_cn"], "not_after": d["not_after"],
                        "replaced_by": d["replaced_by"]} for d in duplicates],
        "ignored_private_keys": ignored_keys,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(out_path.suffix + ".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, out_path)

    print(f"{len(rows)} certificats -> {out_path} (expirés={counts['expired']} <=30j={counts['crit']} "
          f"J-60/J-90={counts['milestone']} anomalies={counts['anomalies']} erreurs={counts['errors']} "
          f"doublons écartés={len(duplicates)} clés privées ignorées={ignored_keys})")


if __name__ == "__main__":
    main()
