"""Relève — module Menus.

À chaque passage de la page « Aujourd'hui » (toutes les heures de 6h à 21h) :
  1. lit les réponses du formulaire « Relève — Menus » et met à jour l'onglet Menus de la Sheet Recettes ;
  2. prépare 3 propositions de plat pour chacun des 6 prochains jours, une fois pour toutes.
     Un seul plat par jour, mangé le midi ; le soir, ce sont les restes si le plat est prévu pour 4
     (colonne « Restes prévus »), sinon un soir léger (soupe, jambon, fromage…). Les propositions
     tiennent compte de la saison, des plats mangés récemment, des plats souvent choisis et de la
     présence d'une auxiliaire à midi (sinon : plats rapides en priorité) ;
  3. remet le formulaire à jour (une question par jour, « On verra le jour même », « Autre »,
     et une case « La commande drive est passée ») ;
  4. réécrit le Google Doc « Relève — Courses » : ingrédients des repas choisis et pas encore commandés,
     triés par rayon, plus les basiques et les jokers de placard ;
  5. renvoie les blocs « Au menu » et les rappels pour la page « Aujourd'hui ».

Variables d'environnement : RECETTES_SHEET_ID, MENUS_FORM_ID, COURSES_DOC_ID (+ CALENDAR_ID).
Test sans rien écrire :  python3 menus.py --dry-run [--date 2026-12-28]
"""
import difflib
import os
import random
import re
import smtplib
import unicodedata
from email.message import EmailMessage
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Paris")
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre"]

NB_JOURS = 6               # jours proposés dans le formulaire (aujourd'hui compris)
NB_PROPOSITIONS = 3
OUBLI = 10                 # un plat mangé n'est pas reproposé pendant 10 jours
RAPIDE = 35                # minutes max quand aucune auxiliaire n'est là pour cuisiner
CRENEAUX = {"midi": (10 * 60 + 30, 13 * 60 + 30), "soir": (17 * 60, 20 * 60)}
OPT_ON_VERRA = "On verra le jour même"
VERSION = "v2"             # un plat par jour ; change si la logique des propositions change
SOIRS = {"restes": "Restes du midi", "leger": "Soir léger"}
Q_COURSES = "Courses"
OPT_COMMANDE = "La commande drive est passée"
RAYONS = ["Fruits et légumes", "Boucherie et volaille", "Poissonnerie", "Charcuterie et traiteur", "Crèmerie et fromage",
          "Boulangerie", "Épicerie", "Surgelés", "Entretien et hygiène"]
ONGLETS = {
    "Propositions": ["Date", "Base", "Texte 1", "Codes 1", "Texte 2", "Codes 2", "Texte 3", "Codes 3"],
    "Menus": ["Date", "Midi", "Soir", "Code midi", "Code soir", "Choisi le", "Commandé le"],
    "Formulaire": ["Question", "Date", "Construit le"],
    "Réponses": ["Traité le", "Réponse"],
    "Commandes": ["Date", "Réponse"],
    "Desserts": ["Date", "Dessert", "Code", "Choisi le", "Commandé le"],
}
Q_DESSERTS = "Desserts"
NB_DESSERTS = 4             # desserts proposés chaque semaine


# ---------------------------------------------------------------- petits outils
def jfr(d):
    return datetime.strptime(d, "%d/%m/%Y").date()


def sfr(d):
    return d.strftime("%d/%m/%Y")


def titre_jour(d):
    return f"{JOURS[d.weekday()].capitalize()} {d.day} {MOIS[d.month - 1]}"


def vrai(x):
    return str(x).strip().upper() in ("TRUE", "VRAI", "OUI", "1")


def nombre(x, defaut=0.0):
    try:
        return float(str(x).replace(",", "."))
    except ValueError:
        return defaut


def saison_ok(saison, d):
    s = str(saison).lower()
    if "hiver" in s:
        return d.month in (10, 11, 12, 1, 2, 3, 4)
    if "été" in s or "ete" in s:
        return d.month in (5, 6, 7, 8, 9)
    return True


# ---------------------------------------------------------------- lecture de la Sheet
def lire(sheets, sid, plage, brut=False):
    opt = {"valueRenderOption": "UNFORMATTED_VALUE"} if brut else {}
    return sheets.spreadsheets().values().get(spreadsheetId=sid, range=plage, **opt).execute().get("values", [])


def assurer_onglets(sheets, sid):
    existants = {s["properties"]["title"] for s in
                 sheets.spreadsheets().get(spreadsheetId=sid, fields="sheets.properties.title").execute()["sheets"]}
    manquants = [n for n in ONGLETS if n not in existants]
    if not manquants:
        return
    sheets.spreadsheets().batchUpdate(spreadsheetId=sid, body={"requests": [
        {"addSheet": {"properties": {"title": n, "gridProperties": {"frozenRowCount": 1}}}} for n in manquants]}).execute()
    for n in manquants:
        sheets.spreadsheets().values().update(spreadsheetId=sid, range=f"'{n}'!A1", valueInputOption="RAW",
                                              body={"values": [ONGLETS[n]]}).execute()


GOUTS = {"j'adore": 3, "j'aime bien": 1.5, "bof": 0.5, "je n'aime pas": 0}


def note_gouts(valeurs):
    """Colonnes « Goût … » d'une recette -> poids moyen ; une case vide compte comme neutre (1).

    0 seulement si tout le monde a répondu « Je n'aime pas » : un plat que l'un n'aime pas reste
    possible, mais revient moins souvent.
    """
    if not valeurs:
        return 1
    notes = [GOUTS.get(str(v).strip().lower(), 1) for v in valeurs]
    return 0 if not any(notes) else sum(notes) / len(notes)


def charger_recettes(sheets, sid):
    rec = {}
    lignes = lire(sheets, sid, "'Recettes'!A1:Z500", brut=True)
    entete = [str(c).strip().lower() for c in (lignes[0] if lignes else [])]
    cols_gout = [i for i, c in enumerate(entete) if i >= 13 and c.startswith("goût")]
    for brute in lignes[1:]:
        gouts = [brute[i] if i < len(brute) else "" for i in cols_gout]
        l = (list(brute) + [""] * 13)[:13]
        if not str(l[0]).strip() or not str(l[1]).strip():
            continue
        rec[str(l[0]).strip()] = {
            "id": str(l[0]).strip(), "plat": str(l[1]).strip(), "accomp": str(l[2]).strip(),
            "repas": str(l[3]).strip(), "temps": nombre(l[4], 60), "portions": nombre(l[6], 2),
            "restes": str(l[7]).strip().lower() == "oui", "saison": l[8],
            "pdt": str(l[9]).strip().lower() == "oui", "etapes": str(l[11]).strip(),
            "actif": l[12] is True or vrai(l[12]), "gout": note_gouts(gouts)}
    ingr = {}
    for l in lire(sheets, sid, "'Ingrédients'!A2:E3000", brut=True):
        l = (list(l) + [""] * 5)[:5]
        if str(l[0]).strip() and str(l[1]).strip():
            ingr.setdefault(str(l[0]).strip(), []).append(
                (str(l[1]).strip(), nombre(l[2], 1), str(l[3]).strip(), str(l[4]).strip() or "Épicerie"))
    basiques = []
    for l in lire(sheets, sid, "'Basiques'!A2:D300"):
        l = (list(l) + [""] * 4)[:4]
        if l[0].strip():
            basiques.append({"article": l[0].strip(), "rayon": l[1].strip(), "type": l[2].strip(), "note": l[3].strip()})
    return rec, ingr, basiques


def charger_etat(sheets, sid):
    menus = {}
    for l in lire(sheets, sid, "'Menus'!A2:G2000"):
        l = (list(l) + [""] * 7)[:7]
        try:
            menus[jfr(l[0])] = l
        except ValueError:
            continue
    props, props_d = {}, {}
    for l in lire(sheets, sid, "'Propositions'!A2:J2000"):
        l = (list(l) + [""] * 10)[:10]
        if str(l[0]).startswith("Desserts "):
            try:
                props_d[jfr(l[0][9:])] = {"base": l[1], "options": [(l[i], l[i + 1]) for i in (2, 4, 6, 8) if l[i]]}
            except ValueError:
                pass
            continue
        try:
            props[jfr(l[0])] = {"base": l[1], "options": [(l[i], l[i + 1]) for i in (2, 4, 6) if l[i]]}
        except ValueError:
            continue
    desserts = {}
    try:
        for l in lire(sheets, sid, "'Desserts'!A2:E2000"):
            l = (list(l) + [""] * 5)[:5]
            try:
                desserts[jfr(l[0])] = l
            except ValueError:
                continue
    except Exception:
        pass
    questions = {l[0]: l[1] for l in lire(sheets, sid, "'Formulaire'!A2:B5000") if len(l) > 1}
    traitees = {l[1] for l in lire(sheets, sid, "'Réponses'!A2:B20000") if len(l) > 1}
    commandes = []
    for l in lire(sheets, sid, "'Commandes'!A2:B2000"):
        try:
            commandes.append(jfr(l[0]))
        except (ValueError, IndexError):
            continue
    return menus, props, questions, traitees, commandes, props_d, desserts


# ---------------------------------------------------------------- textes des propositions
def libelle(codes, rec):
    """« R01/restes » -> « Hachis parmentier · restes le soir » ; « R07/leger » -> « … · soir léger »."""
    midi, soir = (codes.split("/") + [""])[:2]
    if soir in SOIRS:
        r = rec.get(midi)
        plat = r["plat"] if r else midi
        if r and r["accomp"] not in ("", "—"):
            plat += f", {r['accomp'][0].lower() + r['accomp'][1:]}"
        return plat + (" · restes le soir" if soir == "restes" else " · soir léger")
    if midi.startswith("restes:"):
        r = rec.get(midi[7:])
        m = f"restes de {r['plat'][0].lower() + r['plat'][1:]}" if r else "restes"
    else:
        r = rec.get(midi)
        m = (r["plat"] + (", assez pour demain" if r["restes"] else "")) if r else midi
    s = rec[soir]["plat"] if soir in rec else soir
    return f"Midi : {m} · Soir : {s}"


def tirage(rng, pool, poids, n):
    """Tirage pondéré sans remise."""
    pool, poids, out = list(pool), list(poids), []
    while pool and len(out) < n:
        k = rng.choices(range(len(pool)), weights=poids)[0]
        out.append(pool.pop(k))
        poids.pop(k)
    return out


def proposer(d, base, rec, exclus, deja_proposes, faveurs, cuisine):
    """3 propositions « codes midi/soir » pour le jour d."""
    rng = random.Random(f"{d.isoformat()}|{base}")
    actifs = [r for r in rec.values() if r["actif"] and saison_ok(r["saison"], d)]

    def candidats(repas, moment):
        c = [r for r in actifs if r["repas"] in repas and r["gout"] > 0]
        frais = [r for r in c if r["id"] not in exclus]
        return frais if len(frais) >= NB_PROPOSITIONS else c

    def poids(liste, moment):
        # plats souvent choisis favorisés, plats déjà proposés un autre jour freinés,
        # plats rapides (ou faits pour durer) mis en avant quand personne n'est là pour cuisiner
        return [r["gout"] * (1 + 0.3 * min(faveurs.get(r["id"], 0), 5)) * (0.25 if r["id"] in deja_proposes else 1)
                * (4 if not cuisine[moment] and r["temps"] <= RAPIDE else 1) for r in liste]

    midis_c = candidats(("Déjeuner", "Les deux"), "midi")
    choix = tirage(rng, midis_c, poids(midis_c, "midi"), NB_PROPOSITIONS)
    if choix and not any(r["pdt"] for r in choix):  # au moins un plat avec des pommes de terre
        pdt = [r for r in midis_c if r["pdt"] and r not in choix]
        if pdt:
            choix[-1] = rng.choice(pdt)
    out = [f"{r['id']}/{'restes' if r['restes'] else 'leger'}" for r in choix]
    return list(dict.fromkeys(out))


def proposer_desserts(lundi, rec, exclus, faveurs):
    """NB_DESSERTS desserts pour la semaine qui commence le lundi donné."""
    rng = random.Random(f"desserts|{lundi.isoformat()}|{VERSION}")
    c = [r for r in rec.values() if r["actif"] and r["repas"] == "Dessert" and r["gout"] > 0
         and saison_ok(r["saison"], lundi + timedelta(days=3))]
    frais = [r for r in c if r["id"] not in exclus]
    c = frais if len(frais) >= NB_DESSERTS else c
    choix = tirage(rng, c, [r["gout"] * (1 + 0.3 * min(faveurs.get(r["id"], 0), 5)) for r in c], NB_DESSERTS)
    return [(r["plat"], r["id"]) for r in choix]


def base_du_jour(d, menus, rec):
    """Repère de version des propositions : on les refait si la logique a changé."""
    return VERSION


def presence(cal, cal_id, debut, nb):
    """{date: {"midi": bool, "soir": bool}} d'après l'agenda Relève (le ménage ne compte pas)."""
    out = {debut + timedelta(days=i): {"midi": False, "soir": False} for i in range(nb)}
    if not (cal and cal_id):
        return {d: {"midi": True, "soir": True} for d in out}
    t0 = datetime.combine(debut, datetime.min.time(), TZ)
    items = cal.events().list(calendarId=cal_id, timeMin=t0.isoformat(),
                              timeMax=(t0 + timedelta(days=nb)).isoformat(), singleEvents=True,
                              maxResults=500).execute().get("items", [])
    for e in items:
        s, f = e["start"].get("dateTime"), e["end"].get("dateTime")
        if not s or e.get("summary", "").lower().startswith("ménage"):
            continue
        s, f = datetime.fromisoformat(s).astimezone(TZ), datetime.fromisoformat(f).astimezone(TZ)
        if s.date() not in out:
            continue
        a, z = s.hour * 60 + s.minute, f.hour * 60 + f.minute
        for moment, (c0, c1) in CRENEAUX.items():
            if min(z, c1) - max(a, c0) >= 30:
                out[s.date()][moment] = True
    return out


# ---------------------------------------------------------------- reconnaissance du champ « Autre »
MOTS_VIDES = {"de", "du", "des", "la", "le", "les", "au", "aux", "a", "et", "avec", "en", "un", "une", "sans", "pour",
              "on", "midi", "soir", "plat", "fait", "faire", "maison", "bien", "petit", "peu", "puis", "ou"}


def mots(texte):
    """« Lentilles, saucisses ! » -> ["lentille", "saucisse"] (minuscules, sans accents ni pluriel)."""
    t = unicodedata.normalize("NFD", str(texte).lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn").replace("œ", "oe")
    return [m.rstrip("sx") if len(m) > 3 else m for m in re.findall(r"[a-z]+", t)
            if m not in MOTS_VIDES and len(m) > 1]


def proche(a, b):
    """Même mot, ou faute de frappe légère (« parmentié » ~ « parmentier »)."""
    return a == b or (len(a) > 3 and len(b) > 3 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.8)


def chercher_recette(texte, rec, ingr, d, desserts=False):
    """(recette reconnue ou None, recette la plus proche ou None) pour une idée libre.

    Un mot trouvé dans le nom du plat vaut 3, dans l'accompagnement 1,5, dans les ingrédients 1.
    La recette est reconnue quand tous les mots de l'idée s'y retrouvent, dont au moins un dans le nom
    ou l'accompagnement ; sinon on garde l'idée telle quelle et on signale la recette la plus proche.
    """
    q = mots(texte)
    if not q:
        return None, None
    notes = []
    for r in rec.values():
        if (r["repas"] == "Dessert") != desserts:
            continue
        champs = [(mots(r["plat"]), 3), (mots(r["accomp"]), 1.5),
                  ([m for nom, *_ in ingr.get(r["id"], []) for m in mots(nom)], 1)]
        pts = [max((p for ms, p in champs if any(proche(w, m) for m in ms)), default=0) for w in q]
        if not any(pts):
            continue
        complet = all(pts) and max(pts) >= 1.5
        notes.append((complet, sum(pts) / len(q), r["actif"] and saison_ok(r["saison"], d), -len(r["plat"]), r["id"]))
    if not notes:
        return None, None
    meilleure = max(notes)
    return (meilleure[4] if meilleure[0] else None), meilleure[4]


def signaler_idees(idees):
    """Mail à l'aidant : idées libres que la banque ne connaît pas encore."""
    user, pwd = os.environ.get("GMAIL_USER"), os.environ.get("GMAIL_APP_PASSWORD")
    if not (user and pwd and idees):
        return
    msg = EmailMessage()
    msg["From"], msg["To"] = user, os.environ.get("NOTIFY_TO") or user
    msg["Subject"] = "Relève 🍽️ Idée de menu hors banque : " + idees[0][1][:50]
    msg.set_content("\n".join(f"- {d} : « {t} »" + (f" (le plus proche dans la banque : {p})" if p else "")
                              for d, t, p in idees)
                    + "\n\nCes repas sont dans la liste de courses sans ingrédients. Pour que Relève les reconnaisse "
                      "la prochaine fois : ajouter la recette dans la Sheet Relève — Recettes.")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as srv:
        srv.login(user, pwd)
        srv.send_message(msg)


# ---------------------------------------------------------------- réponses du formulaire
def lire_reponses(forms, form_id):
    out, jeton = [], None
    while True:
        r = forms.forms().responses().list(formId=form_id, pageToken=jeton).execute() if jeton else \
            forms.forms().responses().list(formId=form_id).execute()
        out += r.get("responses", [])
        jeton = r.get("nextPageToken")
        if not jeton:
            return sorted(out, key=lambda x: x.get("lastSubmittedTime", ""))


def planifier_dessert(desserts, d0, libelle_, code, quand):
    """Range un dessert au premier jour libre à partir de d0, deux jours après le précédent."""
    a_venir = [d for d in desserts if d >= d0]
    if any(desserts[d][2] == code and (code or desserts[d][1] == libelle_) for d in a_venir):
        return                                   # déjà prévu (formulaire renvoyé)
    d = max([d0] + [x + timedelta(days=2) for x in a_venir])
    while d in desserts:
        d += timedelta(days=1)
    desserts[d] = [sfr(d), libelle_, code, quand.strftime("%d/%m/%Y %H:%M"), ""]


def traiter_reponses(reponses, questions, traitees, menus, props, rec, ingr=None, idees=None,
                     props_d=None, desserts=None):
    """Met à jour menus (dict date -> ligne) ; renvoie (ids traités, dates de commande)."""
    nouveaux, commandes = [], []
    for r in reponses:
        if r["responseId"] in traitees:
            continue
        quand = datetime.fromisoformat(r["lastSubmittedTime"].replace("Z", "+00:00")).astimezone(TZ)
        commande = False
        for qid, v in r.get("answers", {}).items():
            valeurs = [a.get("value", "").strip() for a in v.get("textAnswers", {}).get("answers", [])]
            cible = questions.get(qid)
            if cible == "courses":
                commande = commande or OPT_COMMANDE in valeurs
                continue
            if cible == "desserts":
                if desserts is None:
                    continue
                connus = {t: c for p in (props_d or {}).values() for t, c in p["options"]}
                for val in valeurs:
                    if not val:
                        continue
                    code = connus.get(val)
                    if not code:
                        code, voisin = chercher_recette(val, rec, ingr or {}, quand.date(), desserts=True)
                        if not code and idees is not None:
                            idees.append(("Dessert", val, rec[voisin]["plat"] if voisin else ""))
                    nom = rec[code]["plat"] if code else val[0].upper() + val[1:]
                    planifier_dessert(desserts, quand.date() + timedelta(days=1), nom, code or "", quand)
                continue
            if not cible or not valeurs or not valeurs[0]:
                continue
            d, val = jfr(cible), valeurs[0]
            codes = next((c for t, c in props.get(d, {}).get("options", []) if t == val), None)
            if codes:
                m, s = codes.split("/")
                plat_m = rec[m]["plat"] if m in rec else m
                menus[d] = [sfr(d), plat_m, SOIRS.get(s, rec[s]["plat"] if s in rec else ""),
                            m, s, quand.strftime("%d/%m/%Y %H:%M"), ""]
            elif val == OPT_ON_VERRA:
                menus[d] = [sfr(d), OPT_ON_VERRA, "", "", "", quand.strftime("%d/%m/%Y %H:%M"), ""]
            else:   # « Autre » : on cherche la recette la plus proche dans la banque
                trouve, voisin = chercher_recette(val, rec, ingr or {}, d)
                if trouve:
                    soir = "restes" if rec[trouve]["restes"] else "leger"
                    menus[d] = [sfr(d), rec[trouve]["plat"], SOIRS[soir], trouve, soir,
                                quand.strftime("%d/%m/%Y %H:%M"), ""]
                    print(f"« {val} » reconnu : {rec[trouve]['plat']}")
                else:
                    menus[d] = [sfr(d), val[0].upper() + val[1:], "", "", "", quand.strftime("%d/%m/%Y %H:%M"), ""]
                    if idees is not None:
                        idees.append((titre_jour(d), val, rec[voisin]["plat"] if voisin else ""))
        if commande:
            for d, l in menus.items():
                if d >= quand.date() and not l[6]:
                    l[6] = sfr(quand.date())
            for d, l in (desserts or {}).items():
                if d >= quand.date() and not l[4]:
                    l[4] = sfr(quand.date())
            commandes.append([sfr(quand.date()), r["responseId"]])
        nouveaux.append([datetime.now(TZ).strftime("%d/%m/%Y %H:%M"), r["responseId"]])
    return nouveaux, commandes


# ---------------------------------------------------------------- formulaire
def description_jour(d, menus, cuisine):
    m = menus.get(d)
    if m:
        txt = f"✓ Déjà choisi : {m[1]}" + (f" ({m[2].lower()})" if m[2] else "") + ". Pour changer, cochez une autre ligne."
    else:
        txt = ""
    if not cuisine.get("midi", True):
        txt += (" " if txt else "") + "Pas d'auxiliaire prévue à midi : plats rapides en priorité."
    return txt


def items_voulus(jours, props, menus, pres, rec, props_semaine=None, desserts=None):
    items = []
    for d in jours:
        items.append({"title": titre_jour(d), "description": description_jour(d, menus, pres.get(d, {})),
                      "options": [t for t, _ in props[d]["options"]] + [OPT_ON_VERRA], "other": True,
                      "type": "RADIO", "date": sfr(d)})
    if props_semaine and props_semaine["options"]:
        prevus = [f"{l[1]} ({JOURS[d.weekday()]} {d.day})" for d, l in sorted((desserts or {}).items()) if d >= jours[0]]
        items.append({"title": Q_DESSERTS, "description": "Cochez un ou plusieurs desserts : ils sont ajoutés aux "
                      "courses et prévus sur les prochains jours." + (" ✓ Déjà prévus : " + ", ".join(prevus) + "."
                                                                     if prevus else ""),
                      "options": [t for t, _ in props_semaine["options"]], "other": True,
                      "type": "CHECKBOX", "date": "desserts"})
    items.append({"title": Q_COURSES, "description": "À cocher une fois la commande drive passée : "
                                                    "les repas choisis sortent alors de la liste de courses.",
                  "options": [OPT_COMMANDE], "other": False, "type": "CHECKBOX", "date": "courses"})
    return items


def items_actuels(form):
    out = []
    for it in form.get("items", []):
        q = it.get("questionItem", {}).get("question", {}).get("choiceQuestion", {})
        out.append({"title": it.get("title", ""), "description": it.get("description", ""),
                    "options": [o["value"] for o in q.get("options", []) if not o.get("isOther")],
                    "other": any(o.get("isOther") for o in q.get("options", [])), "type": q.get("type", "")})
    return out


def synchroniser_formulaire(forms, form_id, voulus, desc_form):
    """Reconstruit le formulaire s'il diffère ; renvoie [(questionId, date)] des nouvelles questions."""
    form = forms.forms().get(formId=form_id).execute()
    comparer = lambda l: [{k: v for k, v in i.items() if k != "date"} for i in l]
    if comparer(voulus) == items_actuels(form) and form.get("info", {}).get("description", "") == desc_form:
        return []
    req = [{"deleteItem": {"location": {"index": 0}}} for _ in form.get("items", [])]
    req.append({"updateFormInfo": {"info": {"title": "Relève — Menus", "description": desc_form},
                                   "updateMask": "title,description"}})
    for i, it in enumerate(voulus):
        opts = [{"value": o} for o in it["options"]] + ([{"isOther": True}] if it["other"] else [])
        req.append({"createItem": {"location": {"index": i}, "item": {
            "title": it["title"], "description": it["description"],
            "questionItem": {"question": {"required": False, "choiceQuestion": {"type": it["type"], "options": opts}}}}}})
    forms.forms().batchUpdate(formId=form_id, body={"requests": req}).execute()
    try:
        forms.forms().setPublishSettings(formId=form_id, body={
            "publishSettings": {"publishState": {"isPublished": True, "isAcceptingResponses": True}},
            "updateMask": "publishState"}).execute()
    except Exception as err:
        print("Publication automatique impossible :", err)
    form = forms.forms().get(formId=form_id).execute()
    par_titre = {i["title"]: i["date"] for i in voulus}
    print("Formulaire Menus reconstruit :", form.get("responderUri"))
    return [(it["questionItem"]["question"]["questionId"], par_titre[it["title"]])
            for it in form.get("items", []) if it.get("title") in par_titre and "questionItem" in it]


# ---------------------------------------------------------------- liste de courses
def cle(nom):
    return re.sub(r"s\b", "", nom.lower())


def quantite(q, unite):
    u = unite.lower()
    if u == "kg":
        return q * 1000, "g"
    if u == "cl":
        return q * 10, "ml"
    if u == "l":
        return q * 1000, "ml"
    return q, u


def joli(q):
    return (f"{q:.1f}".rstrip("0").rstrip(".")).replace(".", ",")


def ligne_ingredient(nom, q, u):
    if u == "g":
        return f"{nom} : {joli(q / 1000)} kg" if q >= 1000 else f"{nom} : {joli(q)} g"
    if u == "ml":
        return f"{nom} : {joli(q / 1000)} l" if q >= 1000 else f"{nom} : {joli(q / 10)} cl"
    if u in ("pièce", "piece", ""):
        return f"{nom} × {joli(q)}"
    return f"{nom} : {joli(q)} {u}{'s' if q > 1 and not u.endswith('s') else ''}"


def liste_courses(menus, rec, ingr, basiques, j, maintenant, desserts=None):
    attente = sorted((d, l) for d, l in menus.items() if d >= j and not l[6] and l[1] != OPT_ON_VERRA
                     and (l[3] in rec or not l[3]))
    attente_d = sorted((d, l) for d, l in (desserts or {}).items() if d >= j and not l[4])
    b = [("TITLE", "Liste de courses"), ("SUB", f"Mise à jour le {maintenant:%d/%m à %Hh%M}")]
    if attente or attente_d:
        b.append(("HEADING_2", "Pour ces repas"))
        for d, l in attente:
            b.append(("PASSAGE", f"{JOURS[d.weekday()].capitalize()} {d.day} · {l[1]}"
                                 + (f" ({l[2].lower()})" if l[2] else "")
                                 + ("" if l[3] in rec else " : hors banque, ingrédients à ajouter à la main")))
        for d, l in attente_d:
            b.append(("PASSAGE", f"Dessert · {l[1]} ({JOURS[d.weekday()]} {d.day})"
                                 + ("" if l[2] in rec else " : hors banque, ingrédients à ajouter à la main")))
        total = {}
        for codes in [(l[3], l[4]) for _, l in attente] + [(l[2],) for _, l in attente_d]:
            for code in codes:
                for nom, q, u, rayon in ingr.get(code, []):
                    q, u = quantite(q, u)
                    k = (cle(nom), u)
                    t = total.setdefault(k, {"nom": nom, "q": 0, "u": u, "rayon": rayon})
                    t["q"] += q
                    if len(nom) > len(t["nom"]):
                        t["nom"] = nom
        par_rayon = {}
        for t in total.values():
            par_rayon.setdefault(t["rayon"], []).append(t)
        for rayon in sorted(par_rayon, key=lambda r: RAYONS.index(r) if r in RAYONS else 99):
            b.append(("HEADING_2", rayon))
            b += [("ITEM", ligne_ingredient(t["nom"], t["q"], t["u"]))
                  for t in sorted(par_rayon[rayon], key=lambda t: t["nom"])]
    else:
        b.append(("NORMAL", "Aucun repas en attente de commande. Les menus se choisissent avec le QR code "
                            "« Menus », dans la cuisine."))
    sections = [("Chaque commande", "À prendre à chaque commande"), ("À vérifier", "À vérifier dans les placards"),
                ("Joker", "Repas de secours : en garder deux d'avance")]
    for typ, titre in sections:
        art = [x for x in basiques if x["type"] == typ]
        if art:
            b.append(("HEADING_2", titre))
            b += [("ITEM", x["article"] + (f" ({x['note'].lower()})" if x["note"] and typ != "Joker" else ""))
                  for x in art]
    b.append(("SUB", "Une fois la commande passée : QR code « Menus », cocher « La commande drive est passée »."))
    return b


# ---------------------------------------------------------------- page « Aujourd'hui »
def blocs_page(menus, rec, commandes, j, desserts=None):
    """(bandeaux, section) pour la page Aujourd'hui."""
    bandeaux = []
    a_choisir = [d for d in (j + timedelta(days=i) for i in range(3)) if d not in menus]
    if a_choisir:
        noms = [("aujourd'hui" if d == j else "demain" if d == j + timedelta(days=1) else JOURS[d.weekday()])
                for d in a_choisir]
        bandeaux.append(("BANNER", f"🍽️ Menu à choisir pour {', '.join(noms)} : QR code « Menus », dans la cuisine."))
    a_commander = [d for d, l in menus.items() if j <= d <= j + timedelta(days=1) and not l[6]
                   and (l[3] in rec or l[4] in rec)]
    derniere = max(commandes) if commandes else None
    if a_commander:
        bandeaux.append(("BANNER", "🛒 Les courses du menu " + ("d'aujourd'hui" if j in a_commander else "de demain")
                         + " ne sont pas encore commandées. Liste : QR code « Courses »."))
    elif derniere and (j - derniere).days >= 7:
        bandeaux.append(("BANNER", f"🛒 Pas de commande drive depuis {(j - derniere).days} jours."))
    section = [("HEADING_2", "Au menu")]
    m = menus.get(j)
    dessert = (desserts or {}).get(j)
    if not m:
        section.append(("NORMAL", "Pas encore choisi."))
        m = ["", "", "", "", ""]
    for moment, plat, code in (("Midi", m[1], m[3]), ("Soir", m[2], m[4])):
        if code in SOIRS:
            plat = plat.lower() if code == "restes" else "repas léger"
        if not plat:
            continue
        r = rec.get(code)
        section.append(("PASSAGE", f"{moment} : {plat[0].upper() + plat[1:]}"
                        + (f", avec {r['accomp'][0].lower() + r['accomp'][1:]}" if r and r["accomp"] not in ("", "—") else "")))
        if r and r["etapes"]:
            section.append(("NORMAL", r["etapes"]))
        elif code == "restes":
            section.append(("NORMAL", "Réchauffer ce qui reste du midi."))
        elif code == "leger":
            section.append(("NORMAL", "Quelque chose de simple : soupe, jambon, fromage, yaourt…"))
    if dessert:
        r = rec.get(dessert[2])
        section.append(("PASSAGE", f"Dessert : {dessert[1]}"))
        if r and r["etapes"]:
            section.append(("NORMAL", r["etapes"]))
    return bandeaux, section


# ---------------------------------------------------------------- orchestration
def executer(sheets, cal, docs, forms, j, maintenant, ecrire_doc, dry=False):
    sid, form_id = os.environ["RECETTES_SHEET_ID"], os.environ.get("MENUS_FORM_ID")
    doc_id = os.environ.get("COURSES_DOC_ID")
    if not dry:
        assurer_onglets(sheets, sid)
    rec, ingr, basiques = charger_recettes(sheets, sid)
    try:
        menus, props, questions, traitees, commandes, props_d, desserts = charger_etat(sheets, sid)
    except Exception:          # onglets pas encore créés (dry-run sur une Sheet neuve)
        menus, props, questions, traitees, commandes, props_d, desserts = {}, {}, {}, set(), [], {}, {}

    # 1. réponses
    nouveaux, cmd = [], []
    if form_id:
        idees = []
        nouveaux, cmd = traiter_reponses(lire_reponses(forms, form_id), questions, traitees, menus, props, rec,
                                         ingr, idees, props_d, desserts)
        if idees and not dry:
            try:
                signaler_idees(idees)
            except Exception as err:
                print("Mail des idées hors banque impossible :", err)
        commandes += [jfr(c[0]) for c in cmd]
        if nouveaux:
            print(len(nouveaux), "réponse(s) Menus traitée(s)", "dont commande" if cmd else "")

    # 2. propositions
    jours = [j + timedelta(days=i) for i in range(NB_JOURS)]
    pres = presence(cal, os.environ.get("CALENDAR_ID"), j, NB_JOURS)
    faveurs = {}
    for l in menus.values():
        for c in (l[3], l[4]):
            faveurs[c] = faveurs.get(c, 0) + 1
    recents = {c for d, l in menus.items() if j - timedelta(days=OUBLI) <= d <= j + timedelta(days=NB_JOURS)
               for c in (l[3], l[4])}
    for d in jours:
        base = base_du_jour(d, menus, rec)
        if d in props and props[d]["base"] == base and props[d]["options"]:
            continue
        deja = {c for dd in jours if dd != d and dd in props for _, cs in props[dd]["options"] for c in cs.split("/")}
        codes = proposer(d, base, rec, recents, deja, faveurs, pres[d])
        props[d] = {"base": base, "options": [(libelle(c, rec), c) for c in codes]}
    lundi = j - timedelta(days=j.weekday())
    if lundi not in props_d or props_d[lundi]["base"] != VERSION:
        manges = {l[2] for d, l in desserts.items() if d >= j - timedelta(days=14)}
        fav_d = {}
        for l in desserts.values():
            fav_d[l[2]] = fav_d.get(l[2], 0) + 1
        props_d[lundi] = {"base": VERSION, "options": proposer_desserts(lundi, rec, manges, fav_d)}

    # 3. écriture de l'état
    if not dry:
        garder = j - timedelta(days=60)
        lignes_p = [[sfr(d), p["base"]] + [x for o in p["options"] for x in o]
                    for d, p in sorted(props.items()) if d >= garder]
        lignes_p += [["Desserts " + sfr(d), p["base"]] + [x for o in p["options"] for x in o]
                     for d, p in sorted(props_d.items()) if d >= garder]
        lignes_m = [l for d, l in sorted(menus.items())]
        lignes_d = [l for d, l in sorted(desserts.items())]
        for onglet, lignes, larg in (("Propositions", lignes_p, "J"), ("Menus", lignes_m, "G"),
                                     ("Desserts", lignes_d, "E")):
            sheets.spreadsheets().values().clear(spreadsheetId=sid, range=f"'{onglet}'!A2:{larg}5000").execute()
            if lignes:
                sheets.spreadsheets().values().update(spreadsheetId=sid, range=f"'{onglet}'!A2",
                                                      valueInputOption="RAW", body={"values": lignes}).execute()
        for onglet, lignes in (("Réponses", nouveaux), ("Commandes", cmd)):
            if lignes:
                sheets.spreadsheets().values().append(spreadsheetId=sid, range=f"'{onglet}'!A1",
                                                      valueInputOption="USER_ENTERED", insertDataOption="INSERT_ROWS",
                                                      body={"values": lignes}).execute()

    # 4. formulaire
    lien_courses = f"https://docs.google.com/document/d/{doc_id}/mobilebasic" if doc_id else ""
    desc = ("Choisissez ensemble un plat par jour. Rien n'est obligatoire : on peut répondre pour un seul jour, "
            "et changer d'avis en renvoyant le formulaire. Une autre envie ? Cochez « Autre » et dictez-la "
            "(par exemple « hachis parmentier » ou « saucisses purée ») : Relève cherche la recette correspondante."
            + (f"\n\nListe de courses : {lien_courses}" if lien_courses else ""))
    voulus = items_voulus(jours, props, menus, pres, rec, props_d.get(lundi), desserts)
    if dry:
        for it in voulus:
            print(f"\n[{it['title']}] {it['description']}")
            for o in it["options"]:
                print("   ○", o)
    elif form_id:
        nouvelles_q = synchroniser_formulaire(forms, form_id, voulus, desc)
        if nouvelles_q:
            sheets.spreadsheets().values().append(
                spreadsheetId=sid, range="'Formulaire'!A1", valueInputOption="RAW", insertDataOption="INSERT_ROWS",
                body={"values": [[q, d, maintenant.strftime("%d/%m/%Y %H:%M")] for q, d in nouvelles_q]}).execute()

    # 5. liste de courses
    courses = liste_courses(menus, rec, ingr, basiques, j, maintenant, desserts)
    if dry:
        print()
        for s, t in courses:
            print(f"[{s}] {t}")
    elif doc_id:
        ecrire_doc(docs, doc_id, courses)

    return blocs_page(menus, rec, commandes, j, desserts)


if __name__ == "__main__":
    import argparse
    import aujourdhui
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--date")
    a = p.parse_args()
    maintenant = datetime.now(TZ)
    j = date.fromisoformat(a.date) if a.date else maintenant.date()
    sheets, cal, docs, forms = aujourdhui.services()
    band, sect = executer(sheets, cal, docs, forms, j, maintenant, aujourdhui.ecrire_doc, dry=a.dry_run)
    for s, t in band + sect:
        print(f"[{s}] {t}")
