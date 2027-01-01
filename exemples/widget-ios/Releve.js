// Relève — widget Scriptable (iPhone, iPad) : la page « Aujourd'hui » sur l'écran d'accueil.
// Tailles : petit, moyen, grand, et écran verrouillé (rectangulaire, en ligne, rond).
// Toucher le widget ouvre la page du jour complète.

const DOC = "ID_DU_DOC_AUJOURDHUI";   // entre /d/ et /edit dans l'adresse du Doc « Aujourd'hui »
const SRC = `https://docs.google.com/document/d/${DOC}/export?format=txt`;
const PAGE = `https://docs.google.com/document/d/${DOC}/view`;
const MOIS = ["janvier","février","mars","avril","mai","juin","juillet","août","septembre","octobre","novembre","décembre"];

// Couleurs (fond bleu clair, lisible de jour comme de nuit)
const FOND = new Color("#C0D4FE");
const ENCRE = new Color("#111E3B");
const GRIS = new Color("#111E3B", 0.7);
const ACCENT = new Color("#1B3D9C");
const PISTE = new Color("#111E3B", 0.15);

// ---------- Lecture de la page du jour ----------
const toMin = (h, m) => +h * 60 + +m;
const hm = m => Math.floor(m / 60) + "h" + String(m % 60).padStart(2, "0");

function parse(raw) {
  const L = String(raw).replace(/^\uFEFF/, "").split(/\r?\n/).map(s => s.trim()).filter(Boolean);
  const head = L.find(l => /^Aujourd.hui,/i.test(l));
  if (!head) throw new Error("Page du jour illisible");
  const title = head.replace(/^Aujourd.hui,\s*/i, "").trim();
  const dm = title.match(/(\d{1,2})(?:er)?\s+([a-zéû]+)/i);
  const out = { title, day: dm ? +dm[1] : 0, month: dm ? MOIS.indexOf(dm[2].toLowerCase()) + 1 : 0, mot: [], sec: {} };
  let cur = null;
  L.forEach((l, i) => {
    if (l === head) return;
    const mot = l.match(/Mot de la relève\s*:\s*(.+)$/);
    if (mot) { out.mot.push(mot[1].replace(/\s*\(mot laissé[^)]*\)/i, "").trim()); return; }
    if (/^[☐☑•]/.test(l)) { if (cur) (out.sec[cur] = out.sec[cur] || []).push({ done: l[0] === "☑", t: l.slice(1).trim() }); return; }
    if (l.length <= 40 && /^[☐☑•]/.test(L[i + 1] || "") && !/[:.!?)]$/.test(l)) cur = l;
  });
  const lirePassage = ({ t: s }) => {
    const r = s.match(/(\d{1,2})h(\d{2})\s*[–-]\s*(\d{1,2})h(\d{2})/), one = s.match(/(\d{1,2})h(\d{2})/);
    const annule = /annul/i.test(s);   // « annulée », « annuler »… dans le libellé de l'agenda
    const parts = s.replace(/\s*\(?annul[^\s)]*\)?/gi, "").replace(/^[\d h–-]+·\s*/, "").split(/\s*[—·]\s*/);
    return { annule, a: r ? toMin(r[1], r[2]) : one ? toMin(one[1], one[2]) : null, b: r ? toMin(r[3], r[4]) : null,
      who: parts.length > 1 ? parts[parts.length - 1] : parts[0], what: parts.length > 1 ? parts[0] : "" };
  };
  const passages = (out.sec["Passages"] || []).map(lirePassage);
  // Ajoutés à la page à partir de 17h.
  const demain = (out.sec["Passages de demain"] || []).map(lirePassage).sort((x, y) => (x.a ?? 9999) - (y.a ?? 9999));
  const menu = {};
  for (const { t: s } of out.sec["Au menu"] || []) { const m = s.match(/^(Midi|Soir)\s*:\s*(.+)$/i); if (m) menu[m[1].toLowerCase()] = m[2].trim(); }
  const demandes = (out.sec["Demandes du jour"] || []).filter(x => !x.done).map(x => x.t);
  const SKIP = ["Passages", "Passages de demain", "Au menu", "Demandes du jour"];
  const taches = Object.entries(out.sec).filter(([k]) => !SKIP.includes(k)).map(([k, v]) => ({ k, n: v.length, done: v.filter(x => x.done).length }));
  return { title, day: out.day, month: out.month, mot: out.mot, passages, demain, menu, demandes, taches };
}

// Charge la page ; garde une copie pour les moments sans réseau.
async function charger() {
  const fm = FileManager.local();
  const cache = fm.joinPath(fm.documentsDirectory(), "releve-cache.txt");
  try {
    const txt = await new Request(SRC).loadString();
    parse(txt); // vérifie avant d'enregistrer
    fm.writeString(cache, txt);
    return parse(txt);
  } catch (e) {
    if (fm.fileExists(cache)) return parse(fm.readString(cache));
    return null;
  }
}

// ---------- Ce qui compte maintenant ----------
function vue(p) {
  const d = new Date(), min = d.getHours() * 60 + d.getMinutes();
  if (!p) return { p, min, frais: false };
  const frais = p.day === d.getDate() && p.month === d.getMonth() + 1;
  const timed = p.passages.filter(x => x.a != null && !x.annule).sort((x, y) => x.a - y.a);
  const annules = p.passages.filter(x => x.a != null && x.annule);
  const it = frais ? timed.find(x => (x.b ?? x.a + 30) > min) : null;
  return { p, min, frais, timed, annules, it, enCours: !!(it && it.a <= min) };
}

// ---------- Dessin ----------
function texte(stack, s, taille, gras, couleur = ENCRE, lignes = 1) {
  const t = stack.addText(String(s));
  t.font = gras ? Font.semiboldSystemFont(taille) : Font.systemFont(taille);
  t.textColor = couleur;
  t.lineLimit = lignes;
  t.minimumScaleFactor = 0.8;
  return t;
}

// La journée de 8h à 21h : chaque passage est un trait, l'heure actuelle un point.
function ligneJournee(v, largeur) {
  const H = 16, D0 = 8 * 60, D1 = 21 * 60;
  const dc = new DrawContext();
  dc.size = new Size(largeur, H); dc.opaque = false; dc.respectScreenScale = true;
  const x = m => Math.max(0, Math.min(1, (m - D0) / (D1 - D0))) * largeur;
  const trait = (x0, x1, c) => { const p = new Path(); p.addRoundedRect(new Rect(x0, 3, Math.max(10, x1 - x0), 10), 5, 5); dc.addPath(p); dc.setFillColor(c); dc.fillPath(); };
  trait(0, largeur, PISTE);
  if (v.frais) {
    for (const s of v.timed) { const fin = s.b ?? s.a + 30; trait(x(s.a), x(fin), fin <= v.min ? new Color("#1B3D9C", 0.45) : ACCENT); }
    if (v.min >= D0 && v.min <= D1) { dc.setFillColor(ENCRE); dc.fillEllipse(new Rect(x(v.min) - 8, 0, 16, 16)); }
  }
  return dc.getImage();
}

const ligneDemain = s => ({ k: "Demain", a: (s.a != null ? hm(s.a) + " " : "") + s.who,
  b: s.annule ? "Annulé" : (s.what ? s.what + " · " : "") + (s.b ? "jusqu'à " + hm(s.b) : "") || null, demain: true, annule: s.annule });

// Ordre : ce qui arrive (passages du jour, puis de demain), le mot, le menu, les demandes,
// les tâches ; les passages annulés et le RDV sans heure en dernier.
// avecHero : le titre du grand widget montre déjà le prochain passage, on ne le répète pas.
function lignes(v, avecHero) {
  if (!v.p || !v.frais) return [];
  const r = [], passe = s => (s.b ?? s.a + 30) <= v.min;
  const premierDemain = !v.it ? v.p.demain.find(x => x.a != null && !x.annule) : null;
  if (v.it && !avecHero) r.push({ k: hm(v.it.a), a: v.it.who, b: (v.enCours ? "En ce moment" : "Prochain passage") + (v.it.b ? " · jusqu'à " + hm(v.it.b) : ""), fort: true });
  for (const s of v.timed) if (s !== v.it && !passe(s)) r.push({ k: hm(s.a), a: s.who, b: (s.what ? s.what + " · " : "") + (s.b ? "jusqu'à " + hm(s.b) : "") });
  for (const s of v.p.demain) if (!s.annule && !(avecHero && s === premierDemain)) r.push({ ...ligneDemain(s), fort: s === premierDemain });
  for (const m of v.p.mot) r.push({ k: "Mot", a: m, fort: true });
  if (v.p.menu.midi) r.push({ k: "Midi", a: v.p.menu.midi });
  if (v.p.menu.soir) r.push({ k: "Soir", a: v.p.menu.soir });
  for (const d of v.p.demandes) r.push({ k: "À faire", a: d });
  for (const x of v.p.taches) if (x.done < x.n) r.push({ k: "Tâches", a: x.k, b: (x.n - x.done) + " à faire" });
  if (v.it) for (const s of v.p.passages.filter(x => x.a == null)) r.push({ k: "RDV", a: s.who });
  for (const s of v.annules) if (!passe(s)) r.push({ k: hm(s.a), a: s.who, b: "Annulé", annule: true });
  for (const s of v.p.demain) if (s.annule) r.push(ligneDemain(s));
  return r;
}

function ajouterLigne(w, x) {
  const row = w.addStack(); row.layoutHorizontally(); row.topAlignContent(); row.spacing = 10;
  const k = row.addStack(); k.size = new Size(52, 0); texte(k, x.k, 13, true, x.fort ? ACCENT : GRIS);
  const col = row.addStack(); col.layoutVertically(); col.spacing = 2;
  texte(col, x.a, 14, true, x.annule ? GRIS : ENCRE, x.b ? 1 : 2);
  if (x.b) texte(col, x.b, 12, false, GRIS);
  row.addSpacer();
}

function hero(w, v, taille) {
  const [label, valeur] = !v.p ? ["Page du jour", "Pas de réseau"] : !v.frais ? ["Page du jour", "Pas encore à jour"]
    : !v.it ? ((d => d ? ["Demain", hm(d.a) + " " + d.who] : ["Passages du jour", "Tous passés"])(v.p.demain.find(x => x.a != null && !x.annule)))
    : [v.enCours ? "En ce moment" : "Prochain passage", hm(v.it.a) + " " + v.it.who];
  texte(w, label, 13, false, GRIS);
  texte(w, valeur, taille, true, ENCRE);
}

function construire(p, famille) {
  const v = vue(p), w = new ListWidget();
  const d1 = v.frais && !v.it && v.p.demain.find(x => x.a != null && !x.annule);
  w.url = PAGE;
  w.refreshAfterDate = new Date(Date.now() + 30 * 60000);

  // Écran verrouillé
  if (famille === "accessoryInline") { w.addText(v.it ? hm(v.it.a) + " · " + v.it.who : d1 ? "Demain " + hm(d1.a) + " · " + d1.who : "Relève"); return w; }
  if (famille === "accessoryCircular") {
    w.addAccessoryWidgetBackground = true;
    const t1 = w.addText(v.it ? hm(v.it.a) : d1 ? hm(d1.a) : "—"); t1.font = Font.semiboldSystemFont(14); t1.centerAlignText(); t1.minimumScaleFactor = 0.6;
    return w;
  }
  if (famille === "accessoryRectangular") {
    const s = v.it || d1;
    const a = w.addText(!s ? "Relève" : d1 ? "Demain" : v.enCours ? "En ce moment" : "Prochain passage"); a.font = Font.semiboldSystemFont(14);
    if (s) { v.it = s; const b = w.addText(hm(v.it.a) + (v.it.b ? "–" + hm(v.it.b) : "")); b.font = Font.systemFont(14);
      const c = w.addText(v.it.who); c.font = Font.systemFont(14); c.textOpacity = 0.7; }
    return w;
  }

  // Écran d'accueil
  w.backgroundColor = FOND;
  w.setPadding(14, 16, 14, 16);
  if (famille === "small") {
    texte(w, "Relève", 14, true, ACCENT); w.addSpacer(6);
    const x = lignes(v, false)[0];
    if (!x) { hero(w, v, 17); w.addSpacer(); return w; }
    texte(w, x.k, 20, true, ACCENT); texte(w, x.a, 15, true, ENCRE, 2);
    if (x.b) texte(w, x.b, 12, false, GRIS, 2);
    w.addSpacer();
    return w;
  }
  const grand = famille === "large" || famille === "extraLarge";
  if (grand) { hero(w, v, 24); w.addSpacer(8); }
  w.addImage(ligneJournee(v, grand ? 300 : 290)).resizable = false;
  w.addSpacer(8);
  if (grand && v.p) { texte(w, v.p.title.charAt(0).toUpperCase() + v.p.title.slice(1), 15, true); w.addSpacer(6); }
  const rs = lignes(v, grand);
  if (!rs.length) texte(w, v.p ? "Mise à jour de 6h à 21h" : "Vérifier le réseau", 13, false, GRIS);
  for (const x of rs.slice(0, grand ? 7 : 2)) { ajouterLigne(w, x); w.addSpacer(grand ? 8 : 6); }
  w.addSpacer();
  return w;
}

// ---------- Lancement ----------
const page = await charger();
const famille = config.widgetFamily || "large";
const widget = construire(page, famille);
if (config.runsInWidget) Script.setWidget(widget);
else await widget.presentLarge();
Script.complete();
