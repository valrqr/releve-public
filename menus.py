"""Relève — module Menus.

À chaque passage de la page « Aujourd'hui » (toutes les heures de 6h à 21h) :
  1. lit les réponses du formulaire « Relève — Menus » et met à jour l'onglet Menus de la Sheet Recettes ;
  2. prépare 3 propositions (midi + soir) pour chacun des 6 prochains jours, une fois pour toutes,
     en tenant compte de la saison, des plats mangés récemment, des préférences (plats souvent choisis),
     des restes (un plat pour 4 au midi donne « restes » le lendemain midi) et de la présence
     d'une auxiliaire à midi ou le soir (sinon : plats rapides) ;
  3. remet le formulaire à jour (une question par jour, « On verra le jour même », « Autre »,
     et une case « La commande drive est passée ») ;
  4. réécrit le Google Doc « Relève — Courses » : ingrédients des repas choisis et pas encore commandés,
     triés par rayon, plus les basiques et les jokers de placard ;
  5. renvoie les blocs « Au menu » et les rappels pour la page « Aujourd'hui ».

Variables d'environnement : RECETTES_SHEET_ID, MENUS_FORM_ID, COURSES_DOC_ID (+ CALENDAR_ID).
Test sans rien écrire :  python3 menus.py --dry-run [--date 2026-12-28]
"""
import os
import random
import re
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
Q_COURSES = "Courses"
OPT_COMMANDE = "La commande drive est passée"
RAYONS = ["Fruits et légumes", "Boucherie et volaille", "Charcuterie et traiteur", "Crèmerie et fromage",
          "Boulangerie", "Épicerie", "Surgelés", "Entretien et hygiène"]
ONGLETS = {
    "Propositions": ["Date", "Base", "Texte 1", "Codes 1", "Texte 2", "Codes 2", "Texte 3", "Codes 3"],
    "Menus": ["Date", "Midi", "Soir", "Code midi", "Code soir", "Choisi le", "Commandé le"],
    "Formulaire": ["Question", "Date", "Construit le"],
    "Réponses": ["Traité le", "Réponse"],
    "Commandes": ["Date", "Réponse"],
}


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


def charger_recettes(sheets, sid):
    rec = {}
    for l in lire(sheets, sid, "'Recettes'!A2:M500", brut=True):
        l = (list(l) + [""] * 13)[:13]
        if not str(l[0]).strip() or not str(l[1]).strip():
            continue
        rec[str(l[0]).strip()] = {
            "id": str(l[0]).strip(), "plat": str(l[1]).strip(), "accomp": str(l[2]).strip(),
            "repas": str(l[3]).strip(), "temps": nombre(l[4], 60), "portions": nombre(l[6], 2),
            "restes": str(l[7]).strip().lower() == "oui", "saison": l[8],
            "pdt": str(l[9]).strip().lower() == "oui", "etapes": str(l[11]).strip(),
            "actif": l[12] is True or vrai(l[12])}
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
    props = {}
    for l in lire(sheets, sid, "'Propositions'!A2:H2000"):
        l = (list(l) + [""] * 8)[:8]
        try:
            props[jfr(l[0])] = {"base": l[1], "options": [(l[i], l[i + 1]) for i in (2, 4, 6) if l[i]]}
        except ValueError:
            continue
    questions = {l[0]: l[1] for l in lire(sheets, sid, "'Formulaire'!A2:B5000") if len(l) > 1}
    traitees = {l[1] for l in lire(sheets, sid, "'Réponses'!A2:B20000") if len(l) > 1}
    commandes = []
    for l in lire(sheets, sid, "'Commandes'!A2:B2000"):
        try:
            commandes.append(jfr(l[0]))
        except (ValueError, IndexError):
            continue
    return menus, props, questions, traitees, commandes


# ---------------------------------------------------------------- textes des propositions
def libelle(codes, rec):
    """« R01/R23 » -> « Midi : Hachis parmentier, assez pour demain · Soir : Omelette… »."""
    midi, soir = (codes.split("/") + [""])[:2]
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
        c = [r for r in actifs if r["repas"] in repas]
        frais = [r for r in c if r["id"] not in exclus]
        return frais if len(frais) >= NB_PROPOSITIONS else c

    def poids(liste, moment):
        # plats souvent choisis favorisés, plats déjà proposés un autre jour freinés,
        # plats rapides (ou faits pour durer) mis en avant quand personne n'est là pour cuisiner
        return [(1 + 0.3 * min(faveurs.get(r["id"], 0), 5)) * (0.25 if r["id"] in deja_proposes else 1)
                * (4 if not cuisine[moment] and r["temps"] <= RAPIDE else 1) for r in liste]

    soirs_c = candidats(("Dîner", "Les deux"), "soir")
    if base:
        midis = [base] * NB_PROPOSITIONS
    else:
        midis_c = candidats(("Déjeuner", "Les deux"), "midi")
        choix = tirage(rng, midis_c, poids(midis_c, "midi"), NB_PROPOSITIONS)
        if choix and not any(r["pdt"] for r in choix):  # au moins un plat avec des pommes de terre
            pdt = [r for r in midis_c if r["pdt"] and r not in choix]
            if pdt:
                choix[-1] = rng.choice(pdt)
        midis = [r["id"] for r in choix]
    soirs = tirage(rng, soirs_c, poids(soirs_c, "soir"), len(soirs_c))
    out = []
    for m in midis:
        s = next((s for s in soirs if s["id"] != m and s["id"] not in [o.split("/")[1] for o in out]), None)
        s = s or (soirs[0] if soirs else None)
        out.append(f"{m}/{s['id'] if s else ''}")
    return list(dict.fromkeys(out))


def base_du_jour(d, menus, rec):
    """« restes:R04 » si la veille, le plat du midi était prévu pour 4."""
    veille = menus.get(d - timedelta(days=1))
    if veille and veille[3] in rec and rec[veille[3]]["restes"]:
        return "restes:" + veille[3]
    return ""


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


def traiter_reponses(reponses, questions, traitees, menus, props, rec):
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
            if not cible or not valeurs or not valeurs[0]:
                continue
            d, val = jfr(cible), valeurs[0]
            codes = next((c for t, c in props.get(d, {}).get("options", []) if t == val), None)
            if codes:
                m, s = codes.split("/")
                plat_m = (libelle(codes, rec).split(" · ")[0][7:] if m.startswith("restes:")
                          else rec[m]["plat"] if m in rec else m)
                menus[d] = [sfr(d), plat_m[0].upper() + plat_m[1:], rec[s]["plat"] if s in rec else "",
                            m, s, quand.strftime("%d/%m/%Y %H:%M"), ""]
            elif val == OPT_ON_VERRA:
                menus[d] = [sfr(d), OPT_ON_VERRA, "", "", "", quand.strftime("%d/%m/%Y %H:%M"), ""]
            else:   # « Autre » : idée libre, rien d'automatique dans la liste de courses
                menus[d] = [sfr(d), val[0].upper() + val[1:], "", "", "", quand.strftime("%d/%m/%Y %H:%M"), ""]
        if commande:
            for d, l in menus.items():
                if d >= quand.date() and not l[6]:
                    l[6] = sfr(quand.date())
            commandes.append([sfr(quand.date()), r["responseId"]])
        nouveaux.append([datetime.now(TZ).strftime("%d/%m/%Y %H:%M"), r["responseId"]])
    return nouveaux, commandes


# ---------------------------------------------------------------- formulaire
def description_jour(d, menus, cuisine):
    m = menus.get(d)
    if m:
        txt = f"✓ Déjà choisi : {m[1]}" + (f" · soir : {m[2]}" if m[2] else "") + ". Pour changer, cochez une autre ligne."
    else:
        txt = ""
    if not cuisine.get("midi", True):
        txt += (" " if txt else "") + "Pas d'auxiliaire prévue à midi : plats rapides en priorité."
    return txt


def items_voulus(jours, props, menus, pres, rec):
    items = []
    for d in jours:
        items.append({"title": titre_jour(d), "description": description_jour(d, menus, pres.get(d, {})),
                      "options": [t for t, _ in props[d]["options"]] + [OPT_ON_VERRA], "other": True,
                      "type": "RADIO", "date": sfr(d)})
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


def liste_courses(menus, rec, ingr, basiques, j, maintenant):
    attente = sorted((d, l) for d, l in menus.items() if d >= j and not l[6] and (l[3] in rec or l[4] in rec))
    b = [("TITLE", "Liste de courses"), ("SUB", f"Mise à jour le {maintenant:%d/%m à %Hh%M}")]
    if attente:
        b.append(("HEADING_2", "Pour ces repas"))
        for d, l in attente:
            b.append(("PASSAGE", f"{JOURS[d.weekday()].capitalize()} {d.day} · midi : {l[1]}"
                                 + (f" · soir : {l[2]}" if l[2] else "")))
        total = {}
        for _, l in attente:
            for code in (l[3], l[4]):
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
def blocs_page(menus, rec, commandes, j):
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
    if not m:
        section.append(("NORMAL", "Pas encore choisi."))
        return bandeaux, section
    for moment, plat, code in (("Midi", m[1], m[3]), ("Soir", m[2], m[4])):
        if not plat:
            continue
        r = rec.get(code)
        section.append(("PASSAGE", f"{moment} : {plat[0].upper() + plat[1:]}"
                        + (f", avec {r['accomp'][0].lower() + r['accomp'][1:]}" if r and r["accomp"] not in ("", "—") else "")))
        if r and r["etapes"]:
            section.append(("NORMAL", r["etapes"]))
        elif code.startswith("restes:"):
            section.append(("NORMAL", "Réchauffer les restes de la veille."))
    return bandeaux, section


# ---------------------------------------------------------------- orchestration
def executer(sheets, cal, docs, forms, j, maintenant, ecrire_doc, dry=False):
    sid, form_id = os.environ["RECETTES_SHEET_ID"], os.environ.get("MENUS_FORM_ID")
    doc_id = os.environ.get("COURSES_DOC_ID")
    if not dry:
        assurer_onglets(sheets, sid)
    rec, ingr, basiques = charger_recettes(sheets, sid)
    try:
        menus, props, questions, traitees, commandes = charger_etat(sheets, sid)
    except Exception:          # onglets pas encore créés (dry-run sur une Sheet neuve)
        menus, props, questions, traitees, commandes = {}, {}, {}, set(), []

    # 1. réponses
    nouveaux, cmd = [], []
    if form_id:
        nouveaux, cmd = traiter_reponses(lire_reponses(forms, form_id), questions, traitees, menus, props, rec)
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

    # 3. écriture de l'état
    if not dry:
        garder = j - timedelta(days=60)
        lignes_p = [[sfr(d), p["base"]] + [x for o in p["options"] for x in o]
                    for d, p in sorted(props.items()) if d >= garder]
        lignes_m = [l for d, l in sorted(menus.items())]
        for onglet, lignes, larg in (("Propositions", lignes_p, "H"), ("Menus", lignes_m, "G")):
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
    desc = ("Choisissez ensemble un menu par jour. Rien n'est obligatoire : on peut répondre pour un seul jour, "
            "et changer d'avis en renvoyant le formulaire. Une autre envie ? Cochez « Autre » et dictez-la."
            + (f"\n\nListe de courses : {lien_courses}" if lien_courses else ""))
    voulus = items_voulus(jours, props, menus, pres, rec)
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
    courses = liste_courses(menus, rec, ingr, basiques, j, maintenant)
    if dry:
        print()
        for s, t in courses:
            print(f"[{s}] {t}")
    elif doc_id:
        ecrire_doc(docs, doc_id, courses)

    return blocs_page(menus, rec, commandes, j)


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
