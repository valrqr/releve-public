"""Relève — stock de médicaments, retours de pharmacie et alertes.

Chaque matin :
  1. lit les réponses du formulaire « Relève — Retour de pharmacie » remplies par l'auxiliaire
     (nombre de boîtes rapportées, nouvelles ordonnances) et met à jour le stock dans la Sheet ;
  2. remet le formulaire à jour avec la liste des médicaments de la Sheet ;
  3. envoie un mail aux personnes aidées (copie à l'aidant) quand un médicament passe sous le seuil de stock
     ou quand une ordonnance arrive à échéance, au plus une fois tous les 3 jours par médicament ;
  4. le vendredi, envoie à l'aidant un récapitulatif de tout le stock.

Variables d'environnement (secrets GitHub) :
  GMAIL_USER, GMAIL_APP_PASSWORD, GOOGLE_SA_JSON   (les mêmes que pour le planning)
  PHARMA_SHEET_ID   identifiant de la Google Sheet « Relève — Pharmacie »
  PHARMA_FORM_ID    identifiant du Google Form « Relève — Retour de pharmacie »
  PHARMA_TO         adresses des personnes aidées, séparées par des virgules
  NOTIFY_TO         facultatif : adresse de l'aidant (par défaut GMAIL_USER), en copie et pour le récap

Test sans rien envoyer ni écrire :  python3 pharmacie_alertes.py --dry-run
"""
import argparse
import json
import os
import smtplib
from datetime import date, datetime
from email.message import EmailMessage

ONGLET, JOURNAL = "Médicaments", "Journal"
PREMIERE_LIGNE = 6                 # première ligne de médicament dans la Sheet
RAPPEL_JOURS = 3                   # délai minimum entre deux alertes pour un même médicament
JOUR_RECAP = 4                     # vendredi (lundi = 0)
CHOIX_BOITES = ["0", "1", "2", "3", "4", "5"]

# colonnes de l'onglet Médicaments (0 = A)
A_QUI, B_MED, C_DOSE, D_PRISES, E_UNITES, F_STOCK, G_DATE_STOCK, H_DATE_ORDO = 0, 1, 2, 3, 4, 5, 6, 7
K_ESTIME, L_JOURS, M_RUPTURE, N_FIN, O_JOURS_FIN, P_STATUT, Q_ALERTE = 10, 11, 12, 13, 14, 15, 16
LETTRE = {F_STOCK: "F", G_DATE_STOCK: "G", H_DATE_ORDO: "H", Q_ALERTE: "Q"}

TITRE_GRILLE = "Combien de boîtes avez-vous rapportées ?"
TITRE_ORDO = "Une nouvelle ordonnance a-t-elle été faite aujourd'hui ?"


# ---------------------------------------------------------------- accès Google
def services():
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    info = json.loads(os.environ["GOOGLE_SA_JSON"])
    cred = service_account.Credentials.from_service_account_info(info, scopes=[
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/forms.body",
        "https://www.googleapis.com/auth/forms.responses.readonly"])
    return (build("sheets", "v4", credentials=cred, cache_discovery=False),
            build("forms", "v1", credentials=cred, cache_discovery=False))


def lire(sheets, sheet_id, plage):
    return sheets.spreadsheets().values().get(spreadsheetId=sheet_id, range=plage).execute().get("values", [])


# ---------------------------------------------------------------- lecture de la Sheet
def cellule(ligne, i):
    v = ligne[i] if i < len(ligne) else ""
    return v.strip() if isinstance(v, str) else str(v)


def nombre(texte):
    try:
        return float(texte.replace(",", ".").replace("\u202f", "").replace(" ", ""))
    except (ValueError, AttributeError):
        return None


def date_fr(texte):
    try:
        return datetime.strptime(texte, "%d/%m/%Y").date()
    except (ValueError, TypeError):
        return None


def medicaments(lignes):
    """Une entrée par médicament renseigné (lignes d'exemple ignorées)."""
    out = []
    for n, l in enumerate(lignes[PREMIERE_LIGNE - 1:], start=PREMIERE_LIGNE):
        med = cellule(l, B_MED)
        if not med or med.lower().startswith("exemple"):
            continue
        out.append({"ligne": n, "qui": cellule(l, A_QUI) or "?", "med": med, "dose": cellule(l, C_DOSE),
                    "prises": nombre(cellule(l, D_PRISES)), "unites": nombre(cellule(l, E_UNITES)),
                    "estime": nombre(cellule(l, K_ESTIME)), "jours": cellule(l, L_JOURS),
                    "rupture": cellule(l, M_RUPTURE), "fin": cellule(l, N_FIN), "statut": cellule(l, P_STATUT),
                    "derniere_alerte": date_fr(cellule(l, Q_ALERTE))})
    return out


def nom(m):
    return f"{m['med']} {m['dose']}".strip()


def libelle(m):
    """Libellé d'une ligne du formulaire, unique par médicament."""
    return f"{m['qui']} — {nom(m)}"


# ---------------------------------------------------------------- formulaire
def structure_formulaire(form):
    """questionId -> libellé, pour la grille (boîtes) et pour les cases (ordonnances)."""
    grille, ordo_qid, libelles_grille, libelles_ordo = {}, None, [], []
    for it in form.get("items", []):
        if "questionGroupItem" in it and it.get("title") == TITRE_GRILLE:
            for q in it["questionGroupItem"]["questions"]:
                grille[q["questionId"]] = q["rowQuestion"]["title"]
                libelles_grille.append(q["rowQuestion"]["title"])
        elif "questionItem" in it and it.get("title") == TITRE_ORDO:
            q = it["questionItem"]["question"]
            ordo_qid = q["questionId"]
            libelles_ordo = [o["value"] for o in q["choiceQuestion"]["options"]]
    return grille, ordo_qid, libelles_grille, libelles_ordo


def synchroniser_formulaire(forms, form_id, form, meds):
    """Recrée les questions si la liste des médicaments de la Sheet a changé."""
    voulu = [libelle(m) for m in meds]
    _, _, actuel_grille, actuel_ordo = structure_formulaire(form)
    if voulu == actuel_grille and voulu == actuel_ordo:
        return False
    req = [{"updateFormInfo": {"info": {"title": "Relève — Retour de pharmacie",
                                         "description": "À remplir au retour de la pharmacie, une fois par passage. "
                                                        "Laisser 0 pour les médicaments non achetés."},
                               "updateMask": "title,description"}}]
    req += [{"deleteItem": {"location": {"index": 0}}} for _ in form.get("items", [])]
    if voulu:
        req.append({"createItem": {"location": {"index": 0}, "item": {
            "title": TITRE_GRILLE,
            "questionGroupItem": {"questions": [{"rowQuestion": {"title": v}} for v in voulu],
                                  "grid": {"columns": {"type": "RADIO",
                                                       "options": [{"value": c} for c in CHOIX_BOITES]}}}}}})
        req.append({"createItem": {"location": {"index": 1}, "item": {
            "title": TITRE_ORDO, "description": "Cochez les médicaments concernés, sinon ne cochez rien.",
            "questionItem": {"question": {"required": False, "choiceQuestion": {
                "type": "CHECKBOX", "options": [{"value": v} for v in voulu]}}}}}})
    forms.forms().batchUpdate(formId=form_id, body={"requests": req}).execute()
    return True


def publier_formulaire(forms, form_id):
    """Les formulaires créés par API peuvent être « non publiés » : on tente de les publier."""
    try:
        forms.forms().setPublishSettings(formId=form_id, body={
            "publishSettings": {"publishState": {"isPublished": True, "isAcceptingResponses": True}},
            "updateMask": "publishState"}).execute()
    except Exception as err:  # droits insuffisants ou API ancienne : on publie à la main une fois
        print("Publication automatique impossible (à faire une fois dans Forms) :", err)


def retours(form, reponses, deja_traitees, meds):
    """Transforme les nouvelles réponses en mises à jour de stock et d'ordonnance."""
    grille, ordo_qid, _, _ = structure_formulaire(form)
    par_libelle = {libelle(m): m for m in meds}
    boites, ordos, journal = {}, set(), []
    for r in sorted(reponses, key=lambda r: r.get("lastSubmittedTime", "")):
        rid = r["responseId"]
        if rid in deja_traitees:
            continue
        envoye = r.get("lastSubmittedTime", "")[:16].replace("T", " ")
        rien = True
        for qid, ans in r.get("answers", {}).items():
            valeurs = [a.get("value", "") for a in ans.get("textAnswers", {}).get("answers", [])]
            if qid in grille:
                n = int(nombre(valeurs[0]) or 0) if valeurs else 0
                if n > 0:
                    lib = grille[qid]
                    boites[lib] = boites.get(lib, 0) + n
                    journal.append([rid, envoye, lib, n, "non"])
                    rien = False
            elif qid == ordo_qid:
                for lib in valeurs:
                    ordos.add(lib)
                    journal.append([rid, envoye, lib, 0, "oui"])
                    rien = False
        if rien:
            journal.append([rid, envoye, "", 0, "non"])
    maj, remarques = [], {}
    for lib in set(boites) | ordos:
        m = par_libelle.get(lib)
        if not m:
            remarques[lib] = "médicament plus présent dans la Sheet"
            continue
        if lib in boites:
            if not m["unites"]:
                remarques[lib] = "unités par boîte manquantes : renseigner la colonne E puis corriger le stock à la main"
            else:
                nouveau = round((m["estime"] or 0) + boites[lib] * m["unites"])
                m["nouveau_stock"] = nouveau
                maj.append((m["ligne"], F_STOCK, nouveau))
                maj.append((m["ligne"], G_DATE_STOCK, "AUJOURDHUI"))
                maj.append((m["ligne"], Q_ALERTE, ""))
        if lib in ordos:
            maj.append((m["ligne"], H_DATE_ORDO, "AUJOURDHUI"))
            maj.append((m["ligne"], Q_ALERTE, ""))
    for j in journal:
        m = par_libelle.get(j[2])
        j.append(m.get("nouveau_stock", "") if m and j[3] else "")
        j.append(remarques.get(j[2], ""))
    return maj, journal, boites, ordos, remarques, par_libelle


def ecrire_retours(sheets, sheet_id, maj, journal, aujourdhui):
    jour = aujourdhui.strftime("%d/%m/%Y")
    data = [{"range": f"'{ONGLET}'!{LETTRE[col]}{ligne}", "values": [[jour if v == "AUJOURDHUI" else v]]}
            for ligne, col, v in maj]
    if data:
        sheets.spreadsheets().values().batchUpdate(
            spreadsheetId=sheet_id, body={"valueInputOption": "USER_ENTERED", "data": data}).execute()
    if journal:
        lignes = [[jour, j[1], j[0], j[2], j[3], j[5], j[4], j[6]] for j in journal]
        sheets.spreadsheets().values().append(
            spreadsheetId=sheet_id, range=f"'{JOURNAL}'!A1", valueInputOption="USER_ENTERED",
            insertDataOption="INSERT_ROWS", body={"values": lignes}).execute()


def mail_retours(boites, ordos, remarques, par_libelle):
    l = ["Retour de pharmacie enregistré par l'auxiliaire.", ""]
    for lib, n in sorted(boites.items()):
        m = par_libelle.get(lib, {})
        if "nouveau_stock" in m:
            jours = int(m["nouveau_stock"] / m["prises"]) if m.get("prises") else "?"
            l.append(f"- {lib} : {n} boîte(s) ajoutée(s), stock {m['nouveau_stock']} unités, soit environ {jours} jours")
        else:
            l.append(f"- {lib} : {n} boîte(s), {remarques.get(lib, 'non mis à jour')}")
    for lib in sorted(ordos):
        l.append(f"- {lib} : nouvelle ordonnance enregistrée à la date du jour")
    return "Relève 💊 Retour de pharmacie enregistré", "\n".join(l)


# ---------------------------------------------------------------- alertes et récap
def a_alerter(m, aujourdhui):
    if "Pharmacie" not in m["statut"] and "Ordonnance" not in m["statut"]:
        return False
    return m["derniere_alerte"] is None or (aujourdhui - m["derniere_alerte"]).days >= RAPPEL_JOURS


def mail_alerte(items):
    lignes = ["Bonjour,", ""]
    for qui in sorted({m["qui"] for m in items}):
        pharma = [m for m in items if m["qui"] == qui and "Pharmacie" in m["statut"]]
        ordo = [m for m in items if m["qui"] == qui and "Ordonnance" in m["statut"]]
        lignes.append(f"Pour {qui} :")
        if pharma:
            lignes.append("  À acheter à la pharmacie :")
            lignes += [f"   - {nom(m)} : il reste environ {m['jours']} jours" for m in pharma]
        if ordo:
            lignes.append("  Ordonnance à renouveler (prendre rendez-vous chez le médecin) :")
            lignes += [f"   - {nom(m)} : ordonnance valable jusqu'au {m['fin']}" for m in ordo]
        lignes.append("")
    lignes += ["Merci de transmettre à l'auxiliaire.",
               "Au retour de la pharmacie, elle scanne le QR code « Pharmacie » et indique les boîtes rapportées.",
               "", "Relève"]
    n_ph = sum("Pharmacie" in m["statut"] for m in items)
    n_or = sum("Ordonnance" in m["statut"] for m in items)
    morceaux = ([f"{n_ph} médicament(s) à acheter"] if n_ph else []) + \
               ([f"{n_or} ordonnance(s) à renouveler"] if n_or else [])
    return "Relève 💊 " + " et ".join(morceaux), "\n".join(lignes)


def mail_recap(meds):
    l = ["Récapitulatif hebdomadaire du stock de médicaments.", ""]
    for qui in sorted({m["qui"] for m in meds}):
        l.append(f"{qui} :")
        for m in sorted((m for m in meds if m["qui"] == qui),
                        key=lambda m: int(m["jours"]) if m["jours"].isdigit() else 9999):
            l.append(f"  - {nom(m)} : {m['jours'] or '?'} jours de stock (rupture {m['rupture'] or '?'}), "
                     f"ordonnance jusqu'au {m['fin'] or '?'} — {m['statut'] or '?'}"
                     + ("" if m["unites"] else " — unités par boîte à renseigner"))
        l.append("")
    return "Relève 💊 Récap hebdomadaire pharmacie", "\n".join(l)


def envoyer(sujet, corps, a, cc=None):
    user, pwd = os.environ["GMAIL_USER"], os.environ["GMAIL_APP_PASSWORD"]
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = user, ", ".join(a), sujet
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg.set_content(corps)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
        s.login(user, pwd)
        s.send_message(msg)


def noter_alertes(sheets, sheet_id, items, aujourdhui):
    data = [{"range": f"'{ONGLET}'!Q{m['ligne']}", "values": [[aujourdhui.strftime("%d/%m/%Y")]]} for m in items]
    sheets.spreadsheets().values().batchUpdate(
        spreadsheetId=sheet_id, body={"valueInputOption": "USER_ENTERED", "data": data}).execute()


# ---------------------------------------------------------------- programme
def main(dry_run=False, recap=None, aujourdhui=None):
    aujourdhui = aujourdhui or date.today()
    sheets, forms = services()
    sheet_id, form_id = os.environ["PHARMA_SHEET_ID"], os.environ.get("PHARMA_FORM_ID")
    moi = [os.environ.get("NOTIFY_TO") or os.environ["GMAIL_USER"]]
    parents = [a.strip() for a in os.environ.get("PHARMA_TO", "").split(",") if a.strip()] or moi

    meds = medicaments(lire(sheets, sheet_id, f"'{ONGLET}'!A1:Q200"))

    # 1. retours de pharmacie
    if form_id:
        form = forms.forms().get(formId=form_id).execute()
        reponses = forms.forms().responses().list(formId=form_id).execute().get("responses", [])
        deja = {l[2] for l in lire(sheets, sheet_id, f"'{JOURNAL}'!A2:C5000") if len(l) > 2}
        maj, journal, boites, ordos, remarques, par_lib = retours(form, reponses, deja, meds)
        if journal:
            sujet, corps = mail_retours(boites, ordos, remarques, par_lib)
            print(sujet, "\n", corps, sep="")
            if not dry_run:
                ecrire_retours(sheets, sheet_id, maj, journal, aujourdhui)
                if boites or ordos:
                    envoyer(sujet, corps, moi)
        # 2. formulaire à jour avec la liste de la Sheet
        if not dry_run:
            if synchroniser_formulaire(forms, form_id, form, meds):
                print("Formulaire mis à jour avec la liste des médicaments.")
            publier_formulaire(forms, form_id)
        meds = medicaments(lire(sheets, sheet_id, f"'{ONGLET}'!A1:Q200"))  # stocks recalculés

    # 3. alertes
    items = [m for m in meds if a_alerter(m, aujourdhui)]
    if items:
        sujet, corps = mail_alerte(items)
        print(sujet, "\n", corps, sep="")
        if not dry_run:
            envoyer(sujet, corps, parents, cc=moi if moi != parents else None)
            noter_alertes(sheets, sheet_id, items, aujourdhui)
            from notif import notifier
            n_ph = sum("Pharmacie" in m["statut"] for m in items)
            n_or = sum("Ordonnance" in m["statut"] for m in items)
            morceaux = ([f"{n_ph} médicament{'s' if n_ph > 1 else ''} à racheter à la pharmacie"] if n_ph else []) + \
                       ([f"{n_or} ordonnance{'s' if n_or > 1 else ''} à renouveler chez le médecin"] if n_or else [])
            notifier("Pharmacie", " · ".join(morceaux) + ". Le détail est dans vos mails.", priorite="high", tags=["pill"])
    else:
        print("Aucune alerte aujourd'hui.")

    # 4. récap du vendredi, une seule fois par jour même si le workflow tourne deux fois
    #    (cron GitHub + horloge Apps Script) : la date du dernier envoi est notée en F3.
    jour = aujourdhui.strftime("%d/%m/%Y")
    deja_envoye = (lire(sheets, sheet_id, f"'{ONGLET}'!F3") or [[""]])[0][0] == jour
    if recap is None and deja_envoye:
        print("Récap déjà envoyé aujourd'hui.")
    elif (recap if recap is not None else aujourdhui.weekday() == JOUR_RECAP) and meds:
        sujet, corps = mail_recap(meds)
        print(sujet, "\n", corps, sep="")
        if not dry_run:
            envoyer(sujet, corps, moi)
            sheets.spreadsheets().values().update(
                spreadsheetId=sheet_id, range=f"'{ONGLET}'!E3:F3", valueInputOption="RAW",
                body={"values": [["Dernier récap envoyé le", jour]]}).execute()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true", help="lire sans rien envoyer ni écrire")
    p.add_argument("--recap", action="store_true", help="forcer le récap hebdomadaire")
    a = p.parse_args()
    main(dry_run=a.dry_run, recap=True if a.recap else None)
