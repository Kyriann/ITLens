# ITLens

**Un tableau de bord web pour garder un œil sur un petit parc informatique** : postes, utilisateurs, comptes Active Directory à risque, sauvegardes, certificats, état des serveurs, licences, téléphones, archives PST, scans de ports et disques de rechange.

![Vue d'ensemble d'ITLens](docs/screenshots/01-vue-ensemble.png)

> [!WARNING]
> **ITLens est un proof of concept.** Il a été écrit pour les besoins d'un service informatique de PME (une quinzaine de serveurs, une centaine de postes) puis nettoyé pour être partagé. Il fonctionne, mais :
>
> - il n'a été utilisé que dans **un seul environnement** (GLPI 10, Active Directory Windows Server, Apache sur Debian/Ubuntu) ;
> - il n'a **pas de tests automatisés** ni de garantie de compatibilité entre versions ;
> - l'interface et la documentation sont **en français** ;
> - certains onglets (cartographie réseau, disques de rechange) demandent d'**éditer des fichiers à la main**.
>
> Prenez-le comme une base à adapter, pas comme un produit fini. Les retours et contributions sont bienvenus.

## Sommaire

- [Ce que fait ITLens](#ce-que-fait-itlens)
- [Essayer en une minute (mode démo)](#essayer-en-une-minute-mode-démo)
- [Comment ça marche](#comment-ça-marche)
- [Installation](#installation)
- [Configuration](#configuration)
- [Sécurité](#sécurité)
- [Arborescence du dépôt](#arborescence-du-dépôt)
- [Limites connues](#limites-connues)
- [Licence](#licence)

## Ce que fait ITLens

ITLens ne remplace aucun outil : il **lit** ce qui existe déjà (GLPI, Active Directory, partages de sauvegarde, certificats, réseau) et le rassemble sur une seule page, avec un panneau « Points d'attention » qui liste ce qui demande une action.

| Onglet | Source | Ce qu'on y voit |
|---|---|---|
| **Vue d'ensemble** | tout | Chiffres clés, points d'attention triés par gravité, tendance du parc |
| **Postes** | GLPI (API REST) + ping | Ancienneté du dernier inventaire (vert ≤ 30 j, orange ≤ 60 j, rouge au-delà), utilisateur, en ligne / hors ligne, tickets ouverts |
| **Utilisateurs** | GLPI | Comptes synchronisés depuis l'annuaire, postes attribués, tickets |
| **Téléphones** | GLPI | Modèle, numéro, forfait, âge, statut |
| **Licences** | GLPI | Nombre de licences, coût unitaire et annuel, fournisseur |
| **Comptes AD à risque** | Active Directory (LDAPS) | Privilégiés dormants, désactivés mais privilégiés, kerberoastable, AS-REP roastable, mot de passe trop ancien ou qui n'expire jamais, adminCount orphelin |
| **Sauvegardes** | dossiers de sauvegarde (partage monté) | Date et taille du dernier passage, retards, snapshots Hyper-V anciens |
| **Certificats** | services TLS en direct + dossier de certificats | Jours restants, expirés, J-60 / J-90, nom absent du SAN, émetteur inconnu, clé trop courte |
| **Archives PST** | dossier d'archives des anciens collaborateurs | Date de suppression prévue selon la durée de rétention |
| **Scans** | depuis la fiche d'un poste | Scan des ports TCP courants d'un poste (réseaux privés uniquement) |
| **Serveurs** | ping + ports TCP + `df` | Joignable, ports attendus fermés, latence, disque presque plein |
| **Disques spares** | fichier JSON édité depuis l'interface | Stock de disques de rechange par référence, comparé aux disques en production |
| **Infrastructure** | schéma SVG statique | Cartographie réseau (à redessiner pour votre réseau), avec l'état des serveurs en pastille |

Autres détails : recherche globale (touche `/`), tris et filtres sur toutes les listes, export CSV, thème clair / sombre, ordre des onglets personnalisable, rechargement automatique, affichage mobile.

<details>
<summary><strong>Voir toutes les captures d'écran</strong> (données entièrement factices)</summary>

| | |
|---|---|
| ![Thème clair](docs/screenshots/02-theme-clair.png) Thème clair | ![Postes](docs/screenshots/03-postes.png) Postes |
| ![Utilisateurs](docs/screenshots/04-utilisateurs.png) Utilisateurs | ![Comptes AD à risque](docs/screenshots/05-comptes-ad-a-risque.png) Comptes AD à risque |
| ![Sauvegardes](docs/screenshots/06-sauvegardes.png) Sauvegardes | ![Certificats](docs/screenshots/07-certificats.png) Certificats |
| ![Serveurs](docs/screenshots/08-serveurs.png) Serveurs | ![Licences](docs/screenshots/09-licences.png) Licences |
| ![Téléphones](docs/screenshots/10-telephones.png) Téléphones | ![Archives PST](docs/screenshots/11-archives-pst.png) Archives PST |
| ![Scans](docs/screenshots/12-scans.png) Scans | ![Disques spares](docs/screenshots/13-disques-spares.png) Disques spares |
| ![Infrastructure](docs/screenshots/14-infrastructure.png) Infrastructure | |

</details>

## Essayer en une minute (mode démo)

Le mode démo génère un jeu de données **100 % inventé** (personnes, machines, adresses) en faisant tourner les vrais scripts sur un faux GLPI, un faux Active Directory et de faux partages. Aucun serveur n'est contacté.

Prérequis : Python 3.10 ou plus récent, avec `requests` et `cryptography` (`sudo apt install python3-requests python3-cryptography`, ou `pip install requests cryptography`).

```bash
git clone https://github.com/Kyriann/ITLens.git
cd ITLens
./demo/run_demo.sh
```

Ouvrez ensuite <http://localhost:8080/> et connectez-vous avec n'importe quel identifiant (il n'y a pas d'authentification en démo). Les boutons qui écrivent côté serveur (« Rafraîchir », « Scanner les ports », +/− des disques) ne fonctionnent pas en démo.

## Comment ça marche

ITLens est volontairement simple : **pas de base de données, pas de framework, pas de build**.

```
                      ┌────────────────────────── serveur ITLens (Debian/Ubuntu) ──────────────────────────┐
  GLPI (API REST) ───►│ generate_dashboard_data.py ─┐                                                       │
  Active Directory ──►│ export_ad_last_logon.py ────┤                                                       │
  Partage sauvegardes►│ generate_backups_data.py ───┤   cron (www-data)     /opt/itlens/json/*.json        │
  Certificats / TLS ─►│ scan_certs.py ──────────────┼──────────────────────►  data.json, backups.json,     │
  Archives PST ──────►│ scan_pst.py ────────────────┤                        certs.json, servers.json...   │
  Serveurs (ping/TCP)►│ check_servers.py ───────────┘                                │                     │
                      │                                                              ▼                     │
                      │ Apache (HTTPS, Basic Auth, filtre IP) ── /itlens/ ── index.html + dashboard.js     │
                      │        └─ CGI : refresh.py (Rafraîchir), scan.py (scan de ports), spares.py (+/−)  │
                      └────────────────────────────────────────────────────────────────────────────────────┘
```

1. Des **scripts Python** (bibliothèque standard + `requests`, `cryptography`, `ldap3`) lisent chaque source et écrivent un fichier JSON. Ils tournent par **cron**, en lecture seule partout : aucun ne modifie GLPI, l'AD ou les partages.
2. **Apache** sert une page statique (`index.html`, `dashboard.js`, `dashboard.css`) et les JSON, derrière HTTPS, une authentification Basic et une liste de réseaux autorisés.
3. Le navigateur lit les JSON et affiche tout. Trois petits **CGI** permettent de relancer les scripts à la demande, de scanner les ports d'un poste et de modifier le stock de disques.

## Installation

Sur un serveur **Debian 12 ou Ubuntu 22.04/24.04** dédié (une VM avec 1 vCPU et 2 Go de RAM suffit) :

```bash
git clone https://github.com/Kyriann/ITLens.git
cd ITLens
sudo ITLENS_NETWORKS="10.0.0.0/24" ./install.sh
```

Le script installe les paquets, crée l'arborescence et les droits, configure Apache (HTTPS avec un certificat auto-signé provisoire), crée le premier compte de connexion et installe les tâches cron. Il est relançable : il ne réécrit jamais vos fichiers de configuration.

Le site est ensuite sur `https://<votre-serveur>/itlens/`.

👉 Guide pas à pas, installation manuelle, mise à jour et désinstallation : **[docs/INSTALLATION.md](docs/INSTALLATION.md)**

## Configuration

Tout se règle dans quelques fichiers, sans toucher au code :

| Fichier | Rôle |
|---|---|
| `/opt/itlens/itlens.env` | Accès GLPI, chemins des partages, réglages des modules ([exemple](config/itlens.env.example)) |
| `/opt/itlens/json/servers_config.json` | Serveurs à surveiller et ports attendus ([exemple](config/servers_config.example.json)) |
| `/opt/itlens/json/backups_config.json` | Dossiers de sauvegarde et seuils d'alerte ([exemple](config/backups_config.example.json)) |
| `/opt/itlens/json/certs_services.json` | Services TLS dont on lit le certificat ([exemple](config/certs_services.example.json)) |
| `/opt/itlens/json/spares.json` | Stock de disques de rechange ([exemple](config/spares.example.json)) |
| `/var/www/itlens/config.js` | Onglets à masquer ([exemple](web/config.js)) |
| `ad-export.env` | Accès LDAPS pour l'export Active Directory ([exemple](config/ad-export.env.example)) |

**Chaque module est facultatif.** Vous n'avez pas GLPI, pas d'archives PST ou pas de disques de rechange ? Masquez l'onglet dans `config.js`, ajoutez le module à `ITLENS_DISABLED` et commentez sa ligne dans `/etc/cron.d/itlens`.

👉 Réglage de chaque module, droits à donner dans GLPI et dans l'AD : **[docs/CONFIGURATION.md](docs/CONFIGURATION.md)**

## Sécurité

ITLens est fait pour un **réseau d'administration interne**. Il ne doit jamais être exposé sur Internet.

- HTTPS obligatoire, authentification Basic (mots de passe bcrypt), filtre par adresse IP, en-têtes de durcissement et Content-Security-Policy stricte.
- Comptes de service **en lecture seule** pour GLPI et l'AD ; LDAPS avec vérification du certificat.
- Les CGI exigent un en-tête anti-CSRF, valident toutes les entrées et ne tournent jamais en root.
- Le scan de ports n'accepte que des noms de poste et des adresses de réseaux privés.

Voir **[SECURITY.md](SECURITY.md)** pour le modèle de sécurité, les limites connues, les recommandations de déploiement et la façon de signaler une vulnérabilité.

## Arborescence du dépôt

```
ITLens/
├── install.sh                 Installation / mise à jour sur Debian/Ubuntu
├── web/                       Front statique : index.html, dashboard.js, dashboard.css, config.js, polices
├── python/                    Générateurs de JSON (lancés par cron) + worker du scan de ports
├── cgi-bin/                   refresh.py, scan.py, spares.py (appelés par Apache)
├── glpi-server/               export_ad_last_logon.py (export AD) et glpi_ad_reconcile.py (optionnel)
├── config/                    Exemples de configuration : .env, JSON, vhost Apache, cron
├── scripts/droits.sh          Remise à plat des propriétaires et des droits
├── demo/                      Mode démo : générateur de données factices + serveur local
└── docs/                      Installation, configuration, captures d'écran
```

## Limites connues

- **Interface en français uniquement.**
- **Cartographie réseau** : c'est un SVG dessiné à la main dans `index.html`, à refaire pour votre réseau (ou à masquer).
- **Authentification** : Basic Auth d'Apache, sans gestion de rôles ; tous les comptes voient et peuvent tout faire.
- **Postes en ligne** : ping ICMP depuis le serveur ITLens, donc faussé si le pare-feu des postes bloque l'ICMP.
- **Taille du parc** : pensé pour quelques centaines de postes ; au-delà, la génération de `data.json` (un appel API par poste pour les tickets) devient lente.
- **Sauvegardes** : ITLens ne fait aucune sauvegarde, il regarde seulement les dates et tailles des fichiers déjà présents.
- **Pas de tests automatisés.**

## Licence

[MIT](LICENSE). Utilisez, modifiez et redistribuez librement, sans garantie.

Les polices IBM Plex fournies dans `web/fonts/` sont sous licence [SIL Open Font License 1.1](web/fonts/OFL.txt).
