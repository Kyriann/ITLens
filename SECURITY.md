# Sécurité

ITLens affiche des informations sensibles (comptes à risque, ports ouverts, état des sauvegardes). Il est conçu pour un **réseau d'administration interne** et ne doit **jamais être exposé sur Internet**.

## Signaler une vulnérabilité

Merci de ne pas ouvrir d'issue publique pour une faille. Utilisez le signalement privé de GitHub (onglet **Security > Report a vulnerability** du dépôt). Comme il s'agit d'un projet personnel en proof of concept, aucun délai de correction n'est garanti.

## Modèle de sécurité

| Couche | Mesure |
|---|---|
| Transport | HTTPS uniquement (le port 80 redirige), TLS 1.2 / 1.3, HSTS |
| Accès | Filtre `Require ip` sur toutes les URL + authentification Basic d'Apache (mots de passe bcrypt) sur les JSON et les CGI |
| Navigateur | Content-Security-Policy stricte (`script-src 'self'`, aucun domaine externe, polices servies en local), `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy: no-referrer` ; toutes les données affichées sont échappées |
| CGI | En-tête anti-CSRF `X-Requested-With` exigé et `Origin` contrôlé ; corps limité à 4 Ko ; toutes les entrées validées par liste blanche ; un seul rafraîchissement et un seul scan à la fois ; erreurs détaillées envoyées au journal Apache, jamais au navigateur |
| Système | Tout tourne en `www-data`, jamais en root ; www-data n'écrit que dans `/opt/itlens/json` et `/opt/itlens/sync` (ni le code, ni le front, ni les CGI) ; aucun `shell=True` ; arguments passés en liste |
| Sources | GLPI et Active Directory lus avec des comptes **en lecture seule** ; LDAPS avec vérification du certificat et du nom d'hôte ; partages montés en `ro` |
| Réseau | Scan de ports et contrôle des serveurs limités aux adresses privées (liste réglable) ; la cible d'un scan est résolue une seule fois puis vérifiée, pour éviter qu'un DNS piégé redirige le scan |

## Audit avant publication (décembre 2026)

Le code de ce dépôt a été relu avant sa publication. Contrôles effectués :

- relecture manuelle des trois CGI (`refresh.py`, `scan.py`, `spares.py`), du worker de scan et de tous les appels à `subprocess` ;
- recherche des insertions HTML non échappées dans `dashboard.js` ;
- analyse statique Python avec **Bandit** : 0 problème de gravité moyenne ou haute (26 remarques de gravité basse, toutes vérifiées : faux positifs sur des chaînes comme `"must_change"`, appels `subprocess` sans shell avec arguments contrôlés) ;
- installation complète sur une Ubuntu 24.04 vierge puis tests : accès sans compte refusé (401), CGI sans en-tête anti-CSRF refusés (403), cible de scan malformée refusée, aucun fichier modifiable par www-data en dehors des dossiers prévus, en-têtes HSTS et CSP présents.

### Risques résiduels et recommandations

| Gravité | Constat | Recommandation |
|---|---|---|
| Moyenne | L'authentification Basic d'Apache n'a pas de protection contre les essais de mots de passe en rafale. | Mots de passe longs ; activer la prison `apache-auth` de **fail2ban** ; garder un filtre `Require ip` restreint aux postes d'administration. |
| Moyenne | Après connexion, l'identifiant et le mot de passe sont gardés (encodés en base64, pas chiffrés) dans le `sessionStorage` de l'onglet, pour signer les requêtes suivantes. Un script injecté pourrait les lire. | Risque limité par la CSP (`script-src 'self'`) et l'échappement systématique ; le bouton « Se déconnecter » et la fermeture de l'onglet les effacent. Utiliser des comptes dédiés à ITLens, jamais un mot de passe de l'AD. |
| Moyenne | `itlens.env` (jetons GLPI) est lisible par www-data, car le CGI « Rafraîchir » relance les scripts. Une faille dans un CGI exposerait ces jetons. | Profil GLPI **en lecture seule** et client API limité à l'IP du serveur ITLens. Ne pas mettre de secret AD dans `itlens.env` (fichier séparé `ad-export.env`). |
| Faible | Pas de gestion de rôles : tout compte connecté peut relancer les scripts, lancer un scan de ports et modifier le stock de disques. | Ne créer de compte que pour l'équipe informatique. Les modifications de stock sont tracées avec le nom du compte. |
| Faible | La CSP autorise les styles en ligne (`style-src 'unsafe-inline'`), utilisés par l'interface. | Sans effet sur l'exécution de scripts ; à retirer si les styles en ligne sont un jour supprimés. |
| Faible | `install.sh` crée un certificat auto-signé. | Le remplacer par un certificat de votre CA (voir [INSTALLATION.md](docs/INSTALLATION.md#4-certificat-https)). |
| Info | `scan_certs.py` désactive volontairement la vérification TLS **pour lire** un certificat (même expiré ou auto-signé) ; rien n'est envoyé au service. | Aucune. |
| Info | `AD_USE_SSL=0` (LDAP en clair) et `GLPI_VERIFY_TLS=0` restent possibles pour les environnements de test, avec un avertissement dans les journaux. | Ne pas les utiliser en production. |
| Info | `glpi-server/glpi_ad_reconcile.py` (optionnel) **modifie GLPI** (mise à la corbeille) avec un compte API en écriture. | Ne l'utiliser qu'après plusieurs simulations sans `--apply` ; garder `MAX_DELETE_PCT` bas. |
| Info | Le mode démo (`demo/run_demo.sh`) n'a aucune authentification. | Il n'écoute que sur `127.0.0.1` ; ne jamais l'utiliser comme serveur. |

## Bonnes pratiques de déploiement

- Serveur dédié, mis à jour automatiquement (`unattended-upgrades`) : les dépendances Python viennent des paquets de la distribution.
- Accès au serveur ITLens restreint par le pare-feu aux postes d'administration.
- Comptes de service dédiés (GLPI, AD, partages), en lecture seule, avec des mots de passe propres à ITLens.
- Ne jamais copier `itlens.env`, `ad-export.env`, `.htpasswd-itlens` ou une clé privée dans un dépôt Git (le `.gitignore` les exclut).
- Scanner uniquement des machines que vous administrez.
