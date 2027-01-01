"""Relève — Sélection télé de la semaine.

Chaque dimanche matin, envoie à la personne aidée un mail avec, tout à la demande :
  - un film pour chaque soir de la semaine, sur Netflix, Prime Video ou Canal+ ;
  - deux séries « à commencer » ;
  - en bonus, les 3 meilleurs programmes de la TNT de la semaine, à revoir en replay
    (flux public xmltvfr.fr, qui couvre 5 jours).
Les choix suivent ses goûts (questionnaire « Vos goûts à l'écran », fichier gouts_ecran.json).

Secrets :
  GMAIL_USER, GMAIL_APP_PASSWORD   les mêmes que pour les autres modules
  ECRAN_TO                         l'adresse de la personne aidée
  TMDB_API_KEY                     clé API (v3) ou jeton de lecture (v4) de themoviedb.org
  NOTIFY_TO                        facultatif : reçoit le mail de test (--test)

Usage :
  python tele.py            envoie la sélection à ECRAN_TO
  python tele.py --dry      affiche la sélection sans rien envoyer
  python tele.py --test     envoie la sélection à NOTIFY_TO (ou GMAIL_USER) seulement
"""
import gzip
import html
import json
import os
import re
import smtplib
import sys
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")
ICI = Path(__file__).resolve().parent
GOUTS = ICI / "gouts_ecran.json"
HISTO = ICI / "ecran_historique.json"
XMLTV_URL = "https://xmltvfr.fr/xmltv/xmltv_tnt.xml.gz"
TMDB = "https://api.themoviedb.org/3"
UA = {"User-Agent": "releve-tele/1.0"}

POIDS = {"J'adore": 3.0, "J'aime bien": 1.5, "Bof": 0.5, "Je n'aime pas": 0.0}

# Chaînes TNT gardées, avec l'application de replay à ouvrir si on rate le direct
CHAINES = {
    "TF1.fr": ("TF1", "TF1+"), "France2.fr": ("France 2", "france.tv"),
    "France3.fr": ("France 3", "france.tv"), "CanalPlus.fr": ("Canal+", "myCanal"),
    "France5.fr": ("France 5", "france.tv"), "M6.fr": ("M6", "M6+"),
    "Arte.fr": ("Arte", "arte.tv"), "W9.fr": ("W9", "M6+"), "TMC.fr": ("TMC", "TF1+"),
    "NT1.fr": ("TFX", "TF1+"), "France4.fr": ("France 4", "france.tv"),
    "TF1SeriesFilms.fr": ("TF1 Séries Films", "TF1+"), "6ter.fr": ("6ter", "M6+"),
    "Numero23.fr": ("RMC Story", "RMC BFM Play"), "Cherie25.fr": ("RMC Life", "RMC BFM Play"),
    "CStar.fr": ("CStar", "myCanal"), "Gulli.fr": ("Gulli", "Gulli"),
}

# Mots repérés dans les catégories et la description du flux TV -> clés du questionnaire
MOTS_TV = [
    ("F16", ["horreur", "epouvante", "gore"]),
    ("S7", ["telefilm sentimental", "telefilm romantique", "romance de noel", "telefilm de noel"]),
    ("F14", ["comedie musicale", "film musical"]),
    ("F2", ["comedie romantique", "comedie sentimentale", "romance", "sentimental"]),
    ("F12", ["animation", "dessin anime"]),
    ("F7", ["biopic", "biographi", "histoire vraie", "faits reels"]),
    ("F10", ["science-fiction", "science fiction", "anticipation"]),
    ("F11", ["fantastique", "fantasy", "merveilleux"]),
    ("F13", ["western"]),
    ("F4", ["thriller", "suspense", "espionnage", "film a suspense"]),
    ("S9", ["serie suspense", "serie thriller", "serie a suspense"]),
    ("S3", ["serie medicale", "hopital"]),
    ("S8", ["mini-serie", "mini serie"]),
    ("S4", ["saga", "feuilleton"]),
    ("S6", ["sitcom", "serie humoristique", "comedie de situation"]),
    ("F3", ["policier", "enquete", "polar", "crime", "criminel"]),
    ("F6", ["historique", "en costumes", "peplum", "film de guerre"]),
    ("F8", ["aventure"]),
    ("F9", ["film d'action", "action"]),
    ("F5", ["drame", "dramatique"]),
    ("F1", ["comedie"]),
]
FICTION = ["film", "serie", "telefilm", "fiction", "drame", "thriller", "policier", "comedie", "animation"]
VIOLENT = ["guerre", "violent", "gore", "massacre", "tueur en serie", "serial killer"]

# Genres TMDB -> clés du questionnaire
G_FILM = {53: "F4", 18: "F5", 10749: "F2", 80: "F3", 9648: "F4", 36: "F6", 12: "F8",
          878: "F10", 14: "F11", 16: "F12", 10402: "F14", 28: "F9", 37: "F13", 35: "F1", 27: "F16"}
G_SERIE = {9648: "S9", 80: "S9", 18: "F5", 10765: "F10", 16: "F12", 35: "S6", 10768: "S5",
           10766: "S4", 10759: "F9", 37: "F13"}
PLATEFORMES = {"Netflix": "Netflix", "Amazon Prime Video": "Prime Video", "Canal+": "Canal+"}
JOURS = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre"]


def norm(s):
    s = unicodedata.normalize("NFD", (s or "").lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def jour_fr(d):
    return f"{JOURS[d.weekday()]} {'1er' if d.day == 1 else d.day} {MOIS[d.month - 1]}"


def gouts_favoris():
    return json.loads(GOUTS.read_text(encoding="utf-8")).get("favoris", [])


def charger_gouts():
    g = json.loads(GOUTS.read_text(encoding="utf-8"))
    poids = {k: POIDS.get(v, 1.0) for k, v in g["genres"].items()}
    return poids, g.get("preferences", {})


def note(cles, poids):
    """Note d'un programme d'après les genres repérés : le genre le plus aimé l'emporte,
    un genre détesté l'écarte. Sans genre reconnu : 1."""
    if not cles:
        return 1.0
    v = [poids.get(k, 1.0) for k in cles]
    return 0.0 if min(v) == 0 else max(v)


# ---------------------------------------------------------------- TNT
def lire_xmltv(url=XMLTV_URL):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=120) as r:
        brut = r.read()
    if brut[:2] == b"\x1f\x8b":
        brut = gzip.decompress(brut)
    return ET.fromstring(brut)


def heure(s):
    return datetime.strptime(s[:20].strip(), "%Y%m%d%H%M%S %z").astimezone(PARIS)


def programmes_soir(racine, poids):
    """Programmes de fiction qui commencent entre 20 h 45 et 21 h 40 et durent au moins 50 min."""
    soirs = {}
    for p in racine.iter("programme"):
        cid = p.get("channel")
        if cid not in CHAINES:
            continue
        debut, fin = heure(p.get("start")), heure(p.get("stop"))
        minutes = debut.hour * 60 + debut.minute
        if not (20 * 60 + 45 <= minutes <= 21 * 60 + 40) or (fin - debut).total_seconds() < 50 * 60:
            continue
        titre = (p.findtext("title") or "").strip()
        cats = [c.text or "" for c in p.findall("category")]
        desc = (p.findtext("desc") or "").strip()
        texte_cat = norm(" | ".join(cats))
        if not any(m in texte_cat for m in FICTION):
            continue
        tout = texte_cat + " | " + norm(desc[:400])
        cles = []
        for k, mots in MOTS_TV:
            if any(m in tout for m in mots):
                if k == "F1" and ("F2" in cles or "F14" in cles):
                    continue
                cles.append(k)
        serie = "serie" in texte_cat and "film" not in texte_cat
        if serie:  # les genres de séries du questionnaire priment sur ceux des films
            cles = ["S1" if k == "F3" else "S5" if k == "F6" else "S6" if k == "F1" else k for k in cles]
        if "telefilm" in texte_cat and ("F2" in cles or "noel" in norm(titre)):
            cles.append("S7")
        annee = (p.findtext("date") or "")[:4]
        if "film" in texte_cat and annee.isdigit() and int(annee) < 1980:
            cles.append("F15")
        csa = (p.findtext("rating/value") or "").replace(" ", "")
        s = note(cles, poids)
        if csa in ("-16", "-18") or s == 0:
            continue
        if csa == "-12" or any(m in tout for m in VIOLENT):
            s *= 0.5
        if "S10" in poids and ("vost" in tout or "serie etrangere" in tout):
            s = max(s, poids["S10"])
        soirs.setdefault(debut.date(), []).append({
            "titre": re.sub(r"\s*S\d{1,2}\s*\(\d+/\d+\)\s*$", "", titre), "heure": debut,
            "chaine": CHAINES[cid][0], "replay": CHAINES[cid][1], "categorie": ", ".join(c for c in cats if c)[:60],
            "desc": desc, "cles": cles, "score": s, "film": "film" in texte_cat, "annee": annee,
        })
    return soirs


def choisir_soir(liste, tmdb=None, n=2):
    # Un titre par soir et par chaîne (les séries passent souvent 2 ou 3 épisodes)
    vus, uniques = set(), []
    for p in sorted(liste, key=lambda x: x["heure"]):
        cle = norm(p["titre"])
        if cle not in vus:
            vus.add(cle)
            uniques.append(p)
    if tmdb:
        for p in uniques:
            v = tmdb.note_titre(p["titre"], p["film"], p["annee"])
            if v:
                p["tmdb"] = v
                p["score"] *= 1 + max(-0.5, min(0.6, (v - 6.5) / 4))
    uniques.sort(key=lambda p: -p["score"])
    garde = [p for p in uniques if p["score"] >= 1.4][:n]
    return garde or uniques[:1]


# ---------------------------------------------------------------- TMDB
class Tmdb:
    def __init__(self, cle):
        self.cle = cle
        self.cache = {}

    def get(self, chemin, **params):
        params.setdefault("language", "fr-FR")
        headers = dict(UA, accept="application/json")
        if self.cle.startswith("eyJ"):
            headers["Authorization"] = f"Bearer {self.cle}"
        else:
            params["api_key"] = self.cle
        url = f"{TMDB}{chemin}?{urllib.parse.urlencode(params)}"
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
            return json.load(r)

    def plateformes(self):
        ids = {}
        for genre in ("movie", "tv"):
            for p in self.get(f"/watch/providers/{genre}", watch_region="FR")["results"]:
                if p["provider_name"] in PLATEFORMES:
                    ids[p["provider_id"]] = PLATEFORMES[p["provider_name"]]
        return ids

    def note_titre(self, titre, film, annee=""):
        cle = (norm(titre), film)
        if cle not in self.cache:
            try:
                params = {"query": titre}
                if film and annee.isdigit():
                    params["year"] = annee
                res = self.get("/search/movie" if film else "/search/tv", **params)["results"]
                bons = [r for r in res if r.get("vote_count", 0) >= 50]
                self.cache[cle] = bons[0]["vote_average"] if bons else None
            except Exception as e:  # la note TMDB n'est qu'un bonus
                print(f"  TMDB indisponible pour « {titre} » : {e}")
                self.cache[cle] = None
        return self.cache[cle]

    def ou_voir(self, genre, tid, ids):
        res = self.get(f"/{genre}/{tid}/watch/providers").get("results", {}).get("FR", {})
        noms = [ids[p["provider_id"]] for p in res.get("flatrate", []) if p["provider_id"] in ids]
        return list(dict.fromkeys(noms))

    def interdit_ado(self, genre, tid):
        """Vrai si la classification française est 16 ans ou plus."""
        try:
            if genre == "movie":
                for r in self.get(f"/movie/{tid}/release_dates")["results"]:
                    if r["iso_3166_1"] == "FR":
                        return any(x.get("certification") in ("16", "18") for x in r["release_dates"])
            else:
                for r in self.get(f"/tv/{tid}/content_ratings")["results"]:
                    if r["iso_3166_1"] == "FR":
                        return r.get("rating") in ("16", "18")
        except Exception:
            pass
        return False


def resoudre_favoris(tmdb, favoris):
    """Retrouve chaque titre préféré sur TMDB : [(genre, id, titre), ...]."""
    trouves = []
    for f in favoris:
        genre = "tv" if f.get("type") == "serie" else "movie"
        params = {"query": f["titre"]}
        if f.get("annee"):
            params["year" if genre == "movie" else "first_air_date_year"] = f["annee"]
        try:
            res = tmdb.get(f"/search/{genre}", **params)["results"]
        except Exception as e:
            print(f"  Favori « {f['titre']} » introuvable : {e}")
            continue
        res = sorted(res[:5], key=lambda r: -r.get("vote_count", 0))
        if res:
            trouves.append((genre, res[0]["id"], f["titre"]))
        else:
            print(f"  Favori « {f['titre']} » introuvable sur TMDB.")
    return trouves


def recos_favoris(tmdb, poids, favoris, genre, deja):
    """Titres « dans la même veine » que ses favoris, d'après les recommandations TMDB."""
    table = G_FILM if genre == "movie" else G_SERIE
    mini = 300 if genre == "movie" else 100
    out = {}
    for g, fid, titre in favoris:
        if g != genre:
            continue
        try:
            res = tmdb.get(f"/{g}/{fid}/recommendations")["results"]
        except Exception as e:
            print(f"  Pas de recommandations pour « {titre} » : {e}")
            continue
        for rang, r in enumerate(res[:12]):
            if r["id"] in deja or r.get("vote_count", 0) < mini or r.get("vote_average", 0) < 6.8:
                continue
            cles = [table[x] for x in r.get("genre_ids", []) if x in table]
            if 27 in r.get("genre_ids", []):
                continue
            s = note(cles, poids)
            if s == 0:
                continue
            # bonus « même veine » : plus fort pour les premières recommandations
            s = max(s, 1.5) * (1.6 - rang * 0.03) * (1 + (r.get("vote_average", 7) - 7) / 4)
            if r["id"] not in out or out[r["id"]]["score"] < s:
                principal = max(cles, key=lambda k: poids.get(k, 1.0)) if cles else "?"
                out[r["id"]] = dict(id=r["id"], genre=genre, score=s, note=r.get("vote_average"),
                                    principal=principal, pourquoi=titre,
                                    titre=r.get("title") or r.get("name"),
                                    annee=(r.get("release_date") or r.get("first_air_date") or "")[:4],
                                    desc=r.get("overview") or "", langue=r.get("original_language"))
    return out


def candidats_streaming(tmdb, poids, ids, genre, deja, favoris=()):
    plateformes = "|".join(str(i) for i in ids)
    table = G_FILM if genre == "movie" else G_SERIE
    aimes = [g for g, k in table.items() if poids.get(k, 1) >= 3]
    bien = [g for g, k in table.items() if poids.get(k, 1) == 1.5]
    exclus = [g for g, k in table.items() if poids.get(k, 1) == 0] + [27, 10752]
    requetes = [aimes, bien]
    if genre == "tv" and poids.get("S10", 1) >= 3:
        requetes.insert(0, aimes + ["etranger"])
    out = recos_favoris(tmdb, poids, favoris, genre, deja) if favoris else {}
    for groupe in requetes:
        etranger = "etranger" in groupe
        g = [x for x in groupe if x != "etranger"]
        if not g:
            continue
        for page in (1, 2, 3):
            params = dict(watch_region="FR", with_watch_providers=plateformes,
                          with_watch_monetization_types="flatrate", with_genres="|".join(map(str, g)),
                          without_genres=",".join(map(str, set(exclus))), sort_by="popularity.desc",
                          page=page, **{"vote_average.gte": 7, "vote_count.gte": 300 if genre == "movie" else 150})
            if etranger:
                params["with_original_language"] = "es|ko|da|sv|no|de|it|is|fi"
            for r in tmdb.get(f"/discover/{genre}", **params)["results"]:
                if r["id"] in deja or r["id"] in out:
                    continue
                cles = [table[x] for x in r.get("genre_ids", []) if x in table]
                s = note(cles, poids)
                if s == 0:
                    continue
                s *= 1 + (r.get("vote_average", 7) - 7) / 4
                if etranger:
                    s *= 1.15
                principal = max(cles, key=lambda k: poids.get(k, 1.0)) if cles else "?"
                out[r["id"]] = dict(id=r["id"], genre=genre, score=s, note=r.get("vote_average"), principal=principal,
                                    titre=r.get("title") or r.get("name"),
                                    annee=(r.get("release_date") or r.get("first_air_date") or "")[:4],
                                    desc=r.get("overview") or "", langue=r.get("original_language"))
    return sorted(out.values(), key=lambda x: -x["score"])


def choisir_streaming(tmdb, liste, ids, n, max_par_genre=2, poids=None):
    """Les mieux notés, en variant les genres : au plus max_par_genre titres d'un même genre,
    un de plus pour les genres adorés."""
    garde, par_genre = [], {}
    for c in liste:
        if len(garde) == n:
            break
        plafond = max_par_genre + (1 if poids and poids.get(c["principal"], 1) >= 3 else 0)
        if par_genre.get(c["principal"], 0) >= plafond:
            continue
        if tmdb.interdit_ado(c["genre"], c["id"]):
            continue
        ou = tmdb.ou_voir(c["genre"], c["id"], ids)
        if ou:
            c["ou"] = ou
            garde.append(c)
            par_genre[c["principal"]] = par_genre.get(c["principal"], 0) + 1
    return garde


# ---------------------------------------------------------------- mail
def resume(desc, n=220):
    desc = re.sub(r"\s+", " ", desc or "").strip()
    return desc if len(desc) <= n else desc[:n].rsplit(" ", 1)[0] + "…"


def bloc_html(titre_jour, items):
    h = [f'<h2 style="font-size:24px;margin:28px 0 8px;color:#3b4fc4">{html.escape(titre_jour)}</h2>']
    for it in items:
        ligne = it["ligne"]
        h.append('<div style="background:#eef0fb;border-radius:16px;padding:16px 18px;margin:0 0 12px">'
                 f'<div style="font-size:24px;font-weight:800">{html.escape(it["titre"])}</div>'
                 f'<div style="font-size:19px;margin:4px 0 8px"><b>{html.escape(ligne)}</b></div>'
                 f'<div style="font-size:18px;line-height:1.45">{html.escape(resume(it["desc"]))}</div>'
                 + (f'<div style="font-size:16px;color:#62667a;margin-top:8px">{html.escape(it["note"])}</div>' if it.get("note") else "")
                 + "</div>")
    return "\n".join(h)


def composer(semaine, series, replay, debut):
    sujet = f"📺 Vos soirées de la semaine — à partir du {jour_fr(debut).lower()}"
    intro = "Voici un film pour chaque soir de la semaine, à lancer quand vous voulez."
    corps_t, corps_h = ["Bonjour,", "", intro, ""], []

    def ajoute(titre, items):
        corps_t.append(titre.upper())
        for it in items:
            corps_t.extend([f"  {it['titre']}", f"  {it['ligne']}", f"  {resume(it['desc'], 160)}"]
                           + ([f"  {it['note']}"] if it.get("note") else []) + [""])
        corps_h.append(bloc_html(titre, items))

    for d, items in semaine:
        ajoute(jour_fr(d), items)
    if series:
        ajoute("Les séries de la semaine" if len(series) > 1 else "La série de la semaine", series)
    if replay:
        ajoute("À revoir en replay", replay)
    corps_t.append("Bonne soirée !")
    page = ('<div style="font-family:-apple-system,Helvetica,Arial,sans-serif;color:#191b24;max-width:640px">'
            f'<p style="font-size:20px">Bonjour,<br>{html.escape(intro)}</p>'
            + "\n".join(corps_h)
            + '<p style="font-size:20px;margin-top:28px">Bonne soirée !</p>'
              '<p style="font-size:14px;color:#62667a">Films et séries : TMDB. Programmes TV : xmltvfr.fr. '
              'Pour changer les goûts, refaire le questionnaire « Vos goûts à l\'écran ».</p></div>')
    return sujet, "\n".join(corps_t), page


def envoyer(sujet, texte, page, a):
    user, pwd = os.environ["GMAIL_USER"], os.environ["GMAIL_APP_PASSWORD"]
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = f"Relève <{user}>", ", ".join(a), sujet
    msg.set_content(texte)
    msg.add_alternative(page, subtype="html")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
        s.login(user, pwd)
        s.send_message(msg)


# ---------------------------------------------------------------- programme
def main(args):
    dry, test = "--dry" in args, "--test" in args
    poids, _ = charger_gouts()
    aujourdhui = datetime.now(PARIS).date()
    jours = [aujourdhui + timedelta(days=i) for i in range(7)]
    histo = json.loads(HISTO.read_text(encoding="utf-8")) if HISTO.exists() else {"tmdb": []}
    deja = set(histo.get("tmdb", [])[-80:])

    cle = os.environ.get("TMDB_API_KEY", "").strip()
    tmdb = Tmdb(cle) if cle else None
    if not tmdb:
        print("TMDB_API_KEY absent : pas de suggestions en streaming ni de notes.")

    try:
        soirs = programmes_soir(lire_xmltv(), poids)
    except Exception as e:
        print(f"Programme TV indisponible : {e}")
        soirs = {}

    # Le cœur du mail : un film à la demande pour chaque soir, et deux séries
    films, series = [], []
    if tmdb:
        ids = tmdb.plateformes()
        print(f"Plateformes trouvées : {sorted(set(ids.values()))}")
        favoris = resoudre_favoris(tmdb, gouts_favoris())
        print(f"Favoris retrouvés : {len(favoris)}")
        deja |= {fid for _, fid, _ in favoris}  # déjà vus, on ne les repropose pas
        films = choisir_streaming(tmdb, candidats_streaming(tmdb, poids, ids, "movie", deja, favoris), ids, 7, 2, poids)
        series = choisir_streaming(tmdb, candidats_streaming(tmdb, poids, ids, "tv", deja, favoris), ids, 2, 1)

    # On alterne les genres d'un soir à l'autre
    paquets = {}
    for f in films:
        paquets.setdefault(f["principal"], []).append(f)
    films = []
    while any(paquets.values()):
        for k in list(paquets):
            if paquets[k]:
                films.append(paquets[k].pop(0))

    semaine = []
    for d, f in zip(jours, films):
        ligne = f"Film sur {' ou '.join(f['ou'])}" + (f" · {f['annee']}" if f["annee"] else "")
        vo = f["langue"] not in ("fr", "en")
        semaine.append((d, [dict(titre=f["titre"], ligne=ligne, desc=f["desc"], tmdb_id=f["id"],
                                 note=" ".join(x for x in (
                                     f"Dans la veine de « {f['pourquoi']} »." if f.get("pourquoi") else "",
                                     "En version originale sous-titrée." if vo else "") if x))]))
    series = [dict(titre=x["titre"], tmdb_id=x["id"], desc=x["desc"],
                   ligne=f"Série sur {' ou '.join(x['ou'])}" + (" · en VO sous-titrée" if x["langue"] not in ("fr", "en") else ""),
                   note=(f"Dans la veine de « {x['pourquoi']} ». " if x.get("pourquoi") else "")
                   + "À regarder à son rythme, un ou deux épisodes par soir.") for x in series]

    # En bonus : les meilleurs programmes TNT de la semaine, à revoir en replay quand on veut
    tnt = [p for d in sorted(soirs) for p in choisir_soir(soirs[d], tmdb, 1)]
    replay = [dict(titre=p["titre"], desc=p["desc"],
                   ligne=f"Diffusé {JOURS[p['heure'].weekday()].lower()} soir sur {p['chaine']} · replay sur {p['replay']}",
                   note="Souvent disponible en replay dès le lendemain, pendant quelques jours.")
              for p in sorted(tnt, key=lambda p: -p["score"]) if p["score"] >= 1.5][:3]

    if not semaine and not series and not replay:
        print("Rien à proposer cette semaine (TMDB et programme TV indisponibles).")
        return 1
    sujet, texte, page = composer(semaine, series, replay, aujourdhui)
    print(sujet)
    print(texte)
    if dry:
        Path(ICI / "apercu_tele.html").write_text(page, encoding="utf-8")
        print("\nAperçu écrit dans apercu_tele.html (rien n'est envoyé).")
        return 0
    if test:
        a = [os.environ.get("NOTIFY_TO") or os.environ["GMAIL_USER"]]
    else:
        a = [x.strip() for x in os.environ["ECRAN_TO"].split(",") if x.strip()]
    envoyer(sujet, texte, page, a)
    print(f"Envoyé à {', '.join(a)}.")
    if not test:
        nouveaux = [it["tmdb_id"] for _, items in semaine for it in items if it.get("tmdb_id")]
        nouveaux += [x["tmdb_id"] for x in series]
        histo["tmdb"] = (histo.get("tmdb", []) + nouveaux)[-200:]
        HISTO.write_text(json.dumps(histo, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
