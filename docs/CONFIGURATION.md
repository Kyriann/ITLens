# Configuration d'ITLens

Chaque onglet est un **module indépendant**. Configurez seulement ceux qui vous servent et désactivez les autres (voir [Désactiver un module](#désactiver-un-module)).

Après une modification, relancez le script concerné à la main (toujours en `www-data`, voir [INSTALLATION.md](INSTALLATION.md#8-vérifier-que-tout-tourne)) ou cliquez sur « Rafraîchir » dans ITLens.

- [Désactiver un module](#désactiver-un-module)
- [GLPI : postes, utilisateurs, téléphones, licences](#glpi--postes-utilisateurs-téléphones-licences)
- [Comptes AD à risque](#comptes-ad-à-risque)
- [Sauvegardes](#sauvegardes)
- [Certificats](#certificats)
- [Archives PST](#archives-pst)
- [Serveurs](#serveurs)
- [Scans de ports](#scans-de-ports)
- [Disques spares](#disques-spares)
- [Infrastructure (cartographie)](#infrastructure-cartographie)
- [Alertes par mail](#alertes-par-mail)
- [Fréquence des mises à jour](#fréquence-des-mises-à-jour)

## Désactiver un module

Trois endroits, selon le module :

| Module | Onglet(s) dans `config.js` | `ITLENS_DISABLED` (itlens.env) | Ligne de `/etc/cron.d/itlens` |
|---|---|---|---|
| GLPI | `computers`, `users`, `phones`, `licenses` | `glpi` | generate_dashboard_data.py |
| Comptes AD à risque | `ad-risk` | (inclus dans `glpi`) | export AD |
| Sauvegardes | `backups` | `backups` | generate_backups_data.py |
| Certificats | `certs` | `certs` | scan_certs.py |
| Archives PST | `pst` | `pst` | scan_pst.py |
| Serveurs | `servers` | `servers` | check_servers.py |
| Scans de ports | `reports` | (aucun) | (aucune) |
| Disques spares | `spares` | (aucun) | (aucune) |
| Infrastructure | `infra` | (aucun) | (aucune) |

Exemple : pas d'archives PST ni de disques de rechange.

```js
// /var/www/itlens/config.js (gardez aussi une copie dans /opt/itlens/config.js : install.sh la restaure)
window.ITLENS_CONFIG = {
  modules: { pst: false, spares: false },
};
```

```ini
# /opt/itlens/itlens.env
ITLENS_DISABLED=pst
```

Un onglet masqué disparaît du menu et de la vue d'ensemble, et son JSON n'est jamais demandé.

## GLPI : postes, utilisateurs, téléphones, licences

Script : `python/generate_dashboard_data.py` → `data.json` (toutes les 30 minutes). Lecture seule : aucune écriture dans GLPI.

**1. Activer l'API REST** : *Configuration > Générale > API* : activer l'API REST et la connexion avec un jeton externe. Créer un **client API** limité à l'adresse IP du serveur ITLens et noter son **App-Token**.

**2. Créer un compte dédié**, par exemple `svc-itlens`, avec un **profil en lecture seule** donnant le droit *Lire* sur :

| Droit GLPI | Pour |
|---|---|
| Parc > Ordinateurs, Téléphones | Onglets Postes et Téléphones |
| Administration > Utilisateurs, Entités | Onglet Utilisateurs |
| Assistance > Tickets (voir tous) | Nombre de tickets ouverts |
| Gestion > Licences, Logiciels | Onglet Licences |
| Gestion > Informations financières, Fournisseurs | Prix et fournisseur des licences, date d'achat des téléphones |
| Intitulés (modèles, fabricants, statuts, systèmes d'exploitation) | Libellés |

Dans la fiche du compte, générer le **jeton d'API** (« Clé d'accès distant »).

**3. Renseigner `/opt/itlens/itlens.env`** :

```ini
GLPI_URL=https://glpi.corp.example.local
GLPI_APP_TOKEN=...
GLPI_USER_TOKEN=...
GLPI_VERIFY_TLS=1
DASHBOARD_PING_DOMAIN=corp.example.local
```

Un droit manquant pour les téléphones ou les licences n'arrête pas le script : l'onglet concerné reste simplement vide.

**Détails de calcul**

- *Dernier inventaire* = date de dernière modification de la fiche ordinateur. Vert ≤ 30 jours, orange 31 à 60 jours, rouge au-delà.
- *En ligne* = le poste répond au ping (nom GLPI + `DASHBOARD_PING_DOMAIN`). « Dernière fois vu » est conservé d'un passage à l'autre.
- *Prix d'une licence* : champ *Valeur* de l'onglet *Gestion* de la licence = coût annuel total (prix unitaire = valeur ÷ nombre). À défaut, un montant écrit dans le commentaire (`136,08 €/an`) est pris comme prix unitaire.
- *Fournisseur d'une licence* : fournisseur de l'onglet *Gestion*, sinon une ligne `Fournisseur : X` du commentaire, sinon la table `LICENSE_RESELLERS` (`microsoft=Revendeur A;adobe=Revendeur B`).
- *Utilisateurs* : seuls les comptes synchronisés depuis l'annuaire (authentification LDAP) sont listés.

## Comptes AD à risque

Script : `glpi-server/export_ad_last_logon.py` → `ad_last_logon.json`, lu ensuite par `generate_dashboard_data.py` (variable `AD_RISK_FILE`). Où le lancer : voir [INSTALLATION.md](INSTALLATION.md#7-export-active-directory).

**Compte de service AD** : un utilisateur standard, sans aucun droit d'administration, suffit en général. Il doit pouvoir **lire** `pwdLastSet`, `lastLogonTimestamp`, `userAccountControl`, `memberOf`, `adminCount`, `servicePrincipalName` et `distinguishedName` sur toutes les OU d'utilisateurs. Si des OU ont des permissions durcies, le script le signale (« pwdLastSet illisible ») ; donnez alors le droit de lecture sur ces OU, par exemple :

```powershell
dsacls "OU=Utilisateurs,DC=corp,DC=example,DC=local" /I:S /G "CORP\svc-itlens:RP;;user"
```

**Connexion LDAPS** : `AD_USE_SSL=1`, `AD_PORT=636` et `AD_CA_CERTS` pointant vers la CA qui a signé le certificat du contrôleur de domaine. Le certificat et le nom d'hôte sont vérifiés. LDAP en clair (`AD_USE_SSL=0`) fonctionne mais envoie le mot de passe du compte de service en clair : à éviter.

**Signaux remontés** (un compte désactivé ne remonte que « Désactivé mais privilégié ») :

| Signal | Signification |
|---|---|
| Privilégié dormant | Membre d'un groupe privilégié et sans connexion depuis `AD_DORMANT_DAYS` jours |
| Désactivé mais privilégié | Compte désactivé encore membre d'un groupe privilégié |
| AS-REP roastable | Pré-authentification Kerberos désactivée |
| Kerberoastable | Compte utilisateur avec un SPN |
| Mot de passe n'expire jamais | Drapeau `DONT_EXPIRE_PASSWORD` |
| Mot de passe trop ancien | Changé il y a plus de `AD_PWD_MAX_AGE_DAYS` jours |
| Changement de mot de passe exigé | Case « doit changer le mot de passe à la prochaine ouverture de session » |
| adminCount orphelin | `adminCount=1` sans être encore dans un groupe privilégié |
| Compte privilégié / Dormant | Seuls, quand aucun signal plus précis ne les couvre |

`lastLogonTimestamp` n'est répliqué que tous les 9 à 14 jours par l'AD : la date de dernière connexion est approximative, suffisante pour repérer un compte dormant depuis des mois.

**Script optionnel `glpi_ad_reconcile.py`** : compare l'AD et GLPI et **met à la corbeille dans GLPI** les utilisateurs et ordinateurs qui n'existent plus dans l'AD. Il ne fait rien sans `--apply`, refuse d'agir au-delà de `MAX_DELETE_PCT` % d'éléments, et nécessite un compte API GLPI **avec droits d'écriture**. Il n'est pas nécessaire au fonctionnement d'ITLens : ne l'activez qu'après l'avoir lancé plusieurs fois en simulation.

## Sauvegardes

Script : `python/generate_backups_data.py` → `backups.json` (une fois par jour, et via « Rafraîchir » en mode rapide). Configuration : `/opt/itlens/json/backups_config.json` ([exemple](../config/backups_config.example.json)).

ITLens **ne fait aucune sauvegarde** : il regarde le dossier où vos sauvegardes arrivent (en général un partage monté dans `/mnt/backups`) et vérifie la date et la taille du dernier passage.

```json
{
  "auto_scan_dir": "/mnt/backups",
  "default_warn_hours": 30,
  "default_crit_hours": 72,
  "default_log_filename": "host-info.txt",
  "overrides": {
    "GLPI": { "warn_hours": 26, "crit_hours": 48 },
    "ERP":  { "log_filename": null, "shallow": true },
    "AD":   { "log_filename": null, "size_total": true }
  },
  "exclude": ["tmp", "logs"],
  "snapshots": { "dir": "SNAPSHOT", "warn_hours": 2160, "crit_hours": 8760 },
  "extra_targets": [
    { "name": "Dump SQL", "path_glob": "/srv/dumps/app_*.sql", "warn_hours": 30, "crit_hours": 72 }
  ]
}
```

| Clé | Rôle |
|---|---|
| `auto_scan_dir` | Chaque sous-dossier devient une sauvegarde suivie (son nom = nom affiché) |
| `default_warn_hours` / `default_crit_hours` | Ancienneté à partir de laquelle la sauvegarde passe orange / rouge |
| `default_log_filename` | Fichier texte lu pour connaître la date du dernier passage réussi (plus fiable que la date des fichiers). Formats reconnus : une ligne par passage `hôte: IP \| JJ/MM/AAAA HH:MM:SS \| OK` (seuls les `OK` comptent), ou `Last Backup: JJ/MM/AAAA HH:MM:SS` |
| `overrides.<dossier>` | Réglages propres à un sous-dossier : `warn_hours`, `crit_hours`, `log_filename` (`null` = date du fichier le plus récent), `log_format` (`robocopy` pour un journal Robocopy), `shallow` (ne pas descendre dans les sous-dossiers), `size_total` (taille = tout le dossier, utile pour Windows Server Backup), `size_nightly` (taille calculée seulement la nuit, pour les très gros dossiers) |
| `exclude` | Sous-dossiers à ignorer |
| `snapshots` | Section « Snapshots Hyper-V » : un sous-dossier par VM, date du fichier `.avhdx`/`.vhdx` le plus récent. Défaut : 3 mois orange, 12 mois rouge. `null` pour désactiver |
| `extra_targets` | Sauvegardes hors du dossier principal, désignées par un motif de fichier |

Un journal `host-info.txt` peut être écrit par vos scripts de sauvegarde, par exemple en fin de job Linux :

```bash
echo "$(hostname): $(hostname -I | awk '{print $1}') | $(date '+%d/%m/%Y %H:%M:%S') | OK" >> /mnt/backups/$(hostname)/host-info.txt
```

## Certificats

Script : `python/scan_certs.py` → `certs.json` (une fois par jour). Deux sources, combinées :

1. **Services en direct** : ITLens ouvre une connexion TLS vers chaque service de `/opt/itlens/json/certs_services.json` ([exemple](../config/certs_services.example.json)) et lit le certificat réellement présenté.

   ```json
   [
     { "name": "LDAPS SRV-DC01", "host": "srv-dc01.corp.example.local", "port": 636 },
     { "name": "Admin pare-feu", "host": "10.0.0.2", "port": 443, "sni": "firewall.corp.example.local" },
     { "name": "FTPS", "host": "ftp.corp.example.local", "port": 21, "starttls": "ftp" }
   ]
   ```

   `sni` = nom envoyé et cherché dans le SAN quand on se connecte par adresse IP ; `starttls` accepte `ftp`. Contrôles : nom présent dans le SAN, émetteur = votre CA interne (`CERTS_INTERNAL_CA`) ou une CA reconnue par le système, clé d'au moins 2048 bits (256 en EC).

2. **Fichiers** : tous les `.crt`, `.cer`, `.pem`, `.der` sous `CERTS_ROOT` (dossiers `archive`, `archives` et `_old` ignorés). Les clés privées sont détectées et **jamais lues**. Un certificat renouvelé (même sujet, même émetteur) n'est compté qu'une fois, le plus récent.

Statuts : « Expiré », « ≤ 30 jours », et « J-60 » / « J-90 » le jour exact de ces échéances (pratique pour déclencher une relance).

## Archives PST

Script : `python/scan_pst.py` → `pst_archives.json` (une fois par jour). Pour les entreprises qui conservent la boîte mail des anciens collaborateurs pendant une durée fixée, puis la suppriment.

Chaque fichier `.pst` ou dossier de `PST_ROOT` doit être nommé `<initiale>.<nom>-JJ-MM-AAAA`, avec la **date de départ**, par exemple `d.durand-31-01-2024.pst`. Les autres noms sont ignorés (et signalés dans le journal).

| Variable | Défaut | Rôle |
|---|---|---|
| `PST_ROOT` | `/mnt/pst-archives` | Dossier scanné |
| `PST_RETENTION_YEARS` | `5` | Durée de conservation après le départ |
| `PST_WARN_DAYS` | `90` | Passage en orange avant l'échéance |

ITLens **ne supprime rien** : il indique quelles archives ont dépassé leur durée de conservation.

## Serveurs

Script : `python/check_servers.py` → `servers.json` (toutes les 5 minutes). Configuration : `/opt/itlens/json/servers_config.json` ([exemple](../config/servers_config.example.json)), indiqué par `SERVERS_CONFIG` dans `itlens.env`.

```json
{
  "servers": [
    { "name": "SRV-DC01", "ip": "10.0.0.25", "group": "Windows", "role": "Active Directory, DNS",
      "ports": [[53, "DNS"], [88, "Kerberos"], [389, "LDAP"], [636, "LDAPS"], [3389, "RDP"]] },
    { "name": "SRV-ITLENS", "ip": "10.0.0.39", "group": "Linux", "role": "ITLens",
      "ports": [[22, "SSH"], [443, "HTTPS"]],
      "disks": [{ "path": "/", "label": "/ (système)" }] },
    { "name": "Pare-feu", "ip": "10.0.0.2", "group": "Réseau", "role": "Pare-feu", "ports": [] }
  ]
}
```

| Champ | Rôle |
|---|---|
| `ports` | Ports **attendus ouverts** : un port fermé passe le serveur en orange |
| `group` | Regroupement et filtre (`Windows`, `Linux`, `Réseau`...). Le groupe `Réseau` n'est testé qu'au ping |
| `disks` | Volumes visibles **depuis le serveur ITLens** (son `/`, un partage monté) : orange à 85 %, rouge à 95 % |
| `common_ports` | `false` pour ne pas relever les ports courants sur ce serveur |

En plus des ports attendus, ITLens relève (sans alerte) une liste de ports courants sur chaque serveur : SSH, HTTP(S), SMB, RDP, bases de données, et des ports qui devraient en général être fermés (Telnet, FTP, VNC, Redis, MongoDB...). Cela permet de repérer un service exposé par erreur.

Seules des adresses **privées** sont contactées ; une entrée publique est ignorée et signalée. Aucun agent n'est installé sur les serveurs : tout passe par ping et simple ouverture de connexion TCP.

## Scans de ports

Depuis la fiche d'un poste (onglet Postes), le bouton « Scanner les ports » lance un scan des ports TCP courants de ce poste, en arrière-plan ; le résultat apparaît dans l'onglet Scans.

- Un seul scan à la fois ; la cible doit être un nom de poste valide.
- L'adresse résolue doit appartenir à `DASHBOARD_SCAN_ALLOWED_NETS` (réseaux privés par défaut) : restreignez-la à vos réseaux de postes.
- **Ne scannez que des machines que vous administrez.**

## Disques spares

Le stock de disques de rechange est tenu dans `/opt/itlens/json/spares.json` ([exemple](../config/spares.example.json)) et se modifie **depuis l'interface** : boutons +/−, formulaire « Ajouter un disque », bouton × pour supprimer une ligne à 0. Chaque modification est tracée dans `spares_history.jsonl` avec le compte de connexion.

- `spares` : disques en stock, par référence (P/N).
- `prod` : disques installés dans chaque serveur.
- Pour chaque P/N en production, le stock est rouge à 0, orange jusqu'à `spare_warn_at` (2 par défaut, réglable par ligne avec `warn_at`), vert au-delà.

Ne recopiez jamais le fichier d'exemple par-dessus le vôtre lors d'une mise à jour (install.sh ne le fait pas).

## Infrastructure (cartographie)

L'onglet Infrastructure est un **schéma SVG dessiné à la main** dans `web/index.html` (bloc `<svg class="infra-svg ...">`), fourni à titre d'exemple. Pour l'adapter :

- chaque équipement est un bloc `<g class="infra-node ...">` avec un titre, un sous-titre et une adresse IP (`<text class="infra-ip">`) ;
- si l'adresse IP correspond à un serveur de `servers.json`, une pastille d'état s'affiche automatiquement ;
- `data-view-link="backups"` rend un bloc cliquable vers un onglet.

Si vous ne voulez pas maintenir ce schéma, masquez l'onglet (`infra: false` dans `config.js`).

## Alertes par mail

ITLens n'envoie pas de mail lui-même. Les JSON sont simples à lire par un outil d'automatisation (n8n, script cron, supervision) qui enverra les alertes : par exemple, lire `certs.json` chaque matin et envoyer un mail pour chaque certificat au statut « J-60 », « J-90 » ou « ≤ 30 jours ».

## Fréquence des mises à jour

Réglée dans `/etc/cron.d/itlens` :

| Données | Fréquence par défaut |
|---|---|
| Postes, utilisateurs, téléphones, licences, comptes AD | toutes les 30 minutes |
| Serveurs | toutes les 5 minutes |
| Sauvegardes | 2 h du matin |
| Certificats | 3 h |
| Archives PST | 4 h |

Le bouton « Rafraîchir » relance tous les modules actifs (sauf l'export AD) ; la page relit d'elle-même les JSON toutes les 10 minutes.
