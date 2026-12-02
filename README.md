# NAS Market Watch 1.0.0

Projet Python indépendant de l’ancien paperbot. Interface française sur le port **8080**, watchlist persistante, seuils manuels et alertes Telegram. Aucun backtest, achat ou ordre de vente n’est exécuté.

## Installation Synology (Container Manager / Docker Compose)

1. Décompresser ce dossier dans `/volume1/docker/nas_market_watch` (adapter le volume).
2. En SSH, depuis ce dossier :

```sh
cp .env.example .env
mkdir -p data
sudo chown 1000:1000 data
sudo chmod 750 data
```

3. Modifier `.env` avec un éditeur texte :

```dotenv
TELEGRAM_BOT_TOKEN=le_token_de_votre_bot
TELEGRAM_CHAT_ID=votre_chat_id
WEB_PASSWORD=un_mot_de_passe_pour_la_page
```

Les valeurs Telegram de votre ancien projet peuvent être réutilisées. Le mot de passe web est facultatif sur un réseau local de confiance ; l’identifiant est `admin`. Les caractères `$` des mots de passe doivent être protégés selon les règles Compose : mettre la valeur entre apostrophes dans `.env`. Ne pas partager ce fichier.

4. Démarrer :

```sh
sudo docker compose up -d --build
sudo docker compose logs --tail=50 market-watch
```

5. Ouvrir **http://IP_DU_NAS:8080**. Cliquer sur **Tester Telegram**, puis ajouter par exemple `STMPA.PA`, marché Paris, avec vos deux seuils.

Avec Container Manager, on peut aussi créer un projet à partir de ce dossier et de `compose.yaml`, après préparation de `.env` et des permissions du dossier data. Un ancien DSM peut nécessiter la commande `docker-compose` à la place de `docker compose`.

Si le port 8080 est déjà occupé (par exemple par l’ancien bot), arrêter le service qui l’utilise ou modifier le port de gauche dans `"8080:8080"`. Aucun service existant n’est arrêté par ce projet. L’image tourne avec UID/GID 1000:1000. En cas de refus d’écriture, vérifier également les ACL du dossier partagé DSM. Le premier build nécessite Internet et prend quelques minutes. Cibles : NAS x86_64 ou ARM64 avec Docker et images Python compatibles.

## Fonctionnement

- Ajouter, modifier ou supprimer les tickers depuis la page. **Enregistrer** applique immédiatement la configuration persistante, sans redémarrage ni modification d’une tâche DSM.
- Un seul processus contient le serveur web et le planificateur. Ne pas lancer plusieurs réplicas sur la même base.
- Le planificateur vérifie les valeurs toutes les 10 minutes, alignées sur `:00`, `:10`, etc. Un ajout ou une modification réveille aussi le moniteur. Les appels réseau étant séquentiels, le contrôle d’une longue liste peut prendre plusieurs secondes ou minutes ; aucun cycle ne se chevauche.
- Les calendriers de Paris (par défaut), Amsterdam, Bruxelles, Francfort, Londres et Milan proviennent de `exchange-calendars`. Ils prennent en compte week-ends, jours fériés, séances raccourcies et changements d’heure. Choisir la place correspondant réellement au ticker ; un calendrier incorrect peut empêcher ou décaler les alertes. Le projet ne valide pas automatiquement cette correspondance.
- Les alertes sont limitées à la séance normale définie par le calendrier. Les enchères ou séances étendues ne sont pas un objectif de surveillance. Après la clôture, le moniteur fait également une actualisation entre +20 et +45 minutes pour récupérer la clôture définitive, sans alerte. Au démarrage et sur demande manuelle, il rafraîchit les données même hors séance.
- Source gratuite Yahoo Finance : dernier cours coté (`regularMarketPrice`) et son horodatage, plus dernière bougie quotidienne d’une séance terminée depuis au moins 20 minutes. La clôture affichée est non ajustée et porte sa date. Elle ne sert pas au déclenchement : c’est le dernier cours disponible qui est comparé aux seuils.
- L’interface montre la devise/unité. Les seuils doivent être dans cette même unité : **GBp signifie pence**, et non livres sterling. Il n’y a pas de conversion monétaire.
- Alerte basse si `cours < seuil bas`, haute si `cours > seuil haut` ; l’égalité ne déclenche pas d’alerte. La première observation hors seuil déclenche aussi une alerte.
- Pas de répétition tant que le titre reste dans la même zone. Le retour observé entre les seuils réarme l’alerte ; un passage direct de la zone basse à la zone haute déclenche l’alerte haute. Cet état survit aux redémarrages et au changement de journée.
- Modifier réellement les seuils ou le marché réarme la surveillance. Enregistrer les mêmes valeurs ne la réarme pas. Supprimer un ticker arrête sa surveillance ; le réajouter crée une nouvelle surveillance.
- Les erreurs réseau/Telegram apparaissent sur la page. Une alerte non confirmée est retentée lors du prochain contrôle valide, si la situation justifie encore une alerte. Si le cours revient dans la zone entre-temps, aucune alerte périmée n’est envoyée. Un doublon reste possible si Telegram accepte un message mais que sa réponse réseau se perd, ou en cas d’arrêt brutal au moment de la sauvegarde.
- Les 500 dernières alertes sont conservées ; les 20 plus récentes sont consultables sur la page.
- La page se recharge après 60 secondes si aucun champ n’a été modifié. Une saisie non enregistrée suspend ce rechargement pour ne pas effacer votre travail.

## Configurer Telegram

Si vous avez déjà token et chat ID, réutilisez-les. Sinon :

1. Dans Telegram, créer un bot avec **@BotFather**, commande `/newbot`, et conserver son token.
2. Ouvrir une conversation avec ce bot et lui envoyer `/start`.
3. Depuis votre ordinateur, consulter `https://api.telegram.org/bot<VOTRE_TOKEN>/getUpdates` en remplaçant le placeholder, puis relever `message.chat.id`. Ne pas partager cette URL. Un autre programme qui consomme déjà les updates ou un webhook peut empêcher cette méthode ; utiliser alors le chat ID de votre configuration existante.
4. Renseigner `.env`, puis `sudo docker compose up -d --force-recreate`.
5. Cliquer sur **Tester Telegram** depuis la page.

Pour un groupe, ajouter le bot et utiliser l’identifiant du groupe (souvent négatif). L’application utilise uniquement `sendMessage`, pas `getUpdates` en continu ; elle peut donc partager le bot avec une application existante qui reçoit les messages. Les sujets de forum Telegram ne sont pas pris en charge dans cette version.

## Exploitation et sauvegarde

```sh
# Arrêter / démarrer
sudo docker compose stop
sudo docker compose start
# Mettre à jour après remplacement du code (conserver .env et data)
sudo docker compose up -d --build
```

Sauvegarder **le dossier data et .env**. Pour une copie cohérente de la base SQLite, arrêter temporairement le conteneur pendant la sauvegarde. `data/watchlist.sqlite3` contient les tickers, seuils, cours, états d’alertes et historique ; `data/session.key` permet de conserver les sessions web. Rien n’est écrit dans le code source.

Utilisation prévue sur votre réseau local. Pour un accès distant, utiliser votre VPN ou un reverse proxy HTTPS avec authentification, pas une redirection publique du port 8080. L’authentification Basic seule ne chiffre pas HTTP. Les formulaires ont une protection CSRF et les chaînes affichées sont échappées.

## Limites explicites

Yahoo est une source non contractuelle : cours parfois différés, interruptions et limites de débit possibles. Une cotation de plus de **25 minutes**, future ou extérieure à la séance courante n’est jamais utilisée pour une alerte. Une cotation différée de moins de 25 minutes peut l’être : ce n’est donc pas une surveillance temps réel garantie. Un franchissement survenu puis annulé entre deux relevés peut être manqué. Un ticker illiquide peut ne pas avoir de nouvelle cotation, même pendant une séance ouverte. Le prix de clôture reste affiché avec sa date tant qu’aucune nouvelle clôture n’est disponible. Les changements exceptionnels de calendrier nécessitent une mise à jour de la dépendance.

Les alertes indiquent simplement que **vos seuils** sont franchis ; elles ne vérifient ni portefeuille ni position détenue. Aucun ordre, aucune connexion à un courtier.

## Validation de cette livraison

14 tests automatisés : franchissements stricts, réarmement, redémarrage, modification/suppression pendant une requête, suppression puis réajout, cours périmés/futurs, échec et reprise Telegram, validation des paramètres, calendriers/fériés/heure d’été, séparation clôture/cours du jour, rafraîchissement hors séance et formulaires web/CSRF. Test de récupération réelle de STMPA.PA réussi le 1er décembre 2026. Pas d’envoi Telegram réel effectué, faute d’identifiants ; le bouton permet ce contrôle sur votre NAS. Image Docker non exécutée dans l’environnement de préparation ; application et dépendances testées directement sous Python.

Pour lancer les tests localement (Python 3.12 ou ultérieur) :

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
```

Sources : [Telegram Bot API](https://core.telegram.org/bots/api#sendmessage), [calendriers Euronext](https://www.euronext.com/en/trading/trading-hours-holidays), [exchange_calendars](https://github.com/gerrymanoim/exchange_calendars).
