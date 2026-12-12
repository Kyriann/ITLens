#!/bin/bash
# droits.sh — proprietaires et droits de tout le dashboard sur srv-itlens.
# A lancer en root apres la copie des fichiers :  sudo bash droits.sh
# Idempotent : on peut le relancer apres chaque mise a jour.
#
# Principe : www-data (Apache, CGI, rsync) n'ecrit QUE dans json/ et sync/.
# Tout ce qui est execute (scripts, CGI, front) appartient a root et n'est
# pas modifiable par www-data : une faille dans un CGI ne peut donc pas
# modifier un script lance par un cron, ni le front.
set -u

ok()   { echo "  ok   $*"; }
skip() { echo "  --   $* (absent, ignore)"; }

# Applique proprietaire + droits si le chemin existe
set_perm() {  # set_perm <owner:group> <mode> <chemin>
  if [ -e "$3" ]; then chown "$1" "$3" && chmod "$2" "$3" && ok "$2 $1 $3"; else skip "$3"; fi
}

echo "== Racine /opt/itlens"
set_perm root:root 755 /opt/itlens

echo "== Scripts Python (lus par python3, jamais modifiables par www-data)"
set_perm root:root 755 /opt/itlens/python
find /opt/itlens/python -type f -name '*.py' -exec sed -i 's/\r$//' {} + 2>/dev/null
find /opt/itlens/python -type f -exec chown root:root {} + -exec chmod 644 {} +
find /opt/itlens/python -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null
ok "644 root:root /opt/itlens/python/*"

echo "== CGI (executes par Apache en www-data : lecture + execution, pas d'ecriture)"
set_perm root:www-data 750 /opt/itlens/cgi-bin
for f in /opt/itlens/cgi-bin/*.py; do
  [ -e "$f" ] || continue
  sed -i 's/\r$//' "$f"
  set_perm root:www-data 750 "$f"
done

echo "== JSON generes (seul dossier ecrit par les generateurs, refresh et scan)"
set_perm www-data:www-data 750 /opt/itlens/json
find /opt/itlens/json -type f -exec chown www-data:www-data {} + -exec chmod 640 {} +
ok "640 www-data:www-data /opt/itlens/json/*"

echo "== Depot rsync depuis SRV-GLPI"
set_perm www-data:www-data 750 /opt/itlens/sync
find /opt/itlens/sync -type f -exec chown www-data:www-data {} + -exec chmod 640 {} +
ok "640 www-data:www-data /opt/itlens/sync/*"

echo "== Secrets"
set_perm root:www-data 640 /opt/itlens/itlens.env          # lu par refresh.py (www-data)
set_perm root:root     600 /etc/itlens-cifs-creds               # lu par mount (root) seulement
set_perm root:www-data 640 /etc/apache2/.htpasswd-itlens      # lu par Apache
set_perm root:root     600 /etc/ssl/itlens/itlens.key        # lu par Apache au demarrage (root)
set_perm root:root     644 /etc/ssl/itlens/itlens.crt
set_perm root:root     644 /etc/apache2/sites-available/itlens.conf

echo "== Front (servi par Apache, lecture seule pour www-data)"
set_perm root:root 755 /var/www
set_perm root:root 755 /var/www/itlens
find /var/www/itlens -type d -exec chown root:root {} + -exec chmod 755 {} +
find /var/www/itlens -type f -exec chown root:root {} + -exec chmod 644 {} +
ok "dossiers 755 / fichiers 644 root:root /var/www/itlens"
# Restes de l'ancien emplacement de reports.json
rm -f /var/www/itlens/reports.json.lock /var/www/itlens/reports.json.tmp

echo "== Cle SSH du rsync (home de www-data = /var/www)"
# root proprietaire : www-data ne peut pas y ajouter sa propre cle.
set_perm root:root 755 /var/www/.ssh
set_perm root:root 644 /var/www/.ssh/authorized_keys

echo "== Journaux"
if [ -d /var/log/itlens ]; then
  chmod 750 /var/log/itlens && ok "750 /var/log/itlens (proprietaire inchange : $(stat -c %U:%G /var/log/itlens))"
fi

echo
echo "== Verification : fichiers modifiables par www-data hors json/ et sync/ (doit etre vide)"
su -s /bin/sh www-data -c '
  find /opt/itlens /var/www -writable 2>/dev/null \
    | grep -v -e "^/opt/itlens/json" -e "^/opt/itlens/sync"
' || true
echo "== Fin"
