# Relève — Ma page : installation (15 minutes)

Une page à gros boutons pour choisir les repas et faire une demande.
Elle remplit les formulaires Menus et « Ajouter une tâche » habituels : rien ne change côté scripts.

## 1. Créer le projet
1. Sur l'ordinateur, ouvrir https://script.google.com avec le compte Google (celui qui possède les formulaires).
2. **Nouveau projet**, le renommer « Relève — Ma page ».
3. Remplacer le contenu de `Code.gs` par celui du fichier `Code.gs`.
4. Ajouter la page HTML :
   1. Dans la colonne de gauche, en face du titre **Fichiers**, cliquer sur le **+**.
   2. Dans le petit menu, choisir **HTML**.
   3. Un nouveau fichier apparaît sous `Code.gs`, son nom est sélectionné. Taper `Index`, avec une majuscule
      et **sans** `.html` (l'éditeur l'ajoute tout seul), puis **Entrée**. La liste affiche alors `Index.html`.
   4. Le fichier s'ouvre avec quelques lignes de modèle (`<!DOCTYPE html>`…). Tout sélectionner
      (**Cmd + A**) et effacer.
   5. Sur le Mac, ouvrir `Index.html` (celui du zip) avec un éditeur de code (VS Code), ou avec TextEdit
      (clic droit → Ouvrir avec → TextEdit). Tout sélectionner, copier, et coller dans l'éditeur Apps Script.
      Si TextEdit affiche des boutons au lieu du code : TextEdit → Réglages → Ouvrir et enregistrer →
      cocher « Afficher les fichiers HTML en tant que code HTML », puis rouvrir le fichier.

   Le nom compte : le script cherche exactement `Index`. Si la liste affiche `Index.html.html` ou `index.html`,
   cliquer sur les **⋮** à droite du fichier → **Renommer** → `Index`.
5. Enregistrer (icône disquette).

## 2. Publier la page
1. **Déployer** → **Nouveau déploiement** → roue dentée → **Application Web**.
2. Exécuter en tant que : **Moi**. Qui a accès : **Tout le monde**.
3. **Déployer**, puis autoriser l'accès (« Paramètres avancés » → « Accéder à Relève — Ma page » si Google avertit).
4. Copier l'**URL de l'application Web** (elle finit par `/exec`).

« Tout le monde » veut dire : toute personne qui a ce lien, sans compte Google.
Le lien est long et impossible à deviner ; ne le diffusez pas. La page ne montre que des plats et permet d'ajouter une demande.

## 3. Sur le téléphone ou la tablette
1. Ouvrir l'URL dans **Safari** (iPhone, iPad) ou **Chrome** (Android).
2. iPhone : **Partager** → **Sur l'écran d'accueil**. Android : menu **⋮** → **Ajouter à l'écran d'accueil**. Nommer « Relève ».
3. Une icône s'ajoute : un toucher ouvre la page.

Google affiche un petit bandeau en haut (« Cette application a été créée par un utilisateur de Google Apps Script ») : c'est normal, on ne peut pas l'enlever.

## 4. Modifier les demandes toutes prêtes
Dans `Code.gs`, liste `DEMANDES_PRETES` (6 au plus). Après modification : **Déployer** → **Gérer les déploiements** →
crayon → Version : **Nouvelle version** → Déployer. L'URL ne change pas.

## Ce qui se passe quand elle touche un bouton
- Repas : la réponse arrive dans le formulaire Menus, comme si elle l'avait rempli. Le choix apparaît sur la page du jour au passage suivant.
- Demande : la réponse arrive dans « Ajouter une tâche » ; le script `relancer()` (exemples/apps-script/horloge.gs) relance la page du jour tout de suite.
