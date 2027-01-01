"""Relève — tâches cochées par les auxiliaires.

Le formulaire « Relève — Tâches faites » reprend les tâches du jour encore à faire, par moment
(Matin, Soir, Dans la journée, Au besoin), plus « À rattraper » et « Demandes ». L'auxiliaire coche
ce qu'elle a fait et envoie ; elle peut envoyer plusieurs fois dans la journée. À chaque passage :
  1. les réponses sont rangées dans l'onglet « Suivi » de la Sheet « Relève — Demandes » ;
     une demande cochée est masquée ;
  2. cocher reste facultatif. Seulement les jours où quelqu'un a coché au moins une fois, une tâche
     prévue ce jour précis (draps le lundi…) et pas cochée passe le lendemain dans « Encore à faire »,
     jusqu'à ce qu'elle soit cochée ou que la même tâche revienne à sa date (7 jours au plus).
     Un jour sans aucune case cochée ne reporte rien. Les tâches quotidiennes et « au besoin »
     ne sont jamais reportées. Le formulaire ne demande ni nom ni identité, et Relève ne garde que la tâche
     et le jour où elle a été cochée : ni l'heure, ni qui. Ce n'est pas un outil de contrôle ;
  2 bis. la première question, « Un mot pour l'auxiliaire suivante ? », permet de laisser une consigne
     (« le linge est à étendre », « reste la vaisselle »). Le mot s'affiche en bandeau sur la page
     jusqu'à ce qu'il soit coché comme fait, au plus tard le lendemain soir ;
  3. le formulaire est remis à jour, sans les tâches déjà faites.

Variable d'environnement : SUIVI_FORM_ID (+ DEMANDES_SHEET_ID, qui accueille l'onglet Suivi).
"""
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Paris")
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
ONGLET = "Suivi"
ENTETE = ["Date prévue", "Moment", "Tâche", "Fait le", "Réponse", "", "Suivi depuis"]
RATTRAPER, DEMANDES = "Encore à faire", "Demandes"
Q_MOT = "Un mot pour l'auxiliaire suivante ?"
DESC_MOT = "Facultatif. Une chose à terminer, une info utile : elle s'affichera en haut de la page du jour."
FENETRE = 7                # jours pendant lesquels une tâche non faite reste à rattraper


def sfr(d):
    return d.strftime("%d/%m/%Y")


def jfr(t):
    return datetime.strptime(t, "%d/%m/%Y").date()


# ---------------------------------------------------------------- Sheet « Suivi »
def assurer_onglet(sheets, sid, j):
    titres = {s["properties"]["title"] for s in
              sheets.spreadsheets().get(spreadsheetId=sid, fields="sheets.properties.title").execute()["sheets"]}
    if ONGLET in titres:
        return
    sheets.spreadsheets().batchUpdate(spreadsheetId=sid, body={"requests": [
        {"addSheet": {"properties": {"title": ONGLET, "gridProperties": {"frozenRowCount": 1}}}}]}).execute()
    sheets.spreadsheets().values().update(spreadsheetId=sid, range=f"'{ONGLET}'!A1", valueInputOption="RAW",
                                          body={"values": [ENTETE + [sfr(j)]]}).execute()


def lire_suivi(sheets, sid):
    """-> (faits {(date prévue, moment, tâche)}, faits_le {tâche: [dates]}, réponses traitées, début du suivi,
    jours où le formulaire a servi)."""
    v = sheets.spreadsheets().values().get(spreadsheetId=sid, range=f"'{ONGLET}'!A1:H20000").execute().get("values", [])
    debut = None
    if v and len(v[0]) > 7:
        try:
            debut = jfr(v[0][7])
        except ValueError:
            pass
    faits, faits_le, rids, actifs = set(), {}, set(), set()
    for l in v[1:]:
        l = (l + [""] * 5)[:5]
        if l[4]:
            rids.add(l[4])
        try:
            if l[2]:                       # un envoi avec seulement un mot ne compte pas comme « on a coché »
                actifs.add(jfr(l[3][:10]))
        except ValueError:
            pass
        try:
            d = jfr(l[0])
        except ValueError:
            continue
        faits.add((d, l[1], l[2]))
        try:
            faits_le.setdefault(l[2], []).append(jfr(l[3][:10]))
        except ValueError:
            pass
    return faits, faits_le, rids, debut, actifs


# ---------------------------------------------------------------- formulaire
def titre_q(nom, j):
    return f"{nom} ({j:%d/%m})"


def lire_titre(t, ref):
    """« Matin (23/12) » -> ("Matin", date), l'année étant déduite de la date de référence."""
    m = re.match(r"^(.+) \((\d\d)/(\d\d)\)$", t or "")
    if not m:
        return None, None
    jour, mois = int(m.group(2)), int(m.group(3))
    annee = ref.year - (1 if mois > ref.month + 1 else 0) + (1 if mois < ref.month - 10 else 0)
    return m.group(1), date(annee, mois, jour)


def opt_rattraper(texte, d):
    return f"{texte} · prévue {JOURS[d.weekday()]} {d:%d/%m}"


def lire_opt_rattraper(val, ref):
    m = re.match(r"^(.*) · prévue \w+ (\d\d)/(\d\d)$", val)
    if not m:
        return val, None
    _, d = lire_titre(f"x ({m.group(2)}/{m.group(3)})", ref)
    return m.group(1), d


def traiter_reponses(forms, form_id, rids):
    """Lignes à ajouter au Suivi, textes des demandes cochées (à masquer), mots laissés [(quand, texte, id)]."""
    form = forms.forms().get(formId=form_id).execute()
    titres = {it["questionItem"]["question"]["questionId"]: it.get("title", "")
              for it in form.get("items", []) if "questionItem" in it}
    lignes, demandes, mots, jeton = [], [], [], None
    while True:
        r = forms.forms().responses().list(formId=form_id, **({"pageToken": jeton} if jeton else {})).execute()
        for rep in sorted(r.get("responses", []), key=lambda x: x.get("lastSubmittedTime", "")):
            if rep["responseId"] in rids:
                continue
            quand = datetime.fromisoformat(rep["lastSubmittedTime"].replace("Z", "+00:00")).astimezone(TZ)
            fait_le = quand.strftime("%d/%m/%Y")      # le jour seulement : ni l'heure, ni qui
            avant = len(lignes)
            for qid, a in rep.get("answers", {}).items():
                if titres.get(qid) == Q_MOT:
                    texte = " ".join(x.get("value", "") for x in a.get("textAnswers", {}).get("answers", [])).strip()
                    if texte:
                        mots.append((quand, texte[0].upper() + texte[1:], rep["responseId"]))
                    continue
                nom, d = lire_titre(titres.get(qid), quand.date())
                if not nom:
                    continue
                for val in (x.get("value", "") for x in a.get("textAnswers", {}).get("answers", [])):
                    if nom == RATTRAPER:
                        texte, d0 = lire_opt_rattraper(val, quand.date())
                        lignes.append([sfr(d0 or d), RATTRAPER, texte, fait_le, rep["responseId"]])
                    else:
                        lignes.append([sfr(d), nom, val, fait_le, rep["responseId"]])
                        if nom == DEMANDES:
                            demandes.append(val)
            if len(lignes) == avant:          # envoi sans rien coché : on le note pour ne pas le relire
                lignes.append(["", "", "", fait_le, rep["responseId"]])
        jeton = r.get("nextPageToken")
        if not jeton:
            return lignes, demandes, mots


def une_ligne(texte):
    """Une option de formulaire ne peut pas contenir de retour à la ligne : on joint les lignes par « · »."""
    lignes = [x.strip() for x in str(texte).splitlines() if x.strip()]
    return re.sub(r" {2,}", " ", " · ".join(lignes)).strip()


def synchroniser(forms, form_id, items, description):
    """items : [(titre, [options])], ou (titre, None) pour une question libre. Reconstruit si besoin."""
    items = [(t, None if o is None else [x for x in dict.fromkeys(une_ligne(v) for v in o) if x])
             for t, o in items]
    items = [(t, o) for t, o in items if o is None or o]
    form = forms.forms().get(formId=form_id).execute()
    actuels = []
    for it in form.get("items", []):
        q = it.get("questionItem", {}).get("question", {})
        actuels.append((it.get("title", ""), None if "textQuestion" in q else
                        [o.get("value") for o in q.get("choiceQuestion", {}).get("options", [])]))
    if actuels == items and form.get("info", {}).get("description", "") == description:
        return
    req = [{"deleteItem": {"location": {"index": 0}}} for _ in form.get("items", [])]
    req.append({"updateFormInfo": {"info": {"title": "Relève — Tâches faites", "description": description},
                                   "updateMask": "title,description"}})
    for i, (t, opts) in enumerate(items):
        if opts is None:
            item = {"title": t, "description": DESC_MOT, "questionItem": {"question": {
                "required": False, "textQuestion": {"paragraph": True}}}}
        else:
            item = {"title": t, "questionItem": {"question": {
                "required": False, "choiceQuestion": {"type": "CHECKBOX", "options": [{"value": o} for o in opts]}}}}
        req.append({"createItem": {"location": {"index": i}, "item": item}})
    forms.forms().batchUpdate(formId=form_id, body={"requests": req}).execute()
    try:
        forms.forms().setPublishSettings(formId=form_id, body={
            "publishSettings": {"publishState": {"isPublished": True, "isAcceptingResponses": True}},
            "updateMask": "publishState"}).execute()
    except Exception as err:
        print("Publication automatique du formulaire Tâches faites impossible :", err)


# ---------------------------------------------------------------- calculs
def est_fait(d, moment, texte, faits):
    return (d, moment, texte) in faits


def a_rattraper(fixes_du_jour, lignes, j, faits, faits_le, debut, actifs):
    """[(date prévue, tâche)] : tâches à jour fixe non cochées les jours où l'on a coché."""
    aujourd = {t for _, t in fixes_du_jour(lignes, j)}
    out, vus = [], set()
    for k in range(FENETRE, 0, -1):
        d = j - timedelta(days=k)
        if (debut and d < debut) or d not in actifs:
            continue
        for _, t in fixes_du_jour(lignes, d):
            if t in aujourd or t in vus:
                continue
            fait = any(f[0] == d and f[2] == t for f in faits) or any(x >= d for x in faits_le.get(t, []))
            if not fait:
                out.append((d, t))
                vus.add(t)
    return out
