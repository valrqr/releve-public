"""Relève — page « Aujourd'hui » (Google Doc lu par QR code, en attendant l'écran TRMNL).

Toutes les heures de 6h à 21h, réécrit le Google Doc « Relève — Aujourd'hui » :
  - les passages du jour (agenda Relève : auxiliaires, ménage, RDV ajoutés à la main) ;
  - les tâches du jour, par moment (matin, soir, dans la journée, au besoin), tirées de la Sheet
    « tâches récurentes » ;
  - la météo au domicile, avec une alerte linge si de la pluie est prévue ;
  - un rappel « passage à la pharmacie à prévoir » (sans nom de médicament) ;
  - les demandes ponctuelles envoyées par le formulaire « Relève — Ajouter une tâche ».

Variables d'environnement (secrets GitHub) :
  GOOGLE_SA_JSON, CALENDAR_ID, PHARMA_SHEET_ID   (déjà en place)
  TACHES_SHEET_ID   identifiant de la Sheet « tâches récurentes »
  RDV_SHEET_ID      facultatif : identifiant de la Sheet « rdv récurents » (seuls les RDV hebdomadaires sont repris)
  AUJOURDHUI_DOC_ID identifiant du Google Doc « Relève — Aujourd'hui »
  DEMANDES_FORM_ID  identifiant du Google Form « Relève — Ajouter une tâche »
  DEMANDES_SHEET_ID identifiant de la Sheet « Relève — Demandes »
  GMAIL_USER, GMAIL_APP_PASSWORD, NOTIFY_TO   pour la copie des demandes par mail
  METEO_LAT, METEO_LON   facultatif : coordonnées du domicile pour la météo
  NTFY_TOPIC        facultatif : notification « nouveau mot de la relève » (voir notif.py)
  RECETTES_SHEET_ID, MENUS_FORM_ID, COURSES_DOC_ID   module Menus (voir menus.py)
  SUIVI_FORM_ID     formulaire « Relève — Tâches faites » (voir suivi.py)

Test sans rien écrire :  python3 aujourdhui.py --dry-run [--date 2026-12-28]
"""
import argparse
import json
import os
import re
import smtplib
import urllib.request
from email.message import EmailMessage
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Paris")
LAT = float(os.environ.get("METEO_LAT") or 48.8566)   # coordonnées du domicile (par défaut : Paris)
LON = float(os.environ.get("METEO_LON") or 2.3522)
SEUIL_PLUIE = 50                           # probabilité de pluie (%) qui déclenche l'alerte linge
HEURES_LINGE = range(8, 20)                # heures où le linge sèche dehors

JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre"]
SAISONS = {"automne-hiver": {10, 11, 12, 1, 2, 3}, "printemps-été": {4, 5, 6, 7, 8, 9}}
MOMENTS = ["Matin", "Soir", "Dans la journée", "Au besoin"]


# ---------------------------------------------------------------- règles de récurrence
def numero_dans_mois(j):
    """1 pour le 1er lundi du mois, 2 pour le 2e, etc."""
    return (j.day - 1) // 7 + 1


def jours_cites(texte):
    return {i for i, n in enumerate(JOURS) if re.search(rf"\b{n}\b", texte)}


def ordinaux(texte):
    """« 1er et 3e mercredi » -> {1, 3}."""
    return {int(n) for n in re.findall(r"(\d)\s*(?:er|e|ème|eme)\b", texte)}


def aujourd_hui_concerne(recurrence, jour_fixe, note, j):
    """True si la tâche est à faire ce jour-là, None si la règle n'est pas comprise."""
    r, f, n = recurrence.lower().strip(), jour_fixe.lower().strip(), note.lower()
    for saison, mois in SAISONS.items():
        if saison in n and j.month not in mois:
            return False
    if r.startswith("quotidien") or "par jour" in r:
        return True
    if "demand" in r or "besoin" in r:
        return "besoin"
    jours = jours_cites(f)
    if r.startswith("hebdo") or "semaine" in r:
        return j.weekday() in jours if jours else None
    if "mois" in r or r.startswith("mensuel"):
        ords = ordinaux(f)
        if jours and ords:
            return j.weekday() in jours and numero_dans_mois(j) in ords
        return None
    return None


def moment(periode, recurrence):
    p = periode.lower()
    if "besoin" in recurrence or "demand" in recurrence:
        return ["Au besoin"]
    out = (["Matin"] if "matin" in p else []) + (["Soir"] if "soir" in p else [])
    return out or ["Dans la journée"]


def taches_du_jour(lignes, j):
    """lignes : [tâche, récurrence, jour fixe, période, note] -> {moment: [texte]}, [incomprises]."""
    par_moment, incomprises = {m: [] for m in MOMENTS}, []
    for l in lignes[1:]:
        l = (l + [""] * 5)[:5]
        tache, rec, fixe, periode, note = [str(x).strip() for x in l]
        if not tache:
            continue
        ok = aujourd_hui_concerne(rec, fixe, note, j)
        if ok is None:
            incomprises.append(tache)
            continue
        if not ok:
            continue
        texte = tache[0].upper() + tache[1:]
        if note and not any(s in note.lower() for s in SAISONS):
            texte += f" ({note})"
        for m in (["Au besoin"] if ok == "besoin" else moment(periode, rec)):
            par_moment[m].append(texte)
    return par_moment, incomprises


def fixes_du_jour(lignes, j):
    """[(moment, texte)] des tâches prévues ce jour-là à cause d'un jour fixe (ni quotidiennes, ni au besoin)."""
    out = []
    for l in lignes[1:]:
        l = (l + [""] * 5)[:5]
        tache, rec, fixe, periode, note = [str(x).strip() for x in l]
        r = rec.lower()
        if not tache or r.startswith("quotidien") or "par jour" in r:
            continue
        if aujourd_hui_concerne(rec, fixe, note, j) is not True:
            continue
        texte = tache[0].upper() + tache[1:]
        if note and not any(x in note.lower() for x in SAISONS):
            texte += f" ({note})"
        out += [(m, texte) for m in moment(periode, rec)]
    return out


# ---------------------------------------------------------------- sources
def services():
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    info = json.loads(os.environ["GOOGLE_SA_JSON"])
    cred = service_account.Credentials.from_service_account_info(info, scopes=[
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/calendar.events",
        "https://www.googleapis.com/auth/documents",
        "https://www.googleapis.com/auth/forms.body",
        "https://www.googleapis.com/auth/forms.responses.readonly"])
    b = lambda n, v: build(n, v, credentials=cred, cache_discovery=False)
    return b("sheets", "v4"), b("calendar", "v3"), b("docs", "v1"), b("forms", "v1")


# ---------------------------------------------------------------- demandes ponctuelles
Q_QUOI, Q_QUAND = "Qu'y a-t-il à faire ?", "Pour quand ?"
QUAND = ["Aujourd'hui", "Demain", "Cette semaine"]


def preparer_formulaire(forms, form_id):
    """Crée les deux questions si le formulaire est vide, tente de le publier, affiche le lien de réponse."""
    form = forms.forms().get(formId=form_id).execute()
    titres = [it.get("title") for it in form.get("items", [])]
    if titres != [Q_QUOI, Q_QUAND]:
        # formulaire neuf (souvent créé avec une question « Sans titre ») ou modifié : on le remet en ordre
        forms.forms().batchUpdate(formId=form_id, body={"requests": [
            {"deleteItem": {"location": {"index": 0}}} for _ in titres] + [
            {"updateFormInfo": {"info": {"title": "Relève — Ajouter une tâche",
                                         "description": "Appuyez sur le micro du clavier pour dicter."},
                                "updateMask": "title,description"}},
            {"createItem": {"location": {"index": 0}, "item": {"title": Q_QUOI, "questionItem": {
                "question": {"required": True, "textQuestion": {"paragraph": True}}}}}},
            {"createItem": {"location": {"index": 1}, "item": {"title": Q_QUAND, "questionItem": {
                "question": {"required": False, "choiceQuestion": {
                    "type": "RADIO", "options": [{"value": q} for q in QUAND]}}}}}}]}).execute()
        form = forms.forms().get(formId=form_id).execute()
    try:
        forms.forms().setPublishSettings(formId=form_id, body={
            "publishSettings": {"publishState": {"isPublished": True, "isAcceptingResponses": True}},
            "updateMask": "publishState"}).execute()
    except Exception as err:
        print("Publication automatique impossible (à faire une fois dans Forms) :", err)
    ids = {it["title"]: it["questionItem"]["question"]["questionId"] for it in form.get("items", [])
           if "questionItem" in it}
    print("Lien de réponse :", form.get("responderUri"))
    if Q_QUOI in ids:
        print(f"Raccourci Siri : envoyer en POST à "
              f"{form.get('responderUri', '').replace('viewform', 'formResponse')} "
              f"le champ entry.{int(ids[Q_QUOI], 16)} = texte dicté")
    return form, ids


def fenetre(quand, recue, heure=12):
    """Dates d'affichage d'une demande selon « Pour quand ? ». Après 20h, « Aujourd'hui » reste affiché le lendemain."""
    if quand == "Aujourd'hui" and heure >= 20:
        return recue, recue + timedelta(days=1)
    if quand == "Demain":
        return recue + timedelta(days=1), recue + timedelta(days=1)
    if quand == "Cette semaine":
        return recue, recue + timedelta(days=6 - recue.weekday())
    return recue, recue


def traiter_demandes(forms, sheets, form_id, sheet_id, ids):
    deja = {l[1] for l in sheets.spreadsheets().values().get(
        spreadsheetId=sheet_id, range="'Demandes'!A2:B5000").execute().get("values", []) if len(l) > 1}
    reponses = forms.forms().responses().list(formId=form_id).execute().get("responses", [])
    q2t = {v: k for k, v in ids.items()}
    nouvelles = []
    for r in sorted(reponses, key=lambda r: r.get("lastSubmittedTime", "")):
        if r["responseId"] in deja:
            continue
        rep = {q2t.get(q): " ".join(a.get("value", "") for a in v.get("textAnswers", {}).get("answers", []))
               for q, v in r.get("answers", {}).items()}
        texte = (rep.get(Q_QUOI) or "").strip()
        if not texte:
            continue
        recue = datetime.fromisoformat(r["lastSubmittedTime"].replace("Z", "+00:00")).astimezone(TZ)
        quand = rep.get(Q_QUAND) or "Aujourd'hui"
        du, au = fenetre(quand, recue.date(), recue.hour)
        # Une liste sur plusieurs lignes devient plusieurs demandes, une case chacune.
        # La première garde l'identifiant de la réponse (c'est lui qui évite de la traiter deux fois).
        morceaux = [re.sub(r"^[-•*·–\s]+", "", x).strip() for x in texte.splitlines()]
        morceaux = [m for m in morceaux if m] or [texte]
        for k, m in enumerate(morceaux):
            nouvelles.append([recue.strftime("%d/%m/%Y %H:%M"), r["responseId"] + ("" if k == 0 else f"-{k + 1}"),
                              m[0].upper() + m[1:], quand, du.strftime("%d/%m/%Y"), au.strftime("%d/%m/%Y"), False])
    if nouvelles:
        sheets.spreadsheets().values().append(
            spreadsheetId=sheet_id, range="'Demandes'!A1", valueInputOption="USER_ENTERED",
            insertDataOption="INSERT_ROWS", body={"values": nouvelles}).execute()
    return nouvelles


def demandes_du_jour(sheets, sheet_id, j, lignes=False, actifs=frozenset()):
    """Demandes à afficher. Une demande pas cochée le jour où elle était prévue reste affichée
    (7 jours au plus), mais seulement si quelqu'un a coché des tâches ce jour-là.

    lignes=True : renvoie [(numéro de ligne, texte affiché, texte brut)].
    """
    v = sheets.spreadsheets().values().get(spreadsheetId=sheet_id,
                                           range="'Demandes'!A2:G5000").execute().get("values", [])
    out = []
    for n, l in enumerate(v, start=2):
        l = l + [""] * 7
        du, au = l[4], l[5]
        try:
            du, au = datetime.strptime(du, "%d/%m/%Y").date(), datetime.strptime(au, "%d/%m/%Y").date()
        except ValueError:
            continue
        if str(l[3]).strip() == POUR_SUITE:          # les mots de la relève ont leur propre bandeau
            continue
        if str(l[6]).strip().upper() in ("TRUE", "VRAI") or not (du <= j <= au + timedelta(days=7)):
            continue
        if au < j and au not in actifs:
            continue
        if au < j:
            aff = l[2] + f" (prévue le {au.day}/{au.month})"
        else:
            aff = l[2] + (f" (cette semaine, depuis le {du.day}/{du.month})" if au > du and du < j
                          else " (cette semaine)" if au > du else "")
        out.append((n, aff, l[2]))
    return out if lignes else [a for _, a, _ in out]


POUR_SUITE = "Prochain passage"


def mots_de_la_releve(sheets, sheet_id, j, lignes=False):
    """Mots laissés par une auxiliaire pour la suivante, affichés jusqu'au lendemain soir s'ils ne sont pas cochés."""
    v = sheets.spreadsheets().values().get(spreadsheetId=sheet_id,
                                           range="'Demandes'!A2:G5000").execute().get("values", [])
    out = []
    for n, l in enumerate(v, start=2):
        l = l + [""] * 7
        if str(l[3]).strip() != POUR_SUITE or str(l[6]).strip().upper() in ("TRUE", "VRAI"):
            continue
        try:
            recu = datetime.strptime(l[0], "%d/%m/%Y %H:%M")
        except ValueError:
            continue
        if not (recu.date() <= j <= recu.date() + timedelta(days=1)):
            continue
        quand = "aujourd'hui" if recu.date() == j else "hier"
        out.append((n, f"{l[2]} (mot laissé {quand} à {recu:%Hh%M})", l[2]))
    return out if lignes else [a for _, a, _ in out]


def ajouter_mots(sheets, sheet_id, mots):
    lignes = [[q.strftime("%d/%m/%Y %H:%M"), rid + "-mot", t, POUR_SUITE, q.strftime("%d/%m/%Y"),
               (q + timedelta(days=1)).strftime("%d/%m/%Y"), False] for q, t, rid in mots]
    if lignes:
        sheets.spreadsheets().values().append(spreadsheetId=sheet_id, range="'Demandes'!A1",
                                              valueInputOption="USER_ENTERED", insertDataOption="INSERT_ROWS",
                                              body={"values": lignes}).execute()


def masquer_demandes(sheets, sheet_id, j, textes):
    """Coche « Masquer » pour les demandes et les mots cochés comme faits dans le formulaire."""
    data = []
    for n, aff, brut in demandes_du_jour(sheets, sheet_id, j, lignes=True,
                                         actifs=frozenset({j - timedelta(days=k) for k in range(8)})) + \
            mots_de_la_releve(sheets, sheet_id, j, lignes=True):
        from suivi import une_ligne
        aff, brut = une_ligne(aff), une_ligne(brut)
        if aff in textes or brut in textes or any(t.startswith(brut + " (") for t in textes):
            data.append({"range": f"'Demandes'!G{n}", "values": [[True]]})
    if data:
        sheets.spreadsheets().values().batchUpdate(spreadsheetId=sheet_id, body={
            "valueInputOption": "USER_ENTERED", "data": data}).execute()
    return len(data)


def envoyer_copie(nouvelles):
    user, pwd = os.environ.get("GMAIL_USER"), os.environ.get("GMAIL_APP_PASSWORD")
    if not (user and pwd):
        return
    msg = EmailMessage()
    msg["From"], msg["To"] = user, os.environ.get("NOTIFY_TO") or user
    msg["Subject"] = "Relève ✍️ Nouvelle demande : " + nouvelles[0][2][:60]
    msg.set_content("\n".join(f"- {n[2]} ({n[3].lower()}, reçue le {n[0]})" for n in nouvelles)
                    + "\n\nElle apparaît sur la page « Aujourd'hui ». Pour la retirer : cocher « Masquer » "
                      "dans la Sheet Relève — Demandes.")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
        s.login(user, pwd)
        s.send_message(msg)


def passages(cal, cal_id, j):
    debut = datetime.combine(j, datetime.min.time(), TZ)
    r = cal.events().list(calendarId=cal_id, timeMin=debut.isoformat(),
                          timeMax=(debut + timedelta(days=1)).isoformat(),
                          singleEvents=True, orderBy="startTime").execute()
    out = []
    for e in r.get("items", []):
        s, f = e["start"].get("dateTime"), e["end"].get("dateTime")
        heure = (f"{s[11:16]}–{f[11:16]}".replace(":", "h") if s else "Toute la journée")
        out.append(f"{heure} · {e.get('summary', '')}")
    return out


def rdv_hebdo(sheets, sheet_id, j):
    """RDV marqués « oui » pour ce jour de la semaine, sans fréquence mensuelle ou annuelle."""
    v = sheets.spreadsheets().values().get(spreadsheetId=sheet_id, range="A:I").execute().get("values", [])
    if not v:
        return []
    entete = [str(c).strip().lower() for c in v[0]]
    col = entete.index(JOURS[j.weekday()]) if JOURS[j.weekday()] in entete else None
    out = []
    for l in v[1:]:
        l = l + [""] * 10
        freq = " ".join(str(c) for c in l[len(entete):] + l[1:] if "par" in str(c)).lower()
        if col is not None and str(l[col]).strip().lower() == "oui" and "mois" not in freq and "an" not in freq:
            out.append(f"RDV · {str(l[0]).strip().capitalize()}")
    return out


def pharmacie_a_prevoir(sheets, sheet_id):
    v = sheets.spreadsheets().values().get(spreadsheetId=sheet_id,
                                           range="'Médicaments'!B6:P200").execute().get("values", [])
    return any(len(l) > 14 and l[0] and not l[0].lower().startswith("exemple") and "Pharmacie" in l[14]
               for l in v)


def meteo(j):
    url = (f"https://api.open-meteo.com/v1/forecast?latitude={LAT}&longitude={LON}"
           "&hourly=precipitation_probability,precipitation&daily=temperature_2m_min,temperature_2m_max"
           f"&timezone=Europe%2FParis&start_date={j}&end_date={j}")
    with urllib.request.urlopen(url, timeout=20) as r:
        d = json.load(r)
    heures = [(int(t[11:13]), p or 0, q or 0) for t, p, q in
              zip(d["hourly"]["time"], d["hourly"]["precipitation_probability"], d["hourly"]["precipitation"])]
    pluie = [h for h, p, q in heures if h in HEURES_LINGE and (p >= SEUIL_PLUIE or q >= 0.5)]
    tmin, tmax = d["daily"]["temperature_2m_min"][0], d["daily"]["temperature_2m_max"][0]
    return pluie, round(tmin), round(tmax)


# ---------------------------------------------------------------- page
def contenu(j, maintenant, pas, taches, pluie_info, pharma, demandes=(), menu=((), ()),
            faits=frozenset(), rattraper=(), lien_suivi="", mots=(), demain=None):
    """Liste de (style, texte[, lien]). Styles : TITLE, SUB, BANNER, HEADING_2, ITEM, DONE, NORMAL, LINK."""
    b = [("TITLE", f"Aujourd'hui, {JOURS[j.weekday()]} {j.day} {MOIS[j.month - 1]}"),
         ("SUB", f"Mis à jour à {maintenant:%Hh%M}")]
    b += [("BANNER", f"📝 Mot de la relève : {m}") for m in mots]
    if lien_suivi:
        b.append(("LINK", "Laisser un mot à la suivante, ou cocher ce qui est fait (facultatif)", lien_suivi))
        b.append(("SUB", "Si le lien ne s'ouvre pas : QR code « Un mot, une coche » dans la cuisine. "
                          "Sans nom et sans suivi de qui fait quoi : seulement ce qui reste à faire."))
    if pluie_info:
        pluie, tmin, tmax = pluie_info
        if pluie:
            b.append(("BANNER", f"☔ Pluie prévue vers {pluie[0]}h : ne pas étendre le linge dehors, "
                                f"ou le rentrer avant. ({tmin}° à {tmax}°)"))
        else:
            b.append(("NORMAL", f"☀️ Pas de pluie prévue en journée : le linge peut sécher dehors. ({tmin}° à {tmax}°)"))
    if pharma:
        b.append(("BANNER", "💊 Passage à la pharmacie à prévoir : voir avec la famille. "
                            "Au retour, scanner le QR code « Pharmacie »."))
    bandeaux_menu, section_menu = menu
    b += list(bandeaux_menu)
    if demandes:
        b.append(("HEADING_2", "Demandes du jour"))
        b += [("ITEM", d) for d in demandes]
    if rattraper:
        b.append(("HEADING_2", "Encore à faire"))
        b += [("ITEM", f"{t} (prévue {JOURS[d.weekday()]})") for d, t in rattraper]
    b.append(("HEADING_2", "Passages"))
    b += [("PASSAGE", p) for p in pas] or [("NORMAL", "Aucun passage prévu dans l'agenda.")]
    if demain is not None:
        b.append(("HEADING_2", "Passages de demain"))
        b += [("PASSAGE", p) for p in demain] or [("NORMAL", "Aucun passage prévu demain dans l'agenda.")]
    b += list(section_menu)
    for m in MOMENTS:
        if taches.get(m):
            b.append(("HEADING_2", m))
            b += [("DONE" if (j, m, t) in faits else "ITEM", t) for t in taches[m]]
    b.append(("SUB", "Relève · page mise à jour toutes les heures de 6h à 21h"))
    return b


def ecrire_doc(docs, doc_id, blocs):
    doc = docs.documents().get(documentId=doc_id).execute()
    fin = doc["body"]["content"][-1]["endIndex"]
    req = []
    if fin > 2:
        req.append({"deleteContentRange": {"range": {"startIndex": 1, "endIndex": fin - 1}}})
    texte, styles, i = "", [], 1
    liens = []
    for style, t, *lien in blocs:
        ligne = {"ITEM": "☐  ", "DONE": "☑  ", "PASSAGE": "•  "}.get(style, "") + t + "\n"
        styles.append((style, i, i + len(ligne.encode("utf-16-le")) // 2))
        if lien:
            liens.append((i, styles[-1][2] - 1, lien[0]))
        texte += ligne
        i = styles[-1][2]
    req.append({"insertText": {"location": {"index": 1}, "text": texte}})
    nommes = {"TITLE": "TITLE", "HEADING_2": "HEADING_2"}
    for style, a, z in styles:
        req.append({"updateParagraphStyle": {"range": {"startIndex": a, "endIndex": z},
                    "paragraphStyle": {"namedStyleType": nommes.get(style, "NORMAL_TEXT"),
                                       "spaceBelow": {"magnitude": 6, "unit": "PT"}},
                    "fields": "namedStyleType,spaceBelow"}})
        taille = {"TITLE": 24, "HEADING_2": 16, "SUB": 10}.get(style, 14)
        ts = {"fontSize": {"magnitude": taille, "unit": "PT"}, "bold": style in ("BANNER", "HEADING_2")}
        champs = "fontSize,bold"
        if style in ("SUB", "DONE"):
            ts["foregroundColor"] = {"color": {"rgbColor": {"red": .45, "green": .45, "blue": .45}}}
            champs += ",foregroundColor"
        if style == "DONE":
            ts["strikethrough"] = True
            champs += ",strikethrough"
        req.append({"updateTextStyle": {"range": {"startIndex": a, "endIndex": z - 1}, "textStyle": ts,
                                        "fields": champs}})
        if style == "BANNER":
            req.append({"updateParagraphStyle": {"range": {"startIndex": a, "endIndex": z},
                        "paragraphStyle": {"shading": {"backgroundColor": {"color": {"rgbColor":
                                           {"red": 1, "green": .95, "blue": .8}}}}},
                        "fields": "shading"}})
    for a, z, url in liens:
        req.append({"updateTextStyle": {"range": {"startIndex": a, "endIndex": z},
                    "textStyle": {"link": {"url": url}, "bold": True, "underline": True},
                    "fields": "link,bold,underline"}})
    docs.documents().batchUpdate(documentId=doc_id, body={"requests": req}).execute()


PANNES = []


def panne(message, err):
    """Une partie de la page a échoué : on continue, mais le workflow finira en échec (alerte Healthchecks)."""
    print(message, err)
    PANNES.append(f"{message} {err}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--date", help="AAAA-MM-JJ, pour tester un autre jour")
    a = p.parse_args()
    maintenant = datetime.now(TZ)
    j = date.fromisoformat(a.date) if a.date else maintenant.date()

    sheets, cal, docs, forms = services()
    demandes = []
    if os.environ.get("DEMANDES_SHEET_ID") and os.environ.get("GMAIL_APP_PASSWORD"):
        try:                                   # créneau du Drive, lu dans le mail de confirmation transféré
            import drive
            for l in drive.executer(sheets, os.environ["DEMANDES_SHEET_ID"], dry=a.dry_run):
                print(l)
        except Exception as err:
            panne("Mails du Drive illisibles :", err)
    if os.environ.get("DEMANDES_FORM_ID") and os.environ.get("DEMANDES_SHEET_ID"):
        try:
            _, ids = preparer_formulaire(forms, os.environ["DEMANDES_FORM_ID"])
            if not a.dry_run:
                nouvelles = traiter_demandes(forms, sheets, os.environ["DEMANDES_FORM_ID"],
                                             os.environ["DEMANDES_SHEET_ID"], ids)
                if nouvelles:
                    print(len(nouvelles), "nouvelle(s) demande(s)")
                    envoyer_copie(nouvelles)
            demandes = demandes_du_jour(sheets, os.environ["DEMANDES_SHEET_ID"], j)
        except Exception as err:
            panne("Demandes indisponibles :", err)
    lignes = sheets.spreadsheets().values().get(spreadsheetId=os.environ["TACHES_SHEET_ID"],
                                                range="A:E").execute().get("values", [])
    taches, incomprises = taches_du_jour(lignes, j)
    faits, rattraper, lien_suivi, mots = set(), [], "", []
    if os.environ.get("SUIVI_FORM_ID") and os.environ.get("DEMANDES_SHEET_ID"):
        try:
            import suivi
            fid, dsid = os.environ["SUIVI_FORM_ID"], os.environ["DEMANDES_SHEET_ID"]
            if not a.dry_run:
                suivi.assurer_onglet(sheets, dsid, j)
            faits, faits_le, rids, debut, actifs = suivi.lire_suivi(sheets, dsid)
            nouvelles, dem_faites, nouveaux_mots = suivi.traiter_reponses(forms, fid, rids)
            if nouvelles and not a.dry_run:
                ajouter_mots(sheets, dsid, nouveaux_mots)
                if nouveaux_mots:
                    from notif import notifier
                    doc = os.environ.get("AUJOURDHUI_DOC_ID")
                    n = len(nouveaux_mots)
                    notifier("Relève", "Un nouveau mot de la relève sur la page du jour." if n == 1
                             else f"{n} nouveaux mots de la relève sur la page du jour.",
                             tags=["memo"], lien=f"https://docs.google.com/document/d/{doc}/view" if doc else None)
                sheets.spreadsheets().values().append(
                    spreadsheetId=dsid, range=f"'{suivi.ONGLET}'!A1", valueInputOption="USER_ENTERED",
                    insertDataOption="INSERT_ROWS", body={"values": nouvelles}).execute()
                n = masquer_demandes(sheets, dsid, j, dem_faites)
                print(len(nouvelles), "ligne(s) de suivi,", n, "demande(s) faite(s)")
                faits, faits_le, rids, debut, actifs = suivi.lire_suivi(sheets, dsid)
            demandes = demandes_du_jour(sheets, dsid, j, actifs=actifs)
            mots = mots_de_la_releve(sheets, dsid, j)
            rattraper = suivi.a_rattraper(fixes_du_jour, lignes, j, faits, faits_le, debut or j, actifs)
            items = [(suivi.titre_q(m, j), [t for t in taches[m] if (j, m, t) not in faits])
                     for m in MOMENTS if taches.get(m)]
            if rattraper:
                items.insert(0, (suivi.titre_q(suivi.RATTRAPER, j), [suivi.opt_rattraper(t, d) for d, t in rattraper]))
            if demandes or mots:
                items.insert(0, (suivi.titre_q(suivi.DEMANDES, j), list(dict.fromkeys(mots + demandes))))
            items = [(suivi.Q_MOT, None)] + [(t, o) for t, o in items if o]
            desc = ("Tout est facultatif. Laissez un mot à l'auxiliaire suivante, et cochez ce qui est fait si vous "
                    "aimez cocher, puis Envoyer, autant de fois que vous voulez. La page « Les tâches du jour » se met "
                    "à jour dans l'heure.\n\nPas de nom, pas de suivi de qui fait quoi : Relève garde seulement ce qui "
                    "reste à faire, pas l'heure ni la personne. Ce n'est pas un outil de contrôle."
                    + ("" if len(items) > 1 else "\n\nTout est fait pour aujourd'hui, merci !"))
            if not a.dry_run:
                suivi.synchroniser(forms, fid, items, desc)
            lien_suivi = f"https://docs.google.com/forms/d/{fid}/viewform"
        except Exception as err:
            panne("Suivi des tâches indisponible :", err)
    pas = passages(cal, os.environ["CALENDAR_ID"], j)
    if os.environ.get("RDV_SHEET_ID"):
        try:
            pas += rdv_hebdo(sheets, os.environ["RDV_SHEET_ID"], j)
        except Exception as err:
            panne("Sheet RDV illisible :", err)
    try:
        pluie_info = meteo(j)
    except Exception as err:
        print("Météo indisponible :", err)
        pluie_info = None
    try:
        pharma = pharmacie_a_prevoir(sheets, os.environ["PHARMA_SHEET_ID"]) if os.environ.get("PHARMA_SHEET_ID") else False
    except Exception as err:
        panne("Sheet pharmacie illisible :", err)
        pharma = False

    menu = ((), ())
    if os.environ.get("RECETTES_SHEET_ID"):
        try:
            import menus
            menu = menus.executer(sheets, cal, docs, forms, j, maintenant, ecrire_doc, dry=a.dry_run)
        except Exception as err:
            panne("Module Menus indisponible :", err)

    try:                                       # couleur Tempo EDF : bandeau, et notification la veille d'un jour rouge
        import tempo
        menu = (tuple(tempo.executer(sheets, os.environ.get("DEMANDES_SHEET_ID"), j, maintenant,
                                     dry=a.dry_run)) + tuple(menu[0]), menu[1])
    except Exception as err:                   # source externe : une panne n'affecte pas le reste de la page
        print("Couleur Tempo indisponible :", err)

    demain = None
    if maintenant.hour >= 17:
        try:
            lendemain = j + timedelta(days=1)
            demain = passages(cal, os.environ["CALENDAR_ID"], lendemain)
            if os.environ.get("RDV_SHEET_ID"):
                demain += rdv_hebdo(sheets, os.environ["RDV_SHEET_ID"], lendemain)
        except Exception as err:
            panne("Passages de demain indisponibles :", err)

    blocs = contenu(j, maintenant, pas, taches, pluie_info, pharma, demandes, menu, faits, rattraper, lien_suivi, mots,
                    demain)
    for s, t, *_ in blocs:
        print(f"[{s}] {t}")
    if incomprises:
        print("Règles non comprises (tâches ignorées) :", ", ".join(incomprises))
    if not a.dry_run:
        ecrire_doc(docs, os.environ["AUJOURDHUI_DOC_ID"], blocs)
    if PANNES:
        # La page est quand même écrite ; l'échec sert seulement à déclencher l'alerte.
        print(f"\n{len(PANNES)} partie(s) en panne :", *PANNES, sep="\n - ")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
