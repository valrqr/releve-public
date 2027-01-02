# Relève — on prend le relais, ensemble

<img src="releve-logo.png" alt="Relève" width="220">

Relève est une petite boîte à outils pour organiser le quotidien d'un proche dépendant qui vit chez lui,
aidé par des auxiliaires de vie, une infirmière et sa famille. Il y a beaucoup de choses à retenir, et elles
passent de main en main au fil de la journée. Relève les rassemble au même endroit et les tient à jour toute seule.

L'outil est né d'un besoin réel et tourne au quotidien. Cette version publique ne contient aucune donnée
personnelle. Elle est faite pour qu'une autre famille puisse la reprendre et l'adapter.

**Aucun serveur à louer, aucune application à installer.** Tout repose sur des outils gratuits :
Google Agenda, Sheets, Forms et Docs pour les données et les écrans, et GitHub Actions pour faire tourner
les scripts toutes les heures. Côté maison, il suffit d'imprimer quelques QR codes.

> Relève est un aide-mémoire. Il ne remplace ni l'ordonnance, ni le pilulier, ni l'avis des soignants.

**Pas à l'aise avec GitHub ?** Le [dossier PDF](docs/Releve-dossier.pdf) présente Relève, contient un guide
d'utilisation pour les auxiliaires, la personne aidée et la famille, et explique l'installation pas à pas.

## Les modules

| Module | Ce qu'il fait | Qui s'en sert |
|---|---|---|
| **Planning** (`releve_planning.py`) | Le service d'aide à domicile envoie son planning mensuel en PDF par mail. Le script le lit et remplit un agenda Google partagé avec la famille. | Personne : c'est automatique |
| **Pharmacie** (`pharmacie_alertes.py`) | Estime le stock de chaque médicament, prévient quand il faut passer à la pharmacie ou renouveler une ordonnance. Au retour de la pharmacie, un formulaire (QR code) met le stock à jour. | Les auxiliaires, la famille |
| **Page « Aujourd'hui »** (`aujourdhui.py`) | Un Google Doc réécrit toutes les heures : passages du jour, tâches par moment de la journée, météo avec une alerte « linge dehors », rappel pharmacie, demandes ponctuelles. | Les auxiliaires, par QR code |
| **Demandes** (dans `aujourdhui.py`) | Un formulaire d'une question, à dicter au micro du téléphone, pour ajouter une tâche qui ne revient pas toutes les semaines. Il fonctionne aussi avec un raccourci Siri. | La personne aidée, la famille |
| **Drive** (`drive.py`) | Le mail de confirmation du drive, transféré par un filtre Gmail, devient une tâche « Récupérer les courses — créneau 10h00–10h30 » le jour du retrait. | Personne : c'est automatique |
| **Sélection télé** (`tele.py`) | Chaque dimanche, un mail avec un film à la demande pour chaque soir, deux séries et le meilleur de la TNT en replay, selon les goûts de la personne. | La personne aidée |
| **Notifications** (`notif.py`) | Une notification sur le téléphone (application ntfy, gratuite, sans compte) : alerte pharmacie, nouveau mot de la relève. Jamais de nom de médicament. | La personne aidée, la famille |
| **Couleur Tempo** (`tempo.py`) | La couleur EDF du jour et de demain sur la page (bleu, blanc, rouge), un bandeau les jours rouges et une notification la veille. | Les auxiliaires, la personne aidée |
| **Ma page** (`exemples/ma-page/`) | Une page à très gros boutons pour la personne aidée : voir sa journée, choisir les repas, faire une demande en deux touchers. Elle remplit les formulaires habituels. | La personne aidée |
| **Widget iPhone** (`exemples/widget-ios/`) | La page « Aujourd'hui » sur l'écran d'accueil et l'écran verrouillé, avec l'app gratuite Scriptable : passage en cours, journée en un trait, mot, menu, demandes. | La personne aidée |
| **Menus et courses** (`menus.py`) | Trois idées de plat pour les six jours à venir, choisies dans une banque de recettes. Une liste de courses toujours à jour, triée par rayon, pour la commande en drive. Le menu du jour s'affiche sur la page « Aujourd'hui » avec sa recette. | La personne aidée choisit, les auxiliaires cuisinent |

Chaque module fonctionne seul. Vous pouvez n'en installer qu'un.

## Comment ça s'articule

```
Service d'aide ──PDF par mail──▶ Gmail ──▶ GitHub Actions ──▶ Google Agenda « Relève — Interventions »
                                              │
           Google Sheets (tâches, RDV, ◀──────┤──────▶ Google Doc « Aujourd'hui »  ◀── QR code (cuisine)
           médicaments, recettes)             │──────▶ Google Doc « Courses »      ◀── QR code (cuisine)
                                              │
           Google Forms (pharmacie, ──────────┤──────▶ ntfy (notifications), mail télé du dimanche
           demandes, menus)  ◀── QR codes, téléphone, Siri
                                              │
           Apps Script (horloge horaire) ─────┘            Widget iPhone (Scriptable) ◀── Doc « Aujourd'hui »
```

Les scripts tournent sur GitHub Actions. Les fichiers de workflow sont rangés dans `exemples/workflows/`,
pour qu'ils ne se lancent pas sur ce dépôt modèle :

| Workflow | Fréquence | Script |
|---|---|---|
| `planning.yml` | toutes les heures | `releve_planning.py` |
| `pharmacie.yml` | chaque matin | `pharmacie_alertes.py` |
| `aujourdhui.yml` | toutes les heures de 6h à 21h, et après chaque import du planning | `aujourdhui.py`, qui appelle `menus.py` et `drive.py` |
| `tele.yml` | le dimanche matin | `tele.py` |

**Le cron de GitHub n'est pas fiable.** Sur un compte gratuit, GitHub saute souvent les tâches planifiées
(parfois des journées entières). `exemples/apps-script/horloge.gs` corrige ça : un petit script Google,
déclenché toutes les heures, lance lui-même les workflows, et relance la page dès qu'un formulaire est envoyé.
Les instructions sont en tête du fichier.

Chaque workflow se termine par un **signal de vie** vers [Healthchecks.io](https://healthchecks.io) (gratuit) :
si un workflow échoue, ou ne tourne plus du tout, vous recevez un mail. La page « Aujourd'hui » finit en échec
dès qu'une de ses parties est en panne (demandes, menus, pharmacie…), même si le reste de la page est écrit.

## Installation

Comptez une heure la première fois. Il faut un compte Google, un compte GitHub et une boîte Gmail pour
recevoir le planning et envoyer les alertes.

### 1. Le compte de service Google

1. Dans [Google Cloud Console](https://console.cloud.google.com/), créez un projet, par exemple « releve ».
2. Activez les API **Google Calendar**, **Google Sheets**, **Google Forms** et **Google Docs**.
3. Créez un **compte de service** (IAM et administration → Comptes de service), puis une **clé JSON**.
   Gardez le fichier : son contenu ira dans un secret GitHub. Supprimez-le de votre ordinateur ensuite.
4. Notez l'adresse du compte de service (`…@….iam.gserviceaccount.com`). Chaque fichier Google utilisé
   par Relève doit être partagé avec elle, en **Éditeur** (en « Modifier les événements » pour l'agenda).

Un compte de service n'a pas d'espace Drive : créez les fichiers avec votre propre compte, puis partagez-les.

### 2. Les fichiers Google

Le dossier `modeles/` contient un CSV par onglet. Dans Google Sheets : Fichier → Importer → Importer,
puis « Insérer de nouvelles feuilles ». Mettez la Sheet en **français** (Fichier → Paramètres → Paramètres
régionaux : France), sinon les formules ci-dessous ne passeront pas (séparateur `;`).

| Fichier à créer | Type | Onglets et modèles | Module |
|---|---|---|---|
| Relève — Interventions | Agenda | | Planning, page |
| Relève — Pharmacie | Sheet | *Médicaments* (`pharmacie.csv`, voir plus bas), *Journal* | Pharmacie |
| Relève — Retour de pharmacie | Formulaire vide | rempli par le script | Pharmacie |
| Tâches récurrentes | Sheet | `taches.csv` (premier onglet) | Page |
| RDV récurrents | Sheet | `rdv.csv` (premier onglet), facultatif | Page |
| Relève — Aujourd'hui | Doc vide | | Page |
| Relève — Ajouter une tâche | Formulaire vide | rempli par le script | Demandes |
| Relève — Demandes | Sheet | *Demandes* (`demandes.csv`) | Demandes |
| Relève — Recettes | Sheet | *Recettes*, *Ingrédients*, *Basiques* (`recettes.csv`, `ingredients.csv`, `basiques.csv`) | Menus |
| Relève — Menus | Formulaire vide | rempli par le script | Menus |
| Relève — Courses | Doc vide | | Menus |
| Relève — Tâches faites | Formulaire vide | rempli par le script | Tâches cochées |

Les deux Docs sont lus par QR code : partagez-les aussi en **« Tous les utilisateurs disposant du lien » → Lecteur**.
Ils n'affichent jamais le nom d'un médicament.

### 3. Le dépôt et les secrets

1. Créez un dépôt **privé** à partir de celui-ci (bouton « Use this template » ou fork puis passage en privé).
   Dans votre copie, déplacez les trois fichiers de `exemples/workflows/` vers `.github/workflows/` :
   ils se lanceront alors seuls aux heures prévues.
2. Dans **Settings → Secrets and variables → Actions**, ajoutez les secrets des modules que vous utilisez.
   L'identifiant d'un fichier Google est la longue suite de caractères dans son adresse, entre `/d/` et `/edit`.

| Secret | Contenu | Modules |
|---|---|---|
| `GOOGLE_SA_JSON` | tout le contenu du fichier JSON de la clé | tous |
| `GMAIL_USER` | l'adresse Gmail qui reçoit le planning et envoie les mails | tous |
| `GMAIL_APP_PASSWORD` | un [mot de passe d'application](https://myaccount.google.com/apppasswords) de ce compte | tous |
| `NOTIFY_TO` | facultatif : l'adresse de l'aidant qui reçoit les contrôles et copies | tous |
| `CALENDAR_ID` | Paramètres de l'agenda → « ID de l'agenda » | Planning, page, menus |
| `PLANNING_TO` | facultatif : l'adresse à laquelle le service envoie le planning, si elle est redirigée vers `GMAIL_USER` | Planning |
| `PHARMA_SHEET_ID`, `PHARMA_FORM_ID` | Sheet et formulaire pharmacie | Pharmacie |
| `PHARMA_TO` | adresses qui reçoivent les alertes pharmacie, séparées par des virgules | Pharmacie |
| `TACHES_SHEET_ID`, `RDV_SHEET_ID`, `AUJOURDHUI_DOC_ID` | Sheets tâches et RDV, Doc « Aujourd'hui » | Page |
| `DEMANDES_FORM_ID`, `DEMANDES_SHEET_ID` | formulaire et Sheet des demandes | Demandes |
| `RECETTES_SHEET_ID`, `MENUS_FORM_ID`, `COURSES_DOC_ID` | Sheet recettes, formulaire menus, Doc courses | Menus |
| `SUIVI_FORM_ID` | formulaire vide « Relève — Tâches faites » | Tâches cochées |
| `ECRAN_TO`, `TMDB_API_KEY` | l'adresse qui reçoit la sélection, une [clé API TMDB](https://www.themoviedb.org/settings/api) (gratuite) | Télé |
| `NTFY_TOPIC` | facultatif : un nom de canal long et impossible à deviner (c'est lui qui protège les notifications) | Notifications |
| `HC_PING_KEY` | facultatif : la clé de ping du projet Healthchecks | tous |

3. Dans l'onglet **Variables** (même page), ajoutez `METEO_LAT` et `METEO_LON`, les coordonnées du domicile
   (clic droit sur Google Maps). Sans elles, la météo est celle de Paris.
4. Dans **Actions**, lancez chaque workflow une fois à la main (« Run workflow ») et lisez le journal.
   Le premier passage crée les questions des formulaires et affiche leur lien de réponse.
5. Si le journal indique « Publication automatique impossible », ouvrez le formulaire et cliquez sur **Publier**.
6. Imprimez les QR codes : un générateur en ligne suffit, ou la bibliothèque Python `qrcode`.
   Pour un formulaire : `https://docs.google.com/forms/d/<ID>/viewform`.
   Pour un Doc : `https://docs.google.com/document/d/<ID>/mobilebasic` (lecture confortable sur téléphone).

Pour tester sans rien écrire : `python3 aujourdhui.py --dry-run`, `python3 menus.py --dry-run --date 2027-01-15`,
`python3 pharmacie_alertes.py --dry-run`, `python3 releve_planning.py --pdf planning.pdf --dry-run`,
`python3 tele.py --dry`, `python3 tempo.py`.

## Les modules en détail

### Planning

Le service envoie son planning en PDF à une adresse dédiée, redirigée vers Gmail. Toutes les heures, le script :
1. cherche les mails non traités avec un PDF ;
2. le convertit en créneaux avec `pdftotext -layout` ;
3. remplace, dans l'agenda, les créneaux du mois qu'il avait créés (repérés par une étiquette privée) ;
4. pose le libellé Gmail `releve-traite`, ou `releve-erreur` en cas d'échec avec un seul mail d'alerte
   (retirez le libellé pour relancer) ;
5. envoie un mail de contrôle avec le résumé du mois.

**À adapter :** chaque service a sa propre mise en page. `lire_creneaux` suit un format précis
(« Planning Interventions », le mois, puis une ligne par jour : `S52 L. 22 08:00-09:00 NOM, Prénom`).
Ajustez `TIME_RE`, `DAY_RE` et `lire_creneaux` à votre PDF, et testez avec `--pdf … --dry-run`.
Les réglages en tête du script couvrent les cas rencontrés : heure de fin du soir tronquée dans le PDF
(`FIN_SOIR_PAR_DEFAUT`), ménage hebdomadaire le mercredi matin (`MENAGE`), noms toujours coupés (`NOMS_CONNUS`).

### Pharmacie

L'onglet *Médicaments* commence ligne 6. Les lignes 1 à 5 servent aux seuils et aux titres :
- **B3** : jours de stock restants qui déclenchent l'alerte « pharmacie » (10 par exemple) ;
- **D3** : jours avant la fin de l'ordonnance qui déclenchent l'alerte « ordonnance » (21 par exemple) ;
- **ligne 5** : les titres de colonnes du modèle `pharmacie.csv`, puis K à Q.

Colonnes A à J à remplir (voir le modèle), puis ces formules en ligne 6, à recopier vers le bas :

| Colonne | Titre | Formule (ligne 6) |
|---|---|---|
| K | Stock estimé | `=IF(OR(D6="";F6="";G6="";D6=0);"";MAX(0;F6-D6*MAX(0;TODAY()-G6)))` |
| L | Jours restants | `=IF(K6="";"";ROUNDDOWN(K6/D6))` |
| M | Rupture prévue | `=IF(L6="";"";TODAY()+L6)` |
| N | Fin d'ordonnance | `=IF(OR(H6="";I6="");"";EDATE(H6;I6))` |
| O | Jours avant fin | `=IF(N6="";"";N6-TODAY())` |
| P | Statut | `=IF(B6="";"";LET(s;TRIM(IF(AND(L6<>"";L6<=$B$3);"Pharmacie";"")&" "&IF(AND(L6<>"";N6<>"";L6<=$B$3+$D$3;N6<=M6);"Ordonnance";""));IF(s="";"OK";s)))` |

L'alerte « Ordonnance » ne part que si elle sert à quelque chose : le stock s'épuise dans les B3 + D3 jours
**et** l'ordonnance se termine avant la rupture. Un médicament bien fourni n'est pas signalé.
| Q | Dernière alerte | laissée vide, remplie par le script |

Chaque matin, le script lit les retours de pharmacie (nombre de boîtes rapportées, nouvelle ordonnance),
met le stock à jour, resynchronise le formulaire avec la liste des médicaments, puis envoie les alertes
(au plus une tous les 3 jours par médicament). Le vendredi, l'aidant reçoit un récapitulatif.
Les lignes dont le médicament commence par « Exemple » sont ignorées.
Saisissez toujours la vraie date de comptage, jamais une date future : l'estimation en dépend.

### Page « Aujourd'hui »

Le Doc est réécrit toutes les heures de 6h à 21h. Il contient :
- la date ;
- la météo, avec un bandeau quand la pluie est probable entre 8h et 20h (probabilité de 50 % ou plus, ou 0,5 mm) ;
- un rappel « pharmacie à prévoir » sans nom de médicament ;
- les demandes du jour, les rappels menus et courses ;
- les passages (agenda et RDV hebdomadaires) et le menu du jour ;
- à partir de 17h, les passages du lendemain, pour que l'aide du soir sache qui vient le matin ;
- les tâches, rangées en Matin, Soir, Dans la journée et Au besoin.

Règles lues dans la Sheet des tâches (colonnes Tâche, Récurrence, Jour fixe, Période, Note) :
- **Récurrence :** `quotidienne`, `… par jour`, `hebdomadaire` ou `… par semaine` avec le ou les jours
  (« lundi », « mardi, vendredi »), `mensuel` ou `… par mois` avec le rang (« 1er et 3e mercredi »),
  `on demand` ou `au besoin`.
- **Période :** `matin`, `soir`, `matin et soir`, sinon « Dans la journée ».
- **Note :** `automne-hiver` ou `printemps-été` limite la tâche à la saison. Toute autre note s'affiche entre parenthèses.
- Une règle non comprise est ignorée et signalée dans le journal du workflow.

### Demandes ponctuelles

Le formulaire a deux questions : « Qu'y a-t-il à faire ? » (à dicter) et « Pour quand ? » (aujourd'hui, demain,
cette semaine). La demande apparaît sur la page au passage suivant et une copie part par mail.
« Cette semaine » reste affiché jusqu'au dimanche. Une demande « Aujourd'hui » envoyée après 20h reste affichée
le lendemain. Pour retirer une demande : cocher « Masquer » dans la Sheet.

**Raccourci Siri :** le journal du premier passage donne l'adresse `…/formResponse` et l'identifiant
`entry.…` de la question. Dans l'app Raccourcis : « Dicter le texte », puis « Obtenir le contenu de l'URL »
en méthode POST, corps « Formulaire », un champ `entry.…` qui reçoit le texte dicté.

### Tâches cochées (facultatif)
En haut de la page « Aujourd'hui », un lien « Laisser un mot à la suivante, ou cocher ce qui est fait » ouvre le formulaire
**« Relève — Tâches faites »** : les tâches du jour encore à faire, en cases à cocher, par moment de la journée,
plus « Encore à faire » et « Demandes ». Cocher est **facultatif et anonyme** : aucun nom n'est demandé, et Relève ne garde que la tâche et le jour où elle
a été cochée, ni l'heure ni la personne. Ce n'est pas un outil de contrôle de qui fait quoi. On peut envoyer autant
de fois qu'on veut. Au passage suivant, les tâches cochées apparaissent barrées (☑) sur la page.

- Une tâche à jour fixe (draps le lundi…) pas cochée passe le lendemain dans « Encore à faire », jusqu'à être
  cochée ou jusqu'à ce que la même tâche revienne à sa date (7 jours au plus). Une demande pas cochée reste affichée
  de la même façon, et une demande cochée est masquée dans la Sheet des demandes.
- **Le report ne joue que les jours où quelqu'un a coché au moins une fois.** Un jour sans aucune case cochée ne
  reporte rien : celles qui préfèrent ne pas cocher ne créent pas de liste « en retard ».
- Les tâches quotidiennes et « au besoin » ne sont jamais reportées.
- **Un mot pour l'auxiliaire suivante** : la première question du formulaire, libre et facultative (« le linge est
  à étendre »). Le mot s'affiche en bandeau « 📝 Mot de la relève » en haut de la page, et dans la question « Demandes »
  pour être coché une fois fait. Il disparaît au plus tard le lendemain soir. Il est rangé dans la Sheet des demandes
  (Pour quand = « Prochain passage »).
- Les coches sont rangées dans l'onglet *Suivi* de la Sheet « Relève — Demandes » (créé au premier passage).

Secret : `SUIVI_FORM_ID` (formulaire vide partagé en Éditeur avec le compte de service).

### Menus et courses

À chaque passage de la page, `menus.py` :
1. lit les réponses du formulaire « Menus » et les range dans l'onglet *Menus* de la Sheet Recettes ;
2. prépare, une fois pour toutes, trois propositions de plat pour aujourd'hui et les cinq jours suivants.
   Un seul plat par jour, mangé le midi. Le soir, ce sont les restes si le plat est prévu pour quatre
   (colonne « Restes prévus » à Oui), sinon un soir léger (soupe, jambon, fromage…).
   Les propositions respectent la saison et écartent les plats mangés depuis moins de 10 jours. Elles favorisent
   les plats souvent choisis et comptent au moins un plat avec des pommes de terre. Quand l'agenda ne montre
   aucun passage à midi, les plats rapides passent en priorité ;
3. Les colonnes « Goût … » de l'onglet *Recettes* (une par personne : J'adore, J'aime bien, Bof, Je n'aime pas)
   pèsent dans le tirage : un plat adoré revient plus souvent, un plat peu aimé plus rarement. Il n'est écarté
   que si tout le monde a répondu « Je n'aime pas » (une case vide compte comme neutre) ;
   les plats « Dîner » de la banque ne sont pas proposés automatiquement : passez-les en « Les deux » pour qu'ils le soient ;
3 bis. Les desserts (« Dessert » dans la colonne Repas) ont leur propre question : quatre idées par semaine, à cocher.
   Chaque dessert choisi est prévu sur un des jours suivants (un tous les deux jours), ajouté aux courses et affiché
   sur la page le jour venu (onglet *Desserts*) ;
4. remet le formulaire à jour : une question par jour, « On verra le jour même », « Autre » pour une idée libre,
   et une case « La commande drive est passée » qui sort les repas choisis de la liste de courses ;
   Une idée dictée dans « Autre » est rapprochée de la banque (« saucisse purée » donne « Saucisses de Toulouse »,
   fautes de frappe comprises). Si aucune recette ne correspond, l'idée est gardée telle quelle, apparaît dans la
   liste de courses « hors banque », et un mail signale la recette la plus proche ;
5. réécrit le Doc « Courses » : ingrédients additionnés et triés par rayon, puis les basiques,
   les articles à vérifier et les repas de secours ;
6. ajoute à la page le menu du jour avec les étapes, et des rappels : menu à choisir pour les trois jours qui viennent,
   courses du jour ou du lendemain pas commandées, aucune commande depuis 7 jours.

Les onglets *Propositions*, *Menus*, *Desserts*, *Formulaire*, *Réponses* et *Commandes* se créent au premier passage.
La banque fournie compte 30 classiques français. Ajoutez vos plats de famille, adaptez les quantités
(colonne « Portions »), et décochez « Actif » pour retirer un plat sans l'effacer.
La colonne « Textures possibles » sert à noter les plats qui se mixent, si la déglutition devient difficile.
Demandez conseil à l'équipe soignante.

### Drive

Dans le Gmail qui reçoit les confirmations du drive, un filtre les transfère vers l'adresse du planning
(`PLANNING_TO`). À chaque passage de la page, `drive.py` lit seulement le numéro de commande, le jour et le créneau,
et ajoute une demande « Récupérer les courses au Drive » pour ce jour-là. Une nouvelle confirmation de la même
commande met le créneau à jour ; un mail d'annulation la retire. Le format lu est celui de Carrefour Drive :
pour une autre enseigne, adaptez la recherche et l'expression `CRENEAU`.

### Sélection télé

Chaque dimanche, `tele.py` envoie un mail avec un film pour chaque soir de la semaine, pris sur les plateformes
à la demande (Netflix, Prime Video, Canal+ : modifiables en tête du script), deux séries à commencer, et les trois
meilleurs programmes de la TNT de la semaine, à revoir en replay. Les données viennent de TMDB (films, séries,
plateformes, âge conseillé) et du guide TV public [xmltvfr.fr](https://xmltvfr.fr).

Les goûts sont dans `gouts_ecran.json` : une note par genre, quelques préférences (violence, durée…), et des
**favoris** qui servent de point de départ (« Dans la veine de … »). Le fichier fourni est un exemple : remplacez-le.
Les genres violents, l'horreur et les films interdits aux moins de 16 ans sont écartés. Les titres déjà proposés
sont gardés dans `ecran_historique.json`, que le workflow enregistre dans le dépôt. Pour ce fichier, ajoutez
`!ecran_historique.json` au `.gitignore` de votre copie privée.

Lancez d'abord le workflow en mode `test` : le mail part seulement à `NOTIFY_TO`.

### Notifications

Installez l'application **ntfy** (iPhone, Android) sur le téléphone, puis abonnez-vous au canal choisi dans
`NTFY_TOPIC`. Relève envoie une notification quand une alerte pharmacie part, et quand un nouveau mot de la relève
arrive sur la page (toucher la notification ouvre la page). Les notifications passent par le serveur public
ntfy.sh : elles ne contiennent jamais de nom de médicament ni de détail de santé. Le nom du canal sert de mot
de passe : choisissez-le long et aléatoire.

### Widget iPhone

`exemples/widget-ios/Releve.js` est un script pour l'app gratuite **Scriptable**. Remplacez `ID_DU_DOC_AUJOURDHUI`
par l'identifiant du Doc, copiez le script dans Scriptable, lancez-le une fois, puis ajoutez un widget Scriptable
sur l'écran d'accueil (petit, moyen ou grand) ou l'écran verrouillé et choisissez ce script. Il affiche le passage
en cours ou le prochain, la journée de 8h à 21h en un trait, le mot de la relève, les passages de demain le soir,
le menu et les demandes. Sans réseau, il garde la dernière page lue. Le Doc doit être partagé par lien (Lecteur).

### Couleur Tempo

Pour les foyers à l'option Tempo d'EDF. `tempo.py` lit la couleur du jour et de demain, sans compte ni clé,
chez api-couleur-tempo.fr (relais de l'API RTE), avec calendrier-tempo.fr en secours. La couleur de demain
est connue le matin (10h30 au plus tard). Sur la page : une ligne discrète les jours bleus et blancs, un bandeau
les jours rouges (« lessive, lave-vaisselle, four après 22h si possible »), et la veille d'un jour rouge.
Une notification part la veille d'un jour rouge, une seule fois (la date est notée dans un onglet masqué
« État » de la Sheet Demandes). Aucun conseil sur le chauffage : c'est un choix à faire avec la famille.
Si les deux sources sont en panne, la page s'écrit sans la couleur.

### Ma page

Les formulaires Google sont denses : petites cases serrées, défilement, clavier. Pour une personne qui a du mal
à viser, taper ou faire défiler, `exemples/ma-page/` est une petite application Web Apps Script :
- **Ma journée** : qui vient, le menu, les demandes et les tâches du jour, cochées ou non (lecture seule) ;
- **Choisir les repas** : un jour, puis un plat parmi trois, d'un toucher ;
- **Demander quelque chose** : six demandes toutes prêtes, puis « pour quand », soit deux touchers ;
  « Autre chose… » ouvre un grand champ à dicter.

Boutons de 88 px au moins, bien espacés, texte de 22 à 32 px : la page reste utilisable au doigt, au Contrôle
vocal d'iOS ou en commande du regard. Elle remplit les formulaires Menus et « Ajouter une tâche » : les scripts
Python n'ont rien à changer. Installation pas à pas dans `exemples/ma-page/INSTALLATION.md`. La première
ouverture de « Ma journée » demande une autorisation (« se connecter à un service externe ») : exécuter
une fois `journee` dans l'éditeur, puis publier une nouvelle version.

## Données et vie privée

- Les données restent dans votre compte Google. Le dépôt GitHub ne contient que le code. Gardez-le **privé** :
  les journaux des workflows peuvent afficher des noms de plats, de tâches ou de médicaments.
- Les secrets (clé du compte de service, mot de passe d'application) ne vont que dans les secrets GitHub.
  `.gitignore` exclut les `*.json`, `*.pdf` et `*.ics`.
- Les pages ouvertes par QR code sont lisibles par toute personne qui a le lien. N'y mettez rien de médical :
  la page « Aujourd'hui » ne cite jamais un médicament.
- Les formulaires ne demandent aucune donnée d'identité.

## Pistes pour la suite

- Un écran e-ink (par exemple TRMNL) dans l'entrée, qui affiche la page « Aujourd'hui » à la place du Doc.
- Un Raspberry Pi avec Home Assistant pour piloter un lit médicalisé ou la mise en veille de la télé.
- Un pointage des passages par QR code.

## Licence

[MIT](LICENSE). Vous pouvez reprendre, modifier et redistribuer ce code librement.
