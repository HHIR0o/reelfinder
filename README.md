# ReelFinder

Une PWA personnelle pour identifier les morceaux présentés dans des Reels Instagram
et ouvrir une recherche Spotify, sans compte Spotify ni base distante.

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
Le backend limite chaque Actor à 0,15 USD et recherche d'abord 5 commentaires puis
10 au maximum si nécessaire ; le second appel peut récupérer à nouveau les cinq premiers.
Les crédits gratuits
peuvent être épuisés, et les services tiers peuvent changer de conditions.
Il vérifie le plan Apify Free et le plafond mensuel de 5 USD avant chaque appel,
et bloque l'analyse Gemini tant que GEMINI_FREE_CONFIRMED=true n'a pas été
configuré. Cette confirmation manuelle ne détecte pas un changement ultérieur
de facturation Gemini : conserver le projet sans compte de facturation.
Le serveur limite aussi la création à 5 analyses par 24 h par processus (réinitialisé
si le serveur redémarre). Ce n'est pas une garantie budgétaire durable.

## 3. Téléphone

Ouvrir GitHub Pages, cliquer sur Réglages, saisir l'adresse HTTPS du service Render
et le même code APP_ACCESS_KEY, puis Tester la connexion. Le code est conservé dans
le stockage local de l'appareil (pas dans le dépôt). Installer sur l'écran d'accueil :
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

Le bouton « Essayer un exemple » montre des résultats fictifs, sans requête réseau ni sauvegarde.
Pour un essai réel, utiliser un Reel public dont on connaît déjà les titres :
1. collé seulement ; vérifier le statut de la vidéo, description, commentaires et résultats ;
2. si l'accès échoue, importer le MP4/MOV (20 Mo maximum) et coller les commentaires ;
3. cliquer Spotify et vérifier les titres ; les liens sont des recherches et ne garantissent pas la fiche exacte.
4. contrôler la bibliothèque, le marquage et l'export.

L'analyse intelligente privilégie le titre audio nommé dans les métadonnées Instagram
(notamment musicInfo.song_name et musicInfo.artist_name), puis la description et les
commentaires inclus dans la première extraction. Elle télécharge la vidéo uniquement
si les indices ne suffisent pas, puis recherche 5 commentaires et jusqu'à 10 au besoin.
Elle peut manquer des titres supplémentaires lorsque les indices semblent complets.
Le backend utilise l'oEmbed officiel pour la description lorsqu'elle est disponible,
et une intégration facultative de l'Actor Apify Instagram Scraper pour les données
publiques. Les commentaires et les réponses peuvent être partiels et Instagram
peut bloquer l'accès. Gemini traite l'audio, le texte vidéo et le contexte, mais ne
remplace pas un moteur d'empreintes musicales ; les suppositions fondées uniquement sur
le son ne sont pas ajoutées aux résultats. Le crédit audio Instagram est conservé sans
modification par Gemini, mais ne garantit pas la disponibilité du titre sur Spotify.
Aucun résultat n'est simulé en mode réel.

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
