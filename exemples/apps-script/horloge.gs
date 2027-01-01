/**
 * Relève — horloge Apps Script.
 *
 * GitHub Actions saute souvent les tâches planifiées (cron) des dépôts gratuits.
 * Cette horloge, installée dans un projet Apps Script (par exemple celui du formulaire
 * « Relève — Ajouter une tâche »), lance les workflows elle-même :
 *   - horloge()  : toutes les heures de 6h à 21h, la page du jour et le planning ;
 *                  à 8h, la pharmacie ; le dimanche à 10h, la sélection télé.
 *   - relancer() : à chaque réponse d'un formulaire, la page du jour tout de suite.
 *
 * Installation :
 *   1. Remplacez PROPRIETAIRE et DEPOT ci-dessous.
 *   2. Créez sur GitHub un jeton « fine-grained » limité à ce dépôt, avec la permission
 *      Actions : lecture et écriture. Dans Apps Script : Paramètres du projet → Propriétés
 *      du script → ajoutez GITHUB_TOKEN avec ce jeton. Ne le collez jamais dans le code.
 *   3. Déclencheurs (icône réveil) : horloge → « Déclencheur horaire », toutes les heures ;
 *      relancer → « À partir du formulaire », « Lors de l'envoi du formulaire ».
 *      Le même relancer() peut être installé sur le formulaire « Relève — Tâches faites ».
 */
const PROPRIETAIRE = 'votre-compte';
const DEPOT = 'votre-depot-prive';
const FUSEAU = 'Europe/Paris';

function lancer_(workflow, entrees) {
  const jeton = PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN');
  const r = UrlFetchApp.fetch(
    `https://api.github.com/repos/${PROPRIETAIRE}/${DEPOT}/actions/workflows/${workflow}/dispatches`, {
      method: 'post',
      contentType: 'application/json',
      headers: { Authorization: 'Bearer ' + jeton, Accept: 'application/vnd.github+json' },
      payload: JSON.stringify({ ref: 'main', inputs: entrees || {} }),
      muteHttpExceptions: true,
    });
  if (r.getResponseCode() !== 204) console.log(workflow + ' : ' + r.getResponseCode() + ' ' + r.getContentText());
}

function horloge() {
  const h = +Utilities.formatDate(new Date(), FUSEAU, 'H');
  const jour = Utilities.formatDate(new Date(), FUSEAU, 'u'); // 7 = dimanche
  if (h < 6 || h > 21) return;
  lancer_('planning.yml');          // le planning relance la page du jour quand il a fini
  if (h === 8) lancer_('pharmacie.yml');
  if (jour === '7' && h === 10) lancer_('tele.yml', { mode: 'envoi' });
}

function relancer() {
  lancer_('aujourdhui.yml');
}
