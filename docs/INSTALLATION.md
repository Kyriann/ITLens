# Installation d'ITLens

Ce guide part d'un serveur **Debian 12 ou Ubuntu 22.04 / 24.04** fraîchement installé, avec un accès `sudo`. Comptez une trentaine de minutes, configuration des sources comprise.

- [1. Prérequis](#1-prérequis)
- [2. Installation automatique](#2-installation-automatique)
- [3. Ce que fait install.sh (installation manuelle)](#3-ce-que-fait-installsh-installation-manuelle)
- [4. Certificat HTTPS](#4-certificat-https)
- [5. Comptes de connexion](#5-comptes-de-connexion)
- [6. Monter les partages réseau](#6-monter-les-partages-réseau)
- [7. Export Active Directory](#7-export-active-directory)
- [8. Vérifier que tout tourne](#8-vérifier-que-tout-tourne)
- [9. Mettre à jour](#9-mettre-à-jour)
- [10. Désinstaller](#10-désinstaller)
- [11. Dépannage](#11-dépannage)

## 1. Prérequis

| Élément | Détail |
|---|---|
| Serveur | VM Debian 12 / Ubuntu 22.04+ dédiée, 1 vCPU, 2 Go de RAM, 10 Go de disque |
| Réseau | Le serveur doit joindre GLPI (HTTPS), un contrôleur de domaine (LDAPS 636), les serveurs à surveiller (ping + ports TCP) et les partages (SMB 445) |
| Python | 3.10 ou plus récent (fourni par les distributions ci-dessus) |
| GLPI | Version 10 avec l'API REST activée (facultatif si vous n'utilisez pas les onglets GLPI) |
| Active Directory | Un compte de service en lecture seule (facultatif) |
| Nom DNS | Un nom pour le serveur, ex. `itlens.corp.example.local` |

## 2. Installation automatique

```bash
git clone https://github.com/Kyriann/ITLens.git
cd ITLens
sudo ITLENS_NETWORKS="10.0.0.0/24 10.0.1.0/24" ITLENS_SERVER_NAME="itlens.corp.example.local" ./install.sh
```

| Variable | Rôle | Défaut |
|---|---|---|
| `ITLENS_NETWORKS` | Réseaux autorisés à ouvrir ITLens, séparés par des espaces. **Mettez seulement vos réseaux d'administration.** | tous les réseaux privés RFC 1918 |
| `ITLENS_SERVER_NAME` | Nom DNS du serveur (vhost et certificat) | `hostname -f` |
| `ITLENS_ADMIN_USER` | Premier compte de connexion | `admin` |

Le script demande le mot de passe du premier compte, puis affiche l'adresse du site : `https://itlens.corp.example.local/itlens/`.

À ce stade le site s'ouvre, mais la plupart des onglets sont vides : il reste à renseigner les sources dans [CONFIGURATION.md](CONFIGURATION.md).

## 3. Ce que fait install.sh (installation manuelle)

Si vous préférez tout faire à la main, ou pour savoir ce qui a été modifié sur le serveur :

**Paquets**

```bash
sudo apt install apache2 apache2-utils python3 python3-requests python3-cryptography \
  python3-ldap3 iputils-ping openssl cifs-utils rsync
sudo a2enmod ssl headers cgid alias
```

**Arborescence et droits**

| Chemin | Propriétaire | Droits | Contenu |
|---|---|---|---|
| `/opt/itlens/python/` | root:root | 755 / fichiers 644 | Scripts Python (jamais modifiables par Apache) |
| `/opt/itlens/cgi-bin/` | root:www-data | 750 | CGI `refresh.py`, `scan.py`, `spares.py` |
| `/opt/itlens/json/` | www-data:www-data | 750 / fichiers 640 | JSON générés + fichiers de configuration JSON |
| `/opt/itlens/sync/` | www-data:www-data | 750 | Dépôt de l'export AD s'il vient d'un autre serveur |
| `/opt/itlens/itlens.env` | root:www-data | 640 | Configuration et secrets (jetons GLPI) |
| `/var/www/itlens/` | root:root | 755 / fichiers 644 | Front statique |
| `/var/log/itlens/` | www-data:www-data | 750 | Journaux des tâches cron |

Principe : **www-data n'écrit que dans `json/` et `sync/`**. Une faille dans un CGI ne permet donc ni de modifier un script lancé par cron, ni le front. `scripts/droits.sh` remet tout ceci d'aplomb à tout moment (`sudo bash scripts/droits.sh`).

**Copie des fichiers**

```bash
sudo cp python/*.py /opt/itlens/python/
sudo cp cgi-bin/*.py /opt/itlens/cgi-bin/
sudo cp -r web/. /var/www/itlens/
sudo cp config/itlens.env.example /opt/itlens/itlens.env
sudo cp config/servers_config.example.json /opt/itlens/json/servers_config.json
sudo cp config/backups_config.example.json /opt/itlens/json/backups_config.json
sudo cp config/certs_services.example.json /opt/itlens/json/certs_services.json
sudo cp config/spares.example.json /opt/itlens/json/spares.json
sudo bash scripts/droits.sh
```

**Apache** : copier `config/apache/itlens.conf.example` vers `/etc/apache2/sites-available/itlens.conf`, adapter `ServerName`, les chemins du certificat et **toutes** les lignes `Require ip`, puis :

```bash
sudo a2ensite itlens
sudo apachectl configtest && sudo systemctl reload apache2
```

> Plusieurs réseaux autorisés : écrivez-les **sur la même ligne** (`Require ip 10.0.0.0/24 10.0.1.0/24`). Deux lignes `Require ip` dans un `<RequireAll>` seraient exigées en même temps, et personne ne passerait.

**Cron** : copier `config/cron/itlens.cron` vers `/etc/cron.d/itlens` (propriétaire root, droits 644).

## 4. Certificat HTTPS

`install.sh` crée un certificat **auto-signé** valable 825 jours dans `/etc/ssl/itlens/`, pour que le site fonctionne tout de suite. Le navigateur affichera un avertissement : remplacez-le par un certificat signé par votre autorité interne (AD CS par exemple) ou publique.

```bash
# Clé et demande de certificat générées sur le serveur (la clé ne le quitte jamais)
sudo openssl req -new -newkey rsa:3072 -nodes \
  -keyout /etc/ssl/itlens/itlens.key -out /tmp/itlens.csr \
  -subj "/CN=itlens.corp.example.local" \
  -addext "subjectAltName=DNS:itlens.corp.example.local"
sudo chmod 600 /etc/ssl/itlens/itlens.key
# Faire signer /tmp/itlens.csr par votre CA (modèle « Serveur Web »), puis :
sudo cp itlens.crt /etc/ssl/itlens/itlens.crt
sudo systemctl reload apache2
```

Pensez à ajouter `itlens.corp.example.local:443` dans `certs_services.json` : ITLens surveillera alors l'expiration de son propre certificat.

## 5. Comptes de connexion

Les comptes sont ceux du fichier `/etc/apache2/.htpasswd-itlens` (mots de passe bcrypt). Tous les comptes ont les mêmes droits.

```bash
sudo htpasswd -B /etc/apache2/.htpasswd-itlens prenom.nom    # ajouter ou changer un mot de passe
sudo htpasswd -D /etc/apache2/.htpasswd-itlens prenom.nom    # supprimer
```

Les modifications du stock de disques sont tracées avec le nom du compte dans `/opt/itlens/json/spares_history.jsonl`.

## 6. Monter les partages réseau

Les onglets Sauvegardes, Certificats (partie fichiers) et Archives PST lisent des dossiers **montés localement en lecture seule**. Exemple pour des partages Windows (SMB) :

```bash
# Identifiants d'un compte de service en lecture seule sur les partages
sudo tee /etc/itlens-cifs-creds >/dev/null <<'EOF'
username=svc-itlens
password=a_remplacer
domain=CORP
EOF
sudo chmod 600 /etc/itlens-cifs-creds
sudo mkdir -p /mnt/backups /mnt/certs /mnt/pst-archives
```

Lignes à ajouter dans `/etc/fstab` (adapter le serveur et les noms de partage) :

```
//srv-files/sauvegardes   /mnt/backups       cifs  credentials=/etc/itlens-cifs-creds,uid=www-data,gid=www-data,ro,file_mode=0640,dir_mode=0750,_netdev,nofail  0 0
//srv-files/it/certs      /mnt/certs         cifs  credentials=/etc/itlens-cifs-creds,uid=www-data,gid=www-data,ro,file_mode=0640,dir_mode=0750,_netdev,nofail  0 0
//srv-files/archives-pst  /mnt/pst-archives  cifs  credentials=/etc/itlens-cifs-creds,uid=www-data,gid=www-data,ro,file_mode=0640,dir_mode=0750,_netdev,nofail  0 0
```

```bash
sudo mount -a && ls /mnt/backups
```

`ro` garantit qu'ITLens ne peut rien modifier sur le partage ; `nofail` évite qu'un partage indisponible bloque le démarrage du serveur.

> **Gardez une copie de `/etc/fstab`** avant de le modifier (`sudo cp /etc/fstab /etc/fstab.bak`). Un fstab supprimé ou cassé peut laisser le système en lecture seule au redémarrage.

## 7. Export Active Directory

L'onglet « Comptes AD à risque » lit le fichier produit par `glpi-server/export_ad_last_logon.py`. Deux façons de le faire tourner :

**A. Sur le serveur ITLens (le plus simple)**

```bash
sudo mkdir -p /opt/itlens/ad-export
sudo cp glpi-server/export_ad_last_logon.py /opt/itlens/ad-export/
sudo cp config/ad-export.env.example /opt/itlens/ad-export/ad-export.env
sudo chown -R root:www-data /opt/itlens/ad-export && sudo chmod 750 /opt/itlens/ad-export
sudo chmod 640 /opt/itlens/ad-export/ad-export.env
sudo nano /opt/itlens/ad-export/ad-export.env      # AD_HOST, AD_BIND_DN, AD_BIND_PASSWORD, AD_BASE_DN...
```

Puis décommentez la ligne « Export AD » de `/etc/cron.d/itlens`. Laissez `AD_LAST_LOGON_OUT` et `AD_RISK_FILE` (dans `itlens.env`) sur le même chemin.

**B. Sur un autre serveur** (par exemple celui de GLPI, s'il est le seul autorisé à interroger l'AD) : lancez-y le script par cron, puis envoyez le fichier vers `/opt/itlens/sync/` avec `rsync` et une clé SSH limitée à ce dossier (`rrsync -wo /opt/itlens/sync` dans le `authorized_keys` de www-data).

Droits nécessaires dans l'AD : voir [CONFIGURATION.md](CONFIGURATION.md#comptes-ad-à-risque).

## 8. Vérifier que tout tourne

```bash
# Lancer un générateur à la main : TOUJOURS en www-data, jamais en root
sudo -u www-data bash -c 'cd /opt/itlens/python && set -a && . ../itlens.env && set +a && python3 check_servers.py --out /opt/itlens/json/servers.json'

# Dernières lignes des journaux cron
sudo tail -n 20 /var/log/itlens/*.log

# Fichiers générés et leur date
ls -l /opt/itlens/json/
```

Dans le navigateur, la pastille en haut à droite indique l'âge des données (orange au-delà de 90 minutes).

## 9. Mettre à jour

```bash
cd ITLens
git pull
sudo ./install.sh
```

Le code et le front sont remplacés ; `itlens.env`, les JSON de configuration, `config.js`, le vhost, le certificat, les comptes et le cron sont conservés. Comparez vos fichiers avec les nouveaux exemples de `config/` pour repérer d'éventuels nouveaux réglages. Rechargez la page avec Ctrl+F5.

## 10. Désinstaller

```bash
sudo a2dissite itlens && sudo systemctl reload apache2
sudo rm -f /etc/cron.d/itlens /etc/apache2/sites-available/itlens.conf /etc/apache2/.htpasswd-itlens
sudo rm -rf /opt/itlens /var/www/itlens /var/log/itlens /etc/ssl/itlens
# Partages : retirer les lignes ajoutées dans /etc/fstab, puis
sudo umount /mnt/backups /mnt/certs /mnt/pst-archives
```

## 11. Dépannage

| Symptôme | Cause probable | Solution |
|---|---|---|
| **403 Forbidden** sur la page ou un bouton | Votre poste n'est pas dans un réseau `Require ip` | Ajouter votre réseau, sur la même ligne, dans **tous** les blocs du vhost |
| **500** au clic sur « Rafraîchir » | CGI non exécutable ou fins de ligne Windows (CRLF) | `sudo bash scripts/droits.sh` (corrige droits et CRLF) |
| Données qui ne se mettent plus à jour (« données anciennes ») | Un script a été lancé en root : le JSON ou le journal appartient à root et le cron www-data ne peut plus écrire | `sudo chown www-data:www-data /opt/itlens/json/* /var/log/itlens/*`, et lancer les scripts avec `sudo -u www-data` |
| « Rafraîchir » signale un échec | Un module est mal configuré ou absent | Lire `/var/log/apache2/error.log` ; ajouter les modules inutilisés à `ITLENS_DISABLED` |
| Onglet vide « … introuvable » | JSON jamais généré, ou `Alias` manquant dans le vhost | Lancer le script à la main (section 8), vérifier les `Alias /itlens/*.json` |
| Postes tous « hors ligne » | ICMP bloqué par le pare-feu des postes, ou mauvais suffixe DNS | Vérifier `DASHBOARD_PING_DOMAIN`, autoriser l'ICMP depuis le serveur ITLens |
| Certificats : « Pas un point de montage » | Partage non monté | `sudo mount -a`, vérifier `/etc/fstab` |
| GLPI : erreur SSL | CA interne inconnue | Installer la CA dans `/usr/local/share/ca-certificates/` puis `sudo update-ca-certificates` ; garder `REQUESTS_CA_BUNDLE` dans `itlens.env` |
