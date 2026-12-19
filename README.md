# ReelFinder

Une PWA personnelle pour identifier les morceaux présentés dans des Reels Instagram
et ouvrir une fiche Spotify précise ou une recherche de secours, sans compte Spotify ni base distante.

## 1. GitHub Pages

Dans **Settings → Pages**, sélectionner **Deploy from a branch → main → /docs → Save**.
Adresse prévue : https://hhir0o.github.io/reelfinder/

## 2. Render (offre Free)

Créer un Web Service Python à partir de ce dépôt, branche `main`, root directory `backend`,
build command `pip install -r requirements.txt`, start command
`uvicorn main:app --host 0.0.0.0 --port $PORT`, health check `/health`.
Choisir exclusivement l'instance **Free** (pas de base ni de disque payant).

Dans Environment, configurer :

| Variable | Valeur |
|---|---|
| FRONTEND_ORIGINS | https://hhir0o.github.io |
| APP_ACCESS_KEY | Chaîne aléatoire personnelle de 16 caractères minimum |
| GEMINI_API_KEY | Clé privée Google AI Studio |
| GEMINI_MODEL | gemini-3.1-flash-lite (ou modèle gratuit multimodal disponible sur ton compte) |
| GEMINI_FREE_CONFIRMED | true uniquement après vérification manuelle que le projet Gemini est Free et sans facturation |
| ENABLE_APIFY | false par défaut : true uniquement après vérification des autorisations de collecte |
| APIFY_TOKEN | Clé Apify si collecte autorisée et activée |

Ne jamais publier les clés dans GitHub ni les communiquer dans le chat. Les saisir directement
dans les variables d'environnement Render. Sur https://aistudio.google.com/api-keys,
créer une clé dans un projet éligible à l'offre gratuite, sans activer de facturation.
Si Apify est utilisé, rester sur son offre gratuite sans facturation supplémentaire,
vérifier que la méthode de collecte est autorisée par Instagram, puis ajouter le token.
Le backend limite chaque Actor à 0,15 USD et effectue une seule collecte des
informations du Reel. Aucun commentaire n'est recherché ni envoyé à Gemini.
Si la vidéo n'est pas récupérable, l'analyse est signalée comme incomplète
(plutôt qu'un résultat vide trompeur). Au plus trois adresses vidéo explicites
de la même réponse Apify sont vérifiées, sans nouvelle collecte ; un refus
d'accès ou une limitation arrête les tentatives. Une vidéo MP4/MOV de 100 Mo
maximum peut être importée sans lien Instagram pour éviter une autre collecte.
Un téléchargement peut être retenté une fois sur la même adresse en cas de panne
transitoire. Si le CDN fournit un validateur HTTP, la reprise utilise Range et
If-Range ; sinon elle recommence le téléchargement. Un refus (401, 403 ou 429)
arrête les tentatives. Une redirection n'est suivie que vers un CDN Meta autorisé.
Après un échec transitoire, le bouton « Réessayer le téléchargement » permet
une reprise manuelle bornée dans les 30 minutes, sans relancer Apify. Les logs
n'affichent que le statut technique, le code HTTP éventuel et le volume reçu.
Les vidéos de plus de 20 Mio et jusqu'à 100 Mio sont traitées depuis des fichiers
temporaires (audio et images extraits de l'original, envoi direct via Gemini Files API
si l'analyse complète est nécessaire). Elles ne sont ni compressées ni chargées
intégralement en mémoire. Les fichiers sont nettoyés lorsque l'analyse se termine
ou que l'état temporaire de continuation est libéré. La limite de durée de
l'échantillonnage reste fixée à 180 secondes.
Les journaux serveur ne contiennent que l'identifiant technique du job, son
issue, le statut de récupération et le nombre de titres, sans liens ni titres.
Les résultats incomplets dus à une récupération impossible ne sont pas mis en cache.
Les crédits gratuits
peuvent être épuisés, et les services tiers peuvent changer de conditions.
Il vérifie le plan Apify Free et le plafond mensuel de 5 USD avant chaque appel,
et bloque l'analyse Gemini tant que GEMINI_FREE_CONFIRMED=true n'a pas été
configuré. Cette confirmation manuelle ne détecte pas un changement ultérieur
de facturation Gemini : conserver le projet sans compte de facturation.
La limite fixe de cinq analyses a été supprimée. Le serveur conserve une analyse à
la fois et la vérification Apify avant chaque extraction. En cas de quota Gemini
ou de crédits Apify insuffisants, la file est suspendue ; la reprise est manuelle
pour éviter les appels répétés. Le réglage facultatif « Limite personnelle » (0 =
illimité) compte les tentatives de nouvelles analyses sur 24 h glissantes, dans le
stockage local de chaque appareil ; il ne s'applique ni au cache ni aux reprises
d'une analyse déjà lancée. Ce n'est pas un plafond de facturation global.

## 3. Téléphone

Ouvrir GitHub Pages. Le propriétaire utilise le code APP_ACCESS_KEY existant ;
les invités utilisent un code généré dans les réglages du propriétaire. Créer
un mot de passe local, puis ajouter les clés personnelles si nécessaire et cliquer
sur Tester la connexion dans Réglages. Le serveur HTTPS est fixé dans config.js.
Le coffre de clés est chiffré sur l'appareil. Installer sur l'écran d'accueil :
Safari → Partager → Sur l'écran d'accueil, ou Android → menu Chrome → Installer.

### Partager directement depuis Instagram (Android)

Installer ReelFinder comme application PWA avec Chrome. Dans Instagram, ouvrir Partager,
puis le menu de partage externe (selon la version : « Partager via » ou « Plus »),
choisir ReelFinder. Le lien est extrait du texte reçu et prérempli, sans analyse automatique.
Appuyer sur « Analyser le Reel » pour confirmer. La fonctionnalité exige un navigateur
Android compatible avec Web Share Target. En cas d'absence après une mise à jour,
attendre l'actualisation du manifeste et, si nécessaire, réinstaller la PWA après
avoir exporté la bibliothèque. Tester le traitement hors réseau : `node tests/test_share.js`.

## 4. Tests de fonctionnement

Pour un essai réel, utiliser un Reel public dont on connaît déjà les titres :
1. coller le Reel ; vérifier le statut du crédit Instagram, ShazamIO, images et vidéo complète ;
2. si l'accès échoue, importer le MP4/MOV (100 Mo maximum) et coller la description si nécessaire ;
3. cliquer sur Spotify : « direct » ouvre la fiche exacte, « recherche » ouvre la recherche de secours.
4. contrôler la bibliothèque, le marquage et l'export.

ReelFinder 1.7.0 : récupération du crédit audio et de la description Instagram, puis
extraction locale de l'audio et des images du Reel par FFmpeg. ShazamIO reconnaît les
morceaux réellement joués dans au maximum 8 extraits de 12 secondes, sans tentative
de contournement si le service refuse ou limite une requête. Gemini reçoit la piste
audio et jusqu'à 30 images échantillonnées (une toutes les 2 secondes pour les Reels
courts) dans une requête, pour repérer les titres explicitement affichés ou prononcés
et reconnaître les pochettes d'albums visibles. Un titre observé reste disponible
même lorsque l'artiste est inconnu. Une pochette associée à un titre peut étayer
une identification probable ; une pochette seule apparaît comme indice d'album,
sans ajouter de morceau supposé à la bibliothèque.
Dans les résultats récents, « Voir les images analysées par Gemini » permet
d'afficher les JPEG exacts de la requête échantillonnée et les candidats renvoyés
par Gemini avant le filtrage. Cette inspection privée et authentifiée ne déclenche
aucune nouvelle requête IA. Les images ne sont pas sauvegardées dans la bibliothèque
ni exportées : aperçu disponible en mémoire du serveur pour au plus deux analyses
récentes, pendant au maximum 30 minutes ou jusqu'au redémarrage du serveur.
Les images internes du mode vidéo complète ne sont pas retournées par Gemini.
Les titres visibles et les noms prononcés sont maintenant renvoyés dans des
champs de transcription distincts, afin que le filtre ne rejette pas un morceau
simplement parce que Gemini résume sa preuve au lieu de répéter son titre.
Une attribution d'artiste contradictoire entre deux analyses visuelles reste à vérifier.

### Nouveautés 1.7

- MusicBrainz valide les titres et artistes observés. Les relations d'enregistrement,
  ListenBrainz Labs et les liens de fournisseur ShazamIO servent à obtenir des URL
  Spotify directes. iTunes Search complète les styles et permet une recherche
  d'identifiant via les métadonnées. Sans correspondance exploitable, aucun lien
  Spotify n'est inventé. Un catalogue confirme l'existence d'un titre, pas son
  occurrence dans le Reel ni sa version audio exacte.
- L'analyse locale de transitions acoustiques adapte les extraits ShazamIO sans
  dépasser leur nombre habituel. Ces transitions sont des indices, pas des
  identifications. Les changements confirmés sont les empreintes distinctes.
- Rapide : titre Instagram et description ; intelligent : analyse progressive ;
  approfondi : vidéo complète si la requête initiale a abouti. La reprise
  du mode rapide réutilise les métadonnées déjà récupérées.
- File d'attente et cache de 100 analyses utiles (30 jours) sur l'appareil ;
  les liens sont traités un par un quand l'application est ouverte. Une erreur
  met la file en pause. Le cache est indépendant de l'historique et peut être vidé.
- Historique effaçable par swipe gauche (ou touche Suppr au clavier), avec annulation ; favoris,
  filtres d'artiste/style, vérification de la bibliothèque par lots de six et
  fusion prudente des doublons avec conservation des favoris et origines.
- Le compteur Gemini représente les requêtes et tokens rapportés à ReelFinder
  dans les dernières 24 heures du processus Render, pas le quota global officiel.
  Le solde Apify est relevé au moment de la vérification des réglages.

### Nouveautés 1.7.1

- Suppression de l'exemple fictif et du bouton de suppression visible ; le swipe
  vers la gauche conserve l'annulation.
- Lien Spotify direct en vert ; recherche Spotify de secours en contour neutre.
- Lecteur officiel Spotify pour les liens exacts, ou lecteur intégré Apple Music
  si un titre/artiste exact correspond dans iTunes Search et qu'aucun lien
  Spotify direct n'est disponible. Chargement uniquement sur « Écouter »,
  un seul lecteur à la fois, sans clé supplémentaire ni téléchargement de musique.
  La disponibilité et la durée de lecture dépendent du fournisseur et de la
  session du navigateur. Les titres non identifiés précisément n'ont pas d'extrait.

### Nouveautés 1.7.2

- Plus de plafond fixe à cinq analyses. Limite personnelle facultative,
  persistée sur l'appareil, avec compteur des lancements.
- File mise en pause sur une réponse de quota, même si Gemini a fourni
  des résultats partiels. Pas de nouvelle tentative automatique ; les morceaux
  déjà reconnus sont conservés et les étapes restantes peuvent être reprises
  si l'état temporaire du serveur existe encore.
- Une analyse provenant du cache reste consultable lorsque la file est en pause.
  Les résultats interrompus par un quota ne remplacent pas le cache complet.
L'échantillonnage local couvre au maximum 180 secondes et les extraits brefs peuvent être manqués.
La vidéo complète n'est analysée que si les indices sont insuffisants, ou à la demande
via Continuer à analyser. La reprise utilise les informations précédentes sans nouvelle
collecte Instagram ni reconnaissance ShazamIO. Elle est utilisable pendant au maximum
30 minutes si le serveur reste actif ; seuls deux états de reprise sont conservés.
Si tous les modes sont épuisés sans résultat, aucun titre n'est inventé.
Les crédits Instagram et les correspondances ShazamIO ne garantissent pas la présence
du morceau dans le catalogue Spotify. ShazamIO est une bibliothèque non officielle
sans abonnement configuré ; elle peut cesser de fonctionner et les conditions du service
doivent être respectées. Vérifier la disponibilité et les autorisations avant usage.

Render Free peut se mettre en veille (~1 minute de réveil). Les jobs sont temporaires
en mémoire, un redémarrage les perd. La PWA reprend le suivi d'un job en cours à
la réouverture si le serveur ne l'a pas perdu. L'historique final et les musiques
sont conservés dans IndexedDB sur l'appareil ; exporter régulièrement.
Les vidéos analysées sont transmises à Gemini, puis le fichier distant est supprimé
au mieux. Vérifier les conditions de confidentialité du fournisseur (notamment le
traitement des données dans l'offre gratuite) avant d'envoyer du contenu.

## Développement local

```bash
cd backend
python -m pip install -r requirements.txt
# Définir APP_ACCESS_KEY, GEMINI_API_KEY, FRONTEND_ORIGINS
uvicorn main:app --port 8000
```

Dans un autre terminal depuis la racine : `python -m http.server 8080 -d docs`.
Configurer FRONTEND_ORIGINS=http://localhost:8080 pour ce test, puis
http://localhost:8000 dans les réglages de la PWA.

Les tests unitaires hors réseau : `python -m unittest discover -s tests -v`.

### Version 1.7.3 — collaborations

La recherche MusicBrainz interroge le crédit complet et les artistes individuels.
Les variantes explicites « feat. », « ft. » et les séparateurs sont normalisées,
sans assimiler une reprise, un remix ou un artiste au nom seulement approchant.
Si ListenBrainz ne trouve pas le lien par MBID, une recherche avec le titre, le
crédit et la sortie vérifiés peut compléter le résultat. Les crédits confirmés
apparaissent dans la bibliothèque et dans le filtre des artistes. Le bouton
« Vérifier Spotify » peut retenter un titre sans relancer Gemini ni Apify.
Les résultats sans lien direct sont conservés en cache une heure, pas sept jours.

### Version 1.8.0 — accès personnel et invitations

- Le propriétaire utilise le code APP_ACCESS_KEY déjà configuré sur Render
  (une chaîne aléatoire forte, à ne jamais communiquer à un invité).
  Au premier lancement de cette version, l'ancien code enregistré localement
  est proposé pour la migration. Après création du mot de passe, il est supprimé
  de son ancien emplacement non chiffré.
- Le serveur seul signe les invitations (HMAC-SHA-256, validité 48 heures).
  Un invité reçoit un jeton limité à son espace (validité 365 jours). Il ne
  peut pas générer d'invitations, lire les analyses d'un autre espace, ni
  utiliser les clés Gemini/Apify configurées sur Render. Une seule analyse
  simultanée reste autorisée pour l'ensemble du serveur gratuit.
- Les invitations restent utilisables jusqu'à leur expiration : il n'existe
  pas de registre persistant des codes consommés sur Render Free. Une personne
  possédant le code peut le transférer pendant ces 48 heures. Changer
  APP_ACCESS_KEY invalide toutes les invitations et les jetons existants.
  Ne partager que le code d'invitation, jamais le code propriétaire.
- Au premier accès, chacun choisit son mot de passe (10 caractères minimum).
  Web Crypto chiffre le jeton et les clés API dans le navigateur avec AES-256-GCM,
  PBKDF2-SHA-256 à 600 000 itérations, sel aléatoire de 16 octets, IV unique de
  12 octets et tag d'authentification de 128 bits. Le mot de passe n'est jamais
  enregistré ni envoyé au serveur. Les clés sont déchiffrées en mémoire le temps
  de la session ; elles sont envoyées via HTTPS uniquement aux routes de
  configuration et d'analyse qui en ont besoin. Le backend les utilise
  temporairement, sans les sauvegarder, les renvoyer ou les journaliser.
  Un rechargement exige le mot de passe. Le verrouillage manuel est disponible.
- Chaque invité ajoute sa clé Gemini et son token Apify dans Réglages.
  Le propriétaire peut également remplacer ses clés en local ou laisser les
  champs vides pour utiliser ses variables Render existantes. La confirmation
  manuelle Gemini Free reste obligatoire pour chaque clé personnalisée ;
  elle ne peut pas empêcher une facturation si le compte Google est en réalité
  payant. Le contrôle automatique Apify Free et son plafond de crédits reste
  actif. Les compteurs sont séparés par espace et clé Gemini.
- Mot de passe oublié : réinitialiser localement efface le coffre (mot de passe,
  jeton, clés) mais conserve la bibliothèque et l'historique de cet appareil.
  Le propriétaire entre son code existant ; l'invité utilise une invitation
  valide. Aucun compte email ou serveur de récupération. Les bibliothèques
  ne sont pas chiffrées par ce coffre et restent dans IndexedDB sur l'appareil.
  Aucun accès aux bibliothèques des autres appareils, aucune synchronisation.
- Les clés personnelles ne sont pas incluses dans les exports de bibliothèque.
  Aucun service ou base de données supplémentaire, aucune offre payante ajoutée.
