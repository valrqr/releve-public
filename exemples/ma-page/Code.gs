/**
 * Relève — « Ma page » : une page à gros boutons pour voir sa journée, choisir les menus et faire une demande.
 *
 * Elle remplit les MÊMES formulaires Google que d'habitude (Menus, Ajouter une tâche) :
 * les scripts Python de Relève n'ont rien à changer.
 *
 * Installation : voir INSTALLATION.md.
 */
const MENUS_FORM_ID = 'ID_DU_FORMULAIRE_MENUS';
const DEMANDES_FORM_ID = 'ID_DU_FORMULAIRE_AJOUTER_UNE_TACHE';

// Les demandes toutes prêtes : un toucher chacune. Modifiez librement (6 au plus, c'est plus lisible).
const DEMANDES_PRETES = [
  'Plus de pain',
  'Faire une course',
  'Changer les draps',
  'Appeler la famille',
  'Arroser les plantes',
  'Sortir les poubelles',
];

// Questions du formulaire Menus que la page n'affiche pas (les aidants s'en occupent).
const MENUS_IGNORES = ['Desserts', 'Courses'];
const Q_QUOI = 'Qu\'y a-t-il à faire ?';
const Q_QUAND = 'Pour quand ?';

function doGet() {
  return HtmlService.createTemplateFromFile('Index').evaluate()
    .setTitle('Relève')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no')
    .setXFrameOptionsMode(HtmlService.XFrameOptionsMode.ALLOWALL);
}

// La page du jour (Doc « Relève — Aujourd'hui »), lue en texte pour l'écran « Ma journée ».
const AUJOURDHUI_DOC_ID = 'ID_DU_DOC_AUJOURDHUI';

/**
 * La journée en listes simples, pour l'écran « Ma journée » (lecture seule).
 * Même découpage que le widget : titres de rubrique, puis lignes ☐ ☑ •.
 */
function journee() {
  // Le Doc est partagé par lien (lecture) : pas besoin de jeton, comme pour le widget.
  const txt = UrlFetchApp.fetch(`https://docs.google.com/document/d/${AUJOURDHUI_DOC_ID}/export?format=txt`)
    .getContentText('UTF-8');
  const L = txt.replace(/^\uFEFF/, '').split(/\r?\n/).map(s => s.trim()).filter(Boolean);
  const titre = (L.find(l => /^Aujourd.hui,/i.test(l)) || '').replace(/^Aujourd.hui,\s*/i, '');
  const majA = ((L.find(l => /^Mis à jour à/.test(l)) || '').match(/\d{1,2}h\d{2}/) || [''])[0];
  const mots = [], infos = [], sec = [];
  let cur = null;
  L.forEach((l, i) => {
    const mot = l.match(/Mot de la relève\s*:\s*(.+)$/);
    if (mot) return mots.push(mot[1].replace(/\s*\(mot laissé[^)]*\)/i, '').trim());
    if (/^(☔|☀️|🔴|🔵|⚪)/.test(l)) return infos.push(l);              // météo, électricité
    if (/^[☐☑•]/.test(l)) { if (cur) cur.lignes.push({ fait: l[0] === '☑', t: l.slice(1).trim() }); return; }
    if (l.length <= 40 && /^[☐☑•]/.test(L[i + 1] || '') && !/[:.!?)]$/.test(l)) sec.push(cur = { nom: l, lignes: [] });
  });
  const passage = x => {
    const h = x.t.match(/^(\d{1,2})h(\d{2})\s*[–-]\s*(\d{1,2})h(\d{2})/);
    const qui = x.t.replace(/^[^·]*·\s*/, '').split(/\s*—\s*/).pop();
    const annule = /annul/i.test(x.t);
    return { heure: h ? `${+h[1]}h${h[2]} – ${+h[3]}h${h[4]}` : (x.t.startsWith('RDV') ? 'RDV' : ''),
             qui: qui.replace(/\s*\(?annul[^\s)]*\)?/gi, '').trim(), annule };
  };
  const rub = n => (sec.find(s => s.nom === n) || { lignes: [] }).lignes;
  const AUTRES = ['Passages', 'Passages de demain', 'Au menu', 'Demandes du jour'];
  return {
    titre, majA, mots, infos,
    passages: rub('Passages').map(passage),
    demain: rub('Passages de demain').map(passage),
    menu: rub('Au menu').map(x => x.t),
    demandes: rub('Demandes du jour'),
    taches: sec.filter(s => AUTRES.indexOf(s.nom) < 0),
  };
}

/** Tout ce dont la page a besoin au démarrage. */
function donnees() {
  return { jours: joursMenus_(), demandes: DEMANDES_PRETES };
}

/** Les jours à choisir, tels que le formulaire Menus les propose en ce moment. */
function joursMenus_() {
  const form = FormApp.openById(MENUS_FORM_ID);
  return form.getItems(FormApp.ItemType.MULTIPLE_CHOICE)
    .filter(it => MENUS_IGNORES.indexOf(it.getTitle()) < 0)
    .map(it => {
      const q = it.asMultipleChoiceItem();
      const dejaChoisi = (it.getHelpText().match(/Déjà choisi : ([^.(]+)/) || [])[1];
      return {
        id: it.getId(),
        titre: it.getTitle(),
        deja: dejaChoisi ? dejaChoisi.trim() : '',
        rapide: /plats rapides/.test(it.getHelpText()),
        choix: q.getChoices().map(c => c.getValue()),
      };
    });
}

/** Enregistre le plat choisi pour un jour (ou une idée libre). */
function choisirMenu(itemId, valeur) {
  valeur = String(valeur || '').trim().slice(0, 200);
  if (!valeur) throw new Error('Rien à enregistrer');
  const form = FormApp.openById(MENUS_FORM_ID);
  const q = form.getItemById(itemId).asMultipleChoiceItem();
  form.createResponse().withItemResponse(q.createResponse(valeur)).submit();
  return true;
}

/** Enregistre une demande, comme le formulaire « Ajouter une tâche ». */
function envoyerDemande(texte, quand) {
  texte = String(texte || '').trim().slice(0, 300);
  if (!texte) throw new Error('Demande vide');
  const form = FormApp.openById(DEMANDES_FORM_ID);
  const items = form.getItems();
  const quoi = items.filter(i => i.getTitle() === Q_QUOI)[0];
  const pourQuand = items.filter(i => i.getTitle() === Q_QUAND)[0];
  let rep = form.createResponse().withItemResponse(textResponse_(quoi, texte));
  if (pourQuand && quand) rep = rep.withItemResponse(pourQuand.asMultipleChoiceItem().createResponse(quand));
  rep.submit();
  return true;
}

function textResponse_(item, texte) {
  return item.getType() === FormApp.ItemType.PARAGRAPH_TEXT
    ? item.asParagraphTextItem().createResponse(texte)
    : item.asTextItem().createResponse(texte);
}
