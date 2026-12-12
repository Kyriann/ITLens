#!/usr/bin/env bash
# =====================================================================
# install.sh : installe (ou met à jour) ITLens sur Debian 12 / Ubuntu 22.04+
#
#   sudo ITLENS_NETWORKS="10.0.0.0/24 10.0.1.0/24" ./install.sh
#
# Variables facultatives :
#   ITLENS_NETWORKS     réseaux autorisés à ouvrir ITLens (défaut : réseaux privés RFC 1918)
#   ITLENS_SERVER_NAME  nom DNS du serveur (défaut : hostname -f)
#   ITLENS_ADMIN_USER   premier compte de connexion (défaut : admin)
#
# Relançable sans risque : vos fichiers de configuration existants
# (itlens.env, *.json de configuration, vhost, htpasswd, config.js)
# ne sont jamais écrasés ; seuls le code et le front sont remplacés.
# =====================================================================
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "À lancer en root (sudo ./install.sh)"; exit 1; }
cd "$(dirname "$0")"
SRC="$(pwd)"
NETWORKS="${ITLENS_NETWORKS:-10.0.0.0/8 172.16.0.0/12 192.168.0.0/16}"
SERVER_NAME="${ITLENS_SERVER_NAME:-$(hostname -f 2>/dev/null || hostname)}"
ADMIN_USER="${ITLENS_ADMIN_USER:-admin}"

step() { echo; echo "==> $*"; }
copy_if_absent() {  # copy_if_absent <source> <destination> <owner:group> <mode>
  if [ -e "$2" ]; then echo "    conservé : $2"; else install -o "${3%%:*}" -g "${3##*:}" -m "$4" "$1" "$2"; echo "    créé     : $2"; fi
}

step "Paquets"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq apache2 apache2-utils python3 python3-requests python3-cryptography \
  python3-ldap3 iputils-ping openssl cifs-utils rsync >/dev/null
a2enmod -q ssl headers cgid alias >/dev/null

step "Arborescence"
install -d -o root -g root -m 755 /opt/itlens /opt/itlens/python /var/www/itlens
install -d -o root -g www-data -m 750 /opt/itlens/cgi-bin
install -d -o www-data -g www-data -m 750 /opt/itlens/json /opt/itlens/sync /var/log/itlens

step "Code (remplacé à chaque installation)"
install -o root -g root -m 644 "$SRC"/python/*.py /opt/itlens/python/
install -o root -g www-data -m 750 "$SRC"/cgi-bin/*.py /opt/itlens/cgi-bin/
sed -i 's/\r$//' /opt/itlens/python/*.py /opt/itlens/cgi-bin/*.py
find /var/www/itlens -mindepth 1 ! -name config.js -delete
cp -r "$SRC"/web/. /var/www/itlens/
chown -R root:root /var/www/itlens; find /var/www/itlens -type d -exec chmod 755 {} +; find /var/www/itlens -type f -exec chmod 644 {} +

step "Configuration (jamais écrasée)"
# config.js : le front vient d'être recopié, on restaure la version locale si elle existait
if [ -e /opt/itlens/config.js ]; then cp /opt/itlens/config.js /var/www/itlens/config.js; else cp "$SRC"/web/config.js /opt/itlens/config.js; fi
copy_if_absent "$SRC"/config/itlens.env.example /opt/itlens/itlens.env root:www-data 640
# Listes de serveurs et de services volontairement VIDES au départ : rien n'est
# contacté sur le réseau tant que vous ne les avez pas remplies (voir config/*.example.json).
echo '{"servers": []}' > /tmp/itlens-empty-servers.json; echo '[]' > /tmp/itlens-empty-services.json
copy_if_absent /tmp/itlens-empty-servers.json /opt/itlens/json/servers_config.json www-data:www-data 640
copy_if_absent /tmp/itlens-empty-services.json /opt/itlens/json/certs_services.json www-data:www-data 640
rm -f /tmp/itlens-empty-servers.json /tmp/itlens-empty-services.json
copy_if_absent "$SRC"/config/backups_config.example.json /opt/itlens/json/backups_config.json www-data:www-data 640
copy_if_absent "$SRC"/config/spares.example.json /opt/itlens/json/spares.json www-data:www-data 640

step "Certificat HTTPS"
if [ ! -e /etc/ssl/itlens/itlens.crt ]; then
  install -d -m 700 /etc/ssl/itlens
  openssl req -x509 -newkey rsa:3072 -nodes -days 825 -subj "/CN=${SERVER_NAME}" \
    -addext "subjectAltName=DNS:${SERVER_NAME}" \
    -keyout /etc/ssl/itlens/itlens.key -out /etc/ssl/itlens/itlens.crt 2>/dev/null
  chmod 600 /etc/ssl/itlens/itlens.key
  echo "    certificat AUTO-SIGNÉ créé : remplacez-le par un certificat de votre CA (voir docs/INSTALLATION.md)"
else
  echo "    conservé : /etc/ssl/itlens/itlens.crt"
fi

step "Apache"
if [ ! -e /etc/apache2/sites-available/itlens.conf ]; then
  sed -e "s#srv-itlens.corp.example.local#${SERVER_NAME}#g" \
      -e "s#Require ip 10.0.0.0/24#Require ip ${NETWORKS}#g" \
      "$SRC"/config/apache/itlens.conf.example > /etc/apache2/sites-available/itlens.conf
  echo "    créé : /etc/apache2/sites-available/itlens.conf (réseaux autorisés : ${NETWORKS})"
else
  echo "    conservé : /etc/apache2/sites-available/itlens.conf"
fi
if [ ! -e /etc/apache2/.htpasswd-itlens ]; then
  if [ -t 0 ]; then
    echo "    mot de passe du compte « ${ADMIN_USER} » :"
    htpasswd -B -c /etc/apache2/.htpasswd-itlens "$ADMIN_USER"
  else
    echo "    !! aucun compte créé (pas de terminal). Plus tard : sudo htpasswd -B -c /etc/apache2/.htpasswd-itlens admin"
    touch /etc/apache2/.htpasswd-itlens
  fi
  chown root:www-data /etc/apache2/.htpasswd-itlens; chmod 640 /etc/apache2/.htpasswd-itlens
fi
a2ensite -q itlens >/dev/null
apachectl configtest
systemctl reload apache2 2>/dev/null || apachectl -k graceful 2>/dev/null || apachectl start

step "Cron"
copy_if_absent "$SRC"/config/cron/itlens.cron /etc/cron.d/itlens root:root 644

echo
echo "ITLens est installé : https://${SERVER_NAME}/itlens/"
echo "Étapes suivantes : renseigner /opt/itlens/itlens.env et les fichiers /opt/itlens/json/*.json"
echo "(docs/CONFIGURATION.md). Les tâches cron prennent le relais dès que la configuration est en place."
