"""Relève — import automatique du planning des auxiliaires (PDF du service d'aide à domicile) dans Google Agenda.

Le découpage du PDF (lire_creneaux) suit la mise en page d'un service précis : « Planning Interventions »,
mois et année, puis une ligne par jour (« S52 L. 22 08:00-09:00 NOM, Prénom »). Adaptez TIME_RE, DAY_RE et
lire_creneaux à votre propre PDF ; testez avec --pdf votre-planning.pdf --dry-run.

Chaque passage :
  1. cherche dans Gmail (IMAP) les mails envoyés à PLANNING_TO avec un PDF, pas encore traités ;
  2. convertit le PDF en créneaux (+ ménages du mercredi) ;
  3. remplace les créneaux du mois créés par Relève dans l'agenda partagé ;
  4. marque le mail comme traité (libellé Gmail « releve-traite ») ;
  5. envoie un mail de contrôle (ou d'alerte).

Variables d'environnement (secrets GitHub) :
  GMAIL_USER          adresse Gmail qui reçoit la redirection
  GMAIL_APP_PASSWORD  mot de passe d'application Gmail
  GOOGLE_SA_JSON      contenu JSON de la clé du compte de service Google
  CALENDAR_ID         identifiant de l'agenda « Relève — Interventions »
  NOTIFY_TO           destinataire du mail de contrôle (par défaut GMAIL_USER)
  PLANNING_TO         adresse à laquelle le service envoie le planning (redirigée vers GMAIL_USER)

Test local sans réseau :  python3 releve_planning.py --pdf planning.pdf --dry-run
"""
import argparse
import email
import imaplib
import json
import os
import re
import smtplib
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta
from email.message import EmailMessage

# ---------------------------------------------------------------- réglages
FIN_SOIR_PAR_DEFAUT = "20:30"      # le PDF tronque l'heure de fin du soir (« 19:30-20: »)
MENAGE = ("08:45", "11:30")        # ménage du mercredi quand le PDF n'a aucun bloc le matin
TZ = "Europe/Paris"
SOURCE = "releve-planning"             # étiquette posée sur chaque événement créé
LABEL_TRAITE = "releve-traite"     # libellé Gmail posé sur les mails traités
LABEL_ERREUR = "releve-erreur"     # posé en cas d'échec : retirer ce libellé pour relancer

# Noms que le PDF tronque toujours (créneau du soir) : nom tel qu'il apparaît -> nom complet.
NOMS_CONNUS = {}   # exemple : {"DUPONT": "DUPONT, Marie"}

MOIS = {"janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
        "juillet": 7, "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
        "décembre": 12, "decembre": 12}
TIME_RE = re.compile(r"(\d{2}:\d{2})\s*-\s*(\d{2}:\d{2}|\d{2}:?|\d)?")
DAY_RE = re.compile(r"^S\d{1,2}\s+[LMJVSD]\.\s+(\d{2})")


# ---------------------------------------------------------------- PDF -> créneaux
def pdf_vers_texte(chemin):
    return subprocess.run(["pdftotext", "-layout", chemin, "-"],
                          capture_output=True, text=True, check=True).stdout


def lire_creneaux(texte):
    """Retourne (annee, mois, [(jour, debut, fin, nom)])."""
    m = re.search(r"Planning Interventions.*?\n\s*(\w+)\s+(\d{4})", texte, re.S)
    if not m or m.group(1).lower() not in MOIS:
        raise ValueError("Mois du planning introuvable dans le PDF")
    mois, annee = MOIS[m.group(1).lower()], int(m.group(2))
    lignes = texte.splitlines()
    creneaux = []
    for i, ligne in enumerate(lignes):
        d = DAY_RE.match(ligne.strip())
        if not d:
            continue
        jour = date(annee, mois, int(d.group(1)))
        noms = lignes[i + 1] if i + 1 < len(lignes) else ""
        for t in TIME_RE.finditer(ligne):
            debut, fin = t.group(1), t.group(2) or ""
            if not re.fullmatch(r"\d{2}:\d{2}", fin):
                fin = FIN_SOIR_PAR_DEFAUT
            nom = noms[t.start():t.start() + 40].split("  ")[0].strip()
            creneaux.append((jour, debut, fin, nom))
    return annee, mois, completer_noms(creneaux)


def completer_noms(creneaux):
    """Le PDF tronque les noms du soir (« DUPONT, Ma ») : on complète avec les noms complets vus ailleurs."""
    complets = {n for *_, n in creneaux if re.fullmatch(r"[A-ZÉÈ' -]+, [\wÉéèëï' -]{3,}", n)}
    complets |= set(NOMS_CONNUS.values())
    out = []
    for j, a, b, n in creneaux:
        cands = [c for c in complets if c.startswith(n.rstrip(", "))] if n else []
        n = NOMS_CONNUS.get(n.rstrip(", "), n)
        out.append((j, a, b, n if n in complets else (cands[0] if len(cands) == 1 else n)))
    return out


def prenom(nom):
    """« DUPONT, Marie » -> « Marie » ; nom tronqué -> tel quel."""
    return nom.split(",", 1)[1].strip() if "," in nom and nom.split(",", 1)[1].strip() else nom.strip(", ")


def libelles(creneaux):
    """Prénom seul, ou prénom + initiale du nom quand deux auxiliaires ont le même prénom."""
    noms = {n for *_, n in creneaux}
    par_prenom = {}
    for n in noms:
        par_prenom.setdefault(prenom(n), set()).add(n)
    return {n: (f"{prenom(n)} {n[0]}." if len(par_prenom[prenom(n)]) > 1 and "," in n else prenom(n))
            for n in noms}


def est_menage(jour, debut):
    """Le mercredi matin, le bloc du PDF correspond au ménage."""
    return jour.weekday() == 2 and debut < "12:00"


def evenements(annee, mois, creneaux):
    """Règle du mercredi matin :
    - un bloc dans le PDF  -> « Ménage — prénom », avec les horaires du PDF ;
    - aucun bloc           -> « Ménage », de 8h45 à 11h30.
    """
    def dt(j, h):
        return datetime.combine(j, datetime.strptime(h, "%H:%M").time()).isoformat()

    cle = f"{annee}-{mois:02d}"
    lib = libelles(creneaux)
    ev, mercredis_couverts = [], set()
    for j, a, b, n in creneaux:
        menage = est_menage(j, a)
        if menage:
            mercredis_couverts.add(j)
        titre = "Ménage" if menage else "Auxiliaire"
        ev.append({"summary": f"{titre} — {lib[n] or 'à confirmer'}",
                   "description": f"Intervenant(e) : {n}\nSource : planning du service (import Relève)",
                   "start": {"dateTime": dt(j, a), "timeZone": TZ},
                   "end": {"dateTime": dt(j, b), "timeZone": TZ},
                   "extendedProperties": {"private": {"source": SOURCE, "mois": cle,
                                                      "type": "menage" if menage else "auxiliaire"}}})
    j = date(annee, mois, 1)
    while j.month == mois:
        if j.weekday() == 2 and j not in mercredis_couverts:
            ev.append({"summary": "Ménage",
                       "start": {"dateTime": dt(j, MENAGE[0]), "timeZone": TZ},
                       "end": {"dateTime": dt(j, MENAGE[1]), "timeZone": TZ},
                       "extendedProperties": {"private": {"source": SOURCE, "mois": cle, "type": "menage"}}})
        j += timedelta(days=1)
    return sorted(ev, key=lambda e: e["start"]["dateTime"])


# ---------------------------------------------------------------- Gmail (IMAP)
def dossier_tous_messages(imap):
    """Trouve « Tous les messages » quelle que soit la langue de Gmail (attribut \\All)."""
    _, lignes = imap.list()
    for l in lignes:
        l = l.decode()
        if "\\All" in l:
            return l.rsplit(' "/" ', 1)[1]
    raise RuntimeError("Dossier « Tous les messages » introuvable")


def mails_a_traiter(imap, adresse):
    imap.select(dossier_tous_messages(imap))
    requete = f'to:{adresse} has:attachment filename:pdf -label:{LABEL_TRAITE} -label:{LABEL_ERREUR}'
    _, data = imap.uid("SEARCH", "X-GM-RAW", f'"{requete}"')
    return data[0].split() if data and data[0] else []


def pdfs_du_mail(imap, uid):
    _, data = imap.uid("FETCH", uid, "(RFC822)")
    msg = email.message_from_bytes(data[0][1])
    sujet = str(email.header.make_header(email.header.decode_header(msg.get("Subject", ""))))
    pdfs = [p.get_payload(decode=True) for p in msg.walk()
            if p.get_content_type() == "application/pdf"
            or (p.get_filename() or "").lower().endswith(".pdf")]
    return sujet, pdfs


def marquer(imap, uid, libelle):
    imap.uid("STORE", uid, "+X-GM-LABELS", libelle)


# ---------------------------------------------------------------- Google Agenda
def service_agenda():
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    info = json.loads(os.environ["GOOGLE_SA_JSON"])
    cred = service_account.Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/calendar.events"])
    return build("calendar", "v3", credentials=cred, cache_discovery=False)


def remplacer_mois(svc, cal_id, annee, mois, evs):
    cle = f"{annee}-{mois:02d}"
    anciens, token = [], None
    while True:
        r = svc.events().list(calendarId=cal_id, privateExtendedProperty=[f"source={SOURCE}", f"mois={cle}"],
                              singleEvents=True, maxResults=250, pageToken=token).execute()
        anciens += r.get("items", [])
        token = r.get("nextPageToken")
        if not token:
            break
    for e in anciens:
        svc.events().delete(calendarId=cal_id, eventId=e["id"]).execute()
    for e in evs:
        svc.events().insert(calendarId=cal_id, body=e).execute()
    return len(anciens)


# ---------------------------------------------------------------- mail de contrôle
def envoyer(sujet, corps):
    user, pwd = os.environ["GMAIL_USER"], os.environ["GMAIL_APP_PASSWORD"]
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = user, (os.environ.get("NOTIFY_TO") or user), sujet
    msg.set_content(corps)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
        s.login(user, pwd)
        s.send_message(msg)


def resume(annee, mois, creneaux, n_supprimes=None):
    noms_incomplets = sorted({n for *_, n in creneaux if "," not in n})
    n_men = sum(1 for j, a, *_ in creneaux if est_menage(j, a))
    l = [f"Planning {mois:02d}/{annee} importé : {len(creneaux) - n_men} créneaux auxiliaires, "
         f"ménages du mercredi ({n_men} indiqués dans le PDF, les autres à 8h45-11h30)."]
    if n_supprimes is not None:
        l.append(f"{n_supprimes} anciens événements Relève remplacés pour ce mois.")
    if noms_incomplets:
        l.append("Prénoms à compléter : " + ", ".join(noms_incomplets))
    l.append(f"Fin du créneau du soir fixée à {FIN_SOIR_PAR_DEFAUT} (tronquée dans le PDF).")
    return "\n".join(l)


# ---------------------------------------------------------------- traitement
def traiter_pdf(octets_ou_chemin, svc=None, cal_id=None):
    if isinstance(octets_ou_chemin, bytes):
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(octets_ou_chemin)
            chemin = f.name
    else:
        chemin = octets_ou_chemin
    annee, mois, creneaux = lire_creneaux(pdf_vers_texte(chemin))
    if not creneaux:
        raise ValueError("Aucun créneau trouvé : la mise en page du PDF a peut-être changé")
    evs = evenements(annee, mois, creneaux)
    n_sup = remplacer_mois(svc, cal_id, annee, mois, evs) if svc else None
    return annee, mois, creneaux, evs, n_sup


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--pdf", help="traiter un PDF local au lieu de la boîte mail")
    p.add_argument("--dry-run", action="store_true", help="ne rien écrire dans l'agenda ni envoyer")
    a = p.parse_args()

    if a.pdf:
        svc = None if a.dry_run else service_agenda()
        annee, mois, cr, evs, n_sup = traiter_pdf(a.pdf, svc, os.environ.get("CALENDAR_ID"))
        for e in evs:
            print(e["start"]["dateTime"], "→", e["end"]["dateTime"][11:16], e["summary"])
        print(resume(annee, mois, cr, n_sup))
        return

    adresse = os.environ.get("PLANNING_TO") or os.environ["GMAIL_USER"]
    imap = imaplib.IMAP4_SSL("imap.gmail.com")
    imap.login(os.environ["GMAIL_USER"], os.environ["GMAIL_APP_PASSWORD"])
    uids = mails_a_traiter(imap, adresse)
    if not uids:
        print("Aucun nouveau planning.")
        return
    svc = None if a.dry_run else service_agenda()
    erreurs = 0
    for uid in uids:
        sujet, pdfs = pdfs_du_mail(imap, uid)
        for pdf in pdfs:
            try:
                annee, mois, cr, _, n_sup = traiter_pdf(pdf, svc, os.environ.get("CALENDAR_ID"))
                texte = resume(annee, mois, cr, n_sup)
                print(texte)
                if not a.dry_run:
                    envoyer(f"Relève ✅ Planning {mois:02d}/{annee} importé", texte)
            except Exception as err:  # une seule alerte, puis le mail est mis de côté
                erreurs += 1
                print("ERREUR", sujet, err, file=sys.stderr)
                if not a.dry_run:
                    envoyer("Relève ⚠️ Planning non importé",
                            f"Mail : {sujet}\nErreur : {err}\n\n"
                            f"Pour relancer : retirer le libellé « {LABEL_ERREUR} » du mail dans Gmail.")
                    marquer(imap, uid, LABEL_ERREUR)
                break
        else:
            if not a.dry_run:
                marquer(imap, uid, LABEL_TRAITE)
    imap.logout()
    sys.exit(1 if erreurs else 0)


if __name__ == "__main__":
    main()
