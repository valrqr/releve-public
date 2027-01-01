"""Relève — créneau de retrait au Drive, lu dans le mail de confirmation Carrefour.

Le Gmail de la personne aidée transfère les mails du Drive (filtre Gmail) vers PLANNING_TO.
Le format lu est celui des confirmations Carrefour Drive : adaptez CRENEAU et la recherche à votre enseigne.
À chaque passage de la page du jour :
  1. cherche ces mails pas encore traités (libellé « releve-traite ») ;
  2. ne garde que le numéro de commande, la date et le créneau de retrait (rien d'autre n'est lu ni stocké) ;
  3. ajoute dans l'onglet Demandes « Récupérer les courses au Drive — créneau … » pour le jour du retrait ;
     une nouvelle confirmation de la même commande (créneau modifié) met la ligne à jour,
     un mail d'annulation la masque.
"""
import email
import email.header
import email.utils
import html
import imaplib
import os
import re
from datetime import date, datetime

from releve_planning import LABEL_ERREUR, LABEL_TRAITE, dossier_tous_messages, marquer

POUR_QUAND = "Drive"
MOIS = [("janv", 1), ("fev", 2), ("mar", 3), ("avr", 4), ("mai", 5), ("juin", 6), ("juil", 7),
        ("aou", 8), ("sep", 9), ("oct", 10), ("nov", 11), ("dec", 12)]


def numero_mois(txt):
    t = txt.lower().replace("é", "e").replace("û", "u")
    return next(n for p, n in MOIS if t.startswith(p))
CRENEAU = re.compile(r"(\d{1,2})(?:er)?\s+(janv|f[ée]vr|mars|avr|mai|juin|juil|ao[ûu]t|sept|oct|nov|d[ée]c)\w*\.?"
                     r"\s+(\d{1,2})\s*h\s*(\d{2})?\s*[-–à]\s*(\d{1,2})\s*h\s*(\d{2})?", re.I)
COMMANDE = re.compile(r"commande\s*n[°o]\s*(\d{5,})", re.I)


def texte_du_mail(msg):
    """Texte brut du mail (partie texte, sinon HTML débarrassé de ses balises)."""
    brut, html_ = [], []
    for p in msg.walk():
        t = p.get_content_type()
        if t not in ("text/plain", "text/html"):
            continue
        contenu = p.get_payload(decode=True) or b""
        contenu = contenu.decode(p.get_content_charset() or "utf-8", errors="replace")
        (brut if t == "text/plain" else html_).append(contenu)
    if brut and CRENEAU.search(" ".join(brut)):
        return "\n".join(brut)
    h = "\n".join(html_)
    h = re.sub(r"(?is)<(script|style).*?</\1>", " ", h)
    h = re.sub(r"(?i)<br\s*/?>|</(p|div|td|tr|li|h\d)>", "\n", h)
    return html.unescape(re.sub(r"<[^>]+>", " ", h))


def lire_confirmation(sujet, texte, recu):
    """-> (commande, date de retrait, 'HHhMM–HHhMM', annulée?) ou None si rien de reconnu."""
    t = re.sub(r"[ \t\xa0]+", " ", texte)
    t = re.sub(r"\s*\n\s*", "\n", t)
    commande = COMMANDE.search(t)
    commande = commande.group(1) if commande else None
    annulee = "annul" in sujet.lower()          # pas le corps : il contient toujours « Annuler ma commande »
    m = CRENEAU.search(t.replace("\n", " "))
    if not m:
        return (commande, None, None, True) if (annulee and commande) else None
    jour, mois_txt, h1, m1, h2, m2 = m.groups()
    mois = numero_mois(mois_txt)
    annee = recu.year
    d = date(annee, mois, int(jour))
    if (recu - d).days > 7:                      # retrait en janvier pour un mail de décembre
        d = date(annee + 1, mois, int(jour))
    creneau = f"{int(h1)}h{m1 or '00'}–{int(h2)}h{m2 or '00'}"
    return commande, d, creneau, annulee


def synchroniser(sheets, sheet_id, commande, d, creneau, annulee, recu):
    cle = f"drive-{commande}"
    v = sheets.spreadsheets().values().get(spreadsheetId=sheet_id,
                                           range="'Demandes'!A2:G5000").execute().get("values", [])
    ligne = next((n for n, l in enumerate(v, start=2) if len(l) > 1 and l[1] == cle), None)
    if annulee:
        if ligne:
            sheets.spreadsheets().values().update(spreadsheetId=sheet_id, range=f"'Demandes'!G{ligne}",
                                                  valueInputOption="USER_ENTERED", body={"values": [[True]]}).execute()
        return "annulée"
    jfr = d.strftime("%d/%m/%Y")
    valeurs = [recu.strftime("%d/%m/%Y %H:%M"), cle, f"Récupérer les courses au Drive — créneau {creneau}",
               POUR_QUAND, jfr, jfr, False]
    if ligne:
        sheets.spreadsheets().values().update(spreadsheetId=sheet_id, range=f"'Demandes'!A{ligne}:G{ligne}",
                                              valueInputOption="USER_ENTERED", body={"values": [valeurs]}).execute()
        return "mise à jour"
    sheets.spreadsheets().values().append(spreadsheetId=sheet_id, range="'Demandes'!A1",
                                          valueInputOption="USER_ENTERED", insertDataOption="INSERT_ROWS",
                                          body={"values": [valeurs]}).execute()
    return "ajoutée"


def executer(sheets, sheet_id, dry=False):
    """Traite les nouveaux mails du Drive. Renvoie une liste de lignes de journal."""
    adresse = os.environ.get("PLANNING_TO") or os.environ["GMAIL_USER"]
    imap = imaplib.IMAP4_SSL("imap.gmail.com")
    imap.login(os.environ["GMAIL_USER"], os.environ["GMAIL_APP_PASSWORD"])
    journal = []
    try:
        imap.select(dossier_tous_messages(imap))
        requete = f'to:{adresse} carrefour drive -label:{LABEL_TRAITE} -label:{LABEL_ERREUR}'
        _, data = imap.uid("SEARCH", "X-GM-RAW", f'"{requete}"')
        for uid in (data[0].split() if data and data[0] else []):
            _, d = imap.uid("FETCH", uid, "(RFC822)")
            msg = email.message_from_bytes(d[0][1])
            sujet = str(email.header.make_header(email.header.decode_header(msg.get("Subject", ""))))
            try:
                recu = email.utils.parsedate_to_datetime(msg.get("Date")).date()
            except Exception:
                recu = date.today()
            info = lire_confirmation(sujet, texte_du_mail(msg), recu)
            if not info or not info[0]:
                journal.append(f"Drive : mail ignoré (créneau introuvable) — {sujet}")
                if not dry:
                    marquer(imap, uid, LABEL_ERREUR)
                continue
            commande, jour, creneau, annulee = info
            if dry:
                journal.append(f"Drive (essai) : commande {commande}, {jour}, {creneau}, annulée={annulee}")
                continue
            etat = synchroniser(sheets, sheet_id, commande, jour, creneau, annulee, datetime.now())
            marquer(imap, uid, LABEL_TRAITE)
            journal.append(f"Drive : commande {commande} {etat}" + (f" ({jour:%d/%m}, {creneau})" if jour else ""))
    finally:
        imap.logout()
    return journal
