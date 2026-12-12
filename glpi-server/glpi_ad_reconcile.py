#!/usr/bin/env python3
"""
Reconciliation Active Directory -> GLPI.

Compare ce qui existe dans l'AD avec ce qui existe dans GLPI, et met a la
corbeille dans GLPI ce qui a disparu de l'AD.

  - mode "users"     : compare les logins (sAMAccountName) avec les
                       utilisateurs GLPI d'authtype LDAP.
  - mode "computers" : compare les objets ordinateur de l'AD avec les
                       Computers de GLPI. GLPI ne fait jamais ca nativement,
                       l'inventaire ne connait pas l'annuaire.

Par defaut le script ne modifie RIEN : il affiche ce qu'il ferait.
Il faut passer --apply explicitement.

Dependances (Debian) :
    apt install python3-ldap3 python3-requests
ou :
    pip install ldap3 requests

Configuration : variables d'environnement, voir la classe Config.
"""

from __future__ import annotations

import argparse
import logging
import os
import ssl
import sys
from dataclasses import dataclass, field

try:
    import requests
    from ldap3 import ALL, SUBTREE, Connection, Server, Tls
except ImportError as exc:  # pragma: no cover
    sys.exit(f"Dependance manquante : {exc}. Voir l'en-tete du script.")


log = logging.getLogger("reconcile")


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

@dataclass
class Config:
    # --- Active Directory ---
    ad_host: str = os.environ.get("AD_HOST", "")
    ad_port: int = int(os.environ.get("AD_PORT", "636"))
    ad_use_ssl: bool = os.environ.get("AD_USE_SSL", "1") == "1"
    ad_bind_dn: str = os.environ.get("AD_BIND_DN", "")
    ad_bind_password: str = os.environ.get("AD_BIND_PASSWORD", "")
    ad_base_dn: str = os.environ.get("AD_BASE_DN", "")
    ad_ca_certs: str | None = os.environ.get("AD_CA_CERTS") or None

    # Filtre AD. Par defaut : comptes utilisateurs actifs, hors comptes
    # desactives. Retirer la clause userAccountControl si tu veux que les
    # comptes desactives comptent comme "presents".
    ad_user_filter: str = os.environ.get(
        "AD_USER_FILTER",
        "(&(objectCategory=person)(objectClass=user)"
        "(!(userAccountControl:1.2.840.113556.1.4.803:=2)))",
    )
    ad_computer_filter: str = os.environ.get(
        "AD_COMPUTER_FILTER",
        "(&(objectCategory=computer)"
        "(!(userAccountControl:1.2.840.113556.1.4.803:=2)))",
    )

    # --- GLPI ---
    glpi_url: str = os.environ.get("GLPI_URL", "").rstrip("/")
    glpi_app_token: str = os.environ.get("GLPI_APP_TOKEN", "")
    glpi_user_token: str = os.environ.get("GLPI_USER_TOKEN", "")
    glpi_verify_tls: bool = os.environ.get("GLPI_VERIFY_TLS", "1") == "1"

    # ID de l'annuaire LDAP dans GLPI (glpi_authldaps.id). 0 = tous.
    glpi_authldaps_id: int = int(os.environ.get("GLPI_AUTHLDAPS_ID", "0"))

    # --- Garde-fous ---
    # Logins jamais touches, quoi qu'il arrive.
    protected_logins: set[str] = field(
        default_factory=lambda: {
            l.strip().lower()
            for l in os.environ.get(
                "PROTECTED_LOGINS", "glpi,post-only,tech,normal,glpi-system"
            ).split(",")
            if l.strip()
        }
    )
    # Refuse d'agir si la suppression depasse ce pourcentage du parc.
    # Protection contre un AD qui repond mal ou un filtre trop restrictif.
    max_delete_pct: float = float(os.environ.get("MAX_DELETE_PCT", "20"))

    def validate(self) -> None:
        missing = [
            name
            for name in (
                "ad_host", "ad_bind_dn", "ad_bind_password", "ad_base_dn",
                "glpi_url", "glpi_app_token", "glpi_user_token",
            )
            if not getattr(self, name)
        ]
        if missing:
            sys.exit("Configuration incomplete : " + ", ".join(missing))


# --------------------------------------------------------------------------
# Active Directory
# --------------------------------------------------------------------------

def ad_connect(cfg: Config) -> Connection:
    tls = None
    if cfg.ad_use_ssl:
        # Pas de LDAPS sans verification : sans CA, n'importe qui sur le
        # reseau peut se faire passer pour le DC et recuperer le mot de passe.
        if not cfg.ad_ca_certs:
            sys.exit("AD_USE_SSL=1 mais AD_CA_CERTS est vide : renseigne le chemin du certificat de la CA.")
        tls = Tls(
            validate=ssl.CERT_REQUIRED,
            ca_certs_file=cfg.ad_ca_certs,
            version=ssl.PROTOCOL_TLS_CLIENT,
        )
    else:
        log.warning("LDAP sans SSL : le mot de passe du compte de bind circule en clair.")
    server = Server(
        cfg.ad_host, port=cfg.ad_port, use_ssl=cfg.ad_use_ssl, tls=tls, get_info=ALL
    )
    conn = Connection(
        server, user=cfg.ad_bind_dn, password=cfg.ad_bind_password, auto_bind=True
    )
    log.info("Connecte a l'AD %s:%s", cfg.ad_host, cfg.ad_port)
    return conn


def ad_fetch(conn: Connection, base_dn: str, ldap_filter: str, attr: str) -> set[str]:
    """Recherche paginee. Retourne l'ensemble des valeurs de `attr`, en minuscules."""
    values: set[str] = set()
    entries = conn.extend.standard.paged_search(
        search_base=base_dn,
        search_filter=ldap_filter,
        search_scope=SUBTREE,
        attributes=[attr],
        paged_size=500,
        generator=True,
    )
    for entry in entries:
        if entry.get("type") != "searchResEntry":
            continue
        raw = entry["attributes"].get(attr)
        if isinstance(raw, list):
            raw = raw[0] if raw else None
        if raw:
            values.add(str(raw).strip().lower())
    return values


def ad_users(conn: Connection, cfg: Config) -> set[str]:
    logins = ad_fetch(conn, cfg.ad_base_dn, cfg.ad_user_filter, "sAMAccountName")
    log.info("AD : %d comptes utilisateurs", len(logins))
    return logins


def ad_computers(conn: Connection, cfg: Config) -> set[str]:
    raw = ad_fetch(conn, cfg.ad_base_dn, cfg.ad_computer_filter, "sAMAccountName")
    # sAMAccountName d'un compte machine = "NOM$"
    names = {n.rstrip("$") for n in raw}
    log.info("AD : %d objets ordinateur", len(names))
    return names


# --------------------------------------------------------------------------
# GLPI (API REST historique, /apirest.php)
# --------------------------------------------------------------------------

class Glpi:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.base = f"{cfg.glpi_url}/apirest.php"
        self.session = requests.Session()
        self.session.verify = cfg.glpi_verify_tls
        self.token: str | None = None

    def __enter__(self) -> "Glpi":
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
        log.info("Session GLPI ouverte")
        return self

    def __exit__(self, *exc) -> None:
        if self.token:
            try:
                self.session.get(f"{self.base}/killSession", headers=self._headers(),
                                 timeout=15)
            except requests.RequestException:
                pass

    def _headers(self) -> dict[str, str]:
        return {
            "App-Token": self.cfg.glpi_app_token,
            "Session-Token": self.token or "",
            "Content-Type": "application/json",
        }

    def list_items(self, itemtype: str, params: dict | None = None) -> list[dict]:
        """Recupere tous les items en suivant la pagination (reponses 206)."""
        out: list[dict] = []
        start, page = 0, 200
        while True:
            q = dict(params or {})
            q["range"] = f"{start}-{start + page - 1}"
            r = self.session.get(
                f"{self.base}/{itemtype}", headers=self._headers(), params=q, timeout=60
            )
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

    def trash(self, itemtype: str, item_id: int) -> None:
        """Mise a la corbeille (pas de purge : l'historique est conserve)."""
        r = self.session.delete(
            f"{self.base}/{itemtype}/{item_id}",
            headers=self._headers(),
            json={"input": {"id": item_id}},
            timeout=30,
        )
        if r.status_code not in (200, 204, 206):
            raise RuntimeError(f"{itemtype} {item_id} : HTTP {r.status_code} {r.text}")


# --------------------------------------------------------------------------
# Reconciliation
# --------------------------------------------------------------------------

def reconcile(
    label: str,
    glpi_items: list[tuple[int, str]],   # (id, cle de comparaison en minuscules)
    ad_keys: set[str],
    cfg: Config,
    glpi: Glpi,
    itemtype: str,
    apply: bool,
    force: bool,
) -> int:
    total = len(glpi_items)
    if total == 0:
        log.warning("%s : aucun item GLPI dans le perimetre, rien a faire", label)
        return 0
    if not ad_keys:
        sys.exit(
            f"{label} : l'AD n'a retourne aucun resultat. Arret par securite "
            "(filtre ou BaseDN probablement incorrects)."
        )

    orphans = [
        (i, key) for i, key in glpi_items
        if key not in ad_keys and key not in cfg.protected_logins
    ]
    pct = 100.0 * len(orphans) / total
    log.info(
        "%s : %d dans GLPI, %d dans l'AD, %d absents de l'AD (%.1f%%)",
        label, total, len(ad_keys), len(orphans), pct,
    )

    if not orphans:
        return 0

    for _, key in sorted(orphans, key=lambda t: t[1]):
        print(f"  - {key}")

    if pct > cfg.max_delete_pct and not force:
        sys.exit(
            f"{label} : {pct:.1f}% du parc serait mis en corbeille, au-dessus "
            f"du seuil de {cfg.max_delete_pct}%. Verifie ton filtre AD, puis "
            "relance avec --force si c'est bien voulu."
        )

    if not apply:
        log.info("%s : simulation, rien n'a ete modifie (--apply pour agir)", label)
        return 0

    done = 0
    for item_id, key in orphans:
        try:
            glpi.trash(itemtype, item_id)
            log.info("%s : %s (id %d) mis en corbeille", label, key, item_id)
            done += 1
        except Exception as exc:
            log.error("%s : echec sur %s (id %d) : %s", label, key, item_id, exc)
    return done


def run_users(cfg: Config, conn: Connection, glpi: Glpi, apply: bool, force: bool) -> int:
    ad_keys = ad_users(conn, cfg)
    params = {"is_deleted": 0}
    items = []
    for u in glpi.list_items("User", params):
        if u.get("is_deleted"):
            continue
        # authtype 3 = LDAP : on ne touche pas aux comptes internes
        if u.get("authtype") != 3:
            continue
        if cfg.glpi_authldaps_id and u.get("auths_id") != cfg.glpi_authldaps_id:
            continue
        login = str(u.get("name") or "").strip().lower()
        if login:
            items.append((int(u["id"]), login))
    return reconcile("Utilisateurs", items, ad_keys, cfg, glpi, "User", apply, force)


def run_computers(cfg: Config, conn: Connection, glpi: Glpi, apply: bool,
                  force: bool) -> int:
    ad_keys = ad_computers(conn, cfg)
    items = []
    for c in glpi.list_items("Computer"):
        if c.get("is_deleted") or c.get("is_template"):
            continue
        # GLPI peut stocker un FQDN, l'AD un nom court : on compare le nom court
        name = str(c.get("name") or "").strip().lower().split(".")[0]
        if name:
            items.append((int(c["id"]), name))
    return reconcile("Ordinateurs", items, ad_keys, cfg, glpi, "Computer", apply, force)


def main() -> None:
    p = argparse.ArgumentParser(description="Reconciliation AD -> GLPI")
    p.add_argument("mode", choices=["users", "computers", "both"])
    p.add_argument("--apply", action="store_true",
                   help="applique les changements (sinon simulation)")
    p.add_argument("--force", action="store_true",
                   help="ignore le seuil de securite max_delete_pct")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    cfg = Config()
    cfg.validate()

    if not args.apply:
        log.info("=== SIMULATION === (ajouter --apply pour modifier GLPI)")

    conn = ad_connect(cfg)
    try:
        with Glpi(cfg) as glpi:
            total = 0
            if args.mode in ("users", "both"):
                total += run_users(cfg, conn, glpi, args.apply, args.force)
            if args.mode in ("computers", "both"):
                total += run_computers(cfg, conn, glpi, args.apply, args.force)
            log.info("Termine. %d element(s) mis en corbeille.", total)
    finally:
        conn.unbind()


if __name__ == "__main__":
    main()
