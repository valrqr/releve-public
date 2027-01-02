"""Relève — couleur Tempo (EDF) sur la page du jour, et notification la veille d'un jour rouge.

Les couleurs sont décidées par RTE. On les lit sans compte ni clé chez deux relais publics :
  1. api-couleur-tempo.fr (relais de l'API RTE « Tempo Like Supply Contract ») ;
  2. en secours, calendrier-tempo.fr.
La couleur de demain est connue le matin (vers 6h au plus tôt, 10h30 côté RTE) ;
avant, la page n'affiche que celle du jour.

Heures creuses Tempo : 22h à 6h, quelle que soit la couleur.
Rien de médical ici : les conseils portent seulement sur les appareils (lessive, lave-vaisselle, four).
"""
import json
import urllib.request
from datetime import timedelta

COULEURS = {1: "BLEU", 2: "BLANC", 3: "ROUGE"}
NOTIFIER = {"ROUGE"}            # couleurs de demain qui déclenchent une notification (ajouter "BLANC" si utile)
ONGLET_ETAT = "État"            # petit onglet de la Sheet Demandes : évite d'envoyer deux fois la même notification
PASTILLE = {"BLEU": "🔵", "BLANC": "⚪", "ROUGE": "🔴"}


def _json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Releve/1.0 (aide a domicile)"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())


def _couleur(quand, jour):
    """quand = "today" ou "tomorrow" ; renvoie BLEU, BLANC, ROUGE ou None si pas encore publiée."""
    try:
        d = _json(f"https://www.api-couleur-tempo.fr/api/jourTempo/{quand}")
        if d.get("dateJour") == jour.isoformat() and d.get("codeJour") in COULEURS:
            return COULEURS[d["codeJour"]]
    except Exception as err:
        print(f"api-couleur-tempo indisponible ({quand}) :", err)
    d = _json(f"https://www.calendrier-tempo.fr/api/{quand}")       # secours ; une erreur ici remonte
    if d.get("status") == "ok" and d.get("date") == jour.isoformat() and d.get("code") in COULEURS:
        return COULEURS[d["code"]]
    return None


def couleurs(j):
    return _couleur("today", j), _couleur("tomorrow", j + timedelta(days=1))


def bandeaux(auj, demain, maintenant):
    """Blocs pour la page du jour, au format de contenu() : (style, texte)."""
    b = []
    if auj == "ROUGE" and maintenant.hour < 22:
        b.append(("BANNER", "🔴 Jour rouge EDF aujourd'hui : l'électricité est très chère jusqu'à 22h. "
                            "Lessive, lave-vaisselle, sèche-linge et four : après 22h si possible."))
    if demain == "ROUGE":
        b.append(("BANNER", "🔴 Demain jour rouge EDF : lancer lessives et lave-vaisselle aujourd'hui, "
                            "ou cette nuit après 22h."))
    if not b:
        txt = f"{PASTILLE.get(auj, '')} Électricité : jour {auj.lower()} aujourd'hui" if auj else ""
        if demain:
            txt += ("" if not txt else ", ") + f"{'d' if txt else 'D'}emain {PASTILLE[demain]} {demain.lower()}"
        if auj == "BLANC":
            txt += ". Lessives plutôt après 22h."
        if txt:
            b.append(("NORMAL", txt.strip()))
    return b


def _etat(sheets, sheet_id):
    """Lit l'onglet État (clé, valeur) ; le crée au besoin."""
    noms = [s["properties"]["title"] for s in
            sheets.spreadsheets().get(spreadsheetId=sheet_id, fields="sheets.properties.title").execute()["sheets"]]
    if ONGLET_ETAT not in noms:
        sheets.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": [
            {"addSheet": {"properties": {"title": ONGLET_ETAT, "hidden": True}}}]}).execute()
        return {}
    lignes = sheets.spreadsheets().values().get(spreadsheetId=sheet_id, range=f"'{ONGLET_ETAT}'!A1:B50").execute()
    return {l[0]: l[1] for l in lignes.get("values", []) if len(l) > 1}


def _noter(sheets, sheet_id, etat):
    sheets.spreadsheets().values().update(
        spreadsheetId=sheet_id, range=f"'{ONGLET_ETAT}'!A1:B{len(etat)}", valueInputOption="RAW",
        body={"values": [[k, v] for k, v in etat.items()]}).execute()


def executer(sheets, sheet_id, j, maintenant, dry=False):
    """Renvoie les bandeaux de la page ; envoie au plus une notification par jour rouge à venir."""
    auj, demain = couleurs(j)
    print(f"Tempo : aujourd'hui {auj or '?'}, demain {demain or 'pas encore publiée'}")
    if demain in NOTIFIER and sheet_id and not dry:
        cle, valeur = "tempo_notifie", (j + timedelta(days=1)).isoformat()
        etat = _etat(sheets, sheet_id)
        if etat.get(cle) != valeur:
            from notif import notifier
            notifier(f"Demain jour {demain.lower()} EDF",
                     "Électricité très chère demain de 6h à 22h : lessives et lave-vaisselle aujourd'hui, "
                     "ou cette nuit après 22h.", priorite="high", tags=["zap"])
            etat[cle] = valeur
            _noter(sheets, sheet_id, etat)
    return bandeaux(auj, demain, maintenant)


if __name__ == "__main__":                       # essai rapide : python tempo.py
    from datetime import datetime
    from zoneinfo import ZoneInfo
    m = datetime.now(ZoneInfo("Europe/Paris"))
    a, d = couleurs(m.date())
    print(a, d)
    for s, t in bandeaux(a, d, m):
        print(f"[{s}] {t}")
