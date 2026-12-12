// ---------- Modules actives (config.js) ----------
// config.js (optionnel, a cote de index.html) peut desactiver des onglets :
//   window.ITLENS_CONFIG = { modules: { pst: false, spares: false } };
// Un module desactive disparait du menu et de la vue d'ensemble, et son
// fichier JSON n'est jamais demande.
const ITLENS_MODULES = Object.assign({}, (window.ITLENS_CONFIG || {}).modules);
function moduleOn(view) { return ITLENS_MODULES[view] !== false; }
function applyModules() {
  Object.keys(ITLENS_MODULES).filter(v => !moduleOn(v)).forEach(v => {
    document.querySelectorAll(`#main-nav .nav-item[data-view="${v}"], [data-view-link="${v}"]:not(.infra-node)`)
      .forEach(el => { el.style.display = 'none'; });
  });
}
document.addEventListener('DOMContentLoaded', applyModules);
if (document.readyState !== 'loading') applyModules();

// ---------- Authentification ----------
// Reutilise le meme mecanisme Basic Auth qu'Apache (voir dashboard.conf) :
// la config Apache ne protege plus que les fichiers .json, pas la page HTML
// elle-meme. On construit ici l'en-tete Authorization a la main et on le
// verifie contre data.json avant d'afficher le tableau de bord.
let authHeader = sessionStorage.getItem('dashboard_auth') || '';

// Dates affichees sans les secondes (24/11/2026 13:37).
const DT_FMT = { dateStyle: 'short', timeStyle: 'short' };

// ---------- Notifications ----------
// Remplacent les alert() du navigateur, qui bloquaient la page.
function showToast(message, level = 'crit', ms = 8000) {
  const zone = document.getElementById('toast-zone');
  if (!zone) return;
  const el = document.createElement('div');
  el.className = 'toast ' + level;
  el.setAttribute('role', level === 'crit' ? 'alert' : 'status');
  const text = document.createElement('span');
  text.textContent = message;
  const close = document.createElement('button');
  close.type = 'button';
  close.textContent = '×';
  close.title = 'Fermer';
  close.addEventListener('click', () => el.remove());
  el.append(text, close);
  zone.appendChild(el);
  if (ms) setTimeout(() => el.remove(), ms);
}

// ---------- Petits utilitaires d'affichage ----------
// Couleur de la valeur d'une carte de la vue d'ensemble.
function setStatLevel(id, level) {
  const el = document.getElementById(id);
  if (!el) return;
  el.classList.remove('is-crit', 'is-warn', 'is-ok');
  if (level) el.classList.add('is-' + level);
}

// Compteur du menu colore quand l'onglet contient des alertes.
function setNavAlert(view, level, title) {
  const el = document.getElementById('nav-' + view);
  if (!el) return;
  el.classList.remove('alert-crit', 'alert-warn');
  if (level) el.classList.add('alert-' + level);
  el.title = title || '';
}

// Fleche ↑ / ↓ sur la colonne triee (scope = tableau ou vue).
function markSort(scopeSel, sort) {
  document.querySelectorAll(scopeSel + ' th.sortable').forEach(th => {
    const on = th.dataset.sort === sort.key;
    th.classList.toggle('sorted', on);
    const arrow = th.querySelector('.arrow');
    if (arrow) arrow.textContent = on ? (sort.dir > 0 ? '↑' : '↓') : '↕';
  });
}

// ---------- Points d'attention (vue d'ensemble) ----------
// Chaque chargement (data.json, backups.json...) depose ses alertes ici,
// puis la liste est redessinee : rien n'est recalcule cote serveur.
const attention = {};
const ATT_RANK = { crit: 0, warn: 1 };

function setAttention(source, items) {
  attention[source] = items;
  renderAttention();
}

function renderAttention() {
  const body = document.getElementById('attention-body');
  if (!body) return;
  const items = Object.values(attention).flat()
    .sort((a, b) => (ATT_RANK[a.level] ?? 9) - (ATT_RANK[b.level] ?? 9));
  const crit = items.filter(i => i.level === 'crit').length;
  document.getElementById('attention-count').textContent = items.length
    ? crit + ' critique(s) · ' + (items.length - crit) + ' à surveiller'
    : '';
  if (!items.length) {
    body.innerHTML = '<div class="attention-ok"><span class="led online"></span>Rien à signaler sur les données chargées.</div>';
    return;
  }
  body.innerHTML = items.map((i, n) => `
    <div class="attention-row" data-att="${n}" tabindex="0">
      <span class="tag ${i.level}"><span class="tag-dot"></span>${i.level === 'crit' ? 'Critique' : 'À surveiller'}</span>
      <span class="att-text">${escapeHtml(i.text)}${i.sub ? `<div class="att-sub">${escapeHtml(i.sub)}</div>` : ''}</span>
      <span class="att-go">${escapeHtml(PAGE_TITLES[i.view] ? PAGE_TITLES[i.view][0] : '')} →</span>
    </div>`).join('');
  body.querySelectorAll('.attention-row').forEach(row => {
    const item = items[Number(row.dataset.att)];
    const go = () => goToView(item.view, item.bucket);
    row.addEventListener('click', go);
    row.addEventListener('keydown', e => { if (e.key === 'Enter') go(); });
  });
}

// Ouvre un onglet ; pour Postes, peut aussi poser le filtre d'anciennete.
function goToView(view, bucket) {
  if (view === 'computers' && bucket) {
    computersBucketFilter = bucket;
    document.querySelectorAll('#computers-filters .chip').forEach(c =>
      c.classList.toggle('active', c.dataset.bucket === bucket));
    renderComputers();
  }
  showView(view);
}

function plural(n, one, many) { return n + ' ' + (n > 1 ? (many || one + 's') : one); }

function authFetch(url, options = {}) {
  const headers = Object.assign({}, options.headers || {});
  if (authHeader) headers['Authorization'] = authHeader;
  // Appels aux CGI (POST) : refresh.py et scan.py refusent toute requete
  // sans cet en-tete, qu'un formulaire d'un autre site ne peut pas envoyer
  // (protection CSRF).
  if ((options.method || 'GET').toUpperCase() === 'POST') {
    headers['X-Requested-With'] = 'dashboard';
    headers['Content-Type'] = 'application/json';
  }
  return fetch(url, Object.assign({}, options, { headers }));
}

async function tryLogin(user, pass, { silent = false } = {}) {
  const header = 'Basic ' + btoa(user + ':' + pass);
  const errorEl = document.getElementById('login-error');
  const submitBtn = document.getElementById('login-submit');
  if (!silent) { submitBtn.disabled = true; errorEl.textContent = ' '; }

  try {
    const res = await fetch('./data.json', { cache: 'no-store', headers: { Authorization: header } });
    if (res.status === 401 || res.status === 403) {
      if (!silent) errorEl.textContent = 'Identifiant ou mot de passe incorrect.';
      sessionStorage.removeItem('dashboard_auth');
      return false;
    }
    // 404 = identifiants acceptes par Apache mais data.json pas encore
    // genere (ou module GLPI desactive) : on entre quand meme.
    if (!res.ok && res.status !== 404) {
      if (!silent) errorEl.textContent = 'Erreur serveur (' + res.status + ').';
      return false;
    }
    authHeader = header;
    sessionStorage.setItem('dashboard_auth', header);
    document.getElementById('login-gate').style.display = 'none';
    document.getElementById('app-root').style.display = 'grid';
    loadDashboard();
    return true;
  } catch (err) {
    if (!silent) errorEl.textContent = 'Connexion impossible : ' + err.message;
    return false;
  } finally {
    if (!silent) submitBtn.disabled = false;
  }
}

document.getElementById('login-form').addEventListener('submit', (e) => {
  e.preventDefault();
  const user = document.getElementById('login-user').value.trim();
  const pass = document.getElementById('login-pass').value;
  tryLogin(user, pass);
});

document.getElementById('logout-link').addEventListener('click', () => {
  sessionStorage.removeItem('dashboard_auth');
  authHeader = '';
  document.getElementById('app-root').style.display = 'none';
  document.getElementById('login-gate').style.display = 'flex';
  document.getElementById('login-pass').value = '';
});

// Si des identifiants sont deja en sessionStorage (onglet precedent dans la
// meme session navigateur), on les revalide silencieusement plutot que de
// redemander la connexion a chaque rechargement de page.
(function initAuth() {
  if (authHeader) {
    fetch('./data.json', { cache: 'no-store', headers: { Authorization: authHeader } })
      .then(res => {
        if (res.ok) {
          document.getElementById('login-gate').style.display = 'none';
          document.getElementById('app-root').style.display = 'grid';
          loadDashboard();
        } else {
          sessionStorage.removeItem('dashboard_auth');
          authHeader = '';
        }
      })
      .catch(() => { sessionStorage.removeItem('dashboard_auth'); authHeader = ''; });
  }
})();

// ---------- Chargement des donnees ----------
// Badge « Généré il y a … » : se met a jour chaque minute ; orange quand
// data.json a plus de 90 min (cron toutes les 30 min = 3 passages manques).
let dataGeneratedAt = null;
let syncBadgeTimer = null;
function updateSyncBadge() {
  if (!dataGeneratedAt || isNaN(dataGeneratedAt)) return;
  const ageMin = Math.max(0, Math.round((Date.now() - dataGeneratedAt.getTime()) / 60000));
  const rel = ageMin < 1 ? 'à l\'instant'
    : ageMin < 60 ? 'il y a ' + ageMin + ' min'
    : ageMin < 48 * 60 ? 'il y a ' + Math.floor(ageMin / 60) + ' h ' + String(ageMin % 60).padStart(2, '0')
    : 'il y a ' + Math.floor(ageMin / 1440) + ' j';
  const label = document.getElementById('sync-label');
  label.textContent = 'Généré ' + rel;
  label.parentElement.title = 'data.json généré le ' + dataGeneratedAt.toLocaleString('fr-FR', DT_FMT) +
    (ageMin > 90 ? ' : plus de 90 min, vérifier le cron' : '');
  document.getElementById('sync-dot').classList.toggle('stale', ageMin > 90);
}

async function loadDashboard() {
  restoreView();
  const syncDot = document.getElementById('sync-dot');
  const syncLabel = document.getElementById('sync-label');
  let data;
  try {
    const res = await authFetch('./data.json', { cache: 'no-store' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    data = await res.json();
  } catch (err) {
    syncDot.classList.add('stale');
    syncLabel.textContent = 'data.json introuvable';
    document.getElementById('footnote').classList.add('error');
    document.getElementById('footnote').innerHTML =
      '<strong>Données GLPI absentes.</strong> data.json n\'a pas encore été généré ' +
      '(generate_dashboard_data.py) ou le module GLPI est désactivé. Détail : ' + escapeHtml(err.message);
    loadOtherSources();
    return;
  }

  // Sync badge
  const genDate = new Date(data.generated_at);
  dataGeneratedAt = genDate;
  updateSyncBadge();
  if (!syncBadgeTimer) syncBadgeTimer = setInterval(updateSyncBadge, 60000);
  document.getElementById('foot-generated').textContent = genDate.toLocaleString('fr-FR', DT_FMT);
  document.getElementById('brand-sub').textContent = 'maj auto';
  glpiUrl = data.glpi_url || '';

  // Stat cards
  const computers = data.computers || {};
  // Categorie et compteurs recalcules ici a partir du nombre de jours : les
  // couleurs suivent les seuils du front meme si data.json est plus ancien.
  computersData = (data.computers_list || []).map(c => ({ ...c, age_bucket: ageBucket(c.days_since_update) }));
  const buckets = { moins_30j: 0, '30_60j': 0, plus_60j: 0, inconnue: 0 };
  const bucketKeys = { '0-30j': 'moins_30j', '30-60j': '30_60j', '>60j': 'plus_60j', 'inconnue': 'inconnue' };
  computersData.forEach(c => { buckets[bucketKeys[c.age_bucket]]++; });
  document.getElementById('stat-computers').textContent = computers.total ?? '—';
  document.getElementById('nav-computers').textContent = computers.total ?? '—';
  document.getElementById('stat-stale').textContent = buckets.plus_60j ?? 0;
  setStatLevel('stat-stale', buckets.plus_60j ? 'warn' : 'ok');
  document.getElementById('stat-computers-sub').textContent = computersData.length
    ? computersData.filter(c => c.online === true).length + ' en ligne au dernier passage'
    : ' ';

  const users = data.users || {};
  document.getElementById('stat-users').textContent = users.total_ldap ?? '—';
  document.getElementById('nav-users').textContent = users.total_ldap ?? '—';

  usersData = data.users_list || [];
  renderComputers();
  renderUsers();
  renderTrend(data.trend || []);
  loadPhones(data);
  loadLicenses(data);

  // Comptes AD à risque : deja fusionnes cote Python (build_ad_risk), rien
  // a recalculer ici, juste a afficher. adRisk.generated_at peut differer
  // de data.generated_at : c'est la date du dernier export LDAP
  // (export_ad_last_logon.py sur SRV-GLPI), pas celle de ce data.json.
  const adRisk = data.ad_risk || {};
  adRiskData = data.ad_risk_list || [];
  document.getElementById('nav-ad-risk').textContent = adRisk.generated_at ? String(adRiskData.length) : '—';
  document.getElementById('stat-ad-risk').textContent = adRisk.generated_at ? String(adRiskData.length) : '—';
  document.getElementById('stat-ad-risk-sub').textContent = adRisk.total_ad_accounts
    ? adRisk.total_ad_accounts + ' comptes AD analysés (' + (adRisk.matched_accounts ?? 0) + ' avec fiche GLPI)'
    : ' ';
  document.getElementById('ad-risk-generated').textContent = adRisk.generated_at
    ? 'Export AD du ' + new Date(adRisk.generated_at).toLocaleString('fr-FR', DT_FMT) +
      ' · seuil dormant : ' + (adRisk.dormant_days ?? '?') + ' j' +
      ' · seuil mot de passe : ' + (adRisk.pwd_max_age_days ?? '?') + ' j'
    : 'Aucun export AD disponible (voir export_ad_last_logon.py)';
  renderAdRisk();
  const adCrit = adRiskData.filter(r => flagsFromAdRisk(r).some(f => (AD_RISK_FLAGS[f] || {}).cls === 'crit'));
  setNavAlert('ad-risk', adCrit.length ? 'crit' : null, adCrit.length ? plural(adCrit.length, 'compte') + ' avec un signal critique' : '');
  const att = [];
  if (adCrit.length) att.push({ level: 'crit', view: 'ad-risk',
    text: plural(adCrit.length, 'compte AD') + ' avec un signal critique',
    sub: adCrit.slice(0, 4).map(r => r.login).join(', ') + (adCrit.length > 4 ? '…' : '') });
  if (buckets.plus_60j) att.push({ level: 'warn', view: 'computers', bucket: '>60j',
    text: plural(buckets.plus_60j, 'poste') + ' sans inventaire depuis plus de 60 jours' });
  setAttention('data', att);

  // Age buckets panel
  const ageBody = document.getElementById('age-body');
  const total = computers.total || 1;
  const ageRows = [
    ['≤ 30 jours', buckets.moins_30j ?? 0, 'var(--ok)'],
    ['30 – 60 jours', buckets['30_60j'] ?? 0, 'var(--warn)'],
    ['> 60 jours', buckets.plus_60j ?? 0, 'var(--crit)'],
  ];
  ageBody.innerHTML = ageRows.map(([label, count, color]) => `
    <div class="age-bucket">
      <span class="age-label">${label}</span>
      <div class="age-track"><div class="age-fill" style="width:${Math.round(100*count/total)}%;background:${color}"></div></div>
      <span class="age-count">${count}</span>
    </div>`).join('');

  loadOtherSources();
}

// Sources independantes de data.json : chargees meme sans GLPI.
function loadOtherSources() {
  if (moduleOn('backups')) loadBackups();
  if (moduleOn('reports')) loadReports();
  if (moduleOn('certs')) loadCerts();
  if (moduleOn('pst')) loadPst();
  if (moduleOn('servers')) { loadServers(); startServersAutoReload(); }
  if (moduleOn('spares')) loadSpares();
}

let backupsData = [];
let backupsSort = { key: 'status', dir: 1 };
const BACKUP_STATUS_RANK = { crit: 0, warn: 1, unknown: 2, ok: 3 };
const BACKUP_STATUS_LABELS = {
  ok: ['ok', 'À jour'],
  warn: ['warn', 'À surveiller'],
  crit: ['crit', 'En retard'],
  unknown: ['warn', 'Inconnu'],
};

async function loadBackups() {
  try {
    const res = await authFetch('./backups.json', { cache: 'no-store' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const data = await res.json();
    const genStr = data.generated_at ? 'généré ' + new Date(data.generated_at).toLocaleString('fr-FR', DT_FMT) : '';
    document.getElementById('backups-generated').textContent = genStr;
    document.getElementById('overview-backups-generated').textContent = genStr;
    backupsData = data.backups || [];
    const snap = data.hyperv_snapshots || {};
    snapshotsData = snap.vms || [];
    document.getElementById('snapshots-path').textContent = snap.path || '';
    renderBackups();
    renderOverviewBackups();
    renderSnapshots();
    const late = backupsData.filter(b => b.status === 'crit');
    const watch = backupsData.filter(b => b.status === 'warn' || b.status === 'unknown');
    const snapBad = snapshotsData.filter(v => v.status === 'crit' || v.status === 'warn');
    setNavAlert('backups', late.length ? 'crit' : (watch.length || snapBad.length) ? 'warn' : null,
      late.length ? plural(late.length, 'sauvegarde') + ' en retard' : '');
    const att = [];
    late.forEach(b => att.push({ level: 'crit', view: 'backups', text: 'Sauvegarde ' + b.name + ' en retard',
      sub: b.last_backup ? 'dernier passage le ' + new Date(b.last_backup).toLocaleString('fr-FR', DT_FMT) : 'aucun passage trouvé' }));
    watch.forEach(b => att.push({ level: 'warn', view: 'backups', text: 'Sauvegarde ' + b.name + ' à surveiller',
      sub: b.last_backup ? 'dernier passage le ' + new Date(b.last_backup).toLocaleString('fr-FR', DT_FMT) : 'état inconnu' }));
    if (snapBad.length) att.push({ level: snapBad.some(v => v.status === 'crit') ? 'crit' : 'warn', view: 'backups',
      text: plural(snapBad.length, 'snapshot Hyper-V ancien', 'snapshots Hyper-V anciens'), sub: snapBad.map(v => v.vm).join(', ') });
    setAttention('backups', att);
  } catch (err) {
    const msg = 'Aucune donnée de sauvegarde disponible (backups.json introuvable ou vide).';
    setAttention('backups', [{ level: 'warn', view: 'backups', text: 'Données de sauvegarde indisponibles', sub: 'backups.json introuvable ou illisible' }]);
    document.getElementById('backups-empty').textContent = msg;
    document.getElementById('overview-backups-table').style.display = 'none';
    document.getElementById('overview-backups-empty').textContent = msg;
    document.getElementById('overview-backups-empty').style.display = 'block';
  }
}

// Résumé compact des sauvegardes affiché sur la vue d'ensemble : mêmes
// données que l'onglet Sauvegardes, triées par sévérité (en retard d'abord),
// sans les colonnes de détail ni le tri interactif.
function renderOverviewBackups() {
  const table = document.getElementById('overview-backups-table');
  const body = document.getElementById('overview-backups-body');
  const empty = document.getElementById('overview-backups-empty');

  if (backupsData.length === 0) {
    table.style.display = 'none';
    empty.style.display = 'block';
    return;
  }
  table.style.display = 'table';
  empty.style.display = 'none';

  const rows = [...backupsData].sort((a, b) => {
    const va = BACKUP_STATUS_RANK[a.status] ?? 9;
    const vb = BACKUP_STATUS_RANK[b.status] ?? 9;
    return va - vb;
  });

  body.innerHTML = rows.map(b => {
    const [cls, label] = BACKUP_STATUS_LABELS[b.status] || BACKUP_STATUS_LABELS.unknown;
    const dateStr = b.last_backup ? new Date(b.last_backup).toLocaleString('fr-FR', DT_FMT) : '—';
    const ageStr = b.age_hours === null || b.age_hours === undefined
      ? '—'
      : b.age_hours < 48
        ? Math.round(b.age_hours) + ' h'
        : Math.round(b.age_hours / 24) + ' j';
    return `
      <tr>
        <td class="id-name">${escapeHtml(b.name)}</td>
        <td class="mono">${dateStr}</td>
        <td class="mono backup-age">${ageStr}</td>
        <td><span class="tag ${cls}"><span class="tag-dot"></span>${label}</span></td>
      </tr>`;
  }).join('');
}

function renderBackups() {
  markSort('#backups-table', backupsSort);
  document.getElementById('nav-backups').textContent = backupsData.length || '—';

  const table = document.getElementById('backups-table');
  const body = document.getElementById('backups-body');
  const empty = document.getElementById('backups-empty');

  if (backupsData.length === 0) {
    table.style.display = 'none';
    empty.style.display = 'block';
    return;
  }
  table.style.display = 'table';
  empty.style.display = 'none';

  const rows = [...backupsData].sort((a, b) => {
    let va, vb;
    if (backupsSort.key === 'status') {
      va = BACKUP_STATUS_RANK[a.status] ?? 9;
      vb = BACKUP_STATUS_RANK[b.status] ?? 9;
    } else {
      va = a[backupsSort.key];
      vb = b[backupsSort.key];
      if (va === null || va === undefined) va = backupsSort.key === 'last_backup' ? '' : -1;
      if (vb === null || vb === undefined) vb = backupsSort.key === 'last_backup' ? '' : -1;
      if (typeof va === 'string') va = va.toLowerCase();
      if (typeof vb === 'string') vb = vb.toLowerCase();
    }
    if (va < vb) return -1 * backupsSort.dir;
    if (va > vb) return 1 * backupsSort.dir;
    return 0;
  });

  body.innerHTML = rows.map(b => {
    const [cls, label] = BACKUP_STATUS_LABELS[b.status] || BACKUP_STATUS_LABELS.unknown;
    const dateStr = b.last_backup ? new Date(b.last_backup).toLocaleString('fr-FR', DT_FMT) : '—';
    const ageStr = b.age_hours === null || b.age_hours === undefined
      ? '—'
      : b.age_hours < 48
        ? Math.round(b.age_hours) + ' h'
        : Math.round(b.age_hours / 24) + ' j';
    const sizeStr = b.size_error === 'timeout'
      ? 'Erreur Timeout'
      : (b.size_bytes ? formatSize(b.size_bytes) : '—');
    return `
      <tr>
        <td class="id-cell"><span class="id-name">${escapeHtml(b.name)}</span><span class="id-sub">${escapeHtml(b.path || '')}</span></td>
        <td class="mono">${dateStr}</td>
        <td class="mono backup-age">${ageStr}</td>
        <td class="mono"${b.size_error === 'timeout' ? ' style="color:var(--crit)"' : ''}>${sizeStr}</td>
        <td><span class="tag ${cls}"><span class="tag-dot"></span>${label}</span></td>
      </tr>`;
  }).join('');
}

document.querySelectorAll('#backups-table th.sortable').forEach(th => {
  th.addEventListener('click', () => {
    const key = th.dataset.sort;
    backupsSort.dir = (backupsSort.key === key) ? -backupsSort.dir : 1;
    backupsSort.key = key;
    renderBackups();
  });
});

// Snapshots Hyper-V : section séparée de l'onglet Sauvegardes, une ligne
// par VM (sous-dossier de SNAPSHOTS), mêmes statuts que les sauvegardes.
let snapshotsData = [];
let snapshotsSort = { key: 'status', dir: 1 };

function renderSnapshots() {
  markSort('#snapshots-table', snapshotsSort);
  const table = document.getElementById('snapshots-table');
  const body = document.getElementById('snapshots-body');
  const empty = document.getElementById('snapshots-empty');

  if (snapshotsData.length === 0) {
    table.style.display = 'none';
    empty.style.display = 'block';
    return;
  }
  table.style.display = 'table';
  empty.style.display = 'none';

  const rows = [...snapshotsData].sort((a, b) => {
    let va, vb;
    if (snapshotsSort.key === 'status') {
      va = BACKUP_STATUS_RANK[a.status] ?? 9;
      vb = BACKUP_STATUS_RANK[b.status] ?? 9;
    } else {
      va = a[snapshotsSort.key];
      vb = b[snapshotsSort.key];
      if (va === null || va === undefined) va = snapshotsSort.key === 'last_snapshot' ? '' : -1;
      if (vb === null || vb === undefined) vb = snapshotsSort.key === 'last_snapshot' ? '' : -1;
      if (typeof va === 'string') va = va.toLowerCase();
      if (typeof vb === 'string') vb = vb.toLowerCase();
    }
    if (va < vb) return -1 * snapshotsSort.dir;
    if (va > vb) return 1 * snapshotsSort.dir;
    return 0;
  });

  body.innerHTML = rows.map(s => {
    const [cls, label] = BACKUP_STATUS_LABELS[s.status] || BACKUP_STATUS_LABELS.unknown;
    const dateStr = s.last_snapshot ? new Date(s.last_snapshot).toLocaleString('fr-FR', DT_FMT) : '—';
    const ageStr = s.age_hours === null || s.age_hours === undefined
      ? '—'
      : s.age_hours < 48
        ? Math.round(s.age_hours) + ' h'
        : s.age_hours < 60 * 24
          ? Math.round(s.age_hours / 24) + ' j'
          : Math.round(s.age_hours / (24 * 30.4)) + ' mois';
    const sizeStr = s.error === 'timeout'
      ? 'Erreur Timeout'
      : (s.size_bytes ? formatSize(s.size_bytes) : '—');
    const details = [];
    if (s.snapshot_disks) details.push(s.snapshot_disks + ' disque' + (s.snapshot_disks > 1 ? 's' : '') + ' .avhdx');
    if (s.file_count) details.push(s.file_count + ' fichier' + (s.file_count > 1 ? 's' : ''));
    if (s.latest_file) details.push('dernier : ' + s.latest_file);
    return `
      <tr>
        <td class="id-cell"><span class="id-name">${escapeHtml(s.vm)}</span><span class="id-sub">${escapeHtml(details.join(' · '))}</span></td>
        <td class="mono">${dateStr}</td>
        <td class="mono backup-age">${ageStr}</td>
        <td class="mono"${s.error === 'timeout' ? ' style="color:var(--crit)"' : ''}>${sizeStr}</td>
        <td><span class="tag ${cls}"><span class="tag-dot"></span>${label}</span></td>
      </tr>`;
  }).join('');
}

document.querySelectorAll('#snapshots-table th.sortable').forEach(th => {
  th.addEventListener('click', () => {
    const key = th.dataset.sort;
    snapshotsSort.dir = (snapshotsSort.key === key) ? -snapshotsSort.dir : 1;
    snapshotsSort.key = key;
    renderSnapshots();
  });
});

function formatSize(bytes) {
  if (bytes < 1024) return bytes + ' o';
  if (bytes < 1024 ** 2) return (bytes / 1024).toFixed(1) + ' Ko';
  if (bytes < 1024 ** 3) return (bytes / 1024 ** 2).toFixed(1) + ' Mo';
  return (bytes / 1024 ** 3).toFixed(2) + ' Go';
}

// ---------- Certificats ----------
// certs.json (scan_certs.py) : certificats en service (lus en direct en TLS)
// + certificats du partage Certs, dates lues dans notAfter. Les jours
// restants negatifs = expire (jamais de valeur absolue).
let certsData = [];
let certsErrors = [];
let certsSort = { key: 'days_remaining', dir: 1 };
const CERT_STATUS_RANK = { expired: 0, crit: 1, milestone: 2, ok: 3 };
const CERT_STATUS_LABELS = {
  expired: ['crit', 'Expiré'],
  crit: ['crit', '≤ 30 jours'],
  milestone: ['warn', 'Jalon'],
  ok: ['ok', 'OK'],
};

function certStatusLabel(c) {
  if (c.status === 'milestone') return ['warn', 'J-' + c.days_remaining];
  return CERT_STATUS_LABELS[c.status] || ['warn', c.status || 'Inconnu'];
}

async function loadCerts() {
  try {
    const res = await authFetch('./certs.json', { cache: 'no-store' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const data = await res.json();
    const genStr = data.generated_at
      ? 'Vérifié le ' + new Date(data.generated_at).toLocaleString('fr-FR', DT_FMT) +
        (data.internal_ca ? ' · CA interne attendue : ' + data.internal_ca : '')
      : '';
    document.getElementById('certs-generated').textContent = genStr;
    certsData = data.certs || [];
    certsErrors = data.errors || [];
    const n = data.counts || {};
    const atRisk = certsData.filter(c => c.status !== 'ok' || (c.anomalies && c.anomalies.length)).length;
    document.getElementById('nav-certs').textContent = certsData.length ? String(certsData.length) : '—';
    document.getElementById('stat-certs').textContent = data.generated_at ? String(atRisk) : '—';
    document.getElementById('stat-certs-sub').textContent = data.generated_at
      ? (n.expired || 0) + ' expiré(s) · ' + certsErrors.length + ' erreur(s) · ' + certsData.length + ' certificats'
      : ' ';
    renderCertsErrors(data);
    renderCerts();
    const expired = certsData.filter(c => c.status === 'expired');
    const soon = certsData.filter(c => c.status === 'crit');
    setStatLevel('stat-certs', expired.length || soon.length ? 'crit' : atRisk ? 'warn' : 'ok');
    setNavAlert('certs', expired.length || soon.length ? 'crit' : (atRisk || certsErrors.length) ? 'warn' : null,
      (expired.length + soon.length) ? (expired.length + soon.length) + ' certificat(s) expiré(s) ou ≤ 30 j' : '');
    const att = [];
    expired.forEach(c => att.push({ level: 'crit', view: 'certs', text: 'Certificat ' + (c.subject_cn || 'sans sujet') + ' expiré',
      sub: (c.location || c.path || '') + ' · depuis ' + Math.abs(c.days_remaining) + ' j' }));
    soon.forEach(c => att.push({ level: 'crit', view: 'certs', text: 'Certificat ' + (c.subject_cn || 'sans sujet') + ' expire dans ' + c.days_remaining + ' j',
      sub: c.location || c.path || '' }));
    if (certsErrors.length) att.push({ level: 'warn', view: 'certs', text: plural(certsErrors.length, 'certificat illisible', 'certificats illisibles') + ' (connexion ou fichier)',
      sub: certsErrors.slice(0, 3).map(e => e.location).join(', ') });
    setAttention('certs', att);
  } catch (err) {
    const msg = 'Aucune donnée de certificats disponible (certs.json introuvable ou vide).';
    setAttention('certs', [{ level: 'warn', view: 'certs', text: 'Données des certificats indisponibles', sub: 'certs.json introuvable ou illisible' }]);
    document.getElementById('certs-table').style.display = 'none';
    document.getElementById('certs-empty').style.display = 'block';
    document.getElementById('certs-empty').textContent = msg;
    document.getElementById('certs-errors-panel').style.display = 'none';
    document.getElementById('nav-certs').textContent = '—';
    document.getElementById('stat-certs').textContent = '—';
  }
}

function renderCertsErrors(data) {
  const panel = document.getElementById('certs-errors-panel');
  const list = document.getElementById('certs-errors');
  const dups = data.duplicates || [];
  const keys = data.ignored_private_keys || 0;
  if (!certsErrors.length && !dups.length && !keys) {
    panel.style.display = 'none';
    return;
  }
  panel.style.display = 'block';
  document.getElementById('certs-errors-count').textContent = certsErrors.length + ' erreur(s)';
  const errRows = certsErrors.map(e => `
      <tr>
        <td><div class="id-cell"><span class="id-name">${escapeHtml(e.location)}</span><span class="id-sub">${escapeHtml(e.source || '')}</span></div></td>
        <td><span class="tag crit"><span class="tag-dot"></span>${escapeHtml(e.error)}</span></td>
      </tr>`).join('');
  document.getElementById('certs-errors-body').innerHTML = errRows ||
    '<tr><td colspan="2" class="empty">Aucune erreur (connexion, montage, fichier illisible).</td></tr>';
  const extra = [];
  if (dups.length) {
    extra.push('<details><summary>' + dups.length + ' ancien(s) certificat(s) écarté(s) car renouvelé(s) (même sujet et même émetteur)</summary><ul>' +
      dups.map(d => '<li><code>' + escapeHtml(d.location) + '</code> (' + escapeHtml(d.subject_cn || 'sans sujet') + ', expire le ' +
        (d.not_after ? new Date(d.not_after).toLocaleDateString('fr-FR') : '—') + ') → remplacé par <code>' +
        escapeHtml(d.replaced_by) + '</code></li>').join('') + '</ul></details>');
  }
  if (keys) extra.push('<div>' + keys + ' fichier(s) de clé privée ignoré(s) (contenu jamais lu ni affiché).</div>');
  list.innerHTML = extra.join('');
}

function renderCerts() {
  markSort('#view-certs', certsSort);
  const q = document.getElementById('certs-search').value.trim().toLowerCase();
  let rows = certsData.filter(c =>
    !q ||
    (c.subject_cn || '').toLowerCase().includes(q) ||
    (c.issuer_cn || '').toLowerCase().includes(q) ||
    (c.location || c.path || '').toLowerCase().includes(q) ||
    (c.san || []).join(' ').toLowerCase().includes(q)
  );

  rows = [...rows].sort((a, b) => {
    let va, vb;
    if (certsSort.key === 'status') {
      va = CERT_STATUS_RANK[a.status] ?? 9;
      vb = CERT_STATUS_RANK[b.status] ?? 9;
    } else {
      va = certsSort.key === 'location' ? (a.location || a.path) : a[certsSort.key];
      vb = certsSort.key === 'location' ? (b.location || b.path) : b[certsSort.key];
      if (va === null || va === undefined) va = certsSort.key === 'days_remaining' ? Infinity : '';
      if (vb === null || vb === undefined) vb = certsSort.key === 'days_remaining' ? Infinity : '';
      if (typeof va === 'string') va = va.toLowerCase();
      if (typeof vb === 'string') vb = vb.toLowerCase();
    }
    if (va < vb) return -1 * certsSort.dir;
    if (va > vb) return 1 * certsSort.dir;
    return 0;
  });

  document.getElementById('certs-count').textContent = rows.length + ' / ' + certsData.length;

  const table = document.getElementById('certs-table');
  const body = document.getElementById('certs-body');
  const empty = document.getElementById('certs-empty');

  if (rows.length === 0) {
    table.style.display = 'none';
    empty.style.display = 'block';
    empty.textContent = certsData.length === 0
      ? 'Aucun certificat lu (voir les erreurs ci-dessous).'
      : 'Aucun certificat ne correspond à la recherche.';
    return;
  }
  table.style.display = 'table';
  empty.style.display = 'none';

  body.innerHTML = rows.map(c => {
    const [cls, label] = certStatusLabel(c);
    const expireStr = c.not_after ? new Date(c.not_after).toLocaleDateString('fr-FR') : '—';
    const days = c.days_remaining;
    const daysStr = days === null || days === undefined ? '—' : days + ' j';
    const daysStyle = days !== null && days !== undefined && days <= 30 ? ' style="color:var(--crit)"' : '';
    const cn = c.subject_cn
      ? escapeHtml(c.subject_cn)
      : '<span class="phone-missing">sans sujet</span>';
    const san = (c.san && c.san.length) ? `<span class="id-sub">${escapeHtml(c.san.join(', '))}</span>` : '';
    const where = c.location || c.path || '';
    const kind = c.source === 'service' ? 'Service (lu en direct)' : 'Fichier du partage';
    const anomalies = (c.anomalies || []).map(a =>
      `<span class="tag warn cert-anomaly"><span class="tag-dot"></span><span>${escapeHtml(a)}</span></span>`).join('');
    return `
      <tr>
        <td><div class="id-cell"><span class="id-name">${cn}</span>${san}</div></td>
        <td class="mono">${expireStr}</td>
        <td class="mono"${daysStyle}>${daysStr}</td>
        <td>${escapeHtml(c.issuer_cn || '—')}</td>
        <td class="cert-where"><div class="id-cell"><span class="id-name">${escapeHtml(where)}</span><span class="id-sub">${kind}</span></div></td>
        <td class="cert-status"><span class="tag ${cls}"><span class="tag-dot"></span>${escapeHtml(label)}</span>${anomalies}</td>
      </tr>`;
  }).join('');
}

document.querySelectorAll('#view-certs th.sortable').forEach(th => {
  th.addEventListener('click', () => {
    const key = th.dataset.sort;
    certsSort.dir = (certsSort.key === key) ? -certsSort.dir : 1;
    certsSort.key = key;
    renderCerts();
  });
});

document.getElementById('certs-search').addEventListener('input', renderCerts);

// ---------- Serveurs ----------
// servers.json (check_servers.py, cron toutes les 5 min) : ping, ports TCP
// du role et disque vu depuis srv-itlens. La page relit le fichier chaque
// minute tant qu'elle est ouverte (lecture seule, aucun appel aux serveurs
// depuis le navigateur).
let serversData = [];
let serversSort = { key: 'state', dir: 1 };
let serversFilter = { state: 'all', group: null };
let serversTimer = null;
const SERVER_STATE_RANK = { down: 0, warn: 1, ok: 2 };
const SERVER_STATE_LABELS = {
  down: ['crit', 'Injoignable'],
  warn: ['warn', 'À surveiller'],
  ok: ['ok', 'En ligne'],
};

function sinceLabel(iso) {
  if (!iso) return '—';
  const mins = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  if (mins < 60) return mins + ' min';
  const h = Math.floor(mins / 60);
  if (h < 48) return h + ' h ' + String(mins % 60).padStart(2, '0');
  return Math.floor(h / 24) + ' j';
}

async function loadServers() {
  try {
    const res = await authFetch('./servers.json', { cache: 'no-store' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const data = await res.json();
    serversData = data.servers || [];
    const n = data.counts || {};
    const gen = data.generated_at ? new Date(data.generated_at) : null;
    // Plus de 15 min sans passage : le cron ne tourne plus, on le dit.
    const stale = gen && (Date.now() - gen.getTime()) > 15 * 60000;
    const genEl = document.getElementById('servers-generated');
    genEl.textContent = gen ? 'Vérifié le ' + gen.toLocaleString('fr-FR', DT_FMT) + (stale ? ' · données anciennes, vérifier le cron' : '') : '';
    genEl.style.color = stale ? 'var(--warn)' : '';
    ['ok', 'warn', 'down'].forEach(k => {
      document.getElementById('servers-count-' + k).textContent = String(n[k] || 0);
    });
    const bad = (n.warn || 0) + (n.down || 0);
    document.getElementById('nav-servers').textContent = serversData.length ? String(serversData.length) : '—';
    document.getElementById('stat-servers').textContent = gen ? String(bad) : '—';
    document.getElementById('stat-servers-sub').textContent = gen
      ? (n.down || 0) + ' injoignable(s) · ' + serversData.length + ' serveurs'
      : ' ';
    setStatLevel('stat-servers', n.down ? 'crit' : bad ? 'warn' : gen ? 'ok' : null);
    setNavAlert('servers', n.down ? 'crit' : bad ? 'warn' : null, bad ? plural(bad, 'serveur') + ' en défaut' : '');
    const att = [];
    serversData.filter(x => x.state === 'down').forEach(x => att.push({ level: 'crit', view: 'servers',
      text: x.name + ' injoignable', sub: (x.ip || '') + (x.since ? ' · depuis ' + sinceLabel(x.since) : '') }));
    serversData.filter(x => x.state === 'warn').forEach(x => att.push({ level: 'warn', view: 'servers',
      text: x.name + ' à surveiller', sub: (x.issues || []).join(' · ') }));
    if (stale) att.push({ level: 'warn', view: 'servers', text: 'Contrôle des serveurs arrêté', sub: 'servers.json date du ' + gen.toLocaleString('fr-FR', DT_FMT) + ', vérifier le cron check_servers.py' });
    setAttention('servers', att);
    renderServers();
    renderInfraStatus();
  } catch (err) {
    serversData = [];
    document.getElementById('servers-table').style.display = 'none';
    const empty = document.getElementById('servers-empty');
    empty.style.display = 'block';
    empty.textContent = 'Aucune donnée serveurs disponible (servers.json introuvable ou vide).';
    setAttention('servers', [{ level: 'warn', view: 'servers', text: 'État des serveurs indisponible', sub: 'servers.json introuvable ou illisible (Alias Apache, cron check_servers.py)' }]);
    document.getElementById('nav-servers').textContent = '—';
    document.getElementById('stat-servers').textContent = '—';
  }
}

// Onglet Infrastructure : pastille d'etat (servers.json) sur chaque bloc de
// la cartographie, retrouve par son adresse IP puis par son nom. Un bloc
// sans autre lien ouvre l'onglet Serveurs filtre sur ce serveur.
function renderInfraStatus() {
  const SVG_NS = 'http://www.w3.org/2000/svg';
  const labels = { ok: 'En ligne', warn: 'À surveiller', down: 'Injoignable' };
  document.querySelectorAll('#view-infra .infra-node').forEach(g => {
    const rect = g.querySelector('rect');
    const ip = (g.querySelector('.infra-ip') || {}).textContent;
    const title = ((g.querySelector('.infra-title') || {}).textContent || '').trim().toLowerCase();
    const s = serversData.find(x => ip && x.ip === ip.trim()) ||
              serversData.find(x => title && (x.name || '').toLowerCase() === title);
    const old = g.querySelector('.infra-state');
    if (old) old.remove();
    if (!s || !rect) return;
    const x = Number(rect.getAttribute('x')) + Number(rect.getAttribute('width')) - 13;
    const y = Number(rect.getAttribute('y')) + 13;
    const dot = document.createElementNS(SVG_NS, 'circle');
    dot.setAttribute('class', 'infra-state infra-state-' + (labels[s.state] ? s.state : 'unknown'));
    dot.setAttribute('cx', x); dot.setAttribute('cy', y); dot.setAttribute('r', 4.5);
    const tip = document.createElementNS(SVG_NS, 'title');
    tip.textContent = s.name + ' : ' + (labels[s.state] || 'état inconnu') +
      ((s.issues || []).length ? ' (' + s.issues.join(', ') + ')' : '');
    dot.appendChild(tip);
    g.appendChild(dot);
    if (!g.dataset.viewLink && !g.dataset.infraBound) {
      g.dataset.infraBound = '1';
      g.classList.add('infra-link');
      g.addEventListener('click', () => {
        document.getElementById('servers-search').value = s.name;
        showView('servers');
        renderServers();
      });
    }
  });
}

// Ports du role (expected) : vert ouvert / rouge ferme, comptent dans l'etat.
// Ports communs (22, 80, 443, 445, 3389, bases de donnees) : simple releve,
// ouverts en gris, fermes listes sur une ligne, jamais d'alerte.
// (Un servers.json d'avant ce champ n'a que des ports du role.)
function serverPortsHtml(s) {
  if (!s.ports || !s.ports.length) return '<span class="type-pill">ping seul</span>';
  const tag = (p, cls, style) => {
    const title = (p.expected === false ? 'relevé, ' : 'attendu, ') +
      (p.open ? 'ouvert, ' + p.ms + ' ms' : 'fermé : ' + (p.error || ''));
    return `<span class="tag ${cls}" style="margin:0 4px 4px 0${style}" title="${escapeHtml(title)}"><span class="tag-dot"${cls ? '' : ' style="background:var(--text-faint)"'}></span>${escapeHtml(p.label)} <span class="mono">${escapeHtml(p.port)}</span></span>`;
  };
  const role = s.ports.filter(p => p.expected !== false);
  const common = s.ports.filter(p => p.expected === false);
  const neutral = '; background:var(--panel-2); color:var(--text-dim)';
  let html = '<div style="display:flex; flex-wrap:wrap; max-width:270px">' +
    role.map(p => tag(p, p.open ? 'ok' : 'crit', '')).join('') +
    common.filter(p => p.open).map(p => tag(p, '', neutral)).join('') + '</div>';
  const closed = common.filter(p => !p.open);
  if (closed.length) {
    html += `<div class="id-sub" style="white-space:normal; max-width:270px">fermés : ${closed.map(p => escapeHtml(p.port)).join(', ')}</div>`;
  }
  return html;
}

function serverDisksHtml(s) {
  if (!s.disks || !s.disks.length) return '<span class="type-pill">—</span>';
  return s.disks.map(d => {
    if (d.error) {
      return `<div class="id-sub" style="white-space:normal; max-width:200px; color:var(--warn-text)">${escapeHtml(d.label)} : ${escapeHtml(d.error)}</div>`;
    }
    const pct = Number(d.used_pct) || 0;
    const color = pct >= 95 ? 'var(--crit)' : pct >= 85 ? 'var(--warn)' : 'var(--ok)';
    return `
      <div style="min-width:150px; margin-bottom:4px">
        <div style="display:flex; justify-content:space-between; font-size:11.5px; color:var(--text-dim)">
          <span>${escapeHtml(d.label)}</span><span class="mono">${pct} %</span>
        </div>
        <div class="bar-track"><div class="bar-fill" style="width:${Math.min(100, pct)}%; background:${color}"></div></div>
        <div class="type-pill">${formatSize(d.free)} libres sur ${formatSize(d.total)}</div>
      </div>`;
  }).join('');
}

function renderServers() {
  markSort('#view-servers', serversSort);
  const q = document.getElementById('servers-search').value.trim().toLowerCase();
  let rows = serversData.filter(s =>
    (serversFilter.state !== 'problems' || s.state !== 'ok') &&
    (!serversFilter.group || s.group === serversFilter.group) &&
    (!q || [s.name, s.ip, s.role, s.group].join(' ').toLowerCase().includes(q))
  );

  rows = [...rows].sort((a, b) => {
    let va, vb;
    if (serversSort.key === 'state') {
      va = SERVER_STATE_RANK[a.state] ?? 9;
      vb = SERVER_STATE_RANK[b.state] ?? 9;
    } else {
      va = a[serversSort.key];
      vb = b[serversSort.key];
      if (va === null || va === undefined) va = serversSort.key === 'latency_ms' ? Infinity : '';
      if (vb === null || vb === undefined) vb = serversSort.key === 'latency_ms' ? Infinity : '';
      if (typeof va === 'string') va = va.toLowerCase();
      if (typeof vb === 'string') vb = vb.toLowerCase();
    }
    if (va < vb) return -1 * serversSort.dir;
    if (va > vb) return 1 * serversSort.dir;
    return (a.name || '').localeCompare(b.name || '');
  });

  document.getElementById('servers-result-count').textContent = rows.length + ' / ' + serversData.length;
  const table = document.getElementById('servers-table');
  const empty = document.getElementById('servers-empty');
  if (rows.length === 0) {
    table.style.display = 'none';
    empty.style.display = 'block';
    empty.textContent = serversData.length === 0
      ? 'Aucun serveur vérifié pour le moment.'
      : 'Aucun serveur ne correspond au filtre.';
    return;
  }
  table.style.display = 'table';
  empty.style.display = 'none';

  document.getElementById('servers-body').innerHTML = rows.map(s => {
    const [cls, label] = SERVER_STATE_LABELS[s.state] || ['warn', s.state || 'Inconnu'];
    const issues = (s.issues || []).map(i =>
      `<div class="id-sub" style="white-space:normal; max-width:260px; margin-top:4px; color:${s.state === 'down' ? 'var(--crit-text)' : 'var(--warn-text)'}">${escapeHtml(i)}</div>`).join('');
    let latency;
    if (s.latency_ms === null || s.latency_ms === undefined) {
      latency = '<span class="type-pill">—</span>';
    } else {
      const slow = s.latency_ms > 50 ? ' style="color:var(--warn)"' : '';
      latency = `<span class="mono"${slow}>${escapeHtml(s.latency_ms)} ms</span>`;
    }
    const p = s.ping || {};
    const pingNote = p.ok
      ? (p.loss_pct ? `perte ${escapeHtml(p.loss_pct)} %` : 'ping')
      : (s.reachable ? 'ping bloqué (TCP)' : (p.error ? escapeHtml(p.error) : 'pas de réponse'));
    const lastUp = s.state === 'down' && s.last_seen_up
      ? `<div class="id-sub">vu en ligne le ${new Date(s.last_seen_up).toLocaleString('fr-FR', DT_FMT)}</div>`
      : (s.state === 'down' ? '<div class="id-sub">jamais vu en ligne</div>' : '');
    return `
      <tr>
        <td><div class="id-cell"><span class="id-name">${escapeHtml(s.name)}</span>
          <span class="id-sub">${escapeHtml(s.ip)}</span><span class="id-sub">${escapeHtml(s.role || s.group || '')}</span></div></td>
        <td><span class="led ${s.reachable ? 'online' : 'offline'}"></span>
          <span class="tag ${cls}"><span class="tag-dot"></span>${escapeHtml(label)}</span>
          <span class="id-sub" title="Dans cet état depuis">depuis ${sinceLabel(s.since)}</span>${lastUp}${issues}</td>
        <td><div class="id-cell">${latency}<span class="id-sub">${pingNote}</span></div></td>
        <td>${serverPortsHtml(s)}</td>
        <td>${serverDisksHtml(s)}</td>
      </tr>`;
  }).join('');
}

document.querySelectorAll('#view-servers th.sortable').forEach(th => {
  th.addEventListener('click', () => {
    const key = th.dataset.sort;
    serversSort.dir = (serversSort.key === key) ? -serversSort.dir : 1;
    serversSort.key = key;
    renderServers();
  });
});

document.querySelectorAll('#servers-filters .chip').forEach(chip => {
  chip.addEventListener('click', () => {
    document.querySelectorAll('#servers-filters .chip').forEach(c => c.classList.remove('active'));
    chip.classList.add('active');
    serversFilter = chip.dataset.group
      ? { state: 'all', group: chip.dataset.group }
      : { state: chip.dataset.state, group: null };
    renderServers();
  });
});

document.getElementById('servers-search').addEventListener('input', renderServers);

// Relecture de servers.json chaque minute, seulement si l'onglet est affiche
// et la page visible (pas de trafic inutile en arriere-plan).
function startServersAutoReload() {
  if (serversTimer) return;
  serversTimer = setInterval(() => {
    const view = document.getElementById('view-servers');
    if (view && view.classList.contains('active') && !document.hidden) loadServers();
  }, 60000);
}

// ---------- Téléphones ----------
// Viennent de data.json (build_phones dans generate_dashboard_data.py) :
// aucun fichier ni appel supplementaire.
let phonesData = [];
let phonesSort = { key: 'user', dir: 1 };
let phonesStateFilter = 'all';

function loadPhones(data) {
  const agg = data.phones || {};
  phonesData = data.phones_list || [];
  document.getElementById('nav-phones').textContent = data.phones_list ? String(phonesData.length) : '—';
  const parts = Object.entries(agg.by_state || {}).map(([state, n]) => n + ' ' + state.toLowerCase());
  // Un téléphone en stock sans utilisateur est normal : on ne compte que les autres.
  const orphans = phonesData.filter(p => !p.user && !isStock(p)).length;
  if (orphans) parts.push(orphans + ' sans utilisateur hors stock');
  document.getElementById('phones-summary').textContent = agg.error
    ? 'Lecture GLPI impossible : ' + agg.error
    : parts.join(' · ');

  // Une puce par statut GLPI réellement présent (En Production, En Stock...).
  const chips = document.getElementById('phones-filters');
  const states = Object.keys(agg.by_state || {});
  if (!states.includes(phonesStateFilter)) phonesStateFilter = 'all';
  chips.innerHTML = [['all', 'Tous'], ...states.map(st => [st, st])].map(([key, label]) =>
    `<div class="chip${key === phonesStateFilter ? ' active' : ''}" data-state="${escapeHtml(key)}">${escapeHtml(label)}</div>`
  ).join('');
  chips.querySelectorAll('.chip').forEach(chip => {
    chip.addEventListener('click', () => {
      chips.querySelectorAll('.chip').forEach(c => c.classList.remove('active'));
      chip.classList.add('active');
      phonesStateFilter = chip.dataset.state;
      renderPhones();
    });
  });
  renderPhones();
}

function phoneAgeText(months) {
  if (months === null || months === undefined) return '';
  if (months < 12) return months + ' mois';
  const years = Math.floor(months / 12);
  return years + ' an' + (years > 1 ? 's' : '');
}

function phoneBuyText(p) {
  if (!p.buy_date) return '—';
  return new Date(p.buy_date).toLocaleDateString('fr-FR', { month: 'short', year: 'numeric' });
}

function phoneStateTag(state) {
  if (!state) return '<span class="phone-missing">—</span>';
  const s = state.toLowerCase();
  // Stock : couleur d'accent neutre, ce n'est ni une alerte ni un problème.
  const style = s.includes('stock') ? ' style="background:rgba(82,196,176,0.12);color:var(--accent)"' : '';
  const cls = s.includes('prod') ? 'ok' : s.includes('stock') ? '' : 'warn';
  const dot = s.includes('stock') ? ' style="background:var(--accent)"' : '';
  return `<span class="tag ${cls}"${style}><span class="tag-dot"${dot}></span>${escapeHtml(state)}</span>`;
}

function isStock(p) {
  return (p.state || '').toLowerCase().includes('stock');
}

function phoneUserCell(p) {
  if (!p.user && isStock(p)) return '<span style="color:var(--text-faint)">—</span>';
  if (!p.user) return '<span class="phone-missing">non attribué</span>';
  if (!p.user_in_glpi) return `<em title="Pas de compte GLPI rattaché (champ Usager)">${escapeHtml(p.user)}</em>`;
  return escapeHtml(p.user);
}

// Chiffres seuls, format international : "06 02 09" et "+33 6 02 09" donnent
// tous deux "3360209", pour retrouver un numéro quelle que soit la saisie.
function phoneDigits(str) {
  const d = String(str || '').replace(/\D/g, '');
  return d.startsWith('0') ? '33' + d.slice(1) : d;
}

function phoneNumberMatch(p, q) {
  const d = phoneDigits(q);
  return d.length >= 3 && phoneDigits(p.number).includes(d);
}

function renderPhones() {
  markSort('#view-phones', phonesSort);
  const q = document.getElementById('phones-search').value.trim().toLowerCase();
  let rows = phonesData.filter(p =>
    (phonesStateFilter === 'all' || p.state === phonesStateFilter) &&
    (!q ||
      (p.name || '').toLowerCase().includes(q) ||
      (p.manufacturer || '').toLowerCase().includes(q) ||
      (p.user || '').toLowerCase().includes(q) ||
      (p.plan || '').toLowerCase().includes(q) ||
      (p.os || '').toLowerCase().includes(q) ||
      phoneNumberMatch(p, q))
  );
  rows = sortRows(rows, phonesSort);

  document.getElementById('phones-count').textContent = rows.length + ' / ' + phonesData.length;
  const table = document.getElementById('phones-table');
  const body = document.getElementById('phones-body');
  const empty = document.getElementById('phones-empty');

  if (rows.length === 0) {
    table.style.display = 'none';
    empty.style.display = 'block';
    empty.textContent = phonesData.length === 0
      ? 'Aucun téléphone dans GLPI (ou data.json généré avant l\'ajout de cet onglet).'
      : 'Aucun téléphone ne correspond à la recherche.';
    return;
  }
  table.style.display = 'table';
  empty.style.display = 'none';

  body.innerHTML = rows.map(p => `
    <tr class="clickable" data-phone-id="${p.id}">
      <td class="id-cell"><span class="id-name">${escapeHtml(p.name)}</span><span class="id-sub">${escapeHtml(p.manufacturer || '')}</span></td>
      <td>${phoneUserCell(p)}</td>
      <td class="mono">${p.number ? escapeHtml(p.number) : '<span style="color:var(--text-faint)">—</span>'}</td>
      <td>${escapeHtml(p.plan || '—')}</td>
      <td>${escapeHtml(p.os || '—')}</td>
      <td class="mono" title="${escapeHtml(phoneAgeText(p.age_months))}">${phoneBuyText(p)}</td>
      <td>${phoneStateTag(p.state)}</td>
    </tr>`).join('');

  body.querySelectorAll('tr[data-phone-id]').forEach(tr => {
    tr.addEventListener('click', () => openPhoneDetail(Number(tr.dataset.phoneId)));
  });
}

function openPhoneDetail(id) {
  const p = phonesData.find(x => x.id === id);
  if (!p) return;
  const age = phoneAgeText(p.age_months);
  const rows = [
    detailRow('Utilisateur', phoneUserCell(p)),
    detailRow('Numéro', p.number ? `<span class="mono">${escapeHtml(p.number)}</span>` : '—'),
    detailRow('Forfait', escapeHtml(p.plan || '—')),
    detailRow('Fabricant', escapeHtml(p.manufacturer || '—')),
    detailRow('Modèle', escapeHtml(p.model || p.name)),
    detailRow('Système', escapeHtml(p.os || '—')),
    detailRow('Statut', phoneStateTag(p.state)),
    detailRow('Date d\'achat', p.buy_date ? new Date(p.buy_date).toLocaleDateString('fr-FR') + (age ? ' (' + age + ')' : '') : '—'),
    detailRow('ID GLPI', '#' + p.id),
  ].join('');
  const href = glpiUrl ? `${glpiUrl}/front/phone.form.php?id=${p.id}` : null;
  openDetail(p.name, 'Téléphone', rows, href);
}

document.querySelectorAll('#view-phones th.sortable').forEach(th => {
  th.addEventListener('click', () => {
    const key = th.dataset.sort;
    phonesSort.dir = (phonesSort.key === key) ? -phonesSort.dir : 1;
    phonesSort.key = key;
    renderPhones();
  });
});

document.getElementById('phones-search').addEventListener('input', renderPhones);

document.getElementById('phones-export').addEventListener('click', () => {
  const csv = toCsv(phonesData, [
    { label: 'Modèle', get: p => p.name },
    { label: 'Fabricant', get: p => p.manufacturer || '' },
    { label: 'Utilisateur', get: p => p.user || '' },
    { label: 'Numéro', get: p => p.number || '' },
    { label: 'Forfait', get: p => p.plan || '' },
    { label: 'OS', get: p => p.os || '' },
    { label: 'Date d\'achat', get: p => p.buy_date || '' },
    { label: 'Statut', get: p => p.state || '' },
  ]);
  downloadCsv(csv, 'telephones_' + new Date().toISOString().slice(0, 10) + '.csv');
});

// ---------- Licences ----------
// Viennent de data.json (build_licenses dans generate_dashboard_data.py).
let licensesData = [];
let licensesSort = { key: 'total_price', dir: -1 };
let licensesVendorFilter = 'all';

const euroFmt = new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'EUR' });

function euros(v) {
  return (v === null || v === undefined) ? '—' : euroFmt.format(v);
}

function loadLicenses(data) {
  const agg = data.licenses || {};
  licensesData = data.licenses_list || [];
  document.getElementById('nav-licenses').textContent = data.licenses_list ? String(licensesData.length) : '—';
  const parts = [];
  if (licensesData.length) {
    parts.push(licensesData.length + ' produit' + (licensesData.length > 1 ? 's' : ''));
    parts.push((agg.seats || 0) + ' licences');
    parts.push(euros(agg.annual_cost || 0) + ' / an');
  }
  if (agg.without_price) parts.push(agg.without_price + ' sans prix');
  document.getElementById('licenses-summary').textContent = agg.error
    ? 'Lecture GLPI impossible : ' + agg.error
    : parts.join(' · ');

  // Une puce par éditeur présent (Microsoft, Adobe...).
  const chips = document.getElementById('licenses-filters');
  const vendors = Object.keys(agg.by_manufacturer || {});
  if (!vendors.includes(licensesVendorFilter)) licensesVendorFilter = 'all';
  chips.innerHTML = [['all', 'Tous'], ...vendors.map(v => [v, v])].map(([key, label]) =>
    `<div class="chip${key === licensesVendorFilter ? ' active' : ''}" data-vendor="${escapeHtml(key)}">${escapeHtml(label)}</div>`
  ).join('');
  chips.querySelectorAll('.chip').forEach(chip => {
    chip.addEventListener('click', () => {
      chips.querySelectorAll('.chip').forEach(c => c.classList.remove('active'));
      chip.classList.add('active');
      licensesVendorFilter = chip.dataset.vendor;
      renderLicenses();
    });
  });
  renderLicenses();
}

function licenseVendor(l) {
  return l.manufacturer || 'Sans éditeur';
}

function licenseExpireCell(l) {
  if (!l.expire) return '<span style="color:var(--text-faint)">—</span>';
  const d = new Date(l.expire).toLocaleDateString('fr-FR');
  if (l.days_left < 0) return `<span class="tag crit"><span class="tag-dot"></span>expirée le ${d}</span>`;
  if (l.days_left <= 30) return `<span class="tag warn"><span class="tag-dot"></span>${d}</span>`;
  return `<span class="mono">${d}</span>`;
}

function renderLicenses() {
  markSort('#view-licenses', licensesSort);
  const q = document.getElementById('licenses-search').value.trim().toLowerCase();
  let rows = licensesData.filter(l =>
    (licensesVendorFilter === 'all' || licenseVendor(l) === licensesVendorFilter) &&
    (!q ||
      (l.name || '').toLowerCase().includes(q) ||
      (l.software || '').toLowerCase().includes(q) ||
      (l.manufacturer || '').toLowerCase().includes(q) ||
      (l.reseller || '').toLowerCase().includes(q) ||
      (l.comment || '').toLowerCase().includes(q))
  );
  rows = sortRows(rows, licensesSort);

  document.getElementById('licenses-count').textContent = rows.length + ' / ' + licensesData.length;
  const table = document.getElementById('licenses-table');
  const body = document.getElementById('licenses-body');
  const empty = document.getElementById('licenses-empty');

  if (rows.length === 0) {
    table.style.display = 'none';
    empty.style.display = 'block';
    empty.textContent = licensesData.length === 0
      ? 'Aucune licence dans GLPI (ou data.json généré avant l\'ajout de cet onglet).'
      : 'Aucune licence ne correspond à la recherche.';
    return;
  }
  table.style.display = 'table';
  empty.style.display = 'none';

  const shownTotal = rows.reduce((sum, l) => sum + (l.total_price || 0), 0);
  body.innerHTML = rows.map(l => `
    <tr class="clickable" data-license-id="${l.id}">
      <td class="id-cell"><span class="id-name">${escapeHtml(l.name)}</span>${l.software && l.software !== l.name ? `<span class="id-sub">${escapeHtml(l.software)}</span>` : ''}</td>
      <td>${escapeHtml(l.manufacturer || '—')}</td>
      <td>${escapeHtml(l.reseller || '—')}</td>
      <td class="mono" style="text-align:right">${l.number === null ? 'illimité' : l.number}</td>
      <td class="mono" style="text-align:right">${euros(l.unit_price)}</td>
      <td class="mono" style="text-align:right">${euros(l.total_price)}</td>
    </tr>`).join('') + `
    <tr>
      <td colspan="5" style="text-align:right;color:var(--text-faint)">Total ${rows.length === licensesData.length ? 'annuel' : 'affiché'}</td>
      <td class="mono" style="text-align:right;font-weight:600">${euros(shownTotal)}</td>
    </tr>`;

  body.querySelectorAll('tr[data-license-id]').forEach(tr => {
    tr.addEventListener('click', () => openLicenseDetail(Number(tr.dataset.licenseId)));
  });
}

function openLicenseDetail(id) {
  const l = licensesData.find(x => x.id === id);
  if (!l) return;
  const rows = [
    detailRow('Logiciel', escapeHtml(l.software || '—')),
    detailRow('Éditeur', escapeHtml(l.manufacturer || '—')),
    detailRow('Fournisseur', escapeHtml(l.reseller || '—')),
    detailRow('Nombre', l.number === null ? 'illimité' : String(l.number)),
    detailRow('Prix unitaire', l.unit_price === null ? '—' : euros(l.unit_price) + ' / an'),
    detailRow('Total annuel', l.total_price === null ? '—' : euros(l.total_price)),
    ...(l.expire ? [detailRow('Expiration', licenseExpireCell(l))] : []),
    detailRow('Commentaire', l.comment ? escapeHtml(l.comment).replace(/\n/g, '<br>') : '—'),
    detailRow('ID GLPI', '#' + l.id),
  ].join('');
  const href = glpiUrl ? `${glpiUrl}/front/softwarelicense.form.php?id=${l.id}` : null;
  openDetail(l.name, 'Licence', rows, href);
}

document.querySelectorAll('#view-licenses th.sortable').forEach(th => {
  th.addEventListener('click', () => {
    const key = th.dataset.sort;
    licensesSort.dir = (licensesSort.key === key) ? -licensesSort.dir : 1;
    licensesSort.key = key;
    renderLicenses();
  });
});

document.getElementById('licenses-search').addEventListener('input', renderLicenses);

document.getElementById('licenses-export').addEventListener('click', () => {
  const num = v => (v === null || v === undefined) ? '' : String(v).replace('.', ',');
  const csv = toCsv(licensesData, [
    { label: 'Licence', get: l => l.name },
    { label: 'Logiciel', get: l => l.software || '' },
    { label: 'Éditeur', get: l => l.manufacturer || '' },
    { label: 'Fournisseur', get: l => l.reseller || '' },
    { label: 'Nombre', get: l => l.number === null ? 'illimité' : l.number },
    { label: 'Prix unitaire / an', get: l => num(l.unit_price) },
    { label: 'Total / an', get: l => num(l.total_price) },
  ]);
  downloadCsv(csv, 'licences_' + new Date().toISOString().slice(0, 10) + '.csv');
});

// ---------- Archives PST ----------
let pstData = [];
let pstSort = { key: 'days_remaining', dir: 1 };
let pstStatusFilter = 'all';
const PST_STATUS_RANK = { crit: 0, warn: 1, ok: 2 };
const PST_STATUS_LABELS = {
  ok: ['ok', 'OK'],
  warn: ['warn', 'À surveiller'],
  crit: ['crit', 'À supprimer'],
};

async function loadPst() {
  try {
    const res = await authFetch('./pst_archives.json', { cache: 'no-store' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const data = await res.json();
    const genStr = data.generated_at
      ? 'Scanné le ' + new Date(data.generated_at).toLocaleString('fr-FR', DT_FMT) +
        ' · rétention : ' + data.retention_years + ' ans'
      : '';
    document.getElementById('pst-generated').textContent = genStr;
    pstData = data.entries || [];
    const toDelete = data.counts ? (data.counts.crit || 0) : 0;
    document.getElementById('nav-pst').textContent = pstData.length ? String(pstData.length) : '—';
    document.getElementById('stat-pst').textContent = data.generated_at ? String(toDelete) : '—';
    document.getElementById('stat-pst-sub').textContent = data.generated_at
      ? pstData.length + ' archives suivies'
      : ' ';
    updatePstChipCounts();
    setStatLevel('stat-pst', toDelete ? 'crit' : data.generated_at ? 'ok' : null);
    setNavAlert('pst', toDelete ? 'crit' : null, toDelete ? plural(toDelete, 'archive') + ' à supprimer' : '');
    setAttention('pst', toDelete ? [{ level: 'crit', view: 'pst',
      text: plural(toDelete, 'archive PST', 'archives PST') + ' à supprimer (rétention dépassée)',
      sub: pstData.filter(e => e.status === 'crit').slice(0, 4).map(e => e.display_name).join(', ') }] : []);
    renderPst();
  } catch (err) {
    const msg = 'Aucune donnée d\'archive disponible (pst_archives.json introuvable ou vide).';
    setAttention('pst', [{ level: 'warn', view: 'pst', text: 'Données des archives PST indisponibles', sub: 'pst_archives.json introuvable ou illisible' }]);
    document.getElementById('pst-table').style.display = 'none';
    document.getElementById('pst-empty').style.display = 'block';
    document.getElementById('pst-empty').textContent = msg;
    document.getElementById('nav-pst').textContent = '—';
    document.getElementById('stat-pst').textContent = '—';
  }
}

function renderPst() {
  markSort('#view-pst', pstSort);
  const q = document.getElementById('pst-search').value.trim().toLowerCase();
  let rows = pstData.filter(e =>
    (pstStatusFilter === 'all' || e.status === pstStatusFilter) &&
    (!q ||
      (e.display_name || '').toLowerCase().includes(q) ||
      (e.raw_name || '').toLowerCase().includes(q) ||
      (e.path || '').toLowerCase().includes(q))
  );

  rows = [...rows].sort((a, b) => {
    let va, vb;
    if (pstSort.key === 'status') {
      va = PST_STATUS_RANK[a.status] ?? 9;
      vb = PST_STATUS_RANK[b.status] ?? 9;
    } else {
      va = a[pstSort.key];
      vb = b[pstSort.key];
      if (typeof va === 'string') va = va.toLowerCase();
      if (typeof vb === 'string') vb = vb.toLowerCase();
    }
    if (va < vb) return -1 * pstSort.dir;
    if (va > vb) return 1 * pstSort.dir;
    return 0;
  });

  document.getElementById('pst-count').textContent = rows.length + ' / ' + pstData.length;

  const table = document.getElementById('pst-table');
  const body = document.getElementById('pst-body');
  const empty = document.getElementById('pst-empty');

  if (rows.length === 0) {
    table.style.display = 'none';
    empty.style.display = 'block';
    empty.textContent = pstData.length === 0
      ? 'Aucune archive PST scannée (ou pst_archives.json pas encore disponible).'
      : 'Aucune archive ne correspond à la recherche ou au filtre.';
    return;
  }
  table.style.display = 'table';
  empty.style.display = 'none';

  body.innerHTML = rows.map(e => {
    const [cls, label] = PST_STATUS_LABELS[e.status] || PST_STATUS_LABELS.ok;
    const departStr = e.departure_date ? new Date(e.departure_date).toLocaleDateString('fr-FR') : '—';
    const dueStr = e.delete_due_date ? new Date(e.delete_due_date).toLocaleDateString('fr-FR') : '—';
    const daysStr = e.days_remaining < 0
      ? 'En retard (' + Math.abs(e.days_remaining) + ' j)'
      : e.days_remaining + ' j';
    return `
      <tr>
        <td class="id-cell"><span class="id-name">${escapeHtml(e.display_name)}</span><span class="id-sub">${escapeHtml(e.path)}</span></td>
        <td class="mono">${departStr}</td>
        <td class="mono">${dueStr}</td>
        <td class="mono"${e.status === 'crit' ? ' style="color:var(--crit)"' : ''}>${daysStr}</td>
        <td class="mono">${formatSize(e.size_bytes || 0)}</td>
        <td><span class="tag ${cls}"><span class="tag-dot"></span>${label}</span></td>
      </tr>`;
  }).join('');
}

document.querySelectorAll('#view-pst th.sortable').forEach(th => {
  th.addEventListener('click', () => {
    const key = th.dataset.sort;
    pstSort.dir = (pstSort.key === key) ? -pstSort.dir : 1;
    pstSort.key = key;
    renderPst();
  });
});

document.getElementById('pst-search').addEventListener('input', renderPst);

// Puces de statut (Tous / À supprimer / À surveiller / OK), avec le nombre d'archives.
document.querySelectorAll('#pst-filters .chip').forEach(chip => {
  chip.addEventListener('click', () => {
    document.querySelectorAll('#pst-filters .chip').forEach(c => c.classList.remove('active'));
    chip.classList.add('active');
    pstStatusFilter = chip.dataset.status;
    renderPst();
  });
});
function updatePstChipCounts() {
  document.querySelectorAll('#pst-filters .chip').forEach(chip => {
    if (!chip.dataset.label) chip.dataset.label = chip.textContent;
    const st = chip.dataset.status;
    const n = st === 'all' ? pstData.length : pstData.filter(e => e.status === st).length;
    chip.textContent = chip.dataset.label + ' · ' + n;
  });
}

document.getElementById('pst-export').addEventListener('click', () => {
  const csv = toCsv(pstData, [
    { label: 'Personne', get: e => e.display_name },
    { label: 'Fichier/dossier', get: e => e.path },
    { label: 'Date de départ', get: e => e.departure_date },
    { label: 'À supprimer le', get: e => e.delete_due_date },
    { label: 'Jours restants', get: e => e.days_remaining },
    { label: 'Taille', get: e => e.size_bytes },
    { label: 'Statut', get: e => PST_STATUS_LABELS[e.status] ? PST_STATUS_LABELS[e.status][1] : e.status },
  ]);
  downloadCsv(csv, 'archives_pst_' + new Date().toISOString().slice(0, 10) + '.csv');
});

// Echappe aussi " et ' : la fonction est utilisee dans des attributs
// (title="...", data-...="..."), ou un guillemet non echappe permettait
// d'injecter du JavaScript (ex. cible de scan  x" onfocus="...).
function escapeHtml(str) {
  return String(str ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

// ---------- Disques spares ----------
// spares.json (tenu a jour depuis cet onglet, boutons + / −, via le CGI
// spares.py) : stock de disques de rechange et disques montes en prod,
// rapproches par P/N. Couleur d'un P/N = couverture de sa reference.
let sparesRaw = null;
let sparesPn = [];
let sparesSort = { key: 'state', dir: 1 };
let sparesBusy = false;
const SPARE_STATE_RANK = { crit: 0, warn: 1, ok: 2, none: 3 };
const SPARE_STATE_LABELS = {
  crit: 'Aucun spare',
  warn: 'Stock bas',
  ok: 'Couvert',
  none: 'Pas en prod',
};

function capacityToGb(c) {
  const m = String(c || '').replace(',', '.').match(/([\d.]+)\s*([TG])/i);
  if (!m) return 0;
  return parseFloat(m[1]) * (m[2].toUpperCase() === 'T' ? 1000 : 1);
}

function buildSparesPn(data) {
  // Orange tant que le stock est <= warnAt (2 par defaut),
  // vert au-dessus, rouge a 0. Modifiable : spare_warn_at dans spares.json,
  // ou warn_at sur une ligne de spares.
  const globalWarn = Number.isFinite(Number(data.spare_warn_at)) ? Number(data.spare_warn_at) : 2;
  const byPn = new Map();
  const get = pn => {
    if (!byPn.has(pn)) byPn.set(pn, { pn, spare: 0, prod: 0, servers: [], capacities: new Set(), brands: new Set(), warnAt: globalWarn, inStock: false });
    return byPn.get(pn);
  };
  (data.spares || []).forEach(s => {
    const r = get(String(s.pn || '').trim());
    r.spare += Number(s.count) || 0;
    r.inStock = true;
    if (s.capacity) r.capacities.add(String(s.capacity));
    if (s.brand) r.brands.add(String(s.brand));
    if (s.warn_at !== undefined && Number.isFinite(Number(s.warn_at))) r.warnAt = Number(s.warn_at);
  });
  (data.prod || []).forEach(p => {
    const r = get(String(p.pn || '').trim());
    const n = Number(p.count) || 0;
    r.prod += n;
    if (n > 0) r.servers.push({ name: p.server || '?', count: n });
    if (p.capacity) r.capacities.add(String(p.capacity));
    if (p.brand) r.brands.add(String(p.brand));
  });
  return [...byPn.values()].map(r => {
    let state;
    if (r.prod === 0) state = 'none';
    else if (r.spare === 0) state = 'crit';
    else if (r.spare <= r.warnAt) state = 'warn';
    else state = 'ok';
    const caps = [...r.capacities];
    return { ...r, state, capacity: caps.join(' / '), capacityMismatch: caps.length > 1, brand: [...r.brands].join(' / ') };
  });
}

function pnState(pn) {
  const r = sparesPn.find(x => x.pn === String(pn || '').trim());
  return r ? r.state : 'none';
}

function pnTagHtml(pn) {
  const st = pnState(pn);
  return `<span class="tag pn-tag ${st}" data-pn="${escapeHtml(pn)}" title="${escapeHtml(SPARE_STATE_LABELS[st])} · cliquer pour filtrer"><span class="tag-dot"></span>${escapeHtml(pn)}</span>`;
}

// Couleur d'un nombre de spares : rouge a 0, orange jusqu'au seuil, vert au-dessus.
function spareCountCls(n, lineWarn) {
  const raw = lineWarn !== undefined ? lineWarn : (sparesRaw || {}).spare_warn_at;
  const warnAt = Number.isFinite(Number(raw)) ? Number(raw) : 2;
  return n <= 0 ? 'zero' : n <= warnAt ? 'low' : 'good';
}

function qtyHtml(list, row) {
  const n = Number(row.count) || 0;
  const key = `data-list="${list}" data-pn="${escapeHtml(row.pn)}"` + (list === 'prod' ? ` data-server="${escapeHtml(row.server)}"` : '');
  return `<span class="qty">
      <button type="button" class="qty-btn" data-delta="-1" ${key} ${n <= 0 ? 'disabled' : ''} title="Retirer un disque">−</button>
      <span class="spare-count${list === 'spares' ? ' ' + spareCountCls(n, row.warn_at) : ''}">${n}</span>
      <button type="button" class="qty-btn" data-delta="1" ${key} title="Ajouter un disque">+</button>
      ${n <= 0 ? `<button type="button" class="qty-btn qty-del" data-action="delete" ${key} title="Supprimer cette ligne">×</button>` : ''}
    </span>`;
}

function applySparesData(data) {
  sparesRaw = data;
  sparesPn = buildSparesPn(data);
  const totalSpare = (data.spares || []).reduce((a, s) => a + (Number(s.count) || 0), 0);
  const totalProd = (data.prod || []).reduce((a, p) => a + (Number(p.count) || 0), 0);
  const servers = new Set((data.prod || []).map(p => String(p.server || '').toUpperCase()));
  const crit = sparesPn.filter(r => r.state === 'crit');
  const warn = sparesPn.filter(r => r.state === 'warn');
  document.getElementById('spares-total-spare').textContent = String(totalSpare);
  document.getElementById('spares-total-spare-sub').textContent = plural((data.spares || []).length, 'référence') + ' en stock';
  document.getElementById('spares-total-prod').textContent = String(totalProd);
  document.getElementById('spares-total-prod-sub').textContent = 'sur ' + plural(servers.size, 'serveur');
  document.getElementById('spares-count-crit').textContent = String(crit.length);
  document.getElementById('spares-count-warn').textContent = String(warn.length);
  const warnAt = Number.isFinite(Number(data.spare_warn_at)) ? Number(data.spare_warn_at) : 2;
  document.getElementById('spares-count-warn-sub').textContent = '1 à ' + warnAt + ' disques en stock';
  document.getElementById('nav-spares').textContent = String(totalSpare);
  const upd = data.updated_at ? new Date(data.updated_at) : null;
  document.getElementById('spares-generated').textContent = upd && !isNaN(upd)
    ? 'Modifié le ' + upd.toLocaleString('fr-FR', DT_FMT) + (data.updated_by ? ' par ' + data.updated_by : '')
    : '';
  setNavAlert('spares', crit.length ? 'crit' : warn.length ? 'warn' : null,
    crit.length ? plural(crit.length, 'référence') + ' sans spare' : warn.length ? plural(warn.length, 'référence') + ' en stock bas' : '');
  const att = [];
  crit.forEach(r => att.push({ level: 'crit', view: 'spares',
    text: 'Aucun disque spare pour le P/N ' + r.pn + (r.capacity ? ' (' + r.capacity + ')' : ''),
    sub: plural(r.prod, 'disque') + ' en prod : ' + r.servers.map(s => s.name).filter((v, i, a) => a.indexOf(v) === i).join(', ') }));
  warn.forEach(r => att.push({ level: 'warn', view: 'spares',
    text: 'Stock spare bas pour le P/N ' + r.pn, sub: r.spare + ' en stock (orange jusqu\'à ' + r.warnAt + ') · ' + plural(r.prod, 'disque') + ' en prod' }));
  sparesPn.filter(r => r.capacityMismatch).forEach(r => att.push({ level: 'warn', view: 'spares',
    text: 'Capacités différentes pour le P/N ' + r.pn, sub: r.capacity + ' (vérifier spares.json)' }));
  setAttention('spares', att);
  fillSpareDatalists();
  renderSpares();
}

// Suggestions du formulaire : serveurs (prod + servers.json), P/N et capacites connus.
function fillSpareDatalists() {
  const opts = vals => [...new Set(vals.filter(Boolean).map(v => String(v).trim()))]
    .sort((a, b) => a.localeCompare(b)).map(v => `<option value="${escapeHtml(v)}"></option>`).join('');
  const d = sparesRaw || {};
  document.getElementById('spare-servers-list').innerHTML = opts([
    ...(d.prod || []).map(p => String(p.server || '').toUpperCase()),
    ...serversData.map(x => String(x.name || '').toUpperCase()).filter(n => /-SRV$/.test(n)),
  ]);
  document.getElementById('spare-pn-list').innerHTML = opts([...(d.spares || []), ...(d.prod || [])].map(x => x.pn));
  document.getElementById('spare-cap-list').innerHTML = opts([...(d.spares || []), ...(d.prod || [])].map(x => x.capacity));
}

function sparesPost(payload) {
  return authFetch('/itlens/api/spares', { method: 'POST', body: JSON.stringify(payload) })
    .then(async res => {
      const result = await res.json().catch(() => ({}));
      if (!res.ok || !result.data) throw new Error(result.error || 'HTTP ' + res.status);
      return result.data;
    });
}

document.getElementById('spare-add-list').addEventListener('change', e => {
  document.getElementById('spare-add-server-wrap').style.display = e.target.value === 'prod' ? '' : 'none';
  document.getElementById('spare-add-server').required = e.target.value === 'prod';
});
// P/N deja connu : marque et capacite reprises de la ligne existante.
document.getElementById('spare-add-pn').addEventListener('change', e => {
  const pn = e.target.value.trim();
  const known = [...((sparesRaw || {}).spares || []), ...((sparesRaw || {}).prod || [])].find(x => String(x.pn).trim() === pn);
  if (known) {
    if (known.brand) document.getElementById('spare-add-brand').value = known.brand;
    if (known.capacity) document.getElementById('spare-add-capacity').value = known.capacity;
  }
});
document.getElementById('spare-add-form').addEventListener('submit', async e => {
  e.preventDefault();
  if (sparesBusy) return;
  const list = document.getElementById('spare-add-list').value;
  const payload = {
    action: 'add', list,
    pn: document.getElementById('spare-add-pn').value.trim(),
    brand: document.getElementById('spare-add-brand').value.trim(),
    capacity: document.getElementById('spare-add-capacity').value.trim(),
    count: parseInt(document.getElementById('spare-add-count').value, 10),
  };
  if (list === 'prod') payload.server = document.getElementById('spare-add-server').value.trim().toUpperCase();
  if (!Number.isInteger(payload.count)) { showToast('Nombre invalide'); return; }
  const btn = document.getElementById('spare-add-submit');
  sparesBusy = true;
  btn.disabled = true;
  try {
    applySparesData(await sparesPost(payload));
    showToast('Ajouté : ' + payload.count + ' × ' + payload.pn + (list === 'prod' ? ' sur ' + payload.server : ' en stock'), 'ok', 4000);
    document.getElementById('spare-add-pn').value = '';
    document.getElementById('spare-add-count').value = '1';
  } catch (err) {
    showToast('Ajout non enregistré : ' + err.message);
  } finally {
    sparesBusy = false;
    btn.disabled = false;
  }
});

async function loadSpares() {
  try {
    const res = await authFetch('./spares.json', { cache: 'no-store' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    applySparesData(await res.json());
  } catch (err) {
    sparesRaw = null;
    sparesPn = [];
    document.getElementById('spares-pn-table').style.display = 'none';
    const empty = document.getElementById('spares-empty');
    empty.style.display = 'block';
    empty.textContent = 'Aucune donnée disponible (spares.json introuvable ou illisible).';
    document.getElementById('spares-stock-body').innerHTML = '';
    document.getElementById('spares-prod-body').innerHTML = '';
    document.getElementById('nav-spares').textContent = '—';
    setAttention('spares', [{ level: 'warn', view: 'spares', text: 'Disques spares indisponibles', sub: 'spares.json introuvable ou illisible (Alias Apache, /opt/itlens/json)' }]);
  }
}

function renderSpares() {
  if (!sparesRaw) return;
  markSort('#view-spares', sparesSort);
  const q = document.getElementById('spares-search').value.trim().toLowerCase();
  const match = (...vals) => !q || vals.some(v => String(v || '').toLowerCase().includes(q));

  // Couverture par P/N
  const rows = sparesPn.filter(r => match(r.pn, r.capacity, r.brand, SPARE_STATE_LABELS[r.state], ...r.servers.map(s => s.name)));
  rows.sort((a, b) => {
    let va, vb;
    if (sparesSort.key === 'state') {
      va = SPARE_STATE_RANK[a.state]; vb = SPARE_STATE_RANK[b.state];
      if (va === vb) { va = -a.prod; vb = -b.prod; }
    } else if (sparesSort.key === 'capacity') {
      va = capacityToGb(a.capacity); vb = capacityToGb(b.capacity);
    } else {
      va = a[sparesSort.key]; vb = b[sparesSort.key];
    }
    if (va < vb) return -1 * sparesSort.dir;
    if (va > vb) return 1 * sparesSort.dir;
    return 0;
  });
  document.getElementById('spares-result-count').textContent = rows.length + ' / ' + sparesPn.length;
  const table = document.getElementById('spares-pn-table');
  const empty = document.getElementById('spares-empty');
  if (!rows.length) {
    table.style.display = 'none';
    empty.style.display = 'block';
    empty.textContent = sparesPn.length ? 'Aucune référence ne correspond au filtre.' : 'spares.json ne contient aucun disque.';
  } else {
    table.style.display = 'table';
    empty.style.display = 'none';
  }
  const tagCls = { crit: 'crit', warn: 'warn', ok: 'ok', none: 'none' };
  document.getElementById('spares-pn-body').innerHTML = rows.map(r => {
    // Nombre de serveurs agrege (un meme serveur peut avoir plusieurs lignes)
    const per = new Map();
    r.servers.forEach(s => per.set(s.name, (per.get(s.name) || 0) + s.count));
    const servers = [...per.entries()].map(([name, n]) =>
      `<span class="spare-server"><span class="spare-link" data-filter="${escapeHtml(name)}">${escapeHtml(name)}</span> <span class="type-pill">×${n}</span></span>`).join('') || '<span class="type-pill">—</span>';
    const mismatch = r.capacityMismatch
      ? '<div class="id-sub" style="color:var(--warn-text)">capacités différentes</div>' : '';
    const ratio = r.prod ? `<span class="id-sub">${Math.round(r.spare * 100 / r.prod)} % du parc</span>` : '';
    return `
      <tr>
        <td>${pnTagHtml(r.pn)}</td>
        <td><div class="id-cell"><span>${escapeHtml(r.capacity || '—')}</span><span class="id-sub">${escapeHtml(r.brand)}</span>${mismatch}</div></td>
        <td><div class="id-cell"><span class="spare-count ${spareCountCls(r.spare, r.warnAt)}">${r.spare}</span>${ratio}</div></td>
        <td><span class="spare-count">${r.prod}</span></td>
        <td style="white-space:normal">${servers}</td>
        <td><span class="tag ${tagCls[r.state]}"><span class="tag-dot"></span>${SPARE_STATE_LABELS[r.state]}</span>${r.state === 'warn' ? `<span class="id-sub">≤ ${r.warnAt} en stock</span>` : ''}</td>
      </tr>`;
  }).join('');

  // Tableaux Spare et Prod (ordre du fichier, comme le classeur)
  const stock = (sparesRaw.spares || []).filter(s => match(s.pn, s.brand, s.capacity));
  document.getElementById('spares-stock-count').textContent = plural(stock.reduce((a, s) => a + (Number(s.count) || 0), 0), 'disque');
  document.getElementById('spares-stock-body').innerHTML = stock.map(s => `
      <tr>
        <td>${qtyHtml('spares', s)}</td>
        <td>${escapeHtml(s.brand || '')}</td>
        <td>${escapeHtml(s.capacity || '')}</td>
        <td>${pnTagHtml(s.pn)}</td>
      </tr>`).join('') || '<tr><td colspan="4" class="type-pill">Aucune ligne</td></tr>';
  const prod = (sparesRaw.prod || []).filter(p => match(p.server, p.pn, p.brand, p.capacity));
  document.getElementById('spares-prod-count').textContent = plural(prod.reduce((a, p) => a + (Number(p.count) || 0), 0), 'disque');
  // Une ligne par serveur : ses differentes references empilees dans les
  // cellules (le fichier garde une entree par serveur et par P/N, ce qui
  // permet aux boutons + / − de viser la bonne reference).
  const groups = new Map();
  prod.forEach(p => {
    const key = String(p.server || '').trim().toUpperCase();
    if (!groups.has(key)) groups.set(key, { server: p.server || '', rows: [] });
    groups.get(key).rows.push(p);
  });
  const stack = (rows, fn) => rows.map(r => `<div class="spare-stack">${fn(r)}</div>`).join('');
  document.getElementById('spares-prod-body').innerHTML = [...groups.values()].map(g => {
    const total = g.rows.reduce((a, r) => a + (Number(r.count) || 0), 0);
    const sub = g.rows.length > 1 ? `<span class="id-sub">${plural(total, 'disque')} · ${g.rows.length} références</span>` : '';
    return `
      <tr>
        <td><div class="id-cell"><span class="spare-link id-name" data-filter="${escapeHtml(g.server)}">${escapeHtml(g.server)}</span>${sub}</div></td>
        <td>${stack(g.rows, r => qtyHtml('prod', r))}</td>
        <td>${stack(g.rows, r => escapeHtml(r.brand || ''))}</td>
        <td>${stack(g.rows, r => escapeHtml(r.capacity || ''))}</td>
        <td>${stack(g.rows, r => pnTagHtml(r.pn))}</td>
      </tr>`;
  }).join('') || '<tr><td colspan="5" class="type-pill">Aucune ligne</td></tr>';
}

async function changeSpare(btn) {
  if (sparesBusy) return;
  const payload = btn.dataset.action === 'delete'
    ? { action: 'delete', list: btn.dataset.list, pn: btn.dataset.pn }
    : { list: btn.dataset.list, pn: btn.dataset.pn, delta: Number(btn.dataset.delta) };
  if (btn.dataset.server !== undefined) payload.server = btn.dataset.server;
  if (payload.action === 'delete' && !confirm('Supprimer la ligne ' + payload.pn +
      (payload.server ? ' de ' + payload.server : ' du stock') + ' ?')) return;
  sparesBusy = true;
  document.querySelectorAll('#view-spares .qty-btn').forEach(b => { b.dataset.wasDisabled = b.disabled ? '1' : ''; b.disabled = true; });
  try {
    applySparesData(await sparesPost(payload));
  } catch (err) {
    showToast('Modification non enregistrée : ' + err.message);
    document.querySelectorAll('#view-spares .qty-btn').forEach(b => { b.disabled = b.dataset.wasDisabled === '1'; });
  } finally {
    sparesBusy = false;
  }
}

// Un seul ecouteur pour toute la vue : boutons + / −, clic sur un P/N ou un serveur.
document.getElementById('view-spares').addEventListener('click', e => {
  const btn = e.target.closest('.qty-btn');
  if (btn) { if (!btn.disabled) changeSpare(btn); return; }
  const tag = e.target.closest('[data-pn].pn-tag, .spare-link');
  if (tag) {
    const input = document.getElementById('spares-search');
    const v = tag.dataset.pn || tag.dataset.filter || '';
    input.value = input.value === v ? '' : v;
    renderSpares();
  }
});
document.querySelectorAll('#view-spares th.sortable').forEach(th => {
  th.addEventListener('click', () => {
    const key = th.dataset.sort;
    sparesSort.dir = (sparesSort.key === key) ? -sparesSort.dir : (key === 'spare' || key === 'state' || key === 'pn' ? 1 : -1);
    sparesSort.key = key;
    renderSpares();
  });
});
document.getElementById('spares-search').addEventListener('input', renderSpares);

// ---------- Navigation entre vues ----------
const PAGE_TITLES = {
  overview: ['Vue d\'ensemble du parc', 'État consolidé — postes et comptes'],
  computers: ['Postes', 'Liste complète des ordinateurs référencés dans GLPI'],
  users: ['Utilisateurs', 'Liste complète des comptes référencés dans GLPI'],
  phones: ['Téléphones', 'Flotte mobile : utilisateurs, numéros et forfaits'],
  licenses: ['Licences', 'Abonnements logiciels : nombre de licences et coût annuel'],
  backups: ['Sauvegardes', 'Date et état des derniers passages de sauvegarde'],
  'ad-risk': ['Comptes AD à risque', 'Comptes privilégiés, dormants ou mal configurés côté Active Directory'],
  certs: ['Certificats', 'Dates d\'expiration réelles : services en direct et fichiers du partage Certs'],
  pst: ['Archives PST', 'Archives des anciens collaborateurs et leur échéance de suppression'],
  reports: ['Scans', 'Scans de ports lancés depuis la fiche d\'un poste'],
  servers: ['Serveurs', 'Joignabilité, ports clés, latence et disque de chaque serveur'],
  spares: ['Disques spares', 'Stock de disques de rechange et disques en production, rapprochés par P/N'],
  infra: ['Infrastructure', 'Cartographie réseau Entreprise'],
};

function showView(name) {
  document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
  document.getElementById('view-' + name).classList.add('active');
  document.querySelectorAll('.nav-item').forEach(n => n.classList.toggle('active', n.dataset.view === name));
  const [title, sub] = PAGE_TITLES[name];
  document.getElementById('page-title').textContent = title;
  document.getElementById('page-subtitle').textContent = sub;
  document.title = (name === 'overview' ? '' : title + ' — ') + 'ITLens';
  window.scrollTo(0, 0);
  if (name === 'reports') loadReports();
  if (name === 'servers') loadServers();
  // Onglet courant dans l'URL (#licenses...) : « Rafraîchir » et F5
  // rechargent la page, restoreView() y revient ensuite.
  try {
    history.replaceState(null, '', name === 'overview'
      ? location.pathname + location.search
      : '#' + name);
  } catch (e) { /* URL non modifiable : on reste sur l'onglet sans le memoriser */ }
}

// Appelee une fois, apres la connexion (loadDashboard).
let viewRestored = false;
function restoreView() {
  if (viewRestored) return;
  viewRestored = true;
  const name = decodeURIComponent(location.hash.slice(1));
  if (name && name !== 'overview' && PAGE_TITLES[name] && document.getElementById('view-' + name)) {
    showView(name);
  }
}

document.querySelectorAll('.nav-item[data-view]').forEach(el => {
  el.tabIndex = 0;
  el.addEventListener('click', () => { if (!navEditing) showView(el.dataset.view); });
  el.addEventListener('keydown', e => { if (e.key === 'Enter' && !navEditing) showView(el.dataset.view); });
});

// ---------- Ordre des onglets ----------
// « ⇅ Ordre des onglets » sous le menu : en mode edition, les onglets se
// deplacent par glisser-deposer (souris) ou avec les fleches ▲▼. L'ordre est
// memorise dans ce navigateur (localStorage), pas sur le serveur : chaque
// poste garde le sien, et rien n'est ecrit sur srv-itlens.
const NAV_ORDER_KEY = 'dashboard.navOrder';
let navEditing = false;
const navEl = document.getElementById('main-nav');
const NAV_DEFAULT = [...navEl.querySelectorAll('.nav-item[data-view]')].map(el => el.dataset.view);

function navItems() { return [...navEl.querySelectorAll('.nav-item[data-view]')]; }

function applyNavOrder(order) {
  const byView = Object.fromEntries(navItems().map(el => [el.dataset.view, el]));
  // Onglets inconnus de l'ordre memorise (ajoutes depuis) : a leur place par defaut, en fin.
  const full = order.filter(v => byView[v]).concat(NAV_DEFAULT.filter(v => !order.includes(v)));
  full.forEach(v => navEl.appendChild(byView[v]));
}

function saveNavOrder() {
  try { localStorage.setItem(NAV_ORDER_KEY, JSON.stringify(navItems().map(el => el.dataset.view))); } catch (e) { /* stockage indisponible */ }
}

try {
  const saved = JSON.parse(localStorage.getItem(NAV_ORDER_KEY) || 'null');
  if (Array.isArray(saved)) applyNavOrder(saved.filter(v => typeof v === 'string'));
} catch (e) { /* ordre memorise illisible : ordre par defaut */ }

function navMove(el, delta) {
  const items = navItems();
  const i = items.indexOf(el);
  const j = i + delta;
  if (j < 0 || j >= items.length) return;
  if (delta < 0) navEl.insertBefore(el, items[j]);
  else navEl.insertBefore(el, items[j].nextSibling);
  saveNavOrder();
}

function setNavEditing(on) {
  navEditing = on;
  document.getElementById('nav-order-toggle').textContent = on ? '✓ Terminé' : '⇅ Ordre des onglets';
  document.getElementById('nav-order-toggle').style.color = on ? 'var(--accent)' : 'var(--text-faint)';
  document.getElementById('nav-order-reset').style.display = on ? '' : 'none';
  navItems().forEach(el => {
    el.draggable = on;
    el.style.cursor = on ? 'grab' : '';
    el.style.outline = on ? '1px dashed var(--line)' : '';
    el.style.marginBottom = on ? '3px' : '';
    let arrows = el.querySelector('.nav-arrows');
    if (on && !arrows) {
      arrows = document.createElement('span');
      arrows.className = 'nav-arrows';
      arrows.style.cssText = 'display:inline-flex; gap:2px; margin-left:6px; float:right';
      [['▲', -1], ['▼', 1]].forEach(([sym, d]) => {
        const b = document.createElement('span');
        b.textContent = sym;
        b.title = d < 0 ? 'Monter' : 'Descendre';
        b.style.cssText = 'cursor:pointer; padding:0 3px; font-size:10px; color:var(--text-dim)';
        b.addEventListener('click', ev => { ev.stopPropagation(); navMove(el, d); });
        arrows.appendChild(b);
      });
      el.appendChild(arrows);
    } else if (!on && arrows) {
      arrows.remove();
    }
  });
}

let navDragged = null;
navEl.addEventListener('dragstart', e => {
  if (!navEditing) return;
  navDragged = e.target.closest('.nav-item');
  if (navDragged) { navDragged.style.opacity = '0.4'; e.dataTransfer.effectAllowed = 'move'; }
});
navEl.addEventListener('dragover', e => {
  if (!navEditing || !navDragged) return;
  e.preventDefault();
  const over = e.target.closest('.nav-item');
  if (!over || over === navDragged) return;
  const r = over.getBoundingClientRect();
  navEl.insertBefore(navDragged, e.clientY < r.top + r.height / 2 ? over : over.nextSibling);
});
navEl.addEventListener('dragend', () => {
  if (navDragged) { navDragged.style.opacity = ''; navDragged = null; saveNavOrder(); }
});
navEl.addEventListener('drop', e => { if (navEditing) e.preventDefault(); });

document.getElementById('nav-order-toggle').addEventListener('click', () => setNavEditing(!navEditing));
document.getElementById('nav-order-reset').addEventListener('click', () => {
  applyNavOrder(NAV_DEFAULT);
  try { localStorage.removeItem(NAV_ORDER_KEY); } catch (e) { /* ignore */ }
});
document.querySelectorAll('[data-back]').forEach(el => {
  el.addEventListener('click', () => showView('overview'));
});
document.getElementById('brand-home').addEventListener('click', () => showView('overview'));

// ---------- Recherche globale (sidebar) ----------
// Cherche a la fois dans les postes, les utilisateurs et les sauvegardes
// deja charges en memoire (computersData/usersData/backupsData) — pas
// d'appel reseau supplementaire, resultats instantanes.
function globalSearch(query) {
  const q = query.trim().toLowerCase();
  if (!q) return { computers: [], users: [], backups: [], phones: [], licenses: [], servers: [], certs: [], adAccounts: [] };
  const computers = computersData.filter(c =>
    (c.name || '').toLowerCase().includes(q) ||
    (c.entity || '').toLowerCase().includes(q) ||
    (c.serial || '').toLowerCase().includes(q) ||
    (c.assigned_user || '').toLowerCase().includes(q)
  ).slice(0, 6);
  const users = usersData.filter(u =>
    (u.login || '').toLowerCase().includes(q) ||
    (u.fullname || '').toLowerCase().includes(q) ||
    (u.entity || '').toLowerCase().includes(q)
  ).slice(0, 6);
  const backups = backupsData.filter(b => (b.name || '').toLowerCase().includes(q)).slice(0, 6);
  const phones = phonesData.filter(p =>
    (p.name || '').toLowerCase().includes(q) ||
    (p.user || '').toLowerCase().includes(q) ||
    phoneNumberMatch(p, q)
  ).slice(0, 6);
  const licenses = licensesData.filter(l =>
    (l.name || '').toLowerCase().includes(q) ||
    (l.manufacturer || '').toLowerCase().includes(q)
  ).slice(0, 6);
  const servers = serversData.filter(s =>
    [s.name, s.ip, s.role].join(' ').toLowerCase().includes(q)
  ).slice(0, 6);
  const certs = certsData.filter(c =>
    (c.subject_cn || '').toLowerCase().includes(q) ||
    (c.location || c.path || '').toLowerCase().includes(q) ||
    (c.san || []).join(' ').toLowerCase().includes(q)
  ).slice(0, 6);
  // Comptes AD sans fiche GLPI (comptes de service...) : absents de Utilisateurs.
  const userIds = new Set(users.map(u => u.id));
  const adAccounts = adRiskData.filter(r =>
    !userIds.has(r.id) &&
    ((r.login || '').toLowerCase().includes(q) || (r.fullname || '').toLowerCase().includes(q))
  ).slice(0, 6);
  return { computers, users, backups, phones, licenses, servers, certs, adAccounts };
}

function closeGlobalSearch() {
  document.getElementById('global-search-input').value = '';
  const box = document.getElementById('global-search-results');
  box.classList.remove('open');
  box.innerHTML = '';
}

function renderGlobalSearchResults(query) {
  const box = document.getElementById('global-search-results');
  if (!query.trim()) {
    box.classList.remove('open');
    box.innerHTML = '';
    return;
  }

  const { computers, users, backups, phones, licenses, servers, certs, adAccounts } = globalSearch(query);
  const total = computers.length + users.length + backups.length + phones.length + licenses.length +
    servers.length + certs.length + adAccounts.length;

  if (total === 0) {
    box.innerHTML = '<div class="gsr-empty">Aucun résultat.</div>';
    box.classList.add('open');
    return;
  }

  let html = '';
  if (computers.length) {
    html += '<div class="gsr-group">Postes</div>';
    html += computers.map(c => `
      <div class="gsr-item" data-gsr-type="computer" data-gsr-id="${c.id}">
        <span>${escapeHtml(c.name)}</span>
        <span class="gsr-sub">${escapeHtml(c.assigned_user || 'non attribué')} · ${escapeHtml(c.entity || '—')}</span>
      </div>`).join('');
  }
  if (users.length) {
    html += '<div class="gsr-group">Utilisateurs</div>';
    html += users.map(u => `
      <div class="gsr-item" data-gsr-type="user" data-gsr-id="${u.id}">
        <span>${escapeHtml(u.fullname || u.login || '—')}</span>
        <span class="gsr-sub">${escapeHtml(u.login || '')} · ${escapeHtml(u.entity || '—')}</span>
      </div>`).join('');
  }
  if (phones.length) {
    html += '<div class="gsr-group">Téléphones</div>';
    html += phones.map(p => `
      <div class="gsr-item" data-gsr-type="phone" data-gsr-id="${p.id}">
        <span>${escapeHtml(p.name)}</span>
        <span class="gsr-sub">${escapeHtml(p.user || 'non attribué')} · ${escapeHtml(p.number || '—')}</span>
      </div>`).join('');
  }
  if (licenses.length) {
    html += '<div class="gsr-group">Licences</div>';
    html += licenses.map(l => `
      <div class="gsr-item" data-gsr-type="license" data-gsr-id="${l.id}">
        <span>${escapeHtml(l.name)}</span>
        <span class="gsr-sub">${escapeHtml(l.manufacturer || '—')} · ${l.number === null ? 'illimité' : l.number} licence${l.number > 1 ? 's' : ''}</span>
      </div>`).join('');
  }
  if (adAccounts.length) {
    html += '<div class="gsr-group">Comptes AD à risque</div>';
    html += adAccounts.map(r => `
      <div class="gsr-item" data-gsr-type="ad-risk">
        <span>${escapeHtml(r.login || '—')}</span>
        <span class="gsr-sub">${escapeHtml(r.fullname || 'sans fiche GLPI')} · score ${escapeHtml(r.risk_score)}</span>
      </div>`).join('');
  }
  if (servers.length) {
    html += '<div class="gsr-group">Serveurs</div>';
    html += servers.map(s => `
      <div class="gsr-item" data-gsr-type="servers">
        <span>${escapeHtml(s.name)}</span>
        <span class="gsr-sub">${escapeHtml(s.ip || '')} · ${escapeHtml((SERVER_STATE_LABELS[s.state] || [, s.state || '—'])[1])}</span>
      </div>`).join('');
  }
  if (certs.length) {
    html += '<div class="gsr-group">Certificats</div>';
    html += certs.map(c => `
      <div class="gsr-item" data-gsr-type="certs">
        <span>${escapeHtml(c.subject_cn || 'sans sujet')}</span>
        <span class="gsr-sub">${escapeHtml(c.location || c.path || '')} · ${c.days_remaining === null || c.days_remaining === undefined ? '—' : escapeHtml(c.days_remaining) + ' j'}</span>
      </div>`).join('');
  }
  if (backups.length) {
    html += '<div class="gsr-group">Sauvegardes</div>';
    html += backups.map(b => `
      <div class="gsr-item" data-gsr-type="backup">
        <span>${escapeHtml(b.name)}</span>
        <span class="gsr-sub">${escapeHtml(b.path || '')}</span>
      </div>`).join('');
  }
  box.innerHTML = html;
  box.classList.add('open');

  box.querySelectorAll('.gsr-item').forEach(el => {
    el.addEventListener('click', () => {
      const type = el.dataset.gsrType;
      if (type === 'computer') openComputerDetail(Number(el.dataset.gsrId));
      else if (type === 'user') openUserDetail(Number(el.dataset.gsrId));
      else if (type === 'phone') openPhoneDetail(Number(el.dataset.gsrId));
      else if (type === 'license') openLicenseDetail(Number(el.dataset.gsrId));
      else if (type === 'backup') showView('backups');
      else if (type === 'servers' || type === 'certs' || type === 'ad-risk') showView(type);
      closeGlobalSearch();
    });
  });
}

document.getElementById('global-search-input').addEventListener('input', (e) => {
  renderGlobalSearchResults(e.target.value);
});
document.getElementById('global-search-input').addEventListener('keydown', (e) => {
  if (e.key === 'Escape') closeGlobalSearch();
});
document.addEventListener('click', (e) => {
  if (!e.target.closest('.global-search')) {
    document.getElementById('global-search-results').classList.remove('open');
  }
});
document.querySelectorAll('[data-view-link]').forEach(el => {
  const go = () => goToView(el.dataset.viewLink, el.dataset.bucketLink);
  el.addEventListener('click', go);
  if (el.tabIndex >= 0) el.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } });
});

// Clavier : Echap ferme la fiche ouverte, « / » place le curseur dans la
// recherche globale (sauf pendant une saisie).
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && detailPanel.classList.contains('open')) closeDetail();
  const typing = e.target.closest('input, textarea, select, [contenteditable="true"]');
  if (e.key === '/' && !typing && !e.ctrlKey && !e.metaKey && !e.altKey) {
    e.preventDefault();
    document.getElementById('global-search-input').focus();
  }
});

// ---------- Bouton Rafraîchir ----------
// Declenche generate_dashboard_data.py + generate_backups_data.py +
// scan_certs.py + scan_pst.py via le endpoint CGI /itlens/api/refresh
// (voir refresh.py) au lieu d'attendre le prochain passage cron. Les 4
// scripts tournent en parallele, la duree est celle du plus lent.
//
// Barre de chargement : le CGI ne renvoie rien avant la fin, donc la
// progression est ESTIMEE a partir de la duree du dernier rafraichissement
// reussi (memorisee dans le navigateur, 20 s par defaut). Elle avance vers
// 90 % sur cette duree, puis ralentit sans jamais atteindre 100 % tant que
// le serveur n'a pas repondu.
const REFRESH_DURATION_KEY = 'dashboard.refreshDurationMs';
const REFRESH_DEFAULT_MS = 20000;

function refreshEstimateMs() {
  try {
    const v = parseInt(localStorage.getItem(REFRESH_DURATION_KEY), 10);
    if (v > 0) return v;
  } catch (e) { /* stockage indisponible */ }
  return REFRESH_DEFAULT_MS;
}

function saveRefreshDuration(ms) {
  try { localStorage.setItem(REFRESH_DURATION_KEY, String(Math.round(ms))); } catch (e) { /* ignore */ }
}

function refreshProgressBar() {
  let bar = document.getElementById('refresh-progress');
  if (!bar) {
    bar = document.createElement('div');
    bar.id = 'refresh-progress';
    bar.style.cssText = 'position:fixed;top:0;left:0;height:3px;width:0;z-index:9999;'
      + 'background:var(--accent);box-shadow:0 0 6px var(--accent);'
      + 'transition:width .3s linear, opacity .4s;opacity:0;pointer-events:none;';
    document.body.appendChild(bar);
  }
  return bar;
}

function refreshPercent(elapsed, estimate) {
  const r = elapsed / estimate;
  if (r <= 1) return 90 * r;
  // Au-dela de l'estimation : approche lente de 99 %.
  return 90 + 9 * (1 - Math.exp(-(r - 1) * 2));
}

document.getElementById('refresh-btn').addEventListener('click', async () => {
  const btn = document.getElementById('refresh-btn');
  const original = btn.innerHTML;
  const bar = refreshProgressBar();
  const estimate = refreshEstimateMs();
  const start = performance.now();
  const tick = () => {
    const pct = Math.floor(refreshPercent(performance.now() - start, estimate));
    bar.style.width = pct + '%';
    btn.innerHTML = '<span class="spinner"></span> Actualisation… ' + pct + ' %';
  };
  btn.disabled = true;
  bar.style.opacity = '1';
  tick();
  const timer = setInterval(tick, 250);
  let reloading = false;
  try {
    const res = await authFetch('/itlens/api/refresh', { method: 'POST' });
    const result = await res.json().catch(() => ({}));
    if (!res.ok) {
      // Le detail des erreurs est dans le journal d'Apache (error.log),
      // la reponse ne donne que le script en echec.
      const labels = { glpi: 'postes/utilisateurs (GLPI)', backups: 'sauvegardes', certs: 'certificats', pst: 'archives PST', servers: 'serveurs' };
      const failed = Object.keys(labels).filter(k => result[k] && !result[k].ok);
      const detail = result.error
        || (failed.length ? 'échec de : ' + failed.map(k => labels[k]).join(', ') + ' (détail dans le journal Apache)' : 'HTTP ' + res.status);
      throw new Error(detail);
    }
    saveRefreshDuration(performance.now() - start);
    clearInterval(timer);
    bar.style.width = '100%';
    btn.innerHTML = '<span class="spinner"></span> Actualisation… 100 %';
    reloading = true;
    setTimeout(() => location.reload(), 300);
    return;
  } catch (err) {
    showToast('Échec de l\'actualisation : ' + err.message);
  } finally {
    clearInterval(timer);
    if (!reloading) {
      bar.style.opacity = '0';
      bar.style.width = '0';
      btn.disabled = false;
      btn.innerHTML = original;
    }
  }
});

// ---------- Tableaux détaillés (postes / utilisateurs) ----------
let computersData = [];
let usersData = [];
let adRiskData = [];
let computersSort = { key: 'days_since_update', dir: -1 };
let usersSort = { key: 'login', dir: 1 };
let adRiskSort = { key: 'risk_score', dir: -1 };
let adRiskStatusFilter = 'all';
let adRiskFlagFilter = 'all';
let computersBucketFilter = 'all';
let glpiUrl = '';

// Libellé + sévérité (classe .tag) de chaque signal de risque AD, dans
// l'ordre d'affichage voulu — miroir de AD_RISK_FLAG_LABELS côté Python
// (generate_dashboard_data.py), qui reste la source de vérité pour le
// calcul lui-même (risk_score, flags) : rien n'est recalculé ici.
const AD_RISK_FLAGS = {
  privileged_dormant:        { label: 'Privilégié dormant',            cls: 'crit' },
  disabled_but_privileged:   { label: 'Désactivé mais privilégié',      cls: 'crit' },
  asrep_roastable:           { label: 'AS-REP roastable',               cls: 'crit' },
  kerberoastable:             { label: 'Kerberoastable',                 cls: 'warn' },
  password_never_expires:    { label: 'Mdp n\'expire jamais',           cls: 'warn' },
  password_old:              { label: 'Mdp trop ancien',                cls: 'warn' },
  password_must_change:      { label: 'Changement de mdp exigé',        cls: 'warn' },
  admincount_orphan:         { label: 'adminCount orphelin',            cls: 'warn' },
  privileged:                 { label: 'Compte privilégié',              cls: 'warn' },
  dormant:                     { label: 'Dormant',                        cls: 'warn' },
};

// Meme regle de suppression que cote Python (AD_RISK_FLAG_SUPPRESSED_BY
// dans generate_dashboard_data.py) : un badge plus specifique deja vrai
// (ex. privileged_dormant) masque les badges qu'il subsume (privileged,
// dormant), pour que le panneau detail utilisateur montre exactement les
// memes badges que le tableau de l'onglet — jamais de doublon.
const AD_RISK_FLAG_SUPPRESSED_BY = {
  privileged: ['privileged_dormant', 'disabled_but_privileged'],
  dormant: ['privileged_dormant'],
};

// Meme regle que AD_RISK_FLAGS_FOR_DISABLED cote Python : un compte AD
// desactive ne garde que "Desactive mais privilegie" (il ne peut plus
// s'authentifier, donc Dormant / Kerberoastable / etc. n'ont pas de sens).
const AD_RISK_FLAGS_FOR_DISABLED = ['disabled_but_privileged'];

function flagsFromAdRisk(risk) {
  if (!risk) return [];
  const disabled = risk.enabled === false;
  return Object.keys(AD_RISK_FLAGS).filter(k => {
    if (!risk[k]) return false;
    if (disabled && !AD_RISK_FLAGS_FOR_DISABLED.includes(k)) return false;
    const parents = AD_RISK_FLAG_SUPPRESSED_BY[k] || [];
    return !parents.some(p => risk[p]);
  });
}

// clickable=true ajoute data-filter-flag + le curseur "cliquable" — utilise
// pour le tableau de l'onglet (ou cliquer un badge filtre dessus), pas pour
// le panneau detail utilisateur (adRiskFlagsHtml), qui n'a pas de tableau a
// filtrer a cote de lui.
function adRiskBadges(flags, clickable) {
  if (!flags || flags.length === 0) return '—';
  return '<div class="flag-list">' + flags.map(f => {
    const meta = AD_RISK_FLAGS[f] || { label: f, cls: 'warn' };
    const attrs = clickable
      ? ` class="tag ${meta.cls} tag-clickable" data-filter-flag="${escapeHtml(f)}" title="Cliquer pour filtrer sur ce signal"`
      : ` class="tag ${meta.cls}"`;
    return `<span${attrs}><span class="tag-dot"></span>${escapeHtml(meta.label)}</span>`;
  }).join('') + '</div>';
}

// Date du dernier changement de mot de passe (pwdLastSet). Sans date, AD
// distingue deux cas : pwdLastSet = 0 (case « doit changer le mot de passe
// a la prochaine ouverture de session » cochee) et attribut illisible.
function pwdLastSetHtml(r) {
  if (!r) return '—';
  if (r.pwd_last_set) return new Date(r.pwd_last_set).toLocaleDateString('fr-FR');
  if (r.pwd_state === 'must_change') return '<span class="phone-missing">à changer</span>';
  return '<span class="phone-missing">inconnue</span>';
}

function adRiskFlagsHtml(risk) {
  return adRiskBadges(flagsFromAdRisk(risk), false);
}

// Cle de statut utilisee a la fois pour l'affichage (adAccountStatusTag) et
// pour le filtre par puces (adRiskStatusFilter) — un seul endroit qui
// decide "quel statut a ce compte", pas deux logiques qui pourraient
// diverger.
const AD_STATUS_LABELS = {
  disabled_ad:    ['crit', 'Désactivé (AD)'],
  no_glpi:        ['warn', 'Pas de fiche GLPI'],
  inactive_glpi:  ['warn', 'Inactif (GLPI)'],
  active:         ['ok', 'Actif'],
};

function adAccountStatusKey(r) {
  if (r.ad_enabled === false) return 'disabled_ad';
  if (r.in_glpi === false) return 'no_glpi';
  if (!r.is_active_glpi) return 'inactive_glpi';
  return 'active';
}

function adAccountStatusTag(r) {
  const key = adAccountStatusKey(r);
  const [cls, label] = AD_STATUS_LABELS[key];
  return `<span class="tag ${cls} tag-clickable" data-filter-status="${key}" title="Cliquer pour filtrer sur ce statut"><span class="tag-dot"></span>${label}</span>`;
}

function fmtDays(days) {
  if (days === null || days === undefined) return '—';
  if (days === 0) return 'aujourd\'hui';
  return days + ' j';
}

// Seuils du dernier inventaire : vert jusqu'a 30 j, orange jusqu'a 60 j, rouge au-dela.
function ageBucket(days) {
  if (days === null || days === undefined) return 'inconnue';
  if (days <= 30) return '0-30j';
  if (days <= 60) return '30-60j';
  return '>60j';
}

function bucketTag(bucket) {
  const map = {
    '0-30j': ['ok', '≤ 30 j'],
    '30-60j': ['warn', '30–60 j'],
    '>60j': ['crit', '> 60 j'],
    'inconnue': ['warn', 'Inconnue'],
  };
  const [cls, label] = map[bucket] || ['warn', bucket];
  return `<span class="tag ${cls}"><span class="tag-dot"></span>${label}</span>`;
}

function sortRows(rows, sort) {
  return [...rows].sort((a, b) => {
    let va = a[sort.key], vb = b[sort.key];
    if (Array.isArray(va)) va = va.join(', ');
    if (Array.isArray(vb)) vb = vb.join(', ');
    if (va === null || va === undefined) va = '';
    if (vb === null || vb === undefined) vb = '';
    if (typeof va === 'string') va = va.toLowerCase();
    if (typeof vb === 'string') vb = vb.toLowerCase();
    if (va < vb) return -1 * sort.dir;
    if (va > vb) return 1 * sort.dir;
    return 0;
  });
}

function renderComputers() {
  markSort('#view-computers', computersSort);
  const q = document.getElementById('computers-search').value.trim().toLowerCase();
  let rows = computersData.filter(c =>
    (!q || (c.name || '').toLowerCase().includes(q) || (c.entity || '').toLowerCase().includes(q) ||
     (c.assigned_user || '').toLowerCase().includes(q)) &&
    (computersBucketFilter === 'all' ||
     (computersBucketFilter === 'offline' ? c.online === false : c.age_bucket === computersBucketFilter))
  );
  rows = sortRows(rows, computersSort);

  document.getElementById('computers-count').textContent = rows.length + ' / ' + computersData.length;
  const body = document.getElementById('computers-body');
  const table = body.closest('table');
  const empty = document.getElementById('computers-empty');

  if (rows.length === 0) {
    table.style.display = 'none';
    empty.style.display = 'block';
    return;
  }
  table.style.display = 'table';
  empty.style.display = 'none';

  body.innerHTML = rows.map(c => `
    <tr class="clickable" data-computer-id="${c.id}">
      <td>${onlineLed(c.online, c.last_online_at)}</td>
      <td class="id-name">${escapeHtml(c.name)}</td>
      <td>${c.assigned_user ? escapeHtml(c.assigned_user) : '<span class="phone-missing">non attribué</span>'}</td>
      <td>${escapeHtml(c.entity || '—')}</td>
      <td class="mono" style="color:var(--text-faint)">${escapeHtml(c.serial || '—')}</td>
      <td class="mono">${fmtDays(c.days_since_update)}</td>
      <td>${bucketTag(c.age_bucket)}</td>
    </tr>`).join('');

  body.querySelectorAll('tr[data-computer-id]').forEach(tr => {
    tr.addEventListener('click', () => openComputerDetail(Number(tr.dataset.computerId)));
  });
}

function renderUsers() {
  markSort('#view-users', usersSort);
  const q = document.getElementById('users-search').value.trim().toLowerCase();
  let rows = usersData.filter(u =>
    !q ||
    (u.login || '').toLowerCase().includes(q) ||
    (u.fullname || '').toLowerCase().includes(q) ||
    (u.entity || '').toLowerCase().includes(q) ||
    (u.computers || []).some(name => name.toLowerCase().includes(q))
  );
  rows = sortRows(rows, usersSort);

  document.getElementById('users-count').textContent = rows.length + ' / ' + usersData.length;
  const body = document.getElementById('users-body');
  const table = body.closest('table');
  const empty = document.getElementById('users-empty');

  if (rows.length === 0) {
    table.style.display = 'none';
    empty.style.display = 'block';
    return;
  }
  table.style.display = 'table';
  empty.style.display = 'none';

  body.innerHTML = rows.map(u => {
    const hasPhone = u.phone || u.mobile;
    const phoneCell = hasPhone
      ? escapeHtml(u.phone || u.mobile)
      : '<span class="phone-missing">absent</span>';
    const computers = u.computers || [];
    let computersCell;
    if (computers.length === 0) {
      computersCell = '<span class="phone-missing">aucun</span>';
    } else if (computers.length === 1) {
      computersCell = escapeHtml(computers[0]);
    } else {
      computersCell = escapeHtml(computers[0]) + ` <span style="color:var(--text-faint)">+${computers.length - 1}</span>`;
    }
    return `
    <tr class="clickable" data-user-id="${u.id}">
      <td class="id-name">${escapeHtml(u.login || '—')}</td>
      <td>${escapeHtml(u.fullname || '—')}</td>
      <td>${computersCell}</td>
      <td>${escapeHtml(u.entity || '—')}</td>
      <td class="type-pill">${escapeHtml(u.authtype || '—')}</td>
      <td class="mono" style="${hasPhone ? 'color:var(--text-faint)' : ''}">${phoneCell}</td>
      <td class="mono">${u.last_sync ? new Date(u.last_sync).toLocaleDateString('fr-FR') : '—'}</td>
    </tr>`;
  }).join('');

  body.querySelectorAll('tr[data-user-id]').forEach(tr => {
    tr.addEventListener('click', () => openUserDetail(Number(tr.dataset.userId)));
  });
}

function renderAdRisk() {
  markSort('#view-ad-risk', adRiskSort);
  const q = document.getElementById('ad-risk-search').value.trim().toLowerCase();
  let rows = adRiskData.filter(r =>
    (!q ||
      (r.login || '').toLowerCase().includes(q) ||
      (r.fullname || '').toLowerCase().includes(q) ||
      (r.entity || '').toLowerCase().includes(q) ||
      (r.ou || '').toLowerCase().includes(q) ||
      (r.privileged_groups || []).some(g => g.toLowerCase().includes(q)) ||
      (r.flag_labels || []).some(l => l.toLowerCase().includes(q))) &&
    (adRiskStatusFilter === 'all' || adAccountStatusKey(r) === adRiskStatusFilter) &&
    (adRiskFlagFilter === 'all' || (r.flags || []).includes(adRiskFlagFilter))
  );
  rows = sortRows(rows, adRiskSort);

  document.getElementById('ad-risk-count').textContent = rows.length + ' / ' + adRiskData.length;

  const indicator = document.getElementById('ad-risk-filter-indicator');
  const activeParts = [];
  if (adRiskStatusFilter !== 'all') activeParts.push(AD_STATUS_LABELS[adRiskStatusFilter][1]);
  if (adRiskFlagFilter !== 'all') activeParts.push((AD_RISK_FLAGS[adRiskFlagFilter] || {}).label || adRiskFlagFilter);
  if (activeParts.length) {
    indicator.textContent = 'Filtré : ' + activeParts.join(' + ') + ' ✕';
    indicator.style.display = 'inline';
  } else {
    indicator.style.display = 'none';
  }

  document.querySelector('#view-ad-risk th.filterable[data-filter="status"]')
    .classList.toggle('filter-active', adRiskStatusFilter !== 'all');
  document.querySelector('#view-ad-risk th.filterable[data-filter="flags"]')
    .classList.toggle('filter-active', adRiskFlagFilter !== 'all');
  populateAdRiskFilterDropdowns();

  const body = document.getElementById('ad-risk-body');
  const table = body.closest('table');
  const empty = document.getElementById('ad-risk-empty');

  if (rows.length === 0) {
    table.style.display = 'none';
    empty.style.display = 'block';
    empty.textContent = adRiskData.length === 0
      ? 'Aucun compte à risque détecté (ou export AD pas encore disponible).'
      : 'Aucun compte ne correspond à la recherche.';
    return;
  }
  table.style.display = 'table';
  empty.style.display = 'none';

  body.innerHTML = rows.map(r => {
    const ouCell = r.ou
      ? `<span title="${escapeHtml(r.ou_path || r.ou)}">${escapeHtml(r.ou)}</span>`
      : '<span class="phone-missing">inconnue</span>';
    const lastLogonCell = r.last_logon
      ? new Date(r.last_logon).toLocaleString('fr-FR', DT_FMT)
      : '<span class="phone-missing">jamais</span>';
    const pwdCell = pwdLastSetHtml(r);
    const rowAttr = r.id ? ` class="clickable" data-user-id="${r.id}"` : '';
    return `
    <tr${rowAttr}>
      <td class="id-cell"><span class="id-name">${escapeHtml(r.login || '—')}</span><span class="id-sub">${escapeHtml(r.fullname || '')}</span></td>
      <td>${escapeHtml(r.entity || '—')}</td>
      <td>${adAccountStatusTag(r)}</td>
      <td>${ouCell}</td>
      <td class="mono">${lastLogonCell}</td>
      <td class="mono">${pwdCell}</td>
      <td>${adRiskBadges(r.flags, true)}</td>
      <td class="mono">${r.risk_score}</td>
    </tr>`;
  }).join('');

  body.querySelectorAll('tr[data-user-id]').forEach(tr => {
    tr.addEventListener('click', (e) => {
      // Un clic sur un badge filtrable (statut ou signal) ne doit PAS aussi
      // ouvrir le panneau detail : sans ce garde-fou, le clic sur le tr
      // s'execute AVANT que l'evenement ne remonte jusqu'au listener de
      // filtrage pose sur le tbody (voir plus bas) — stopPropagation() la-bas
      // arrive trop tard, le panneau s'est deja ouvert.
      if (e.target.closest('[data-filter-status], [data-filter-flag]')) return;
      openUserDetail(Number(tr.dataset.userId));
    });
  });
}

// Delegation sur le tbody : un seul listener, valable pour toutes les lignes
// meme apres un re-render (body.innerHTML est remplace a chaque renderAdRisk,
// donc des listeners poses directement sur les badges seraient perdus a
// chaque fois — la delegation sur le parent stable evite ce piege).
document.getElementById('ad-risk-body').addEventListener('click', (e) => {
  const statusBadge = e.target.closest('[data-filter-status]');
  const flagBadge = e.target.closest('[data-filter-flag]');
  if (!statusBadge && !flagBadge) return;
  e.stopPropagation(); // n'ouvre pas le panneau detail de la ligne en meme temps
  if (statusBadge) {
    const key = statusBadge.dataset.filterStatus;
    adRiskStatusFilter = (adRiskStatusFilter === key) ? 'all' : key; // re-cliquer retire le filtre
  }
  if (flagBadge) {
    const key = flagBadge.dataset.filterFlag;
    adRiskFlagFilter = (adRiskFlagFilter === key) ? 'all' : key;
  }
  renderAdRisk();
});

document.getElementById('ad-risk-filter-indicator').addEventListener('click', () => {
  adRiskStatusFilter = 'all';
  adRiskFlagFilter = 'all';
  renderAdRisk();
});

// ---------- Filtre par en-tête de colonne ("Statut" / "Signaux") ----------
// Menu déroulant type Excel : cliquer sur le titre de colonne ouvre la liste
// des valeurs possibles (avec le nombre de comptes pour chacune, calculé sur
// l'ensemble des comptes, pas seulement ceux visibles après filtrage), et
// cliquer une valeur applique le filtre. Rappel : la recherche texte et le
// clic sur un badge dans une ligne (data-filter-status/data-filter-flag)
// écrivent dans les mêmes variables adRiskStatusFilter/adRiskFlagFilter, donc
// les deux mécanismes restent toujours cohérents entre eux.
function populateAdRiskFilterDropdowns() {
  const statusDropdown = document.querySelector('.filter-dropdown[data-dropdown="status"]');
  const flagDropdown = document.querySelector('.filter-dropdown[data-dropdown="flags"]');
  if (!statusDropdown || !flagDropdown) return;

  const statusCounts = {};
  const flagCounts = {};
  adRiskData.forEach(r => {
    const sk = adAccountStatusKey(r);
    statusCounts[sk] = (statusCounts[sk] || 0) + 1;
    (r.flags || []).forEach(f => { flagCounts[f] = (flagCounts[f] || 0) + 1; });
  });

  const renderOptions = (options, current) => options.map(([key, label, count]) => `
    <div class="filter-option${current === key ? ' selected' : ''}" data-filter-value="${key}">
      <span>${escapeHtml(label)}</span><span class="count">${count}</span>
    </div>`).join('');

  const statusOptions = [['all', 'Tous', adRiskData.length], ['__sep__']]
    .concat(Object.keys(AD_STATUS_LABELS)
      .filter(k => statusCounts[k])
      .map(k => [k, AD_STATUS_LABELS[k][1], statusCounts[k]]));
  statusDropdown.innerHTML = statusOptions.map(o =>
    o[0] === '__sep__' ? '<div class="filter-sep"></div>' : renderOptions([o], adRiskStatusFilter)
  ).join('');

  const flagOptions = [['all', 'Tous', adRiskData.length], ['__sep__']]
    .concat(Object.keys(AD_RISK_FLAGS)
      .filter(k => flagCounts[k])
      .map(k => [k, AD_RISK_FLAGS[k].label, flagCounts[k]]));
  flagDropdown.innerHTML = flagOptions.map(o =>
    o[0] === '__sep__' ? '<div class="filter-sep"></div>' : renderOptions([o], adRiskFlagFilter)
  ).join('');
}

document.querySelectorAll('#view-ad-risk th.filterable').forEach(th => {
  th.addEventListener('click', (e) => {
    if (e.target.closest('.filter-dropdown')) return; // géré par le listener du dropdown lui-même
    const dropdown = th.querySelector('.filter-dropdown');
    const wasOpen = dropdown.classList.contains('open');
    document.querySelectorAll('#view-ad-risk .filter-dropdown.open').forEach(d => d.classList.remove('open'));
    if (!wasOpen) dropdown.classList.add('open');
  });
});

document.querySelectorAll('#view-ad-risk .filter-dropdown').forEach(dropdown => {
  dropdown.addEventListener('click', (e) => {
    e.stopPropagation(); // ne pas re-déclencher le toggle du th parent
    const opt = e.target.closest('.filter-option');
    if (!opt) return;
    const key = opt.dataset.filterValue;
    if (dropdown.dataset.dropdown === 'status') adRiskStatusFilter = key;
    else adRiskFlagFilter = key;
    dropdown.classList.remove('open');
    renderAdRisk();
  });
});

// Clic en dehors d'un en-tête filtrable : referme tout menu ouvert.
document.addEventListener('click', (e) => {
  if (!e.target.closest('#view-ad-risk th.filterable')) {
    document.querySelectorAll('#view-ad-risk .filter-dropdown.open').forEach(d => d.classList.remove('open'));
  }
});

document.getElementById('computers-search').addEventListener('input', renderComputers);
document.getElementById('users-search').addEventListener('input', renderUsers);
document.getElementById('ad-risk-search').addEventListener('input', renderAdRisk);

document.querySelectorAll('#view-computers th.sortable').forEach(th => {
  th.addEventListener('click', () => {
    const key = th.dataset.sort;
    computersSort.dir = (computersSort.key === key) ? -computersSort.dir : 1;
    computersSort.key = key;
    renderComputers();
  });
});
document.querySelectorAll('#view-users th.sortable').forEach(th => {
  th.addEventListener('click', () => {
    const key = th.dataset.sort;
    usersSort.dir = (usersSort.key === key) ? -usersSort.dir : 1;
    usersSort.key = key;
    renderUsers();
  });
});
document.querySelectorAll('#view-ad-risk th.sortable').forEach(th => {
  th.addEventListener('click', () => {
    const key = th.dataset.sort;
    adRiskSort.dir = (adRiskSort.key === key) ? -adRiskSort.dir : 1;
    adRiskSort.key = key;
    renderAdRisk();
  });
});

// ---------- Filtres par état (postes) ----------
document.querySelectorAll('#computers-filters .chip').forEach(chip => {
  chip.addEventListener('click', () => {
    document.querySelectorAll('#computers-filters .chip').forEach(c => c.classList.remove('active'));
    chip.classList.add('active');
    computersBucketFilter = chip.dataset.bucket;
    renderComputers();
  });
});

// ---------- Export CSV ----------
function toCsv(rows, columns) {
  const escape = v => {
    const s = (v === null || v === undefined) ? '' : String(v);
    return /[",;\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  };
  const header = columns.map(c => c.label).join(';');
  const lines = rows.map(r => columns.map(c => escape(c.get(r))).join(';'));
  return [header, ...lines].join('\n');
}

function downloadCsv(content, filename) {
  const blob = new Blob(['﻿' + content], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = filename;
  document.body.appendChild(a); a.click(); document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

document.getElementById('computers-export').addEventListener('click', () => {
  const csv = toCsv(computersData, [
    { label: 'En ligne', get: c => c.online === true ? 'Oui' : c.online === false ? 'Non' : '' },
    { label: 'Nom', get: c => c.name },
    { label: 'Utilisateur', get: c => c.assigned_user || '' },
    { label: 'Entité', get: c => c.entity },
    { label: 'N° série', get: c => c.serial },
    { label: 'Jours depuis dernier inventaire', get: c => c.days_since_update },
    { label: 'État', get: c => c.age_bucket },
  ]);
  downloadCsv(csv, 'postes_' + new Date().toISOString().slice(0, 10) + '.csv');
});

document.getElementById('users-export').addEventListener('click', () => {
  const csv = toCsv(usersData, [
    { label: 'Identifiant', get: u => u.login },
    { label: 'Nom complet', get: u => u.fullname },
    { label: 'Poste(s)', get: u => (u.computers || []).join(' | ') },
    { label: 'Entité', get: u => u.entity },
    { label: 'Type', get: u => u.authtype },
    { label: 'Téléphone', get: u => u.phone || u.mobile || '' },
    { label: 'Dernière synchro', get: u => u.last_sync },
  ]);
  downloadCsv(csv, 'utilisateurs_' + new Date().toISOString().slice(0, 10) + '.csv');
});

document.getElementById('ad-risk-export').addEventListener('click', () => {
  const csv = toCsv(adRiskData, [
    { label: 'Identifiant', get: r => r.login },
    { label: 'Nom complet', get: r => r.fullname },
    { label: 'Entité', get: r => r.entity },
    { label: 'Activé (AD)', get: r => r.ad_enabled === false ? 'Non' : 'Oui' },
    { label: 'Fiche GLPI', get: r => r.in_glpi === false ? 'Aucune' : (r.is_active_glpi ? 'Oui, active' : 'Oui, inactive') },
    { label: 'OU', get: r => r.ou_path || r.ou || '' },
    { label: 'Groupes privilégiés', get: r => (r.privileged_groups || []).join(' | ') },
    { label: 'Dernière connexion AD', get: r => r.last_logon || '' },
    { label: 'Mot de passe changé le', get: r => r.pwd_last_set || (r.pwd_state === 'must_change' ? 'à changer' : '') },
    { label: 'Signaux', get: r => (r.flag_labels || []).join(' | ') },
    { label: 'Score de risque', get: r => r.risk_score },
  ]);
  downloadCsv(csv, 'comptes_ad_risque_' + new Date().toISOString().slice(0, 10) + '.csv');
});

document.getElementById('certs-export').addEventListener('click', () => {
  const csv = toCsv(certsData, [
    { label: 'CN', get: c => c.subject_cn || '(sans sujet)' },
    { label: 'Expire le', get: c => c.not_after || '' },
    { label: 'Jours restants', get: c => c.days_remaining ?? '' },
    { label: 'Émetteur', get: c => c.issuer_cn || '' },
    { label: 'Emplacement', get: c => c.location || c.path || '' },
    { label: 'Type', get: c => c.source === 'service' ? 'Service' : 'Fichier' },
    { label: 'Statut', get: c => certStatusLabel(c)[1] },
    { label: 'Anomalies', get: c => (c.anomalies || []).join(' | ') },
    { label: 'SAN', get: c => (c.san || []).join(' ') },
  ]);
  downloadCsv(csv, 'certificats_' + new Date().toISOString().slice(0, 10) + '.csv');
});

// ---------- Panneau détail (slide-over) ----------
const detailOverlay = document.getElementById('detail-overlay');
const detailPanel = document.getElementById('detail-panel');

function closeDetail() {
  detailOverlay.classList.remove('open');
  detailPanel.classList.remove('open');
}
detailOverlay.addEventListener('click', closeDetail);
document.getElementById('detail-close').addEventListener('click', closeDetail);

function openDetail(title, subtitle, rowsHtml, glpiHref, extraFootHtml) {
  document.getElementById('detail-title').textContent = title;
  document.getElementById('detail-subtitle').textContent = subtitle;
  document.getElementById('detail-body').innerHTML = rowsHtml;
  const foot = document.getElementById('detail-foot');
  const glpiLink = glpiHref
    ? `<a class="detail-action" href="${glpiHref}" target="_blank" rel="noopener">Ouvrir dans GLPI ↗</a>`
    : '';
  foot.innerHTML = glpiLink + (extraFootHtml || '');
  detailOverlay.classList.add('open');
  detailPanel.classList.add('open');
}

function lastOnlineText(lastOnlineAt) {
  return lastOnlineAt ? new Date(lastOnlineAt).toLocaleString('fr-FR', DT_FMT) : 'jamais vu en ligne';
}

function onlineLed(online, lastOnlineAt) {
  // true = ping ICMP reussi au dernier passage de generate_dashboard_data.py,
  // false = injoignable (eteint, hors reseau, pare-feu), null = pas de nom
  // exploitable pour un ping. C'est un etat au moment de la generation des
  // donnees, pas en temps reel — voir l'heure de "Généré" dans le bandeau.
  // lastOnlineAt persiste meme quand le poste est actuellement hors ligne
  // (voir last_online.json cote generate_dashboard_data.py).
  if (online === true) return '<span class="led online" title="En ligne au dernier contrôle"></span>';
  if (online === false) return `<span class="led offline" title="Injoignable au dernier contrôle — dernier ping réussi : ${lastOnlineText(lastOnlineAt)}"></span>`;
  return '<span class="led unknown" title="État réseau inconnu"></span>';
}

function ticketCountCell(count) {
  // null/undefined : l'endpoint tickets n'a pas repondu (a verifier cote
  // GLPI, voir generate_dashboard_data.py). 0 est une vraie valeur, connue.
  if (count === null || count === undefined) return '—';
  if (count === 0) return '0';
  return `<span class="tag warn"><span class="tag-dot"></span>${count} ouvert${count > 1 ? 's' : ''}</span>`;
}

function detailRow(label, value) {
  return `<div class="detail-row"><div class="k">${escapeHtml(label)}</div><div class="v">${value}</div></div>`;
}

function openComputerDetail(id) {
  const c = computersData.find(x => x.id === id);
  if (!c) return;
  const rows = [
    detailRow('État réseau', onlineLed(c.online, c.last_online_at) + ' ' + (c.online === true ? 'En ligne' : c.online === false ? 'Injoignable' : 'Inconnu')),
    detailRow('Dernier ping réussi', escapeHtml(lastOnlineText(c.last_online_at))),
    detailRow('Utilisateur', c.assigned_user ? escapeHtml(c.assigned_user) : '<span class="phone-missing">non attribué</span>'),
    detailRow('Entité', escapeHtml(c.entity || '—')),
    detailRow('N° de série', escapeHtml(c.serial || '—')),
    detailRow('Dernier inventaire', c.last_update ? new Date(c.last_update).toLocaleString('fr-FR', DT_FMT) : '—'),
    detailRow('Ancienneté', fmtDays(c.days_since_update)),
    detailRow('État', bucketTag(c.age_bucket)),
    detailRow('Tickets ouverts', ticketCountCell(c.open_tickets)),
    detailRow('ID GLPI', '#' + c.id),
  ].join('');
  const href = glpiUrl ? `${glpiUrl}/front/computer.form.php?id=${c.id}` : null;
  const scanBtn = '<button class="detail-action" id="detail-scan-btn" type="button">🔍 Scanner les ports</button>';
  openDetail(c.name, 'Poste', rows, href, scanBtn);
  document.getElementById('detail-scan-btn').addEventListener('click', () => startPortScan(c));
}

function openUserDetail(id) {
  const u = usersData.find(x => x.id === id);
  if (!u) return;
  const computers = u.computers || [];
  const computersHtml = computers.length === 0
    ? '<span class="phone-missing">aucun</span>'
    : computers.map(escapeHtml).join('<br>');
  const rows = [
    detailRow('Nom complet', escapeHtml(u.fullname || '—')),
    detailRow('Poste(s)', computersHtml),
    detailRow('Entité', escapeHtml(u.entity || '—')),
    detailRow('Type de compte', escapeHtml(u.authtype || '—')),
    detailRow('Téléphone', u.phone ? escapeHtml(u.phone) : '<span class="phone-missing">absent</span>'),
    detailRow('Mobile', u.mobile ? escapeHtml(u.mobile) : '<span class="phone-missing">absent</span>'),
    detailRow('Dernière synchro', u.last_sync ? new Date(u.last_sync).toLocaleString('fr-FR', DT_FMT) : '—'),
    detailRow('Tickets ouverts', ticketCountCell(u.open_tickets)),
    detailRow('ID GLPI', '#' + u.id),
  ];
  if (u.ad_risk) {
    rows.push(detailRow('Mot de passe AD changé le', pwdLastSetHtml(u.ad_risk)));
    rows.push(detailRow('Signaux AD à risque', adRiskFlagsHtml(u.ad_risk)));
  }
  const href = glpiUrl ? `${glpiUrl}/front/user.form.php?id=${u.id}` : null;
  openDetail(u.login, 'Utilisateur', rows.join(''), href);
}

// ---------- Rapports de scan de ports ----------
// Un scan est lance depuis la fiche d'un poste (bouton "Scanner les ports"),
// s'execute en arriere-plan cote serveur (voir scan.py + port_scan_worker.py)
// et son resultat atterrit dans reports.json, lu ici comme data.json/
// backups.json. Tant qu'un rapport est "en cours", on reinterroge
// reports.json toutes les 4s pour voir la fin du scan sans que l'utilisateur
// ait a rafraichir la page.
let reportsData = [];
let reportsPollTimer = null;

function reportStatusTag(status) {
  if (status === 'running') return '<span class="tag warn"><span class="tag-dot"></span>En cours…</span>';
  if (status === 'error') return '<span class="tag crit"><span class="tag-dot"></span>Erreur</span>';
  return '<span class="tag ok"><span class="tag-dot"></span>Terminé</span>';
}

async function loadReports() {
  try {
    const res = await authFetch('./reports.json', { cache: 'no-store' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const data = await res.json();
    reportsData = data.reports || [];
    document.getElementById('reports-generated').textContent =
      data.generated_at ? 'Généré ' + new Date(data.generated_at).toLocaleString('fr-FR', DT_FMT) : '';
    document.getElementById('nav-reports').textContent = reportsData.length || '—';
    renderReports();
  } catch (err) {
    reportsData = [];
    document.getElementById('reports-table').style.display = 'none';
    document.getElementById('reports-empty').style.display = 'block';
    document.getElementById('reports-empty').textContent = 'Aucun scan disponible pour le moment.';
  }
  manageReportsPolling();
}

function manageReportsPolling() {
  const hasRunning = reportsData.some(r => r.status === 'running');
  if (hasRunning && !reportsPollTimer) {
    reportsPollTimer = setInterval(loadReports, 4000);
  } else if (!hasRunning && reportsPollTimer) {
    clearInterval(reportsPollTimer);
    reportsPollTimer = null;
  }
}

function renderReports() {
  const table = document.getElementById('reports-table');
  const body = document.getElementById('reports-body');
  const empty = document.getElementById('reports-empty');

  if (reportsData.length === 0) {
    table.style.display = 'none';
    empty.style.display = 'block';
    empty.textContent = 'Aucun scan lancé pour le moment — ouvre la fiche d\'un poste puis clique sur "Scanner les ports".';
    return;
  }
  table.style.display = 'table';
  empty.style.display = 'none';

  body.innerHTML = reportsData.map(r => {
    const portsCell = r.status === 'error'
      ? `<span class="phone-missing">${escapeHtml(r.error || 'échec')}</span>`
      : r.status === 'running'
        ? '—'
        : (r.open_ports && r.open_ports.length
            ? r.open_ports.map(p => `${p.port}/${escapeHtml(p.service)}`).join(', ')
            : '<span class="phone-missing">aucun port ouvert</span>');
    const started = r.started_at ? new Date(r.started_at).toLocaleString('fr-FR', DT_FMT) : '—';
    return `
    <tr>
      <td class="id-name">${escapeHtml(r.computer_name || '—')}</td>
      <td>${r.computer_user ? escapeHtml(r.computer_user) : '<span class="phone-missing">non attribué</span>'}</td>
      <td class="mono">${started}</td>
      <td>${reportStatusTag(r.status)}</td>
      <td class="ports-cell">${portsCell}</td>
      <td>
        <div class="reports-actions">
          <button class="export-btn report-rerun" data-id="${escapeHtml(r.id)}" data-target="${escapeHtml(r.target || '')}" type="button"${r.status === 'running' ? ' disabled' : ''}>↻ Relancer</button>
          <button class="export-btn report-delete" data-id="${escapeHtml(r.id)}" type="button">Supprimer</button>
        </div>
      </td>
    </tr>`;
  }).join('');

  body.querySelectorAll('.report-rerun').forEach(btn => {
    btn.addEventListener('click', () => rerunScan(btn.dataset.id, btn.dataset.target));
  });
  body.querySelectorAll('.report-delete').forEach(btn => {
    btn.addEventListener('click', () => deleteReport(btn.dataset.id));
  });
}

async function startPortScan(computer) {
  // Bouton desactive immediatement : evite qu'un double-clic (ou une
  // attente sans retour visuel) ne lance plusieurs scans en parallele sur
  // la meme cible.
  const btn = document.getElementById('detail-scan-btn');
  if (btn) { btn.disabled = true; btn.innerHTML = '<span class="spinner"></span> Lancement…'; }
  try {
    const res = await authFetch('/itlens/api/scan', {
      method: 'POST',
      body: JSON.stringify({
        action: 'start', computer_id: computer.id, name: computer.name,
        target: computer.name, assigned_user: computer.assigned_user || null,
      }),
    });
    const result = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(result.error || ('HTTP ' + res.status));
    closeDetail();
    showView('reports');
  } catch (err) {
    showToast('Impossible de lancer le scan : ' + err.message);
    if (btn) { btn.disabled = false; btn.innerHTML = '🔍 Scanner les ports'; }
  }
}

async function rerunScan(id, target) {
  const btn = document.querySelector(`.report-rerun[data-id="${id}"]`);
  if (btn) { btn.disabled = true; btn.textContent = '…'; }
  try {
    const res = await authFetch('/itlens/api/scan', {
      method: 'POST',
      body: JSON.stringify({ action: 'rerun', id, target }),
    });
    const result = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(result.error || ('HTTP ' + res.status));
    loadReports();
  } catch (err) {
    showToast('Impossible de relancer le scan : ' + err.message);
    if (btn) { btn.disabled = false; btn.textContent = '↻ Relancer'; }
  }
}

async function deleteReport(id) {
  if (!confirm('Supprimer ce scan ?')) return;
  try {
    const res = await authFetch('/itlens/api/scan', {
      method: 'POST',
      body: JSON.stringify({ action: 'delete', id }),
    });
    const result = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(result.error || ('HTTP ' + res.status));
    loadReports();
  } catch (err) {
    showToast('Impossible de supprimer : ' + err.message);
  }
}

// ---------- Tendance (sparkline SVG, sans dependance) ----------
function renderTrend(trend) {
  const svg = document.getElementById('trend-svg');
  const last = (trend && trend.length) ? trend[trend.length - 1] : null;
  document.getElementById('trend-last-computers').textContent = last && last.computers_active != null ? last.computers_active : '';
  document.getElementById('trend-last-users').textContent = last && last.users_total != null ? last.users_total : '';
  if (!trend || trend.length < 2) {
    svg.innerHTML = '<text x="300" y="45" text-anchor="middle" fill="#56636f" font-size="12">Pas encore assez de points — reviens dans quelques jours.</text>';
    return;
  }
  const W = 600, H = 90, PAD = 6;
  const series = [
    { key: 'computers_active', color: '#52c4b0' },
    { key: 'users_total', color: '#7aa2c9' },
  ];
  const allValues = series.flatMap(s => trend.map(t => t[s.key] || 0));
  const max = Math.max(...allValues, 1);
  const min = 0;
  const stepX = (W - 2 * PAD) / (trend.length - 1);

  const toY = v => H - PAD - ((v - min) / (max - min || 1)) * (H - 2 * PAD);

  let svgContent = '';
  series.forEach(s => {
    const points = trend.map((t, i) => `${(PAD + i * stepX).toFixed(1)},${toY(t[s.key] || 0).toFixed(1)}`).join(' ');
    svgContent += `<polyline points="${points}" fill="none" stroke="${s.color}" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"/>`;
  });
  svg.innerHTML = svgContent;
}

// ---------- Thème clair / sombre ----------
// Choix memorise dans ce navigateur (localStorage), sombre par defaut.
const THEME_KEY = 'dashboard.theme';
function applyTheme(theme) {
  if (theme === 'light') document.documentElement.setAttribute('data-theme', 'light');
  else document.documentElement.removeAttribute('data-theme');
  const t = document.getElementById('theme-toggle');
  if (t) t.textContent = theme === 'light' ? '☾ Thème sombre' : '☀ Thème clair';
}
try { applyTheme(localStorage.getItem(THEME_KEY) || 'dark'); } catch (e) { applyTheme('dark'); }
function toggleTheme() {
  const next = document.documentElement.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
  applyTheme(next);
  try { localStorage.setItem(THEME_KEY, next); } catch (e) { /* stockage indisponible */ }
}
document.getElementById('theme-toggle').addEventListener('click', toggleTheme);
document.getElementById('theme-toggle').addEventListener('keydown', e => { if (e.key === 'Enter') toggleTheme(); });

// ---------- Rechargement automatique ----------
// Relit tous les JSON toutes les 10 minutes tant que la page est visible
// (le cron regenere data.json toutes les 30 min, servers.json toutes les 5).
// Aucun script n'est relance cote serveur : c'est le role de « Rafraîchir ».
// Les filtres, tris et recherches en cours sont conserves.
const AUTO_RELOAD_MS = 10 * 60000;
let lastAutoReload = Date.now();
function autoReload() {
  if (!authHeader || document.hidden) return;
  if (document.getElementById('refresh-btn').disabled) return; // rafraichissement en cours
  if (document.getElementById('app-root').style.display === 'none') return;
  lastAutoReload = Date.now();
  loadDashboard();
}
setInterval(() => { if (Date.now() - lastAutoReload >= AUTO_RELOAD_MS) autoReload(); }, 60000);
// Retour sur l'onglet du navigateur apres une longue absence : relecture immediate.
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && Date.now() - lastAutoReload >= AUTO_RELOAD_MS) autoReload();
});
