#!/usr/bin/env bash
# Lance ITLens en mode démo, avec des données 100 % factices :
# aucun GLPI, aucun Active Directory, aucun partage réseau nécessaire.
#   ./demo/run_demo.sh            puis ouvrir http://localhost:8080/
#   PORT=9000 ./demo/run_demo.sh  pour un autre port
# Identifiant / mot de passe : n'importe quelle valeur (pas d'authentification en démo).
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${PORT:-8080}"
WWW="demo/www"
rm -rf "$WWW"
mkdir -p "$WWW"
cp -r web/. "$WWW/"
python3 demo/generate_demo_data.py --out "$WWW"
echo
echo "ITLens (démo) : http://localhost:${PORT}/   (Ctrl+C pour arrêter)"
echo "Les boutons « Rafraîchir », « Scanner les ports » et +/- des spares ne fonctionnent pas en démo (pas de CGI)."
cd "$WWW"
exec python3 -m http.server "$PORT" --bind 127.0.0.1
