#!/usr/bin/env python3
"""Genere un jeu de donnees FACTICE complet pour essayer ITLens sans GLPI,
sans Active Directory et sans partage reseau.

Les vrais scripts du dossier python/ sont executes, mais branches sur :
  - un faux GLPI en memoire (postes, utilisateurs, telephones, licences) ;
  - un faux export Active Directory ;
  - une arborescence temporaire de fausses sauvegardes, de faux certificats
    et de fausses archives PST (fichiers creux : rien n'occupe le disque) ;
  - de faux resultats ping / ports / disques pour l'onglet Serveurs.
Toutes les personnes, machines, adresses et societes sont inventees.

Usage :
    python3 demo/generate_demo_data.py --out demo/www
Le dossier --out recoit les .json ; run_demo.sh y copie aussi le front.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import random
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))

rng = random.Random(42)
NOW = datetime.now(timezone.utc)
NOW_LOCAL = datetime.now()

FIRST = ["Camille", "Lucas", "Léa", "Hugo", "Chloé", "Louis", "Manon", "Jules", "Inès", "Arthur",
         "Sarah", "Nathan", "Emma", "Théo", "Julie", "Paul", "Clara", "Adam", "Zoé", "Tom",
         "Alice", "Noah", "Lina", "Maël", "Anna", "Victor", "Eva", "Gabriel", "Rose", "Martin",
         "Lou", "Raphaël", "Jade", "Ethan", "Mila", "Sacha", "Nina", "Léo", "Ambre", "Robin"]
LAST = ["Martin", "Bernard", "Dubois", "Thomas", "Robert", "Richard", "Petit", "Durand", "Leroy",
        "Moreau", "Simon", "Laurent", "Lefebvre", "Michel", "Garcia", "David", "Bertrand", "Roux",
        "Vincent", "Fournier", "Morel", "Girard", "Andre", "Mercier", "Dupont", "Lambert", "Bonnet",
        "Francois", "Martinez", "Legrand", "Garnier", "Faure", "Rousseau", "Blanc", "Guerin",
        "Muller", "Henry", "Roussel", "Nicolas", "Perrin"]
ENTITIES = {0: "Entité racine", 1: "Siège", 2: "Agence Nord", 3: "Agence Sud", 4: "Atelier"}


def ago(days: float, hours: float = 0) -> datetime:
    return NOW - timedelta(days=days, hours=hours)


def glpi_dt(dt: datetime) -> str:
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- faux GLPI

def build_fake_glpi():
    users = [{"id": 2, "name": "glpi", "authtype": 1, "is_active": 1},
             {"id": 3, "name": "post-only", "authtype": 1, "is_active": 1}]
    people = []
    for i in range(40):
        fn, ln = FIRST[i], LAST[i]
        login = (fn[0] + "." + ln).lower().replace("é", "e").replace("ë", "e").replace("ï", "i")
        uid = 10 + i
        people.append((uid, login, fn, ln))
        users.append({
            "id": uid, "name": login, "firstname": fn, "realname": ln.upper(),
            "entities_id": rng.choice([1, 1, 1, 2, 3, 4]), "authtype": 3,
            "phone": f"01 00 00 {i:02d} {rng.randint(10, 99)}", "mobile": None,
            "date_sync": glpi_dt(ago(0, rng.randint(1, 20))), "is_active": 0 if i in (37, 38) else 1,
        })

    computers = []
    for i in range(1, 73):
        r = rng.random()
        days = rng.randint(0, 25) if r < 0.78 else rng.randint(31, 58) if r < 0.9 else rng.randint(61, 240)
        owner = people[(i * 7) % len(people)][0] if rng.random() > 0.12 else 0
        prefix = "PC" if i % 4 else "PORT"
        computers.append({
            "id": 100 + i, "name": f"{prefix}-{i:03d}", "entities_id": rng.choice([1, 1, 2, 3, 4]),
            "serial": f"SN{rng.randint(10**7, 10**8 - 1)}", "date_mod": glpi_dt(ago(days, rng.randint(0, 20))),
            "users_id": owner, "is_template": 0,
        })

    states = [{"id": 1, "name": "En production"}, {"id": 2, "name": "En stock"}, {"id": 3, "name": "En réparation"}]
    makers = [{"id": 1, "name": "Microsoft"}, {"id": 2, "name": "Adobe"}, {"id": 3, "name": "Samsung"},
              {"id": 4, "name": "Apple"}, {"id": 5, "name": "Éditeur Antivirus"}, {"id": 6, "name": "Éditeur Sauvegarde"}]
    models = [{"id": 1, "name": "Galaxy A55"}, {"id": 2, "name": "iPhone 15"}, {"id": 3, "name": "Galaxy S24"}]
    oses = [{"id": 1, "name": "Android"}, {"id": 2, "name": "iOS"}]
    plans = ["Forfait 20 Go", "Forfait 50 Go", "Forfait 100 Go"]
    phones, phone_os, infocoms = [], [], []
    for i in range(1, 19):
        mid = rng.choice([1, 1, 2, 3])
        pid = 500 + i
        uid = people[i * 2][0] if i % 6 else 0
        phones.append({
            "id": pid, "name": "", "phonemodels_id": mid, "manufacturers_id": 4 if mid == 2 else 3,
            "users_id": uid, "contact": "" if uid else rng.choice(["Accueil", "Astreinte", ""]),
            "contact_num": f"06 00 00 {i:02d} {rng.randint(10, 99)}" if i % 5 else "",
            "comment": rng.choice(plans), "states_id": 2 if i in (5, 11) else 1, "is_template": 0,
        })
        phone_os.append({"itemtype": "Phone", "items_id": pid, "operatingsystems_id": 2 if mid == 2 else 1})
        buy = (NOW_LOCAL - timedelta(days=rng.randint(60, 1300))).strftime("%Y-%m-01")
        infocoms.append({"itemtype": "Phone", "items_id": pid, "buy_date": buy})

    softwares = [{"id": 1, "name": "Suite bureautique"}, {"id": 2, "name": "Retouche photo"},
                 {"id": 3, "name": "Antivirus"}, {"id": 4, "name": "Sauvegarde postes"},
                 {"id": 5, "name": "Messagerie"}, {"id": 6, "name": "Lecteur PDF Pro"}]
    suppliers = [{"id": 1, "name": "Revendeur A"}, {"id": 2, "name": "Revendeur B"}]
    licenses = [
        {"id": 901, "name": "Suite bureautique Business", "softwares_id": 1, "manufacturers_id": 1, "number": 45, "comment": "", "expire": ""},
        {"id": 902, "name": "Messagerie Standard", "softwares_id": 5, "manufacturers_id": 1, "number": 52, "comment": "54,00 €/an", "expire": ""},
        {"id": 903, "name": "Retouche photo", "softwares_id": 2, "manufacturers_id": 2, "number": 4, "comment": "Fournisseur : Revendeur B\n420,00 €/an", "expire": ""},
        {"id": 904, "name": "Antivirus Entreprise", "softwares_id": 3, "manufacturers_id": 5, "number": 80, "comment": "", "expire": ""},
        {"id": 905, "name": "Sauvegarde postes", "softwares_id": 4, "manufacturers_id": 6, "number": 60, "comment": "", "expire": ""},
        {"id": 906, "name": "Lecteur PDF Pro", "softwares_id": 6, "manufacturers_id": 2, "number": 12, "comment": "", "expire": ""},
    ]
    for lid, value, sup in [(901, 11340.0, 1), (904, 2160.0, 2), (905, 1800.0, 2)]:
        infocoms.append({"itemtype": "SoftwareLicense", "items_id": lid, "value": value, "suppliers_id": sup})

    tables = {
        "Entity": [{"id": k, "name": v} for k, v in ENTITIES.items()],
        "User": users, "Computer": computers, "Phone": phones, "PhoneModel": models,
        "Manufacturer": makers, "State": states, "OperatingSystem": oses,
        "Item_OperatingSystem": phone_os, "Infocom": infocoms, "SoftwareLicense": licenses,
        "Software": softwares, "Supplier": suppliers,
    }
    tickets = {f"Computer/{c['id']}/Ticket": [{"status": rng.choice([1, 2, 5, 6])} for _ in range(rng.choice([0, 0, 0, 1, 2]))]
               for c in computers}
    tickets.update({f"User/{u['id']}/Ticket": [{"status": rng.choice([1, 2, 4, 6])} for _ in range(rng.choice([0, 0, 1, 3]))]
                    for u in users})

    class FakeGlpi:
        def __init__(self, cfg):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def list_items(self, itemtype, params=None):
            return [dict(x) for x in tables.get(itemtype, [])]

        def get(self, path):
            return tickets.get(path, [])

        def get_optional(self, path):
            return tickets.get(path, [])

    return FakeGlpi, people, computers


def fake_ad_export(path: Path, people):
    accounts = {}

    def acc(login, *, enabled=True, last=5, pwd=40, pwd_state="set", priv=(), spn=0,
            never_expires=False, asrep=False, admin_count=False, ou="Utilisateurs"):
        last_dt = ago(last) if last is not None else None
        pwd_dt = ago(pwd) if pwd_state == "set" else None
        privileged = bool(priv)
        dormant = last_dt is None or (NOW - last_dt).days >= 90
        accounts[login] = {
            "last_logon": last_dt.isoformat() if last_dt else None,
            "pwd_last_set": pwd_dt.isoformat() if pwd_dt else None,
            "pwd_state": pwd_state, "spn_count": spn, "admin_count": admin_count or privileged,
            "privileged_groups": list(priv), "ou": ou, "ou_path": f"Entreprise/{ou}",
            "enabled": enabled, "privileged": privileged, "dormant": dormant,
            "privileged_dormant": privileged and dormant,
            "disabled_but_privileged": (not enabled) and privileged,
            "password_never_expires": never_expires,
            "password_must_change": pwd_state == "must_change",
            "password_old": pwd_dt is not None and (NOW - pwd_dt).days >= 365,
            "kerberoastable": spn > 0, "asrep_roastable": asrep,
            "admincount_orphan": admin_count and not privileged,
        }

    for i, (_, login, _, _) in enumerate(people):
        acc(login, last=rng.randint(0, 20), pwd=rng.randint(5, 300))
    # Quelques cas a risque, tous inventes
    acc(people[3][1], last=140, pwd=500)
    acc(people[8][1], pwd=410)
    acc(people[12][1], pwd_state="must_change")
    acc(people[37][1], enabled=False, last=200, priv=("Domain Admins",))
    acc(people[20][1], never_expires=True, pwd=700)
    acc("administrateur", last=2, pwd=900, priv=("Domain Admins", "Enterprise Admins"), never_expires=True, ou="Admins")
    acc("adm.sauvegarde", last=1, pwd=30, priv=("Backup Operators",), never_expires=True, ou="Comptes de service")
    acc("svc.sql", last=0, pwd=800, spn=2, never_expires=True, ou="Comptes de service")
    acc("svc.web", last=3, pwd=420, spn=1, ou="Comptes de service")
    acc("adm.ancien", last=260, pwd=600, priv=("Domain Admins",), ou="Admins")
    acc("stagiaire.2023", last=None, pwd=480, asrep=True)
    acc("ancien.prestataire", last=310, pwd=650, admin_count=True)
    path.write_text(json.dumps({"generated_at": ago(0, 2).isoformat(), "dormant_days": 90,
                                "pwd_max_age_days": 365, "accounts": accounts}, ensure_ascii=False, indent=2),
                    encoding="utf-8")


def gen_data(out: Path, tmp: Path):
    ad_file = tmp / "ad_last_logon.json"
    trend = tmp / "trend.jsonl"
    os.environ.update({
        "DASHBOARD_ENV_FILE": str(tmp / "absent.env"), "GLPI_URL": "https://glpi.corp.example.local",
        "GLPI_APP_TOKEN": "demo", "GLPI_USER_TOKEN": "demo", "AD_RISK_FILE": str(ad_file),
        "DASHBOARD_TREND_FILE": str(trend), "DASHBOARD_LAST_ONLINE_FILE": str(tmp / "last_online.json"),
        "RECONCILE_HISTORY_FILE": str(tmp / "history.jsonl"),
    })
    gdd = importlib.import_module("generate_dashboard_data")
    FakeGlpi, people, computers = build_fake_glpi()
    fake_ad_export(ad_file, people)
    gdd.Glpi = FakeGlpi
    offline = {c["name"] for c in computers if rng.random() < 0.18}
    gdd.check_online = lambda names, max_workers=0: {n: n not in offline for n in names}
    # 45 jours d'historique pour la courbe de tendance
    with trend.open("w", encoding="utf-8") as f:
        for d in range(45, 0, -1):
            day = (NOW_LOCAL - timedelta(days=d)).strftime("%Y-%m-%d")
            f.write(json.dumps({"date": day, "computers_total": 60 + (45 - d) // 4,
                                "computers_active": 50 + (45 - d) // 5, "users_total": 36 + (45 - d) // 12,
                                "gaps": 0}) + "\n")
    sys.argv = ["generate_dashboard_data.py", "--out", str(out / "data.json")]
    gdd.main()


# --------------------------------------------------------- fausses sauvegardes

def sparse(path: Path, size: int, mtime: datetime):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as f:
        f.truncate(size)
    ts = mtime.timestamp()
    os.utime(path, (ts, ts))


def gen_backups(out: Path, tmp: Path):
    base = tmp / "backups"
    hosts = {"SRV-GLPI": ("10.0.0.37", 0.3, 6), "SRV-ITLENS": ("10.0.0.39", 0.4, 1),
             "SRV-MONITOR": ("10.0.0.38", 0.35, 3), "SRV-N8N": ("10.0.0.40", 1.6, 2)}
    for name, (ip, last_days, gb) in hosts.items():
        d = base / name
        lines = []
        for k in range(10, -1, -1):
            when = ago(last_days + k).astimezone()
            lines.append(f"{name.lower()}: {ip} | {when:%d/%m/%Y %H:%M:%S} | {'OK' if k != 3 else 'ECHEC'}")
        d.mkdir(parents=True, exist_ok=True)
        (d / "host-info.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        sparse(d / "current" / "archive.tar.gz", gb * 1024**3, ago(last_days))
    sparse(base / "ERP" / f"erp_{ago(0.2):%Y%m%d}.bak", 18 * 1024**3, ago(0.2))
    sparse(base / "MESSAGERIE" / f"mail_{ago(4):%Y%m%d}.zip", 42 * 1024**3, ago(4))
    sparse(base / "AD" / "WindowsImageBackup" / "SRV-DC01" / "disk.vhdx", 31 * 1024**3, ago(0.9))
    sparse(base / "AD" / "WindowsImageBackup" / "SRV-DC01" / "MediaId", 16, ago(0.9))
    for vm, days, gb in [("SRV-DC01", 20, 12), ("SRV-ERP", 140, 48), ("SRV-FILES", 400, 95)]:
        sparse(base / "SNAPSHOT" / vm / f"{vm}_snap.avhdx", gb * 1024**3, ago(days))
    cfg = {
        "auto_scan_dir": str(base), "default_warn_hours": 30, "default_crit_hours": 72,
        "default_log_filename": "host-info.txt",
        "overrides": {"ERP": {"log_filename": None}, "MESSAGERIE": {"log_filename": None},
                      "AD": {"log_filename": None, "size_total": True}},
    }
    cfg_path = tmp / "backups_config.json"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    sys.argv = ["generate_backups_data.py", "--config", str(cfg_path), "--out", str(out / "backups.json")]
    mod = importlib.import_module("generate_backups_data")
    rc = mod.main()
    # Les chemins temporaires n'ont aucun interet dans la demo
    p = out / "backups.json"
    p.write_text(p.read_text(encoding="utf-8").replace(str(base), "/mnt/backups"), encoding="utf-8")
    return rc


# ------------------------------------------------------- faux certificats

def make_cert(cn, days_left, issuer_cn=None, san=None, bits=2048, issued_days=365):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    key = rsa.generate_private_key(public_exponent=65537, key_size=bits)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer_cn)]) if issuer_cn else subject
    b = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(key.public_key())
         .serial_number(x509.random_serial_number())
         .not_valid_before(NOW - timedelta(days=issued_days)).not_valid_after(NOW + timedelta(days=days_left, hours=6)))
    if san:
        b = b.add_extension(x509.SubjectAlternativeName([x509.DNSName(s) for s in san]), critical=False)
    return b.sign(key, hashes.SHA256())


def gen_certs(out: Path, tmp: Path):
    from cryptography.hazmat.primitives.serialization import Encoding
    sc = importlib.import_module("scan_certs")
    ca = sc.INTERNAL_CA_CN
    root = tmp / "certs"
    files = {
        "Web/intranet.corp.example.local.crt": make_cert("intranet.corp.example.local", 212, ca),
        "Web/www.example.com.pem": make_cert("www.example.com", 60, "Autorité publique R1"),
        "VPN/vpn.example.com.cer": make_cert("vpn.example.com", 24, "Autorité publique R1"),
        "Wifi/radius.corp.example.local.crt": make_cert("radius.corp.example.local", -12, ca),
        "Messagerie/mail.example.com.crt": make_cert("mail.example.com", 143, "Autorité publique R1"),
        "CA/ca-racine.crt": make_cert(ca, 3200, issued_days=600),
        "Imprimantes/print.corp.example.local.crt": make_cert("print.corp.example.local", 90, ca),
    }
    for rel, cert in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(cert.public_bytes(Encoding.PEM))
    services = [
        {"name": "LDAPS SRV-DC01", "host": "srv-dc01.corp.example.local", "port": 636},
        {"name": "LDAPS SRV-DC02", "host": "srv-dc02.corp.example.local", "port": 636},
        {"name": "GLPI", "host": "glpi.corp.example.local", "port": 443},
        {"name": "ITLens (SRV-ITLENS)", "host": "srv-itlens.corp.example.local", "port": 443},
        {"name": "Admin pare-feu", "host": "10.0.0.2", "port": 443, "sni": "firewall.corp.example.local"},
        {"name": "Supervision", "host": "monitor.corp.example.local", "port": 443},
    ]
    live = {
        "LDAPS SRV-DC01": make_cert("srv-dc01.corp.example.local", 301, ca, ["srv-dc01.corp.example.local"]),
        "LDAPS SRV-DC02": make_cert("srv-dc02.corp.example.local", 27, ca, ["srv-dc02.corp.example.local"]),
        "GLPI": make_cert("glpi.corp.example.local", 655, ca, ["glpi.corp.example.local"]),
        "ITLens (SRV-ITLENS)": make_cert("srv-itlens.corp.example.local", 690, ca, ["srv-itlens.corp.example.local"]),
        "Admin pare-feu": make_cert("FGT-DEMO", 1500, bits=1024),
    }
    sc.tls_handshake = lambda svc, ctx: (_ for _ in ()).throw(TimeoutError("timed out")) \
        if svc["name"] not in live else live[svc["name"]].public_bytes(Encoding.DER)
    sc.trusted_by_system = lambda svc: False
    svc_file = tmp / "services.json"
    svc_file.write_text(json.dumps(services), encoding="utf-8")
    sys.argv = ["scan_certs.py", "--root", str(root), "--out", str(out / "certs.json"),
                "--services-file", str(svc_file), "--no-mount-check"]
    sc.main()
    p = out / "certs.json"
    p.write_text(p.read_text(encoding="utf-8").replace(str(root), "/mnt/certs"), encoding="utf-8")


# --------------------------------------------------------- fausses archives PST

def gen_pst(out: Path, tmp: Path):
    root = tmp / "pst"
    leavers = [("j.exemple", 2000), ("m.fictif", 1600), ("a.demo", 1200), ("p.test", 820),
               ("c.sample", 400), ("r.modele", 1790), ("l.essai", 150), ("s.inconnu", 1880)]
    for name, days in leavers:
        d = NOW_LOCAL - timedelta(days=days)
        sparse(root / f"{name}-{d:%d-%m-%Y}.pst", rng.randint(1, 9) * 1024**3, ago(days))
    sys.argv = ["scan_pst.py", "--root", str(root), "--out", str(out / "pst_archives.json")]
    mod = importlib.import_module("scan_pst")
    mod.main()
    p = out / "pst_archives.json"
    p.write_text(p.read_text(encoding="utf-8").replace(str(root), "/mnt/pst-archives"), encoding="utf-8")


# ------------------------------------------------------------- faux serveurs

def gen_servers(out: Path):
    cs = importlib.import_module("check_servers")
    cfg = json.loads((ROOT / "config" / "servers_config.example.json").read_text(encoding="utf-8"))
    by_ip = {s["ip"]: s for s in cfg["servers"]}
    down = {"10.0.0.27"}
    closed_expected = {("10.0.0.26", 443)}
    extra_open = {("10.0.0.22", 1433), ("10.0.0.37", 3306), ("10.0.0.37", 80), ("10.0.0.39", 80),
                  ("10.0.0.10", 139), ("10.0.0.25", 139), ("10.0.0.25", 5985), ("10.0.0.35", 5985),
                  ("10.0.0.40", 5678), ("10.0.0.36", 1433), ("10.0.0.28", 8080)}

    def ping(ip):
        if ip in down:
            return {"ok": False, "rtt_ms": None, "loss_pct": 100}
        if by_ip[ip].get("group") == "Windows" and ip in ("10.0.0.22", "10.0.0.36"):
            return {"ok": False, "rtt_ms": None, "loss_pct": 100}  # pare-feu Windows
        return {"ok": True, "rtt_ms": round(rng.uniform(0.2, 1.8), 1), "loss_pct": 0}

    def tcp(ip, port, timeout=0):
        if ip in down or (ip, port) in closed_expected:
            return {"open": False, "error": "délai dépassé"}
        expected = {int(p) for p, _ in by_ip[ip].get("ports", [])}
        if port in expected or (ip, port) in extra_open:
            return {"open": True, "ms": round(rng.uniform(0.3, 3.0), 1)}
        return {"open": False, "error": "refusé"}

    def disk(path):
        total = (2 * 1024**4) if "backups" in path else 40 * 1024**3
        pct = 88 if "backups" in path else 41
        used = total * pct // 100
        return {"total": total, "used": used, "free": total - used, "used_pct": pct}

    cs.ping, cs.tcp, cs.disk = ping, tcp, disk
    cs.time.sleep = lambda s: None
    sys.argv = ["check_servers.py", "--config", str(ROOT / "config" / "servers_config.example.json"),
                "--out", str(out / "servers.json")]
    cs.main()


def gen_static(out: Path):
    shutil.copy(ROOT / "config" / "spares.example.json", out / "spares.json")
    reports = {"generated_at": NOW.isoformat(), "reports": [
        {"id": "demo1", "computer_id": 105, "computer_name": "PC-005", "computer_user": "Hugo Thomas",
         "target": "PC-005", "status": "done", "started_at": ago(0, 3).isoformat(),
         "finished_at": ago(0, 3).isoformat(),
         "open_ports": [{"port": 135, "service": "RPC"}, {"port": 445, "service": "SMB"}, {"port": 3389, "service": "RDP"}]},
        {"id": "demo2", "computer_id": 112, "computer_name": "PORT-012", "computer_user": "Lina Martinez",
         "target": "PORT-012", "status": "done", "started_at": ago(1, 5).isoformat(),
         "finished_at": ago(1, 5).isoformat(), "open_ports": []},
        {"id": "demo3", "computer_id": 131, "computer_name": "PC-031", "computer_user": None,
         "target": "PC-031", "status": "error", "started_at": ago(2).isoformat(),
         "finished_at": ago(2).isoformat(), "error": "Poste injoignable"},
    ]}
    (out / "reports.json").write_text(json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(ROOT / "demo" / "www"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="itlens-demo-") as t:
        tmp = Path(t)
        gen_data(out, tmp)
        gen_backups(out, tmp)
        gen_certs(out, tmp)
        gen_pst(out, tmp)
    gen_servers(out)
    gen_static(out)
    print(f"Données de démonstration écrites dans {out}")


if __name__ == "__main__":
    main()
