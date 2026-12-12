#!/usr/bin/env python3
"""
export_ad_last_logon.py

A placer sur SRV-GLPI (a cote de glpi_ad_reconcile.py). Exporte, pour
chaque compte utilisateur AD, la derniere connexion (lastLogonTimestamp)
ET un ensemble de signaux de risque (comptes privilegies, mots de passe
qui n'expirent jamais, comptes kerberoastables/AS-REP roastables, etc.),
vers un fichier JSON transfere ensuite vers srv-itlens (cron + rsync/scp)
pour que generate_dashboard_data.py les fusionne avec les comptes GLPI.

lastLogonTimestamp est un attribut REPLIQUE entre controleurs de domaine
(contrairement a lastLogon, propre a chaque DC) mais volontairement
approximatif — l'AD ne le met a jour que toutes les ~9-14 jours par defaut
pour limiter le trafic de replication. Suffisant pour reperer un compte
dormant depuis des mois, pas pour une precision a la journee pres.

Signaux de risque calcules par compte (voir build_risk_flags) :
  - privileged            : adminCount=1 OU membre direct d'un groupe de
                             AD_PRIVILEGED_GROUPS (Domain Admins, etc.)
  - dormant                : pas de connexion depuis AD_DORMANT_DAYS jours
                              (ou jamais connecte)
  - privileged_dormant     : les deux a la fois — le cas le plus critique
  - disabled_but_privileged: compte desactive mais toujours membre d'un
                              groupe privilegie (devrait en etre retire)
  - password_never_expires : bit DONT_EXPIRE_PASSWORD de userAccountControl
  - password_must_change   : pwdLastSet == 0, c'est-a-dire la case
                              « L'utilisateur doit changer le mot de passe a
                              la prochaine ouverture de session » cochee (AD
                              remet pwdLastSet a 0 dans ce cas, meme juste
                              apres une reinitialisation par un admin)
  - password_old           : mot de passe change il y a plus de
                              AD_PWD_MAX_AGE_DAYS jours (365 par defaut)
  pwdLastSet ABSENT de la reponse LDAP (compte de bind sans droit de
  lecture sur l'objet) = inconnu : aucun signal mot de passe, jamais
  « jamais change ».
  - kerberoastable         : au moins un servicePrincipalName (SPN) present
  - asrep_roastable        : bit DONT_REQUIRE_PREAUTH de userAccountControl
  - admincount_orphan      : adminCount=1 mais plus membre d'aucun groupe
                              de AD_PRIVILEGED_GROUPS (reliquat SDProp —
                              signe qu'un compte a ete admin par le passe)

adminCount=1 est pose par le processus SDProp d'AD des qu'un compte est
(ou a ete) membre d'un groupe protege, y compris via imbrication de
groupes — c'est un filet plus large que le memberOf direct verifie ici
(qui ne resout pas les groupes imbriques).

Reutilise les memes variables d'environnement que glpi_ad_reconcile.py :
AD_HOST, AD_PORT, AD_USE_SSL, AD_BIND_DN, AD_BIND_PASSWORD, AD_BASE_DN,
AD_CA_CERTS (obligatoire en LDAPS : certificat de la CA qui a signe celui
du DC ; le certificat est verifie, nom d'hote compris).
Nouvelles variables optionnelles :
AD_PRIVILEGED_GROUPS (CN separes par des virgules), AD_DORMANT_DAYS,
AD_PWD_MAX_AGE_DAYS, AD_EXPORT_USER_FILTER.

AD_USER_FILTER (celui de glpi_ad_reconcile.py) n'est volontairement PAS
utilise ici : il exclut les comptes desactives, ce qui empechait le signal
disabled_but_privileged de jamais etre vrai. Ce script a son propre filtre,
AD_EXPORT_USER_FILTER, qui par defaut inclut les comptes desactives. Le
champ "enabled" de chaque compte permet ensuite a generate_dashboard_data.py
de ne retenir, pour un compte desactive, que les signaux qui ont un sens.

Usage :
    set -a && . ./ad-export.env && set +a
    python3 export_ad_last_logon.py
"""

from __future__ import annotations

import json
import logging
import os
import ssl
import sys
from datetime import datetime, timezone, timedelta

try:
    from ldap3 import Server, Connection, SUBTREE, Tls
except ImportError as exc:
    sys.exit(f"Dependance manquante : {exc}. pip install ldap3 --break-system-packages")

log = logging.getLogger("ad-last-logon")

# Epoque Windows FILETIME : 1601-01-01, unite = intervalles de 100ns.
FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)

# Bits userAccountControl utiles ici (voir MS-ADTS 2.2.16) — pas la liste
# complete, seulement ceux qui alimentent un signal de risque.
UAC_ACCOUNTDISABLE = 0x0002
UAC_DONT_EXPIRE_PASSWORD = 0x10000
UAC_DONT_REQUIRE_PREAUTH = 0x400000

DEFAULT_PRIVILEGED_GROUPS = [
    "Domain Admins", "Enterprise Admins", "Schema Admins", "Administrators",
    "Group Policy Creator Owners", "Account Operators", "Backup Operators",
    "Server Operators", "Print Operators",
]


def filetime_to_dt(raw_value) -> datetime | None:
    try:
        v = int(raw_value)
    except (TypeError, ValueError):
        return None
    if v <= 0:
        return None  # 0 (ou absent) = jamais connecte / jamais defini d'apres l'AD
    return FILETIME_EPOCH + timedelta(microseconds=v / 10)


def first(attrs: dict, key: str):
    v = attrs.get(key)
    if isinstance(v, list):
        return v[0] if v else None
    return v


def as_list(attrs: dict, key: str) -> list:
    v = attrs.get(key)
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def dn_matches_group(dn: str, group_cns: set[str]) -> bool:
    """Vrai si le premier RDN du DN est CN=<un des groupes>. Comparaison
    insensible a la casse, comme AD lui-meme."""
    if not dn or not dn.upper().startswith("CN="):
        return False
    cn = dn.split(",", 1)[0][3:]
    return cn.strip().lower() in group_cns


def extract_ou(dn: str) -> tuple[str | None, str | None]:
    """A partir du distinguishedName du compte, renvoie (ou_immediate,
    ou_path) : l'OU qui contient directement le compte, et le chemin
    complet des OU parentes (de la racine vers la feuille, separe par
    " > "). (None, None) si le compte n'est dans aucune OU (cas rare :
    conteneur par defaut CN=Users, qui n'est pas une vraie OU)."""
    if not dn:
        return None, None
    # Le premier composant est le RDN du compte lui-meme (CN=...) : on
    # l'ignore, seuls les composants OU= qui suivent nous interessent.
    parts = dn.split(",")[1:]
    ou_parts = [p.split("=", 1)[1] for p in parts if p.strip().upper().startswith("OU=")]
    if not ou_parts:
        return None, None
    return ou_parts[0], " > ".join(reversed(ou_parts))


def build_risk_flags(*, uac: int, admin_count: bool, member_of: list[str],
                      privileged_groups: set[str], spn_count: int,
                      pwd_last_set: datetime | None, pwd_state: str,
                      last_logon: datetime | None,
                      dormant_days: int, pwd_max_age_days: int) -> dict:
    now = datetime.now(timezone.utc)

    enabled = not bool(uac & UAC_ACCOUNTDISABLE)
    in_privileged_group = any(dn_matches_group(dn, privileged_groups) for dn in member_of)

    # IMPORTANT : "privileged" ne se base QUE sur l'appartenance directe
    # confirmee (in_privileged_group), jamais sur admin_count seul. Les deux
    # etaient melanges avant (privileged = admin_count OU in_privileged_group),
    # ce qui faisait declencher "Compte privilegie" ET "adminCount orphelin"
    # EN MEME TEMPS pour un compte avec juste adminCount=1 sans groupe direct
    # — deux badges qui se contredisent (l'un dit "il l'est", l'autre "il ne
    # l'est plus"), en comptant deux fois le meme fait dans le score. Avec
    # cette separation, "privileged" = confirme, "admincount_orphan" = signal
    # distinct et mutuellement exclusif (voir plus bas).
    privileged = in_privileged_group

    dormant = last_logon is None or (now - last_logon).days >= dormant_days
    admincount_orphan = admin_count and not in_privileged_group

    # Pas de score calcule ici : le score final est "nombre de badges
    # affiches", et la liste des badges affiches (qui supprime les doublons
    # comme "Compte privilegie" + "Dormant" quand "Privilegie dormant" est
    # deja vrai) est decidee cote generate_dashboard_data.py, au meme endroit
    # que l'affichage lui-meme — un seul endroit qui decide, impossible que
    # le score et les badges divergent. Ce script ne renvoie que les faits
    # bruts (les booleens ci-dessous), jamais un score deja calcule.
    return {
        "enabled": enabled,
        "privileged": privileged,
        "dormant": dormant,
        "privileged_dormant": privileged and dormant,
        "disabled_but_privileged": (not enabled) and privileged,
        "password_never_expires": bool(uac & UAC_DONT_EXPIRE_PASSWORD),
        # Avant : password_never_changed = (pwd_last_set is None), qui
        # melangeait trois cas : pwdLastSet = 0 (changement exige a la
        # prochaine connexion, souvent juste apres une reinitialisation par
        # un admin), pwdLastSet absent (pas lisible par le compte de bind)
        # et "jamais change". D'ou des comptes marques "jamais change" alors
        # que leur mot de passe avait ete change recemment.
        "password_must_change": pwd_state == "must_change",
        "password_old": pwd_last_set is not None and (now - pwd_last_set).days >= pwd_max_age_days,
        "kerberoastable": spn_count > 0,
        "asrep_roastable": bool(uac & UAC_DONT_REQUIRE_PREAUTH),
        "admincount_orphan": admincount_orphan,
    }


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s")

    required = ["AD_HOST", "AD_BIND_DN", "AD_BIND_PASSWORD", "AD_BASE_DN"]
    missing = [n for n in required if not os.environ.get(n)]
    if missing:
        sys.exit("Configuration incomplete : " + ", ".join(missing))

    host = os.environ["AD_HOST"]
    port = int(os.environ.get("AD_PORT", "636"))
    use_ssl = os.environ.get("AD_USE_SSL", "1") == "1"
    bind_dn = os.environ["AD_BIND_DN"]
    bind_password = os.environ["AD_BIND_PASSWORD"]
    base_dn = os.environ["AD_BASE_DN"]
    # Surtout pas AD_USER_FILTER : voir docstring (comptes desactives requis).
    user_filter = os.environ.get("AD_EXPORT_USER_FILTER", "(&(objectClass=user)(objectCategory=person))")
    out_path = os.environ.get("AD_LAST_LOGON_OUT", "/opt/itlens/sync/ad_last_logon.json")
    dormant_days = int(os.environ.get("AD_DORMANT_DAYS", "90"))
    pwd_max_age_days = int(os.environ.get("AD_PWD_MAX_AGE_DAYS", "365"))
    privileged_groups = {
        g.strip().lower()
        for g in os.environ.get("AD_PRIVILEGED_GROUPS", ",".join(DEFAULT_PRIVILEGED_GROUPS)).split(",")
        if g.strip()
    }

    tls = None
    if use_ssl:
        ca_certs = os.environ.get("AD_CA_CERTS")
        if not ca_certs:
            sys.exit("AD_USE_SSL=1 mais AD_CA_CERTS est vide : renseigne le chemin du certificat de la CA.")
        tls = Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=ca_certs, version=ssl.PROTOCOL_TLS_CLIENT)
    else:
        log.warning("LDAP sans SSL : le mot de passe du compte de bind circule en clair.")
    server = Server(host, port=port, use_ssl=use_ssl, tls=tls, get_info=None)
    conn = Connection(server, user=bind_dn, password=bind_password, auto_bind=True)

    entries = {}
    pwd_unknown = 0
    results = conn.extend.standard.paged_search(
        search_base=base_dn,
        search_filter=user_filter,
        search_scope=SUBTREE,
        attributes=[
            "sAMAccountName", "lastLogonTimestamp", "userAccountControl",
            "adminCount", "memberOf", "servicePrincipalName", "pwdLastSet",
            "distinguishedName",
        ],
        paged_size=500,
        generator=True,
    )
    for entry in results:
        if entry.get("type") != "searchResEntry":
            continue
        attrs = entry.get("attributes", {})
        raw_attrs = entry.get("raw_attributes", {})

        login = first(attrs, "sAMAccountName")
        if not login:
            continue

        raw_last_logon = first(raw_attrs, "lastLogonTimestamp")
        last_logon = filetime_to_dt(raw_last_logon) if raw_last_logon else None

        # Trois etats distincts (voir build_risk_flags) : "set" (date connue),
        # "must_change" (pwdLastSet = 0) et "unknown" (attribut absent ou
        # illisible). Ne jamais deduire "jamais change" d'une valeur absente.
        raw_pwd_last_set = first(raw_attrs, "pwdLastSet")
        pwd_last_set = filetime_to_dt(raw_pwd_last_set) if raw_pwd_last_set else None
        if pwd_last_set is not None:
            pwd_state = "set"
        else:
            try:
                pwd_state = "must_change" if int(raw_pwd_last_set) == 0 else "unknown"
            except (TypeError, ValueError):
                pwd_state = "unknown"
        if pwd_state == "unknown":
            pwd_unknown += 1

        uac = int(first(attrs, "userAccountControl") or 0)
        # ldap3 renvoie les attributs comme des CHAINES (pas de schema charge
        # ici, donc pas de conversion de type automatique) : bool("0") vaut
        # True en Python puisque c'est une chaine non vide. Il faut donc
        # comparer la valeur numerique elle-meme, pas juste sa presence —
        # sinon un compte avec adminCount=0 (l'attribut remis a zero) est
        # quand meme compte comme "a ete admin", ce qui declenche a tort le
        # signal admincount_orphan pour tout le monde.
        try:
            admin_count = int(first(attrs, "adminCount") or 0) != 0
        except (TypeError, ValueError):
            admin_count = False
        member_of = as_list(attrs, "memberOf")
        spns = as_list(attrs, "servicePrincipalName")

        flags = build_risk_flags(
            uac=uac, admin_count=admin_count, member_of=member_of,
            privileged_groups=privileged_groups, spn_count=len(spns),
            pwd_last_set=pwd_last_set, pwd_state=pwd_state,
            last_logon=last_logon,
            dormant_days=dormant_days, pwd_max_age_days=pwd_max_age_days,
        )

        privileged_group_names = sorted({
            dn.split(",", 1)[0][3:] for dn in member_of
            if dn_matches_group(dn, privileged_groups)
        })

        ou, ou_path = extract_ou(first(attrs, "distinguishedName"))

        entries[str(login).lower()] = {
            "last_logon": last_logon.isoformat() if last_logon else None,
            "pwd_last_set": pwd_last_set.isoformat() if pwd_last_set else None,
            "pwd_state": pwd_state,
            "spn_count": len(spns),
            "admin_count": admin_count,
            "privileged_groups": privileged_group_names,
            "ou": ou,
            "ou_path": ou_path,
            **flags,
        }

    conn.unbind()

    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "dormant_days": dormant_days,
            "pwd_max_age_days": pwd_max_age_days,
            "accounts": entries,
        }, f, ensure_ascii=False, indent=2)
    os.replace(tmp, out_path)
    if pwd_unknown:
        log.warning("pwdLastSet illisible pour %d compte(s) : verifier les droits de lecture "
                    "du compte de bind sur ces objets (aucun signal mot de passe pour eux).", pwd_unknown)
    log.info("Ecrit : %s (%d comptes)", out_path, len(entries))


if __name__ == "__main__":
    main()
