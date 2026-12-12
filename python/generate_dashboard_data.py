#!/usr/bin/env python3
"""
generate_dashboard_data.py

Reutilise le meme fichier d'environnement que glpi_ad_reconcile.py
(memes variables GLPI_URL, GLPI_APP_TOKEN, GLPI_USER_TOKEN, GLPI_VERIFY_TLS).

Ce script ne modifie jamais rien dans GLPI : uniquement des lectures.

Usage :
    python3 generate_dashboard_data.py --out /var/www/itlens/data.json

Le fichier d'environnement (par defaut /opt/itlens/itlens.env,
modifiable via DASHBOARD_ENV_FILE) est charge automatiquement au demarrage :
plus besoin de faire "set -a && . fichier.env && set +a" avant d'appeler le
script. Une variable deja exportee dans l'environnement d'appel garde
priorite sur celle du fichier.

Si un fichier d'historique de reconciliation existe (voir
RECONCILE_HISTORY_FILE ci-dessous), ses dernieres lignes sont incluses.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import html
import json
import logging
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

try:
    import requests
except ImportError as exc:
    sys.exit(f"Dependance manquante : {exc}. pip install requests --break-system-packages")


def _load_env_file(path: str) -> None:
    """Charge un fichier KEY=VALUE (format .env simple, pas de citation
    shell complexe) dans os.environ, sans ecraser une variable deja
    presente dans l'environnement d'appel (celui-ci garde priorite)."""
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env_file(os.environ.get("DASHBOARD_ENV_FILE", "/opt/itlens/itlens.env"))


log = logging.getLogger("dashboard-data")

RECONCILE_HISTORY_FILE = os.environ.get(
    "RECONCILE_HISTORY_FILE", "/opt/glpi-reconcile/history.jsonl"
)

# Fichier produit par export_ad_last_logon.py sur SRV-GLPI (derniere
# connexion AD + signaux de risque par compte), transfere sur ce serveur
# par le meme mecanisme cron/rsync que le reste (voir docstring du script).
AD_RISK_FILE = os.environ.get("AD_RISK_FILE", "/opt/itlens/sync/ad_last_logon.json")

# Libelles des signaux de risque AD, dans l'ordre d'affichage souhaite
# (du plus critique au moins critique) — reutilise pour construire
# ad_risk_list et le libelle "flags" de chaque ligne.
AD_RISK_FLAG_LABELS = [
    ("privileged_dormant", "Privilégié dormant"),
    ("disabled_but_privileged", "Désactivé mais privilégié"),
    ("asrep_roastable", "AS-REP roastable"),
    ("kerberoastable", "Kerberoastable"),
    ("password_never_expires", "Mot de passe n'expire jamais"),
    ("password_old", "Mot de passe trop ancien"),
    ("password_must_change", "Changement de mot de passe exigé"),
    ("admincount_orphan", "adminCount orphelin"),
    ("privileged", "Compte privilégié"),
    ("dormant", "Dormant"),
]

# Un badge n'est PAS affiche s'il est deja entierement couvert par un badge
# plus specifique presente avant lui dans AD_RISK_FLAG_LABELS — sinon un
# compte "Privilegie dormant" afficherait EN PLUS "Compte privilegie" et
# "Dormant" separement : 3 badges pour une seule situation, et un score
# ("nombre de badges") qui compterait le meme fait trois fois. La regle
# vaut aussi pour la liste : "flags" (utilisee pour le score et l'export
# CSV) suit exactement les memes badges que ceux montres a l'ecran.
AD_RISK_FLAG_SUPPRESSED_BY = {
    "privileged": {"privileged_dormant", "disabled_but_privileged"},
    "dormant": {"privileged_dormant"},
}


# Seuls signaux retenus pour un compte AD DESACTIVE. L'export inclut les
# comptes desactives (pour que disabled_but_privileged puisse s'allumer),
# mais sans ce filtre chacun d'eux ressortirait aussi "Dormant" (il ne se
# connecte plus, par definition), "Mot de passe n'expire jamais",
# "Kerberoastable"... : la liste serait noyee sous des comptes qui ne
# peuvent pas s'authentifier (le KDC refuse tout ticket, AS comme TGS, pour
# un compte desactive). Le seul risque reel d'un compte desactive, c'est
# qu'il reste dans un groupe privilegie : une reactivation suffit a lui
# rendre tous ses droits.
AD_RISK_FLAGS_FOR_DISABLED = {"disabled_but_privileged"}


def displayed_ad_risk_flags(risk: dict) -> list[str]:
    """Liste ordonnee des cles de AD_RISK_FLAG_LABELS a la fois vraies pour
    ce compte et non supprimees par un badge plus specifique deja inclus.
    Source unique pour les badges affiches ET pour le score (= len(...)).
    Un compte desactive (enabled == False) ne garde que les signaux de
    AD_RISK_FLAGS_FOR_DISABLED ; enabled absent (ancien export) = actif."""
    disabled = risk.get("enabled") is False
    shown = []
    for key, _label in AD_RISK_FLAG_LABELS:
        if not risk.get(key):
            continue
        if disabled and key not in AD_RISK_FLAGS_FOR_DISABLED:
            continue
        if any(risk.get(parent) for parent in AD_RISK_FLAG_SUPPRESSED_BY.get(key, ())):
            continue
        shown.append(key)
    return shown


# Statuts GLPI de ticket consideres "ouverts" (non resolus/clos) :
# 1=Nouveau, 2=En cours (attribue), 3=En cours (planifie), 4=En attente.
OPEN_TICKET_STATUSES = {1, 2, 3, 4}


class Config:
    glpi_url = os.environ.get("GLPI_URL", "").rstrip("/")
    glpi_app_token = os.environ.get("GLPI_APP_TOKEN", "")
    glpi_user_token = os.environ.get("GLPI_USER_TOKEN", "")
    glpi_verify_tls = os.environ.get("GLPI_VERIFY_TLS", "1") == "1"

    def validate(self):
        missing = [n for n in ("glpi_url", "glpi_app_token", "glpi_user_token")
                   if not getattr(self, n)]
        if missing:
            sys.exit("Configuration incomplete : " + ", ".join(missing))


class Glpi:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.base = f"{cfg.glpi_url}/apirest.php"
        self.session = requests.Session()
        self.session.verify = cfg.glpi_verify_tls
        # Assez de connexions en pool pour les appels paralleles de
        # count_open_tickets_many (sinon urllib3 en rouvre sans cesse).
        adapter = requests.adapters.HTTPAdapter(pool_maxsize=max(10, TICKET_MAX_WORKERS))
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        self.token = None

    def __enter__(self):
        r = self.session.get(
            f"{self.base}/initSession",
            headers={
                "App-Token": self.cfg.glpi_app_token,
                "Authorization": f"user_token {self.cfg.glpi_user_token}",
            },
            timeout=30,
        )
        r.raise_for_status()
        self.token = r.json()["session_token"]
        return self

    def __exit__(self, *exc):
        if self.token:
            try:
                self.session.get(f"{self.base}/killSession", headers=self._headers(), timeout=15)
            except requests.RequestException:
                pass

    def _headers(self):
        return {"App-Token": self.cfg.glpi_app_token, "Session-Token": self.token or ""}

    def list_items(self, itemtype: str, params: dict | None = None) -> list[dict]:
        out, start, page = [], 0, 300
        while True:
            q = dict(params or {})
            q["range"] = f"{start}-{start + page - 1}"
            r = self.session.get(f"{self.base}/{itemtype}", headers=self._headers(),
                                  params=q, timeout=60)
            if r.status_code not in (200, 206):
                r.raise_for_status()
            batch = r.json()
            if not isinstance(batch, list) or not batch:
                break
            out.extend(batch)
            if len(batch) < page:
                break
            start += page
        return out

    def get(self, path: str) -> dict | list:
        r = self.session.get(f"{self.base}/{path}", headers=self._headers(), timeout=30)
        r.raise_for_status()
        return r.json()

    def get_optional(self, path: str) -> dict | list | None:
        """Comme get(), mais ne leve jamais : renvoie None si la ressource
        n'existe pas ou si l'appel echoue (utilise pour le comptage de
        tickets, une relation qui peut varier selon la version de GLPI)."""
        try:
            r = self.session.get(f"{self.base}/{path}", headers=self._headers(), timeout=15)
            if r.status_code != 200:
                return None
            return r.json()
        except requests.RequestException:
            return None


def parse_dt(s: str | None):
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        return None


AUTHTYPE_LABELS = {1: "Interne", 3: "LDAP"}


def user_display_name(u: dict) -> str:
    """Nom affiche pour un utilisateur GLPI brut : prenom+nom si connus,
    sinon l'identifiant de connexion."""
    fullname = " ".join(filter(None, [u.get("firstname"), u.get("realname")])).strip()
    return fullname or u.get("name") or f"(utilisateur #{u.get('id')})"


def age_bucket_label(days: int | None) -> str:
    if days is None:
        return "inconnue"
    # Seuils du dernier inventaire : vert jusqu'a 30 j, orange jusqu'a 60 j,
    # rouge au-dela.
    if days <= 30:
        return "0-30j"
    if days <= 60:
        return "30-60j"
    return ">60j"


PING_TIMEOUT_S = float(os.environ.get("DASHBOARD_PING_TIMEOUT", "1"))
PING_MAX_WORKERS = int(os.environ.get("DASHBOARD_PING_WORKERS", "30"))
# Appels GLPI simultanes pour le comptage des tickets ouverts : assez pour
# aller vite, assez peu pour ne pas charger le GLPI de production.
TICKET_MAX_WORKERS = int(os.environ.get("DASHBOARD_TICKET_WORKERS", "8"))
# Les noms de postes GLPI sont des noms courts (ex: PC-COMPTA01), qui ne se
# resolvent pas tels quels : srv-itlens doit interroger le DNS de l'AD avec
# le nom pleinement qualifie. Suffixe ajoute automatiquement si le nom ne
# contient pas deja de point.
PING_DOMAIN_SUFFIX = os.environ.get("DASHBOARD_PING_DOMAIN", "corp.example.local")


def resolve_ping_target(name: str) -> str:
    if PING_DOMAIN_SUFFIX and "." not in name:
        return f"{name}.{PING_DOMAIN_SUFFIX}"
    return name


def ping_host(host: str, timeout: float = PING_TIMEOUT_S) -> bool:
    """Un seul paquet ICMP, timeout court. False si injoignable, en echec
    de resolution DNS, ou si la commande ping elle-meme echoue/timeout —
    jamais d'exception qui ferait planter toute la generation pour un
    poste eteint ou hors reseau.

    Le timeout est impose via la commande externe `timeout` plutot que
    l'option -W de ping : cette option (unite, presence meme) varie selon
    l'implementation de ping installee (iputils, BusyBox, etc.), alors que
    `timeout` a un comportement constant partout."""
    try:
        result = subprocess.run(
            ["timeout", str(max(1, int(timeout)) + 1), "ping", "-c", "1", "--", host],  # "--" : un nom en "-..." n'est pas une option
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=timeout + 3,
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def check_online(names: list[str], max_workers: int = PING_MAX_WORKERS) -> dict[str, bool]:
    """Ping en parallele une liste de noms de postes (resolution DNS via
    l'annuaire AD — srv-itlens doit avoir une ligne reseau directe vers
    les postes, pas seulement vers GLPI/AD). Renvoie {nom: True/False}."""
    results: dict[str, bool] = {}
    if not names:
        return results
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_map = {executor.submit(ping_host, resolve_ping_target(name)): name for name in names}
        for future in concurrent.futures.as_completed(future_map):
            name = future_map[future]
            try:
                results[name] = bool(future.result())
            except Exception:
                results[name] = False
    return results


LAST_ONLINE_FILE = os.environ.get("DASHBOARD_LAST_ONLINE_FILE", "/opt/itlens/python/last_online.json")


def load_last_online(path: str) -> dict[str, str]:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_last_online(path: str, data: dict[str, str]) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load_ad_risk(path: str) -> dict[str, dict]:
    """Charge le JSON produit par export_ad_last_logon.py (cote AD Domain
    Controller / SRV-GLPI). Renvoie {} si le fichier est absent ou
    invalide — les signaux de risque AD sont alors simplement absents du
    dashboard plutot que de faire echouer toute la generation."""
    if not os.path.exists(path):
        log.info("Fichier de risque AD introuvable (%s) — onglet ignoré", path)
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        accounts = data.get("accounts")
        return accounts if isinstance(accounts, dict) else {}
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("Fichier de risque AD illisible (%s) : %s", path, exc)
        return {}


def count_open_tickets_many(glpi: Glpi, itemtype: str, item_ids: list[int]) -> dict[int, int | None]:
    """count_open_tickets pour une liste d'objets, en parallele : un appel
    API par objet reste necessaire, mais TICKET_MAX_WORKERS appels a la fois
    au lieu d'un seul, ce qui divise d'autant la duree du script (c'etait la
    partie la plus lente, plusieurs centaines d'appels sequentiels)."""
    ids = [i for i in item_ids if i]
    if not ids:
        return {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=TICKET_MAX_WORKERS) as executor:
        counts = executor.map(lambda i: count_open_tickets(glpi, itemtype, i), ids)
        return dict(zip(ids, counts))


def count_open_tickets(glpi: Glpi, itemtype: str, item_id: int) -> int | None:
    """Nombre de tickets ouverts lies a un objet GLPI (Computer ou User),
    via l'endpoint de sous-elements de l'API REST (/<itemtype>/<id>/Ticket).

    Renvoie None (affiche comme "—" cote dashboard) si l'endpoint n'est pas
    disponible sur cette instance/version de GLPI, plutot que de faire
    planter toute la generation de data.json pour ce detail secondaire."""
    tickets = glpi.get_optional(f"{itemtype}/{item_id}/Ticket")
    if not isinstance(tickets, list):
        return None
    return sum(1 for t in tickets if isinstance(t, dict) and t.get("status") in OPEN_TICKET_STATUSES)


def build_computers(glpi: Glpi, entities: dict[int, str],
                     users_by_id: dict[int, str] | None = None) -> tuple[dict, list[dict]]:
    """Retourne (agregats, liste detaillee) pour les ordinateurs.

    L'utilisateur assigne vient directement du champ 'users_id' de
    l'objet Computer renvoye par l'API REST standard (GLPI expose ce
    champ nativement sur les assets assignables — pas besoin du moteur
    de recherche ni d'appel API supplementaire)."""
    raw = glpi.list_items("Computer", {"is_deleted": 0})
    now = datetime.now()
    users_by_id = users_by_id or {}

    buckets = Counter()
    rows = []
    pingable_by_id: dict[int, str] = {}
    for c in raw:
        if c.get("is_template"):
            continue
        last = parse_dt(c.get("date_mod"))
        days = (now - last).days if last else None
        bucket = age_bucket_label(days)
        buckets[bucket] += 1

        eid = c.get("entities_id")
        cid = c.get("id")
        uid = c.get("users_id") or None  # 0 ou absent = pas d'utilisateur assigne
        raw_name = c.get("name")
        rows.append({
            "id": cid,
            "name": raw_name or f"(sans nom #{cid})",
            "entity": entities.get(eid, "Entite inconnue") if eid is not None else "Non affecte",
            "serial": c.get("serial") or None,
            "last_update": c.get("date_mod"),
            "days_since_update": days,
            "age_bucket": bucket,
            "assigned_user": users_by_id.get(uid) if uid else None,
            "assigned_user_id": uid,
            "open_tickets": None,  # rempli ci-dessous, en parallele
            "online": None,  # None = pas de nom exploitable pour un ping (rempli ci-dessous)
            "last_online_at": None,
        })
        if raw_name:
            pingable_by_id[cid] = raw_name

    tickets_by_id = count_open_tickets_many(glpi, "Computer", [r["id"] for r in rows])
    for r in rows:
        r["open_tickets"] = tickets_by_id.get(r["id"])

    # Ping reseau en parallele, une seule fois pour tous les postes nommes
    # (plutot qu'un ping sequentiel par poste, qui serait beaucoup trop
    # lent sur un parc de plusieurs centaines de machines).
    online_status = check_online(list(pingable_by_id.values()))

    # "Dernier ping reussi" persiste entre les passages : si un poste ne
    # repond pas cette fois-ci, on garde la date du dernier succes connu
    # plutot que de la perdre (utile pour voir depuis quand un poste est
    # injoignable, pas juste qu'il l'est "maintenant").
    now_iso = datetime.now(timezone.utc).isoformat()
    last_online = load_last_online(LAST_ONLINE_FILE)
    for name, is_up in online_status.items():
        if is_up:
            last_online[name] = now_iso
    save_last_online(LAST_ONLINE_FILE, last_online)

    for r in rows:
        name = pingable_by_id.get(r["id"])
        if name is not None:
            r["online"] = online_status.get(name, False)
            r["last_online_at"] = last_online.get(name)

    rows.sort(key=lambda r: (r["days_since_update"] is None, -(r["days_since_update"] or 0)))

    aggregates = {
        "total": len(rows),
        "age_buckets": {
            "moins_30j": buckets["0-30j"],
            "30_60j": buckets["30-60j"],
            "plus_60j": buckets[">60j"],
            "inconnue": buckets["inconnue"],
        },
        "sans_utilisateur": sum(1 for r in rows if not r["assigned_user"]),
        "online": sum(1 for r in rows if r["online"] is True),
        "offline": sum(1 for r in rows if r["online"] is False),
    }
    return aggregates, rows


def _names_by_id(glpi: Glpi, itemtype: str) -> dict[int, str]:
    """{id: nom} d'un intitule GLPI (fabricant, modele...). {} si l'API
    refuse la lecture : la colonne correspondante s'affiche alors "—"."""
    try:
        return {int(i["id"]): html.unescape(str(i.get("name") or ""))
                for i in glpi.list_items(itemtype) if i.get("id")}
    except Exception as exc:  # droit manquant, reponse inattendue...
        log.warning("Lecture de %s impossible (%s)", itemtype, exc)
        return {}


def _by_phone(glpi: Glpi, itemtype: str) -> list[dict]:
    """Lignes d'une table liee (Infocom, Item_OperatingSystem) qui
    concernent un telephone. [] si l'API refuse la lecture."""
    try:
        return [i for i in glpi.list_items(itemtype) if i.get("itemtype") == "Phone"]
    except Exception as exc:  # droit manquant, reponse inattendue...
        log.warning("Telephones : lecture de %s impossible (%s)", itemtype, exc)
        return []


def build_phones(glpi: Glpi, users_by_id: dict[int, str]) -> tuple[dict, list[dict]]:
    """Retourne (agregats, liste detaillee) pour les telephones (objets
    Phone de GLPI, importes par glpi_import_phones.py ou saisis a la main).

    Numero = champ "Usager numero" (contact_num), forfait = commentaire,
    utilisateur = compte GLPI assigne, ou a defaut le champ "Usager"
    (contact) quand le nom n'a pas ete rapproche d'un compte."""
    raw = glpi.list_items("Phone", {"is_deleted": 0})
    models = _names_by_id(glpi, "PhoneModel")
    manufacturers = _names_by_id(glpi, "Manufacturer")
    states = _names_by_id(glpi, "State")
    oses = _names_by_id(glpi, "OperatingSystem")

    os_by_phone: dict[int, str] = {}
    for link in _by_phone(glpi, "Item_OperatingSystem"):
        name = oses.get(int(link.get("operatingsystems_id") or 0))
        if name:
            os_by_phone.setdefault(int(link["items_id"]), name)
    buy_by_phone = {int(i["items_id"]): i.get("buy_date")
                    for i in _by_phone(glpi, "Infocom") if i.get("buy_date")}

    today = datetime.now().date()
    rows = []
    for p in raw:
        if p.get("is_template"):
            continue
        pid = int(p["id"])
        uid = p.get("users_id") or None
        contact = html.unescape(str(p.get("contact") or "")).strip()
        comment = html.unescape(str(p.get("comment") or "")).strip()
        buy = buy_by_phone.get(pid)
        age_months = None
        if buy:
            try:
                d = datetime.strptime(buy[:10], "%Y-%m-%d").date()
                age_months = (today.year - d.year) * 12 + today.month - d.month
            except ValueError:
                buy = None
        model = models.get(int(p.get("phonemodels_id") or 0))
        rows.append({
            "id": pid,
            "name": html.unescape(str(p.get("name") or "")) or model or f"(sans nom #{pid})",
            "model": model,
            "manufacturer": manufacturers.get(int(p.get("manufacturers_id") or 0)),
            "user": users_by_id.get(uid) if uid else (contact or None),
            "user_in_glpi": bool(uid),
            "number": str(p.get("contact_num") or "").strip() or None,
            "plan": comment.splitlines()[0] if comment else None,
            "os": os_by_phone.get(pid),
            "state": states.get(int(p.get("states_id") or 0)),
            "buy_date": buy[:10] if buy else None,
            "age_months": age_months,
        })

    rows.sort(key=lambda r: ((r["user"] or "~").lower(), (r["name"] or "").lower()))
    aggregates = {
        "total": len(rows),
        "by_state": dict(Counter(r["state"] or "Sans statut" for r in rows).most_common()),
        "by_plan": dict(Counter(r["plan"] for r in rows if r["plan"]).most_common()),
        "without_user": sum(1 for r in rows if not r["user"]),
        "with_number": sum(1 for r in rows if r["number"]),
    }
    return aggregates, rows


def parse_price(text: str) -> float | None:
    """Premier montant d'un commentaire de licence : "136,08 €/an" -> 136.08,
    "1 033,20 €/an" -> 1033.2. None si aucun montant."""
    m = re.search(r"(\d[\d\s\u00a0\u202f]*(?:[.,]\d{1,2})?)\s*(?:€|eur)", text or "", re.I)
    if not m:
        return None
    try:
        return round(float(re.sub(r"[\s\u00a0\u202f]", "", m.group(1)).replace(",", ".")), 2)
    except ValueError:
        return None


# Fournisseur par defaut, selon l'editeur, quand il n'est renseigne ni dans
# l'onglet Gestion de la licence (Infocom) ni dans son commentaire
# ("Revendeur : X" ou "Fournisseur : X").
# Format de LICENSE_RESELLERS : "editeur=fournisseur;editeur=fournisseur",
# ex. LICENSE_RESELLERS="microsoft=Revendeur A;adobe=Revendeur A".
RESELLERS_BY_MANUFACTURER = {
    k.strip().lower(): v.strip()
    for k, _, v in (pair.partition("=") for pair in os.environ.get("LICENSE_RESELLERS", "").split(";"))
    if k.strip() and v.strip()
}


def license_reseller(manufacturer: str | None, comment: str,
                     supplier: str | None = None) -> str | None:
    if supplier:
        return supplier
    m = re.search(r"^\s*(?:revendeur|fournisseur)\s*:\s*(.+?)\s*$", comment or "", re.I | re.M)
    if m:
        return m.group(1)
    return RESELLERS_BY_MANUFACTURER.get((manufacturer or "").strip().lower())


def build_licenses(glpi: Glpi) -> tuple[dict, list[dict]]:
    """Retourne (agregats, liste detaillee) pour les licences logicielles
    (objets SoftwareLicense de GLPI, importees par glpi_import_licences.py
    ou saisies a la main).

    Prix, tout depuis GLPI :
      - champ "Valeur" de l'onglet Gestion (Infocom.value) = total annuel,
        prix unitaire = valeur / nombre ;
      - a defaut, montant du commentaire ("136,08 €/an") = prix unitaire,
        total = prix unitaire x nombre."""
    raw = glpi.list_items("SoftwareLicense", {"is_deleted": 0})
    manufacturers = _names_by_id(glpi, "Manufacturer")
    softwares = _names_by_id(glpi, "Software")
    # Fournisseur saisi dans l'onglet Gestion de la licence ; {} si le compte
    # API n'a pas le droit de lire les infos financieres ou les fournisseurs.
    suppliers = _names_by_id(glpi, "Supplier")
    supplier_by_license: dict[int, str] = {}
    value_by_license: dict[int, float] = {}
    try:
        for inf in glpi.list_items("Infocom", {"searchText[itemtype]": "SoftwareLicense"}):
            if inf.get("itemtype") != "SoftwareLicense":
                continue
            item = int(inf["items_id"])
            name = suppliers.get(int(inf.get("suppliers_id") or 0))
            if name:
                supplier_by_license[item] = name
            try:
                value = float(inf.get("value") or 0)
            except (TypeError, ValueError):
                value = 0
            if value > 0:
                value_by_license[item] = round(value, 2)
    except Exception as exc:
        log.warning("Licences : lecture de Infocom impossible (%s)", exc)

    today = datetime.now().date()
    rows = []
    for lic in raw:
        if lic.get("is_template"):
            continue
        lid = int(lic["id"])
        comment = html.unescape(str(lic.get("comment") or "")).strip()
        number = int(lic.get("number") or 0)
        name = html.unescape(str(lic.get("name") or ""))
        total = value_by_license.get(lid)
        if total is not None and number > 0:
            unit = round(total / number, 2)
        else:
            unit = parse_price(comment)
            total = round(unit * number, 2) if unit is not None and number > 0 else None
        expire = str(lic.get("expire") or "")[:10] or None
        days_left = None
        if expire:
            try:
                days_left = (datetime.strptime(expire, "%Y-%m-%d").date() - today).days
            except ValueError:
                expire = None
        software = softwares.get(int(lic.get("softwares_id") or 0))
        manufacturer = manufacturers.get(int(lic.get("manufacturers_id") or 0))
        rows.append({
            "id": lid,
            "name": name or software or f"(sans nom #{lid})",
            "software": software,
            "manufacturer": manufacturer,
            "reseller": license_reseller(manufacturer, comment, supplier_by_license.get(lid)),
            # -1 = illimite dans GLPI
            "number": number if number >= 0 else None,
            "unit_price": unit,
            "total_price": total,
            "expire": expire,
            "days_left": days_left,
            "comment": comment or None,
        })

    rows.sort(key=lambda r: (-(r["total_price"] or 0), (r["name"] or "").lower()))
    aggregates = {
        "total": len(rows),
        "seats": sum(r["number"] or 0 for r in rows),
        "annual_cost": round(sum(r["total_price"] or 0 for r in rows), 2),
        "by_manufacturer": dict(Counter(r["manufacturer"] or "Sans éditeur" for r in rows).most_common()),
        "without_price": sum(1 for r in rows if r["unit_price"] is None),
    }
    return aggregates, rows


def build_service_breakdown(computers_list: list[dict]) -> list[dict]:
    """Repartition des ordinateurs par entite GLPI, a partir de la liste
    deja recuperee (aucun appel API supplementaire). Conserve pour un usage
    futur eventuel — n'est plus affiche sur la vue d'ensemble du dashboard."""
    counts = Counter(c["entity"] for c in computers_list)
    return [{"service": name, "count": count} for name, count in counts.most_common()]


def build_users(glpi: Glpi, raw: list[dict], entities: dict[int, str],
                 computers_by_user: dict[int, list[str]] | None = None,
                 ad_risk: dict[str, dict] | None = None) -> tuple[dict, list[dict]]:
    """Retourne (agregats, liste detaillee) pour les utilisateurs a partir
    d'une liste deja recuperee (voir main : un seul appel a /User, reutilise
    a la fois pour construire users_by_id et cette liste finale).

    computers_by_user (id utilisateur -> liste de noms de postes) est
    construit a partir de computers_list, deja recuperee ailleurs : aucun
    appel API supplementaire n'est necessaire pour savoir quel poste est
    attribue a quel utilisateur, c'est le miroir exact de assigned_user.

    ad_risk (login en minuscules -> signaux, voir load_ad_risk) est fusionne
    ici par identifiant de connexion : c'est la seule cle commune fiable
    entre un compte GLPI synchronise depuis LDAP et l'export AD brut."""
    computers_by_user = computers_by_user or {}
    ad_risk = ad_risk or {}

    # Comptes internes GLPI (glpi, post-only, normal, tech...) : authtype=1,
    # pas de compte AD derriere. On ne garde que les vrais comptes
    # synchronises depuis l'annuaire (authtype=3) dans le dashboard.
    ldap_raw = [u for u in raw if u.get("authtype") == 3]

    rows = []
    for u in ldap_raw:
        eid = u.get("entities_id")
        uid = u.get("id")
        login = u.get("name")
        fullname = " ".join(filter(None, [u.get("firstname"), u.get("realname")])).strip()
        risk = ad_risk.get((login or "").lower())

        rows.append({
            "id": uid,
            "login": login,
            "fullname": fullname or None,
            "entity": entities.get(eid, "Entite inconnue") if eid is not None else None,
            "authtype": AUTHTYPE_LABELS.get(u.get("authtype"), str(u.get("authtype"))),
            "phone": u.get("phone") or None,
            "mobile": u.get("mobile") or None,
            "last_sync": u.get("date_sync"),
            "is_active": bool(u.get("is_active", 1)),
            "computers": computers_by_user.get(uid, []),
            "open_tickets": None,  # rempli ci-dessous, en parallele
            "ad_risk": risk,  # None si pas de correspondance dans l'export AD
        })

    tickets_by_id = count_open_tickets_many(glpi, "User", [r["id"] for r in rows])
    for r in rows:
        r["open_tickets"] = tickets_by_id.get(r["id"])

    rows.sort(key=lambda r: (r["login"] or "").lower())

    aggregates = {"total_ldap": len(ldap_raw), "total": len(ldap_raw)}
    return aggregates, rows


def build_ad_risk(users_list: list[dict], ad_risk_raw: dict[str, dict],
                   ad_risk_generated_at: str | None,
                   dormant_days: int | None,
                   pwd_max_age_days: int | None = None) -> tuple[dict, list[dict]]:
    """Retourne (agregats, liste triee) des comptes AD presentant au moins
    un signal de risque — PAS seulement ceux qui ont une fiche GLPI.

    C'est volontaire : un compte de service, un admin integre ou tout
    compte AD jamais provisionne dans GLPI n'apparaitrait jamais dans
    users_list (qui ne contient que les comptes GLPI synchronises depuis
    LDAP), alors que ce sont typiquement les comptes les plus a risque —
    justement parce que personne ne les surveille via GLPI. On part donc
    de ad_risk_raw (TOUS les comptes exportes par export_ad_last_logon.py)
    et on rattache une fiche GLPI quand elle existe, sans jamais exclure
    un compte au seul motif qu'il n'en a pas."""
    ad_risk_raw = ad_risk_raw or {}
    glpi_by_login = {(u.get("login") or "").lower(): u for u in users_list if u.get("login")}

    risky_rows = []
    counts = Counter()
    matched_accounts = 0
    disabled_accounts = 0

    for login, risk in ad_risk_raw.items():
        if risk.get("enabled") is False:
            disabled_accounts += 1
        glpi_user = glpi_by_login.get(login)
        if glpi_user:
            matched_accounts += 1

        # Le score EST le nombre de badges affiches, calcule ici (voir
        # displayed_ad_risk_flags) — pas une pondweration separee qui
        # pourrait un jour ne plus correspondre a ce que la personne compte
        # a l'oeil dans la colonne Signaux.
        flags = displayed_ad_risk_flags(risk)
        if not flags:
            continue

        for f in flags:
            counts[f] += 1

        flag_label_by_key = dict(AD_RISK_FLAG_LABELS)
        risky_rows.append({
            "id": glpi_user["id"] if glpi_user else None,
            "login": glpi_user["login"] if glpi_user else login,
            "fullname": glpi_user["fullname"] if glpi_user else None,
            "entity": glpi_user["entity"] if glpi_user else None,
            "is_active_glpi": glpi_user["is_active"] if glpi_user else None,
            "in_glpi": glpi_user is not None,
            "ad_enabled": risk.get("enabled"),
            "last_logon": risk.get("last_logon"),
            "pwd_last_set": risk.get("pwd_last_set"),
            "pwd_state": risk.get("pwd_state"),
            "privileged_groups": risk.get("privileged_groups") or [],
            "ou": risk.get("ou"),
            "ou_path": risk.get("ou_path"),
            "spn_count": risk.get("spn_count", 0),
            "risk_score": len(flags),
            "flags": flags,
            "flag_labels": [flag_label_by_key[key] for key in flags],
        })

    risky_rows.sort(key=lambda r: (-r["risk_score"], (r["login"] or "").lower()))

    aggregates = {
        "generated_at": ad_risk_generated_at,
        "dormant_days": dormant_days,
        "pwd_max_age_days": pwd_max_age_days,
        # L'export inclut maintenant les comptes desactives : total_ad_accounts
        # garde son sens d'avant (comptes actifs) pour ne pas faire bondir le
        # chiffre affiche, et les desactives sont comptes a part.
        "total_ad_accounts": len(ad_risk_raw) - disabled_accounts,
        "disabled_ad_accounts": disabled_accounts,
        "matched_accounts": matched_accounts,
        "risky_accounts": len(risky_rows),
        "counts": dict(counts),
    }
    return aggregates, risky_rows


def read_history(path: str, limit: int = 7) -> list[dict]:
    if not os.path.exists(path):
        return []
    lines = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                lines.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return lines[-limit:][::-1]


TREND_FILE = os.environ.get("DASHBOARD_TREND_FILE", "/opt/itlens/trend.jsonl")


def update_trend(path: str, computers_total: int, computers_active: int,
                  users_total: int, gaps: int, limit_days: int = 60) -> list[dict]:
    """Ajoute (ou remplace) le point du jour dans le fichier de tendance,
    et retourne les `limit_days` derniers points, un par jour.

    Un seul point par jour est conserve : si le script tourne plusieurs
    fois dans la journee (cron horaire), seul le dernier passage du jour
    est garde pour cette date.
    """
    today = datetime.now().strftime("%Y-%m-%d")
    points: dict[str, dict] = {}

    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    p = json.loads(line)
                    points[p["date"]] = p
                except (json.JSONDecodeError, KeyError):
                    continue

    points[today] = {
        "date": today,
        "computers_total": computers_total,
        "computers_active": computers_active,
        "users_total": users_total,
        "gaps": gaps,
    }

    ordered_dates = sorted(points.keys())[-limit_days:]
    trimmed = [points[d] for d in ordered_dates]

    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for p in trimmed:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    os.replace(tmp, path)

    return trimmed


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="data.json", help="chemin du fichier JSON de sortie")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                         format="%(asctime)s %(levelname)-7s %(message)s")

    cfg = Config()
    cfg.validate()

    with Glpi(cfg) as glpi:
        entities = {e["id"]: e["name"] for e in glpi.list_items("Entity")}

        # Un seul appel a /User, reutilise pour les deux besoins : resoudre
        # les users_id des ordinateurs, puis construire la liste finale des
        # utilisateurs avec leurs postes attribues.
        raw_users = glpi.list_items("User", {"is_deleted": 0})
        users_by_id = {u["id"]: user_display_name(u) for u in raw_users if u.get("id")}

        computers_agg, computers_list = build_computers(glpi, entities, users_by_id)
        services = build_service_breakdown(computers_list)

        computers_by_user = defaultdict(list)
        for c in computers_list:
            if c["assigned_user_id"]:
                computers_by_user[c["assigned_user_id"]].append(c["name"])

        ad_risk_raw = load_ad_risk(AD_RISK_FILE)
        users_agg, users_list = build_users(glpi, raw_users, entities, computers_by_user, ad_risk_raw)

        # Telephones : un echec (droit "Telephones" absent du compte API,
        # par exemple) ne doit jamais empecher l'ecriture de data.json.
        try:
            # "NOM Prenom", comme dans la liste des telephones (tri par nom).
            phone_users = {u["id"]: " ".join(filter(None, [u.get("realname"), u.get("firstname")])).strip()
                           or user_display_name(u) for u in raw_users if u.get("id")}
            phones_agg, phones_list = build_phones(glpi, phone_users)
        except Exception as exc:
            log.warning("Telephones ignores : %s", exc)
            phones_agg, phones_list = {"error": str(exc)}, []

        # Licences : meme principe, un droit manquant n'arrete rien.
        try:
            licenses_agg, licenses_list = build_licenses(glpi)
        except Exception as exc:
            log.warning("Licences ignorees : %s", exc)
            licenses_agg, licenses_list = {"error": str(exc)}, []

    history = read_history(RECONCILE_HISTORY_FILE)

    ad_risk_generated_at = None
    ad_risk_dormant_days = None
    ad_risk_pwd_max_age_days = None
    if os.path.exists(AD_RISK_FILE):
        try:
            with open(AD_RISK_FILE, "r", encoding="utf-8") as f:
                _ad_meta = json.load(f)
            ad_risk_generated_at = _ad_meta.get("generated_at")
            ad_risk_dormant_days = _ad_meta.get("dormant_days")
            ad_risk_pwd_max_age_days = _ad_meta.get("pwd_max_age_days")
        except (OSError, json.JSONDecodeError):
            pass
    ad_risk_agg, ad_risk_list = build_ad_risk(users_list, ad_risk_raw, ad_risk_generated_at, ad_risk_dormant_days,
                                               ad_risk_pwd_max_age_days)

    # Le nombre d'ecarts du dernier passage (users + computers confondus),
    # utilise a la fois pour la tendance et pour l'affichage.
    latest_by_mode = {}
    for h in history:
        latest_by_mode.setdefault(h.get("mode"), h)
    gaps_count = sum(h.get("orphans_count", len(h.get("items", []))) for h in latest_by_mode.values())

    trend = update_trend(
        TREND_FILE,
        computers_total=computers_agg["total"],
        computers_active=computers_agg["age_buckets"]["moins_30j"],
        users_total=users_agg["total_ldap"],
        gaps=gaps_count,
    )

    data = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "glpi_url": cfg.glpi_url,
        "computers": computers_agg,
        "computers_list": computers_list,
        "services": services,
        "users": users_agg,
        "users_list": users_list,
        "ad_risk": ad_risk_agg,
        "ad_risk_list": ad_risk_list,
        "phones": phones_agg,
        "phones_list": phones_list,
        "licenses": licenses_agg,
        "licenses_list": licenses_list,
        "reconcile_history": history,
        "trend": trend,
    }

    tmp = args.out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, args.out)
    log.info("Ecrit : %s", args.out)


if __name__ == "__main__":
    main()
