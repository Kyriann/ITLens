#!/usr/bin/env python3
"""
Genere le backups.json consomme par l'onglet Sauvegardes du dashboard.

Deux facons de declarer ce qu'il faut surveiller, combinables :

1. SCAN AUTOMATIQUE D'UN DOSSIER PARENT (le cas le plus courant, ex.
   /it/backup/ contenant un sous-dossier par systeme : GLPI, PRJ, ...).
   Chaque sous-dossier immediat devient une cible ; le fichier le plus
   recent a l'interieur (recursif) donne la date et la taille retenues.

2. CIBLES EXPLICITES, pour un chemin ou un motif particulier qui ne
   rentre pas dans le schema d'un dossier parent (ex. un seul fichier de
   dump avec un nom horodate).

Ne fait aucune sauvegarde lui-meme : il observe seulement ce qui existe
deja sur le disque (ou un point de montage NFS/SMB si les sauvegardes
sont centralisees ailleurs et montees localement).

Fichier de configuration (--config), format :

{
  "auto_scan_dir": "/it/backup",
  "default_warn_hours": 30,
  "default_crit_hours": 72,
  "default_log_filename": "host-info.txt",
  "overrides": {
    "GLPI": { "warn_hours": 26, "crit_hours": 48 },
    "BackupERP": { "log_filename": "BackupERP.log", "log_format": "robocopy" },
    "PRJ":  { "warn_hours": 48, "crit_hours": 96, "log_filename": null }
  },
  "exclude": ["tmp", "logs"],
  "extra_targets": [
    { "name": "Dump SQL horodate", "path_glob": "/root/backup_glpi_*.sql",
      "warn_hours": 30, "crit_hours": 72 }
  ]
}

Tous les champs sont optionnels. Sans "auto_scan_dir", seuls les
"extra_targets" explicites sont utilises. "overrides" cible un
sous-dossier par son nom exact (ex. "GLPI" pour /it/backup/GLPI).
"exclude" retire des noms de sous-dossiers du scan automatique (utile
pour un dossier temporaire ou de logs qui traine au meme endroit).

"log_filename" (par cible, ou "default_log_filename" pour tous) : au lieu
de chercher le fichier le plus recent par sa date de modification, lit ce
fichier texte precis a la racine du sous-dossier et en extrait la date de
la derniere sauvegarde. Plus fiable que le mtime sur un partage reseau, et
plus rapide puisqu'un seul petit fichier texte est lu, pas de scan du
dossier. Mettre "log_filename": null sur une cible desactive ce mode pour
elle et revient au scan par date de modification (voir "shallow"
ci-dessous).

"log_format" (par cible, ou "default_log_format" pour tous) : precise
comment lire "log_filename". Deux valeurs supportees :
  - "host_info" (par defaut) : cherche la date la plus recente parmi les
    lignes du type "Last Backup: JJ/MM/AAAA HH:MM:SS".
  - "robocopy" : lit un log Robocopy (sortie console Windows redirigee
    vers un fichier) et prend la date de la ligne "Fin : <jour> <jour
    numero> <mois francais> <annee> HH:MM:SS". Le fichier est lu en
    essayant plusieurs encodages (CP850 d'abord, encodage OEM habituel
    d'une console Windows francaise redirigee) pour eviter que les
    accents et l'espace insecable autour de "Fin :" ne cassent le
    parsing.

"shallow" (par cible, ou "default_shallow" pour tous, ignore si
"log_filename" s'applique) : ne regarde que les fichiers directement a la
racine du sous-dossier, sans descendre dans une eventuelle arborescence
en dessous. A activer quand le fichier de sauvegarde est toujours pose
directement dans ce dossier — beaucoup plus rapide qu'un parcours
recursif complet sur un partage reseau volumineux, et ca evite le risque
de timeout sur un dossier qui contient par ailleurs beaucoup de
fichiers/sous-dossiers annexes.

"size_shallow" (par cible, ou "default_size_shallow" pour tous) : quand
"log_filename" est utilise, la taille affichee n'est PAS celle du fichier
journal (souvent quelques Ko, non representative) mais celle du contenu
reel du dossier, calculee separement. Par defaut ce calcul est recursif
(somme de tous les fichiers, quelle que soit leur profondeur), protege
par le meme timeout que le reste : si le dossier est trop volumineux pour
etre scanne a temps, la taille reste vide (affichee comme inconnue) mais
la date, elle, reste valable puisqu'elle vient du journal. Mettre
"size_shallow": true pour ne sommer que les fichiers directement a la
racine, plus rapide sur un dossier volumineux dont on sait que les
fichiers de sauvegarde ne sont jamais dans un sous-dossier.

"size_nightly" (par cible) : pour un dossier trop volumineux pour que
sa taille soit calculee en SCAN_TIMEOUT_SECONDS (ex. GLPI, ~6 Go). Le calcul
recursif complet n'est fait que lors du passage cron (sans --quick), avec
un delai porte a NIGHTLY_SIZE_TIMEOUT_SECONDS. Le bouton Rafraichir lance
le script avec --quick : la taille de ces cibles est alors reprise telle
quelle du backups.json precedent au lieu d'etre recalculee (la date, elle,
est toujours relue dans le journal). Sans taille precedente, calcul normal.

"snapshots" : section « Snapshots Hyper-V » de l'onglet Sauvegardes. Par
defaut, si <auto_scan_dir>/SNAPSHOT (ou SNAPSHOTS) existe, il est pris automatiquement :
chaque sous-dossier immediat = une VM, le fichier Hyper-V le plus recent
(.avhdx, .vhdx, .vmcx, .vmrs...) donne la date du dernier snapshot, la
taille est la somme du dossier de la VM. Ce dossier n'apparait alors plus
comme une cible ordinaire. Options (toutes facultatives) :
  "snapshots": { "dir": "/mnt/backups/SNAPSHOT",
                 "warn_hours": 2160, "crit_hours": 8760,   (3 et 12 mois, par defaut)
                 "overrides": { "SRV-AD01": { "warn_hours": 200, "crit_hours": 400 } },
                 "exclude": ["old"] }
"dir" peut etre relatif a auto_scan_dir. "snapshots": null desactive la
section (SNAPSHOT redevient alors une cible ordinaire).

"size_total" (par cible, sans "log_filename") : la taille affichee est
la somme de tout le dossier au lieu de la taille du fichier le plus
recent. Pour une sauvegarde Windows Server (WindowsImageBackup), ou le
fichier le plus recent est un petit .xml et pas le .vhdx.

"scan_order_last" (liste de noms de sous-dossiers) : ces cibles sont
traitees apres toutes les autres plutot que dans l'ordre alphabetique.
Utile pour un dossier volumineux dont le calcul de taille est lent
(potentiellement jusqu'a SCAN_TIMEOUT_SECONDS) : les cibles rapides
apparaissent dans les logs sans attendre derriere lui.

Usage :
    python3 generate_backups_data.py --config backups_config.json --out /var/www/itlens/backups.json
"""

from __future__ import annotations

import argparse
import glob
import json
import logging
import os
import re
import signal
from datetime import datetime, timezone

log = logging.getLogger("backups-data")

DEFAULT_WARN_HOURS = 30
DEFAULT_CRIT_HOURS = 72
SCAN_TIMEOUT_SECONDS = 60  # par cible, evite qu'un montage reseau bloque tout le script
NIGHTLY_SIZE_TIMEOUT_SECONDS = 30 * 60  # cibles "size_nightly", passage cron uniquement

# Reconnait "Last Backup: 24/07/2025 14:14:57" (insensible a la casse,
# espaces variables). D'autres formats de log peuvent etre ajoutes ici si
# besoin plus tard.
LOG_LINE_PATTERN = re.compile(
    r"Last Backup:\s*(\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2})", re.IGNORECASE
)
# Format des sauvegardes Linux : une ligne par passage,
# "srv-itlens: 10.0.0.39 | 20/10/2026 10:32:57 | OK". Seuls les
# passages OK comptent : un echec laisse vieillir la date, donc l'alerte monte.
LOG_LINE_PATTERN_PIPE = re.compile(
    r"\|\s*(\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2})\s*\|\s*OK\b", re.IGNORECASE
)

# Reconnait la ligne de fin d'un log Robocopy, ex. (format francais) :
#    Fin : jeudi 3 septembre 2026 19:01:59
# Le nom du jour est ignore (on ne s'en sert pas), on capture jour/mois/annee
# + heure. Le mois est un mot (lettres uniquement), converti ensuite via
# ROBOCOPY_MONTHS_FR. ".{0,2}?" entre "Fin" et ":" tolere un ou deux
# caracteres parasites (espace insecable, etc.) qui peuvent survivre meme
# apres tentative de decodage dans le bon encodage.
ROBOCOPY_END_PATTERN = re.compile(
    r"^\s*Fin.{0,2}?:\s*\S+\s+(\d{1,2})\s+([A-Za-zÀ-ÿ]+)\s+(\d{4})\s+(\d{1,2}):(\d{2}):(\d{2})",
    re.IGNORECASE | re.MULTILINE,
)

# Mois francais -> numero. Cle en minuscules et sans accent, pour matcher
# meme si l'encodage du fichier a ete mal interprete quelque part dans la
# chaine (voir ROBOCOPY_ENCODINGS ci-dessous, qui evite normalement ce cas).
ROBOCOPY_MONTHS_FR = {
    "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
    "juillet": 7, "aout": 8, "septembre": 9, "octobre": 10,
    "novembre": 11, "decembre": 12,
}

# Robocopy, lance depuis une console Windows francaise et redirige vers un
# fichier (">"), ecrit generalement en CP850 (page de code OEM console),
# pas en UTF-8 : les caracteres accentues (Debut, Termine, Copie...) et
# l'espace insecable autour de "Fin :" ne se decodent correctement qu'avec
# le bon encodage. On essaie plusieurs encodages dans l'ordre de
# probabilite plutot que de deviner a l'aveugle.
ROBOCOPY_ENCODINGS = ("cp850", "cp1252", "utf-8")


def _strip_accents(s: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def _read_text_multi_encoding(file_path: str, encodings: tuple[str, ...]) -> str:
    """Essaie plusieurs encodages dans l'ordre ; retombe sur utf-8 en mode
    'replace' si aucun ne fonctionne proprement (au moins on obtient du
    texte exploitable pour la partie ASCII, qui suffit a nos regex)."""
    last_content = None
    for enc in encodings:
        try:
            with open(file_path, "r", encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, LookupError):
            continue
    with open(file_path, "r", encoding="utf-8", errors="replace") as f:
        last_content = f.read()
    return last_content


class ScanTimeout(Exception):
    pass


def _raise_timeout(signum, frame):
    raise ScanTimeout()


def load_config(path: str) -> dict:
    if not os.path.exists(path):
        log.warning("Fichier de config %s introuvable. Aucune cible a surveiller — "
                    "cree ce fichier (voir l'en-tete du script pour le format).", path)
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def newest_file_in(dir_path: str, shallow: bool = False) -> tuple[str, float, int] | None:
    """Retourne (chemin, mtime, taille) du fichier le plus recent dans
    dir_path, ou None si vide/absent.

    shallow=True : ne regarde que les fichiers directement a la racine de
    dir_path, sans descendre dans les sous-dossiers. Beaucoup plus rapide
    sur un partage reseau volumineux (CIFS/NFS) quand on sait que le
    fichier de sauvegarde est toujours pose directement dans ce dossier,
    sans arborescence en dessous.

    shallow=False (defaut) : parcourt recursivement tout l'arbre.

    Protege par un timeout (SCAN_TIMEOUT_SECONDS) dans les deux cas : sur
    un montage reseau lent, un os.stat() peut prendre bien plus longtemps
    que prevu meme sans etre completement bloque."""
    if not os.path.isdir(dir_path):
        return None

    signal.signal(signal.SIGALRM, _raise_timeout)
    signal.alarm(SCAN_TIMEOUT_SECONDS)
    try:
        best_path, best_mtime, best_size = None, -1.0, 0

        if shallow:
            with os.scandir(dir_path) as it:
                for entry in it:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    try:
                        stat = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat.st_mtime > best_mtime:
                        best_path, best_mtime, best_size = entry.path, stat.st_mtime, stat.st_size
        else:
            for root, _dirs, files in os.walk(dir_path):
                for fname in files:
                    fpath = os.path.join(root, fname)
                    try:
                        stat = os.stat(fpath)
                    except OSError:
                        continue
                    if stat.st_mtime > best_mtime:
                        best_path, best_mtime, best_size = fpath, stat.st_mtime, stat.st_size

        if best_path is None:
            return None
        return best_path, best_mtime, best_size
    except ScanTimeout:
        log.warning("Timeout (%ds) en scannant %s — montage reseau lent ou bloque, cible ignoree.",
                    SCAN_TIMEOUT_SECONDS, dir_path)
        return None
    finally:
        signal.alarm(0)


def newest_file_matching(path_glob: str) -> tuple[str, float, int] | None:
    signal.signal(signal.SIGALRM, _raise_timeout)
    signal.alarm(SCAN_TIMEOUT_SECONDS)
    try:
        matches = glob.glob(path_glob)
        if not matches:
            return None
        best = max(matches, key=lambda p: os.path.getmtime(p))
        stat = os.stat(best)
        return best, stat.st_mtime, stat.st_size
    except ScanTimeout:
        log.warning("Timeout (%ds) en cherchant %s — cible ignoree.",
                    SCAN_TIMEOUT_SECONDS, path_glob)
        return None
    finally:
        signal.alarm(0)


def folder_total_size(dir_path: str, shallow: bool = False,
                      timeout: int = SCAN_TIMEOUT_SECONDS) -> tuple[int | None, bool]:
    """Additionne la taille de tous les fichiers de dir_path (recursif par
    defaut) et retourne (total_en_octets, timed_out).

    total est None si le dossier est vide/absent OU si le scan a depasse
    SCAN_TIMEOUT_SECONDS ; timed_out distingue precisement ce second cas,
    pour que l'appelant puisse afficher "Erreur Timeout" plutot qu'une
    simple absence de donnee.

    Utilise pour donner une taille representative du contenu reel d'une
    sauvegarde quand la date, elle, vient d'un petit fichier journal
    (host-info.txt, log Robocopy) qui ne reflete pas le volume des donnees
    sauvegardees. Protege par le meme timeout que le reste : un depassement
    ne fait perdre que la taille, jamais la date deja obtenue par ailleurs."""
    if not os.path.isdir(dir_path):
        return None, False

    signal.signal(signal.SIGALRM, _raise_timeout)
    signal.alarm(timeout)
    try:
        total = 0
        found_any = False

        if shallow:
            with os.scandir(dir_path) as it:
                for entry in it:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    try:
                        total += entry.stat(follow_symlinks=False).st_size
                        found_any = True
                    except OSError:
                        continue
        else:
            for root, _dirs, files in os.walk(dir_path):
                for fname in files:
                    fpath = os.path.join(root, fname)
                    try:
                        total += os.stat(fpath).st_size
                        found_any = True
                    except OSError:
                        continue

        return (total if found_any else None), False
    except ScanTimeout:
        log.warning("Timeout (%ds) en calculant la taille de %s — taille non disponible "
                    "(la date reste valable, issue du journal).", timeout, dir_path)
        return None, True
    finally:
        signal.alarm(0)


def newest_from_log_file(file_path: str) -> tuple[str, float, int] | None:
    """Lit un fichier journal du type host-info.txt et extrait la date la
    plus recente parmi toutes les lignes "Last Backup: JJ/MM/AAAA HH:MM:SS".

    Plus fiable que la date de modification du fichier lui-meme : la date
    est ecrite explicitement par le systeme qui fait la sauvegarde, donc
    independante d'un eventuel decalage d'horloge introduit par le partage
    reseau (CIFS/NFS peuvent arrondir ou decaler les mtimes selon la
    configuration du serveur de fichiers)."""
    if not os.path.isfile(file_path):
        return None

    signal.signal(signal.SIGALRM, _raise_timeout)
    signal.alarm(SCAN_TIMEOUT_SECONDS)
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()

        best_dt = None
        matches = list(LOG_LINE_PATTERN.finditer(content)) + list(LOG_LINE_PATTERN_PIPE.finditer(content))
        for match in matches:
            try:
                dt = datetime.strptime(match.group(1), "%d/%m/%Y %H:%M:%S")
            except ValueError:
                continue
            if best_dt is None or dt > best_dt:
                best_dt = dt

        if best_dt is None:
            log.warning("Aucune ligne 'Last Backup: ...' ni '| JJ/MM/AAAA HH:MM:SS | OK' reconnue dans %s.", file_path)
            return None

        size = os.path.getsize(file_path)
        return file_path, best_dt.timestamp(), size
    except ScanTimeout:
        log.warning("Timeout (%ds) en lisant %s — cible ignoree.", SCAN_TIMEOUT_SECONDS, file_path)
        return None
    except OSError as exc:
        log.warning("Impossible de lire %s : %s", file_path, exc)
        return None
    finally:
        signal.alarm(0)


def newest_from_robocopy_log(file_path: str) -> tuple[str, float, int] | None:
    """Lit un log Robocopy et extrait la date de la ligne "Fin : ..."
    (format francais). S'il y a plusieurs executions loggees dans le meme
    fichier (mode append), on garde la plus recente."""
    if not os.path.isfile(file_path):
        return None

    signal.signal(signal.SIGALRM, _raise_timeout)
    signal.alarm(SCAN_TIMEOUT_SECONDS)
    try:
        content = _read_text_multi_encoding(file_path, ROBOCOPY_ENCODINGS)

        best_dt = None
        for match in ROBOCOPY_END_PATTERN.finditer(content):
            day, month_word, year, hh, mm, ss = match.groups()
            month_key = _strip_accents(month_word.lower())
            month_num = ROBOCOPY_MONTHS_FR.get(month_key)
            if month_num is None:
                continue
            try:
                dt = datetime(int(year), month_num, int(day), int(hh), int(mm), int(ss))
            except ValueError:
                continue
            if best_dt is None or dt > best_dt:
                best_dt = dt

        if best_dt is None:
            log.warning("Aucune ligne 'Fin : ...' reconnue dans %s.", file_path)
            return None

        size = os.path.getsize(file_path)
        return file_path, best_dt.timestamp(), size
    except ScanTimeout:
        log.warning("Timeout (%ds) en lisant %s — cible ignoree.", SCAN_TIMEOUT_SECONDS, file_path)
        return None
    except OSError as exc:
        log.warning("Impossible de lire %s : %s", file_path, exc)
        return None
    finally:
        signal.alarm(0)


# Extensions des fichiers d'une VM Hyper-V : disques (.vhdx/.avhdx pour les
# points de controle), configuration (.vmcx), etat d'execution (.vmrs/.vmgs)
# et anciens formats (.vhd/.avhd/.xml/.bin/.vsv).
HYPERV_EXTENSIONS = (".avhdx", ".avhd", ".vhdx", ".vhd", ".vmcx", ".vmrs", ".vmgs",
                     ".xml", ".bin", ".vsv")
SNAPSHOT_DISK_EXTENSIONS = (".avhdx", ".avhd")
# Seuils par defaut des snapshots, bien plus longs que ceux des sauvegardes :
# vert jusqu'a 3 mois, orange de 3 a 12 mois, rouge au-dela de 12 mois.
SNAPSHOTS_DEFAULT_WARN_HOURS = 90 * 24
SNAPSHOTS_DEFAULT_CRIT_HOURS = 365 * 24
# Noms acceptes pour le dossier des snapshots dans auto_scan_dir (casse
# ignoree) : sur le partage it/backup il s'appelle "SNAPSHOT".
SNAPSHOTS_DEFAULT_DIRNAMES = ("SNAPSHOT", "SNAPSHOTS")


def resolve_snapshots_dir(cfg: dict) -> str | None:
    """Chemin du dossier des snapshots Hyper-V, ou None si la section est
    desactivee ("snapshots": null) ou si le dossier n'existe pas."""
    if "snapshots" in cfg and cfg["snapshots"] is None:
        return None
    snap_cfg = cfg.get("snapshots") or {}
    scan_dir = cfg.get("auto_scan_dir")
    snap_dir = snap_cfg.get("dir")
    if snap_dir is None:
        if not scan_dir or not os.path.isdir(scan_dir):
            return None
        for d in sorted(os.listdir(scan_dir)):
            if d.upper() in SNAPSHOTS_DEFAULT_DIRNAMES and os.path.isdir(os.path.join(scan_dir, d)):
                return os.path.join(scan_dir, d)
        return None
    if not os.path.isabs(snap_dir):
        if not scan_dir:
            return None
        snap_dir = os.path.join(scan_dir, snap_dir)
    return snap_dir if os.path.isdir(snap_dir) else None


def scan_vm_snapshot_dir(dir_path: str, recursive: bool = True) -> dict | None:
    """Parcourt le dossier d'une VM et retourne le plus recent fichier Hyper-V
    (date), la taille totale, le nombre de fichiers et de disques de snapshot
    (.avhdx). Sans aucun fichier a extension Hyper-V, retombe sur le plus
    recent fichier quel qu'il soit. None si vide, "timeout" si trop long."""
    signal.signal(signal.SIGALRM, _raise_timeout)
    signal.alarm(SCAN_TIMEOUT_SECONDS)
    try:
        best_hv = (None, -1.0)
        best_any = (None, -1.0)
        total = files = disks = 0
        if recursive:
            walker = ((root, names) for root, _d, names in os.walk(dir_path))
        else:
            walker = [(dir_path, [e.name for e in os.scandir(dir_path)
                                  if e.is_file(follow_symlinks=False)])]
        for root, names in walker:
            for fname in names:
                fpath = os.path.join(root, fname)
                try:
                    st = os.stat(fpath)
                except OSError:
                    continue
                files += 1
                total += st.st_size
                low = fname.lower()
                if low.endswith(SNAPSHOT_DISK_EXTENSIONS):
                    disks += 1
                if low.endswith(HYPERV_EXTENSIONS) and st.st_mtime > best_hv[1]:
                    best_hv = (fpath, st.st_mtime)
                if st.st_mtime > best_any[1]:
                    best_any = (fpath, st.st_mtime)
        if files == 0:
            return None
        path, mtime = best_hv if best_hv[0] else best_any
        return {"path": path, "mtime": mtime, "size": total, "files": files, "disks": disks}
    except ScanTimeout:
        log.warning("Timeout (%ds) en scannant les snapshots de %s.", SCAN_TIMEOUT_SECONDS, dir_path)
        return "timeout"
    finally:
        signal.alarm(0)


def build_snapshot_entries(cfg: dict, snap_dir: str) -> list[dict]:
    """Une entree par VM (sous-dossier immediat de snap_dir). Des fichiers
    poses directement a la racine de snap_dir sont regroupes dans une
    pseudo-VM "(racine)" pour ne rien perdre."""
    snap_cfg = cfg.get("snapshots") or {}
    default_warn = snap_cfg.get("warn_hours", SNAPSHOTS_DEFAULT_WARN_HOURS)
    default_crit = snap_cfg.get("crit_hours", SNAPSHOTS_DEFAULT_CRIT_HOURS)
    overrides = snap_cfg.get("overrides", {})
    exclude = set(snap_cfg.get("exclude", []))

    try:
        names = sorted(os.listdir(snap_dir))
    except OSError as exc:
        log.warning("Impossible de lister %s : %s", snap_dir, exc)
        return []

    vm_names = [n for n in names if os.path.isdir(os.path.join(snap_dir, n)) and n not in exclude]
    has_root_files = any(os.path.isfile(os.path.join(snap_dir, n)) for n in names)

    targets = [(n, os.path.join(snap_dir, n), True) for n in vm_names]
    if has_root_files:
        targets.append(("(racine)", snap_dir, False))

    entries = []
    now = datetime.now().timestamp()
    for name, path, recursive in targets:
        ov = overrides.get(name, {})
        warn_h = ov.get("warn_hours", default_warn)
        crit_h = ov.get("crit_hours", default_crit)
        found = scan_vm_snapshot_dir(path, recursive=recursive)
        entry = {
            "vm": name, "path": path, "last_snapshot": None, "latest_file": None,
            "age_hours": None, "size_bytes": None, "file_count": 0,
            "snapshot_disks": 0, "error": None, "status": "unknown",
        }
        if found == "timeout":
            entry["error"] = "timeout"
        elif found:
            age = (now - found["mtime"]) / 3600
            entry.update({
                "last_snapshot": datetime.fromtimestamp(found["mtime"], tz=timezone.utc).isoformat(),
                "latest_file": os.path.relpath(found["path"], path),
                "age_hours": round(age, 1),
                "size_bytes": found["size"],
                "file_count": found["files"],
                "snapshot_disks": found["disks"],
                "status": status_for(age, warn_h, crit_h),
            })
        entries.append(entry)
    return entries


def status_for(age_hours: float | None, warn_h: float, crit_h: float) -> str:
    if age_hours is None:
        return "unknown"
    if age_hours > crit_h:
        return "crit"
    if age_hours > warn_h:
        return "warn"
    return "ok"


def build_entry(name: str, found: tuple[str, float, int] | None,
                warn_h: float, crit_h: float, display_path: str,
                size_override: int | None = None, size_timed_out: bool = False) -> dict:
    if found is None:
        return {
            "name": name,
            "path": display_path,
            "last_backup": None,
            "age_hours": None,
            "size_bytes": None,
            "size_error": None,
            "status": "unknown",
        }
    path, mtime, size = found
    age_hours = (datetime.now().timestamp() - mtime) / 3600
    return {
        "name": name,
        "path": path,
        "last_backup": datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat(),
        "age_hours": round(age_hours, 1),
        "size_bytes": size_override if size_override is not None else size,
        "size_error": "timeout" if size_timed_out else None,
        "status": status_for(age_hours, warn_h, crit_h),
    }


def load_previous_sizes(path: str) -> dict[str, int]:
    """Tailles du backups.json precedent (nom de cible -> octets), reprises
    en mode --quick pour les cibles "size_nightly"."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return {b["name"]: b["size_bytes"] for b in data.get("backups", [])
                if b.get("name") and b.get("size_bytes") is not None}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def build_auto_scan_entries(cfg: dict, skip_path: str | None = None,
                             quick: bool = False,
                             previous_sizes: dict[str, int] | None = None) -> list[dict]:
    scan_dir = cfg.get("auto_scan_dir")
    if not scan_dir:
        return []
    if not os.path.isdir(scan_dir):
        log.warning("auto_scan_dir %s introuvable ou inaccessible — ignore.", scan_dir)
        return []

    default_warn = cfg.get("default_warn_hours", DEFAULT_WARN_HOURS)
    default_crit = cfg.get("default_crit_hours", DEFAULT_CRIT_HOURS)
    overrides = cfg.get("overrides", {})
    exclude = set(cfg.get("exclude", []))
    # Dossiers a scanner en dernier (typiquement les plus volumineux, pour
    # ne pas retarder l'affichage des cibles rapides derriere un scan qui
    # peut prendre jusqu'a SCAN_TIMEOUT_SECONDS).
    scan_last = set(cfg.get("scan_order_last", []))

    all_names = [
        d for d in os.listdir(scan_dir)
        if os.path.isdir(os.path.join(scan_dir, d)) and d not in exclude
        # Le dossier des snapshots Hyper-V a sa propre section.
        and not (skip_path and os.path.realpath(os.path.join(scan_dir, d)) == os.path.realpath(skip_path))
    ]
    subdirs = sorted(n for n in all_names if n not in scan_last) + \
              sorted(n for n in all_names if n in scan_last)

    if not subdirs:
        log.warning("Aucun sous-dossier trouve dans %s.", scan_dir)

    entries = []
    for name in subdirs:
        full_path = os.path.join(scan_dir, name)
        ov = overrides.get(name, {})
        warn_h = ov.get("warn_hours", default_warn)
        crit_h = ov.get("crit_hours", default_crit)

        # Priorite au parsing d'un fichier journal si declare (host-info.txt
        # ou robocopy), sinon retour au scan par date de modification de
        # fichier (shallow ou recursif).
        log_filename = ov.get("log_filename", cfg.get("default_log_filename"))
        log_format = ov.get("log_format", cfg.get("default_log_format", "host_info"))
        size_override, size_timed_out = None, False
        if log_filename:
            log_path = os.path.join(full_path, log_filename)
            if log_format == "robocopy":
                found = newest_from_robocopy_log(log_path)
            else:
                found = newest_from_log_file(log_path)

            # La date vient du journal, mais sa taille de fichier n'a
            # aucun rapport avec le volume reel sauvegarde : on calcule la
            # taille separement, sur le contenu du dossier lui-meme.
            if found is not None:
                size_shallow = ov.get("size_shallow", cfg.get("default_size_shallow", False))
                if ov.get("size_nightly") and quick and name in (previous_sizes or {}):
                    size_override = previous_sizes[name]
                elif ov.get("size_nightly"):
                    size_override, size_timed_out = folder_total_size(
                        full_path, shallow=size_shallow, timeout=NIGHTLY_SIZE_TIMEOUT_SECONDS)
                else:
                    size_override, size_timed_out = folder_total_size(full_path, shallow=size_shallow)
        else:
            shallow = ov.get("shallow", cfg.get("default_shallow", False))
            found = newest_file_in(full_path, shallow=shallow)
            # "size_total": la taille affichee est celle de tout le dossier,
            # pas celle du fichier le plus recent (ex. sauvegarde Windows
            # Server : le plus recent est un petit .xml, pas le .vhdx).
            if found is not None and ov.get("size_total"):
                size_override, size_timed_out = folder_total_size(full_path, shallow=shallow)

        entries.append(build_entry(name, found, warn_h, crit_h, full_path,
                                    size_override=size_override, size_timed_out=size_timed_out))

    return entries


def build_extra_target_entries(cfg: dict) -> list[dict]:
    entries = []
    for t in cfg.get("extra_targets", []):
        name = t["name"]
        path_glob = t["path_glob"]
        warn_h = t.get("warn_hours", cfg.get("default_warn_hours", DEFAULT_WARN_HOURS))
        crit_h = t.get("crit_hours", cfg.get("default_crit_hours", DEFAULT_CRIT_HOURS))
        found = newest_file_matching(path_glob)
        entries.append(build_entry(name, found, warn_h, crit_h, path_glob))
    return entries


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--config", default="/opt/itlens/json/backups_config.json",
                    help="chemin du fichier JSON de configuration")
    p.add_argument("--out", default="backups.json", help="chemin du fichier JSON de sortie")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--quick", action="store_true",
                    help="reprend la taille des cibles size_nightly du backups.json precedent "
                         "(utilise par le bouton Rafraichir)")
    args = p.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                         format="%(asctime)s %(levelname)-7s %(message)s")

    cfg = load_config(args.config)

    snap_dir = resolve_snapshots_dir(cfg)
    previous_sizes = load_previous_sizes(args.out) if args.quick else {}
    entries = build_auto_scan_entries(cfg, skip_path=snap_dir, quick=args.quick,
                                      previous_sizes=previous_sizes) + build_extra_target_entries(cfg)

    for e in entries:
        log.info("%s : %s (%s)", e["name"], e["last_backup"] or "jamais trouve", e["status"])

    snapshots = build_snapshot_entries(cfg, snap_dir) if snap_dir else []
    for e in snapshots:
        log.info("Snapshot %s : %s (%s)", e["vm"], e["last_snapshot"] or "aucun fichier", e["status"])

    data = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "backups": entries,
        "hyperv_snapshots": {"path": snap_dir, "vms": snapshots},
    }

    tmp = args.out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, args.out)
    log.info("Ecrit : %s", args.out)


if __name__ == "__main__":
    main()
