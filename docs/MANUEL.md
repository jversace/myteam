# Manuel utilisateur de myTeam

**Version du manuel : 1.16.0** · Application : gestion de projets de développement par une équipe d'agents IA

> Ce manuel s'adresse à la personne qui **pilote** les projets (vous). Il ne décrit pas le code : pour cela, voir `CLAUDE.md`. L'historique des versions est dans [`CHANGELOG.md`](../CHANGELOG.md) et les notes de chaque version dans [`release-notes/`](../release-notes/).

## Sommaire

1. [Introduction](#1-introduction)
2. [Démarrage rapide](#2-démarrage-rapide)
3. [L'interface et ses contrôles](#3-linterface-et-ses-contrôles)
4. [Comment ça marche : les mécanismes](#4-comment-ça-marche--les-mécanismes)
5. [Cas d'usage pas à pas](#5-cas-dusage-pas-à-pas)
6. [Conseils : faire ceci plutôt que cela](#6-conseils--faire-ceci-plutôt-que-cela)
7. [Dépannage](#7-dépannage)
8. [Glossaire](#8-glossaire)

---

## 1. Introduction

**myTeam** est une application web qui vous permet de conduire un projet de développement avec une **équipe d'agents IA**. Chaque agent est une « personne » de l'équipe : il a un prénom, un **rôle** (chef de projet, architecte, développeur, testeur…), un **service IA** qui le fait « penser » (Claude, ChatGPT, Mistral, Gemini, DeepSeek, un modèle local…), des **droits** et, selon le mode choisi, sa **branche git** ou son espace de travail.

Vous restez le **responsable** : vous fixez les règles, vous répondez aux questions des agents, vous validez les décisions importantes. Les agents, eux, découpent le travail, écrivent le code, se coordonnent entre eux, se relisent mutuellement et vous rendent des comptes.

### Ce que l'application fait pour vous

| Besoin | Ce que myTeam apporte |
|---|---|
| Organiser le travail | Projets, **modules**, **tâches** arborescentes (sous-tâches, dépendances), **bugs** liés aux modules |
| Faire travailler plusieurs IA ensemble | Une équipe de rôles, un **agent principal** qui coordonne, des messages entre agents |
| Garder le contrôle | **Décisions** à valider, droits par rôle, niveaux d'autonomie, questions posées quand c'est ambigu |
| Travailler proprement avec git | Une branche par agent, **merge requests** relues par l'agent principal, **releases** publiées par vous |
| Automatiser | **Workflows** déclenchés à la demande ou à heure fixe, étapes système sans IA |
| Contrôler la qualité | **Contrôles automatiques** (tests, lint, build) lancés par l'application, vérification des tâches terminées |
| Maîtriser les coûts | Compteurs de tokens et de coût par agent, **plafond de budget**, techniques d'économie intégrées |
| Réutiliser un projet | **Export / import** d'un projet (avec ou sans son équipe) d'une instance de myTeam à une autre, voir [4.15](#415-exporter-et-importer-un-projet) |
| Étendre les capacités | **Outils tiers** (programmes, API, serveurs MCP…) que vous attribuez aux rôles, et **skills** (fiches de méthode) |

### Principes à retenir

- **Les agents travaillent côté serveur** : une tâche lancée continue même si vous fermez le navigateur. Votre travail est sauvegardé automatiquement et retrouvé à la reconnexion.
- **L'application exécute, l'agent demande.** Un agent ne touche jamais directement à votre machine : il demande une action (lire un fichier, lancer un outil…), l'application vérifie les droits, exécute, et lui renvoie le résultat.
- **Rien d'important sans vous.** Les modifications sensibles (release, outils, contrôles automatiques, tâches de premier niveau selon l'autonomie choisie…) passent par l'onglet **Décisions**.
- **Tout est tracé.** Chaque échange entre vous et les agents, ou entre agents, est dans l'**Historique**.
- **Aucune dépendance à installer** côté serveur : Python seul suffit. Les données sont de simples fichiers dans le dossier `data/`.

---

## 2. Démarrage rapide

L'installation détaillée (Windows 11, macOS, serveur Linux) est dans le [`README.md`](../README.md). En résumé :

1. Installez **Python 3.10 ou plus** (et Git).
2. Récupérez le projet : `git clone https://github.com/jversace/myteam.git`, puis `cd myteam`.
3. Lancez le serveur : double-clic sur `start.bat` (Windows) ou `start.command` (macOS), ou `python server.py`. Laissez la fenêtre ouverte.
4. Ouvrez <http://127.0.0.1:8000> et cliquez sur **Créer le compte**.

Puis, dans l'ordre :

1. **Services IA** → ajoutez au moins un service et collez-y votre **clé API** (**Configurer la clé**, puis **Tester**).
2. **Projets** → **Nouveau projet**.
3. Dans le projet, onglet **Git & releases** → **Configurer** : URL du dépôt GitHub, branche de base, token (ou définissez un **répertoire local**).
4. Onglet **Équipe** → **Recruter un agent** : le premier devient l'**agent principal**.
5. Onglet **Vue globale** → écrivez votre demande à l'agent principal : il crée les modules et les tâches (certaines vous seront soumises dans **Décisions**).

Vous avez déjà un fichier d'export (projet venant d'une autre instance) ? **Projets** → **Importer un projet** remplace les étapes 2 à 4 : voir [4.15](#415-exporter-et-importer-un-projet).

Le serveur n'écoute que sur votre machine (`127.0.0.1`) par défaut. Pour l'ouvrir au réseau, voir [la sécurité](#414-données-et-sécurité).

---

## 3. L'interface et ses contrôles

### 3.1 Organisation générale

L'application est une page unique avec :

- une **barre de navigation à gauche** (niveau application : ce qui concerne tous vos projets) ;
- un **contenu** à droite ; quand un projet est ouvert, ce contenu est organisé en **onglets**.

Une petite **pastille** signale ce qui attend une action de votre part (décisions à valider, skills à examiner, dialogue manuel en attente).

### 3.2 La barre de gauche

| Entrée | Rôle |
|---|---|
| **Tableau de bord** | Vue d'ensemble des projets ouverts avec leurs indicateurs (avancement, tâches en cours, agents…). Le bouton **Ouvrir** d'un projet l'affiche. |
| **Projets** | Liste de tous les projets : **Nouveau projet**, recherche, **Ouvrir**, **Fermer / Rouvrir**, **Exporter**, **Importer un projet** (voir 4.15), **Supprimer**. Un projet fermé n'apparaît plus au tableau de bord. |
| **Services IA** | Les fournisseurs d'IA utilisables par les agents (voir 3.3). |
| **Rôles** | Les rôles et leurs droits, définis **une seule fois** pour tous les projets (voir 3.4). |
| **Outils** | Le registre des outils tiers (programmes, API, MCP…) et des serveurs MCP (voir 4.12). |
| **Skills** | Les fiches de méthode que les agents peuvent consulter (voir 4.13). Une pastille indique les skills à valider. |
| **À propos** | Numéro de version, lien vers le dépôt GitHub et lien vers ce **manuel**. |
| Votre nom · **Déconnexion** | Fin de session. Le travail des agents continue. |

### 3.3 Services IA

Un **service IA** est un fournisseur de modèle : Claude (API Anthropic) ou tout service au format « compatible OpenAI » (ChatGPT, Mistral, DeepSeek, Gemini, Ollama et autres modèles locaux…).

- **Configurer la clé** / **Changer la clé** : un lien ouvre la console du fournisseur, vous créez une clé et la collez. Elle n'est stockée que chez vous (dans `data/`, en clair : ne partagez jamais ce dossier).
- **Tester** : vérifie que la clé et le modèle répondent.
- **Modifier** : nom, adresse (URL de base), **modèle**, **tarif** (en dollars par million de tokens, entrée et sortie : à saisir vous-même, car les tarifs changent), **points forts** et **points faibles** (pour vous souvenir à quoi chaque service sert le mieux).
- **Révoquer** : retire le service.
- **Proxy pour ce service** (dans **Modifier**) : *Suivre le réglage global* (défaut) ou *Toujours sans proxy* (service interne ou local).
- **Tarif des tokens lus en cache** (dans **Modifier**) : $ par million de tokens lus dans le cache du fournisseur (DeepSeek, OpenAI, Claude) ; vide = 10 % du tarif d'entrée. Le cache est compté pour tous les services.
- **Appels d'outils natifs** (dans **Modifier**) : *Automatique* (défaut) ou *Désactivés*. Les agents déclenchent leurs actions par appel d'outil (function calling) : arguments toujours en JSON valide, plusieurs actions dans une même réponse. Si le service refuse les outils, l'application revient seule au texte. Désactivez-les seulement si un service se comporte mal avec les outils.

Sans tarif, l'application compte seulement les tokens (pas le coût).

**Proxy réseau** (carte en haut de la vue Services IA). À régler si votre organisation (VPN, réseau d'entreprise) impose un proxy pour sortir sur Internet. Il concerne les appels aux services IA, à GitHub, aux skills et les commandes git du mode git local.

- **Configurer le proxy** : choisissez le **mode** : *Proxy du système* (défaut : variables `HTTP_PROXY` / `HTTPS_PROXY`, réglages Windows), *Proxy manuel* (adresse du type `http://proxy.entreprise:8080`) ou *Sans proxy*. Ajoutez au besoin l'**identifiant** et le **mot de passe** du proxy (saisissez-les tels quels, sans les encoder), et la liste des **hôtes joints sans proxy** (par exemple `.interne.local, 10.0.0.0/8`). **Enregistrer et tester** vérifie aussitôt la connexion.
- **Tester** : essaie de joindre GitHub à travers le proxy.
- Si votre proxy utilise l'ouverture de session Windows (NTLM / Kerberos), l'identifiant simple est refusé : installez un relais local (**Px** ou **Cntlm**), qui s'authentifie à votre place, et indiquez son adresse (par exemple `http://127.0.0.1:3128`) en proxy manuel, sans identifiants.
- Les outils tiers de type API et les serveurs MCP http ne passent pas par le proxy (adresses locales uniquement).

### 3.4 Rôles

La vue **Rôles** liste les rôles (une liste standard est fournie : chef de projet, architecte, développeur, testeur QA, rédacteur technique…) ; vous pouvez en **créer**, **modifier** ou **supprimer** (impossible si un agent l'utilise). Pour chaque rôle, vous réglez des **droits** :

| Droit | Signification |
|---|---|
| Créer des sous-tâches | Sous ses propres tâches |
| Créer des tâches de premier niveau | Les tâches « racines » d'un projet |
| Créer des modules | Les grands blocs fonctionnels |
| Déclarer des bugs / les faire évoluer / les vérifier | Cycle de vie des bugs |
| Valider les merge requests | Relire et fusionner le travail des autres agents |
| Lier des modules | Rattacher tâches et bugs aux modules |
| Proposer des contrôles automatiques | Tests, lint, build (toujours soumis à votre approbation) |
| Proposer des outils tiers | Toujours soumis à votre approbation |
| **Outils autorisés** | Une case par outil du registre : le rôle peut s'en servir |

Chaque droit a trois niveaux : **✔ libre**, **✋ soumis à votre validation**, **— interdit**.

### 3.5 Les onglets d'un projet

Quand vous ouvrez un projet, vous voyez ces onglets :

#### Vue globale
Le poste de pilotage.
- **Avancement** (pourcentage, tâches terminées / en cours / à vérifier), nombre d'agents, bugs ouverts.
- **Dialogue avec l'agent principal** : votre **prompt global**. C'est ici que vous exprimez vos demandes générales (« ajoute une page de statistiques », « prépare la prochaine release »…).
- **Description** du projet.
- Trois réglages en boutons :
  - **Autonomie des agents** : *Prudent* (tout à valider), *Équilibré* (selon les droits des rôles, par défaut), *Autonome* (seules les questions remontent) ;
  - **Suivi automatique** : activé / désactivé (surveillance des tâches et relances) ;
  - **Lancement automatique des tâches** : activé / désactivé.
- **Instructions partagées** : **Ajouter**, **Consolider** (un agent fusionne les doublons et retire les instructions contredites).
- Le **plafond de budget** et sa consommation, s'il est défini.

#### Décisions
Tout ce qui attend votre réponse, avec une pastille de notification :
- **Propositions** de tâches, modules ou bugs : vous pouvez corriger le titre et la description, puis **accepter**, ou **refuser avec un motif** (transmis à l'agent) ;
- **Questions** des agents (ambiguïtés, choix structurants) avec options et recommandation ; vous pouvez ajouter une **précision** ;
- **Validations** : tâche terminée, merge request, conflit de fusion, escalade après plusieurs refus ;
- cartes d'approbation d'un **contrôle automatique** (🧪), d'un **outil** demandé (🛠️) ou proposé (🧰), d'une **confirmation d'étape de workflow** ;
- **Classer sans suite** : écarte une question devenue sans objet.

Quand une nouvelle décision remplace une ancienne sur le même sujet, l'ancienne est marquée « remplacée ».

#### Tâches
- **Nouvelle tâche** ; sur chaque tâche : **+ sous-tâche** (jusqu'à 4 niveaux), **Dépend de…** (une tâche ne démarre que lorsque ses prérequis sont terminés **et leurs merge requests fusionnées**), suppression.
- Chaque tâche a un **statut** : à faire → en cours → **à vérifier** → terminée (ou « en attente » si une question vous est posée).
- **▶ Exécuter** lance l'agent affecté. En temps normal ce n'est plus nécessaire : le lancement est automatique (voir 4.7).
- **Filtre d'affichage** (en haut de l'onglet) : **Toutes** ou **Non terminées**. Une tâche terminée reste visible tant qu'une de ses sous-tâches ne l'est pas. Le choix est mémorisé dans le navigateur ; il ne change aucune donnée.

#### Modules

**Périmètre et contrat** (fenêtre du module). *Propriétaire* + *fichiers* : seul le propriétaire (et l'agent principal) peut écrire dans ces fichiers ; les autres lui écrivent avec `notify`. *Contrat* : fichier décrivant les interfaces du module (API, signaux, invariants), avec son *rédacteur* et son état, **brouillon** ou **figé** (version +1 à chaque figeage). Tant que le contrat est en brouillon, les tâches liées au module ne démarrent pas (sauf celle du rédacteur) ; une fois figé, il ne se modifie plus sans repasser en brouillon (`contract_unfreeze` avec une raison, les agents concernés sont prévenus). Motifs de fichiers : un par ligne, `*` (dans un dossier), `**` (toute profondeur), `dossier/`, ou fichier exact. Sans propriétaire ni contrat, un module ne change rien.

**Répartition des modules par l'agent principal.** Demandez-lui de répartir les modules entre les agents : il vous soumet un lot (action `module_set`) dans l'onglet **Décisions**, avec pour chaque module l'ancien et le nouveau propriétaire et les fichiers éventuels. *Accepter* applique tout le lot, *Refuser* ne change rien. Le propriétaire reçoit ensuite les tâches de son module (affectation automatique) ; avec des fichiers renseignés, lui seul peut y écrire. Vous pouvez aussi renseigner propriétaires et fichiers à la main (Modules > Modifier).

**Cache copié dans les nouveaux espaces de travail** (onglet Git). Liste de dossiers non versionnés (un par ligne, ex. `.godot`) copiés depuis l'espace d'intégration dans chaque *nouvel* espace d'agent, pour éviter un réimport complet. Un dossier déjà présent n'est jamais écrasé.

**Assistant de dimensionnement** (onglet Équipe). Vous décrivez le projet et le nombre maximal d'agents ; un modèle (celui de Paramètres > Assistants de paramétrage, sinon l'agent principal) propose modules, rôles manquants, composition de l'équipe (rôle, service IA, nombre), outils et compétences recommandés. Cochez ce que vous gardez, cliquez sur *Appliquer la sélection…* et choisissez le service IA de chaque entrée : modules, rôles (droits par défaut) et agents sont alors créés et les agents reçoivent leur accueil. Un agent dont le service n'a pas de clé API est ignoré (avec explication). Outils et compétences ne sont jamais créés automatiquement.

**Sorties d'outils volumineuses.** Au-delà de la limite, l'agent reçoit le début, toutes les erreurs et avertissements distincts (regroupés « ×N ») et la fin, avec les parties omises signalées ; avec un modèle choisi pour « Condensation des sorties d'outils volumineuses », quelques puces de résumé indicatif sont ajoutées dessous.

**Paramètres (menu de gauche).** *Assistants et analyses* : service IA dédié à la vérification des règles et à la consolidation des instructions partagées ; sans réglage, un agent du projet s'en charge. Un modèle local (Ollama) est gratuit, fonctionne hors ligne et convient à ces tâches ; il n'est pas fait pour exécuter les tâches des agents. Avec un modèle dédié, la consolidation est une proposition que vous appliquez ou ignorez ; une analyse de règles est marquée « à confirmer ». *Modèles locaux* : « Détecter Ollama » affiche les modèles installés et trois préréglages (Léger : phi4-mini, Standard : qwen2.5:7b, Confort : phi4) ; « Installer » télécharge puis crée une variante au contexte de 16 384 tokens (Ollama limite par défaut le contexte à 4 000 tokens, ce qui couperait nos textes sans prévenir) ; « Ajouter comme service IA » crée le service. Ollama : https://ollama.com/download ; autre PC du réseau : variable `OLLAMA_HOST` côté Ollama.

**Escalade d'une tâche refusée plusieurs fois.** Après trois refus à la vérification, la question vous montre le dernier motif du vérificateur et le compte rendu de l'agent. Quatre réponses : relancer, mettre en pause, abandonner, ou **valider la tâche telle quelle**. Dès la deuxième sollicitation, valider est la réponse recommandée.

**Bugs.** Un agent doit fournir le fichier ou les étapes pour reproduire (ou une description détaillée), avec idéalement l'attendu, l'obtenu et la version de l'outil. Un bug qui ne se reproduit pas passe au statut **non reproductible** (avec une note expliquant ce qui a été essayé) et ne reçoit pas de tâche de correction.

**Contrôle de cohérence.** En plus de l'analyse IA, l'application signale sans IA les instructions et règles en quasi-doublon et celles qui citent une action inexistante.

**Tâches parentes (tâches qui ont des sous-tâches).** Elles ne sont jamais exécutées ni vérifiées par un agent : ce sont des regroupements. Avec *Affectation et statuts automatiques* active, l'application (sans IA) leur donne un **responsable** : le propriétaire du module si elles n'en touchent qu'un, sinon l'agent auquel toutes les sous-tâches sont affectées, sinon (sous-tâches réparties entre plusieurs agents) le chef de projet ; un responsable choisi à la main est conservé. Leur **statut** suit les sous-tâches : *en cours* dès que l'une est entamée, *à vérifier* ou *terminée* quand toutes le sont ; une sous-tâche ajoutée ou rouverte rouvre la tâche parente. « En cours » signifie seulement que la tâche peut être interrogée globalement. Si une tâche parente contient aussi du travail propre, l'agent principal la découpe avec `task_split` (demandez-le-lui) : une sous-tâche « … — travail propre » reprend ses actions.

**Affectation automatique** (onglet Git > *Affectation et statuts automatiques*). Quand elle est active, l'application, sans IA : crée la sous-tâche de correction de chaque bug resté sans tâche au bout de 90 secondes, puis affecte chaque tâche « à faire » sans agent : au **propriétaire de l'un de ses modules**, sinon au **responsable de sa tâche parente**, sinon à l'**agent par défaut** (à choisir). Les tâches prêtes démarrent ensuite seules (suivi automatique actif). Sans propriétaire ni agent par défaut, la tâche reste à affecter par l'agent principal ou par vous (une alerte est écrite dans l'historique). À associer au droit *libre* de l'agent principal pour la création de tâches de premier niveau.

**Doublons.** Un module qui existe déjà est refusé dès la proposition ; une tâche très proche d'une tâche ouverte des mêmes modules est refusée (l'agent peut insister avec `distinct` en expliquant ce qui change). Si vous acceptez une proposition devenue un doublon, la décision se ferme.

**Fusion automatique des merge requests** (onglet Git > *Fusion des merge requests*). En mode git local, une merge request est fusionnée sans validateur quand tous les contrôles bloquants sont verts (il en faut au moins un dont l'état de référence est vert) et qu'elle ne touche aucun fichier protégé (contrats des modules et motifs que vous listez). Sinon elle est relue par l'agent principal, et la raison est notée dans l'historique. Option : accepter automatiquement la tâche liée à une MR ainsi fusionnée.
Les grands blocs fonctionnels du projet : **Nouveau module**, **Modifier**, **Supprimer**. Une tâche ou un bug peut être rattaché à **plusieurs** modules.

#### Équipe
- **Recruter un agent** : prénom (aléatoire proposé), **service IA**, **mode de connexion** (API automatique, ou chat manuel), **rôle**, **branche**, **source de travail** (branche GitHub, ou répertoire local), droit de déclarer des bugs, **agents qu'il peut contacter** (vide = tous, « aucun » = personne), notes. À l'embauche, l'agent reçoit toutes les règles du projet.
- Pour chaque agent : **Dialoguer**, **Modifier**, **Principal** (le désigner agent principal), **Réinitialiser…** (efface sa conversation, annule son travail, peut remettre sa branche à zéro), **Révoquer**. L'onglet montre sa tâche en cours, sa prochaine reprise automatique et sa dernière activité.
- **Diagnostic des blocages** : explique les vraies causes d'un blocage (conflit ouvert, verrou, question en attente, quota…).
- **Verrous de fichiers** (répertoire local) : **Libérer** un fichier, **Arrêter l'agent**, **Annuler son travail**, **Tout libérer**.
- **Outils lancés par les agents** : journal des 10 derniers lancements d'outils.

#### Règles
Tout ce qui encadre le travail des agents (voir 4.5 et 4.6) :
- **Règles globales** (pour tous) et **règles spécifiques** (une zone de texte par agent) ;
- **Workflows** : **Nouveau workflow**, **Depuis un modèle**, **Lancer…**, **Simuler**, **Modifier** ;
- **Cohérence** : un message signale les règles incohérentes ou contradictoires ; **Vérifier maintenant** relance l'analyse (elle fait un appel à l'IA) ;
- **Contrôles automatiques** actifs (proposés par les agents, activés par vous).

#### Dialogue
Conversation directe avec **un agent précis**. Si l'agent est en **chat manuel**, un bandeau prépare le message à copier dans votre chatbot ; vous collez ensuite sa réponse.

#### Historique
Toutes les discussions (vous, agents, « Système », « Application ») : **Tout**, ou **Entre agents seulement**.

#### Récapitulatif
Deux vues générées à partir de l'état du projet : **Fonctionnel** (description, spécifications, modules et tâches) et **Technique**. Utile pour reprendre un projet ou le présenter.

#### Coût
Par agent et pour tout le projet : nombre d'appels, tokens d'entrée et de sortie, tokens lus dans le cache, **coût estimé** (indicatif : la facture du fournisseur fait foi). Vous pouvez y fixer le **plafond de budget** ; au-delà, les agents en mode API sont mis en pause. Les agents en chat manuel ne sont pas mesurés.

#### Git & releases
- **Dépôt du projet** → **Configurer** : URL GitHub, branche de base, **token** (permissions *Contents* et *Pull requests* en lecture/écriture). Le dépôt et le token sont propres au **projet** ; seule la branche varie selon l'agent.
- **Répertoire local** : un dossier de votre machine où les agents travaillent (avec des verrous de fichiers, ou avec un vrai dépôt git local si vous décochez « Sans git »).
- **Release en cours** : **Démarrer une release**, **Vérifier sur GitHub**, publication.
- **Conflits de fusion** : la règle (*je décide*, *l'auteur résout*, *un agent désigné résout*) et les boutons **Vérifier**, **Classer résolu**, **Relancer la résolution**, **Abandonner**.
- **Commits poussés**, **Releases publiées**, et (git local) **Pousser les branches des agents**, **Pousser main, develop et les tags**.

#### Bugs
**Déclarer un bug** (gravité, modules concernés). Statuts : ouvert → en correction → corrigé → vérifié (ou rouvert). Voir 4.8.


---

## 4. Comment ça marche : les mécanismes

### 4.1 L'équipe et l'agent principal

- Chaque agent garde **sa propre conversation** avec son service IA, plus des **notes** et un **fichier de contexte** (`.agents/<Prénom>.md`) qu'il tient à jour.
- L'**agent principal** est le chef d'orchestre : il écrit aux autres agents, crée les tâches et les modules, tient les **spécifications** à jour, **valide les merge requests**, pose le **tag** à chaque release et remonte vers vous les ambiguïtés. Vous parlez surtout à lui (Vue globale) ; vous pouvez aussi dialoguer avec n'importe quel agent.
- Par défaut, **tout agent peut contacter tous les autres**. Il voit qui travaille sur quoi, reçoit le compte rendu des tâches dont il dépend et se concerte avant de coder une interface partagée. Vous pouvez restreindre cela agent par agent.
- Un agent peut **envoyer une notification** à un autre **sans aucun appel IA** : c'est gratuit en tokens, mais sans réponse attendue.

### 4.2 Droits et autonomie

Trois niveaux d'autonomie par projet (Vue globale) :

| Autonomie | Effet |
|---|---|
| **Prudent** | Tout passe par vous |
| **Équilibré** *(défaut)* | Les droits de chaque **rôle** s'appliquent (libre / à valider / interdit) |
| **Autonome** | Seules les questions des agents remontent |

Réglages par défaut des rôles : sous-tâches libres sous ses propres tâches ; **tâches de premier niveau et modules soumis à validation** pour le chef de projet et l'architecte ; bugs libres pour tous sauf le rédacteur ; vérification des bugs pour le testeur QA ; validation des merge requests pour chef de projet, architecte et QA. Le tableau complet des droits est au [§3.4](#34-rôles).

### 4.3 Décisions et questions

> **Brouillons et identifiants (1.5.1)** : ce que vous tapez sans l'envoyer (dialogue, réponse, motif de refus) est conservé quand vous changez d'onglet ou de vue, jusqu'à l'envoi ou la déconnexion. Dans les messages des agents et les questions, un identifiant de tâche, de bug ou de module est souligné en pointillés : survolez-le pour voir son titre.

Quand un agent a besoin de vous, il crée une **décision** :
- **Proposition** (niveau « à valider ») : rien n'est créé tant que vous n'avez pas accepté. Vous pouvez corriger les champs avant d'accepter, ou refuser avec un motif.
- **Question** (`ambiguïté`, `décision structurante`) : la tâche liée passe « en attente » ; dès que vous répondez, **elle reprend toute seule**. Une réponse **structurante** s'ajoute automatiquement aux **instructions partagées**, donc aux agents concernés.
- Une même question reposée **remplace** l'ancienne réponse ; une décision plus récente sur le même sujet remplace la précédente.

### 4.4 Instructions partagées et spécifications

- Une **instruction partagée** est une consigne **durable** que vous donnez (ou que l'agent principal consigne). Elle a une **portée** : *globale*, *par rôle*, *par agent* ou *par module*. Elle est numérotée, affichée dans l'interface et transmise aux agents concernés à leur prochain échange.
- **Plus récent remplace** : une nouvelle instruction du même sujet et de la même portée désactive la précédente (**annule et remplace**).
- **Consolider** demande à un agent de fusionner les doublons et de retirer les instructions contredites ou obsolètes.
- Les **spécifications** du projet sont tenues à jour par l'agent principal et lisibles par tous les agents. Si elles sont longues, les agents reçoivent un **sommaire** et lisent les sections utiles à la demande.

### 4.5 Les règles : par défaut, du projet, et leur priorité

Trois étages, du plus fort au plus souple :

1. **Règles par défaut verrouillées** : garde-fous intégrés (droits, vérification des tâches, verrous de fichiers, dossiers `.github/` et `.agents/` protégés, release publiée par l'utilisateur…). Aucune règle utilisateur ne les remplace.
2. **Règles par défaut modifiables**, regroupées par **sujet** : langue, ambiguïtés, interruptions, coordination, fichier de contexte, fichiers. Vous pouvez les remplacer par une instruction portant sur le même sujet.
3. **Vos règles** : règles globales, règles d'un agent, instructions partagées.

**Priorité** pour un même sujet : la portée **la plus spécifique l'emporte** (agent > rôle ou module > global), puis **la plus récente**. Si une nouvelle règle plus large entre en conflit avec une règle plus spécifique, l'application ne l'enregistre pas silencieusement : elle vous pose une **question** (« remplacer », « garder la spécifique », « sujets différents »).

L'onglet **Règles** affiche en tête un message de **cohérence** : contrôle automatique (workflow sans étape, agent introuvable, boucle possible…) **et** analyse par un agent (contradictions, ambiguïtés). **Toute modification de règle est communiquée automatiquement** aux agents concernés (message, bloc « Nouveautés », fichier de contexte mis à jour).

### 4.6 Les workflows

Un **workflow** est un enchaînement d'étapes que vous définissez dans l'onglet **Règles**.

**Une étape** comporte :
- un **type** :
  - *Instruction à un agent* : un agent réalise une consigne et conclut par « réussi » ou « échec » (avec un commentaire) ;
  - *Démarrer les tâches prêtes* ;
  - *Poser une question à l'utilisateur* ;
  - *Étape système* : une action réalisée **par l'application, sans appel IA** (voir ci-dessous) ;
- **qui** la réalise : l'agent principal, l'agent assigné à la tâche, l'agent demandeur, un agent précis, ou un **rôle** ;
- **que faire en cas d'échec** : arrêter, continuer, aller à une autre étape, ou vous demander.

**Déclencheurs** :
- **à votre demande** (bouton **Lancer…**, éventuellement sur une tâche cible) ;
- **à la demande d'un agent**, si le workflow l'autorise ;
- par une **minuterie** : tous les jours à une heure fixe (sur certains jours), ou à intervalle régulier ;
- par un **événement** (merge request ouverte, bug déclaré, statut de tâche…).

**Pré-filtre** (champ *Pré-filtre* de la fenêtre du workflow) : pour les déclenchements automatiques (minuterie, événement), l'application vérifie **sans IA** qu'il y a matière : une tâche « à faire » sans agent, un bug à planifier, une merge request ouverte ou une tâche « à vérifier ». S'il n'y en a pas, rien ne démarre, rien n'est écrit dans l'historique et aucun token n'est consommé. Un lancement à votre demande n'est jamais filtré. À utiliser sur tout workflow à minuterie.

**Garde-fous** : au plus 10 déroulements par heure, 20 étapes exécutées par déroulement, pas de doublon sur la même tâche. Le bouton **Simuler** montre ce qui se passerait sans rien exécuter. Les déroulements récents s'affichent avec **Reprendre** et **Arrêter**. Deux modèles sont fournis (**Depuis un modèle**) : *validation d'une tâche terminée*, et *démarrage quotidien des tâches à 8 h*.

**Étapes système (0 token d'IA).** Parmi les actions disponibles :

| Famille | Actions |
|---|---|
| Tâches et bugs | changer le statut, affecter, ajouter une note, créer une sous-tâche, lier des modules, ajouter une dépendance, clore les sous-tâches, lancer l'agent assigné, affecter la correction d'un bug |
| Git et merge requests | synchroniser une branche, aligner les merge requests sur le dépôt, fusionner, marquer terminée, créer la branche d'une tâche, pousser une branche, supprimer les branches fusionnées |
| Contrôles et release | lancer les contrôles automatiques, démarrer une release, publier la release, pousser la release et les tags |
| Communication | informer un agent (sans IA), informer l'utilisateur, écrire dans l'historique |
| Flux | attendre, condition « si », lancer un autre workflow, lancer un workflow sur chaque sous-tâche, terminer le workflow |
| Maintenance | arrêter un agent, retirer un verrou, remettre à zéro les compteurs, réécrire le contexte d'un agent |
| Outils | lancer un outil tiers du registre |

Les actions **sensibles** (publier une release, pousser la release et les tags, supprimer les branches fusionnées, forcer un verrou, remettre les compteurs à zéro, lancer un outil) demandent par défaut **votre confirmation** à l'exécution de l'étape.

> **Pourquoi privilégier les étapes système ?** Elles font la même chose qu'une consigne à un agent, mais sans consommer de tokens et sans risque d'erreur d'interprétation.

### 4.7 Le cycle de vie d'une tâche

1. **Création** par vous, ou par un agent (selon ses droits ; le premier niveau peut vous être soumis).
2. **Lancement automatique** : une tâche **affectée** à un agent démarre toute seule dès que ses dépendances sont satisfaites et que l'agent est libre (**une tâche à la fois par agent**). Les agents en chat manuel ne sont jamais lancés seuls. Réglage : **Lancement automatique des tâches**.
3. **Travail** : l'agent lit, modifie, se synchronise (pull) au démarrage, se concerte avec les autres si besoin. Il **enchaîne ses actions sans s'arrêter** tant que la tâche est en cours et conclut avec **`finish`** : *done* (travail fait, soumis à vérification) ou *blocked* (question précise pour vous). S'il s'arrête sans conclure, il est relancé automatiquement (jusqu'à 6 tours).
4. **« À vérifier »** : une tâche n'est **jamais** « terminée » d'office. L'agent principal (ou le QA) relit le travail **réellement présent dans le dépôt** (les commits de l'agent servent de preuve) puis la **clôture**, ou la **refuse en listant ce qui manque** : l'agent reprend alors avec ce motif. Après 3 refus, la question **vous** est posée.
5. **Terminée** (et, en mode git, merge request fusionnée).

**Suivi automatique** (toutes les minutes côté serveur, désactivable par projet) :
- manque de tokens ou service indisponible → relance automatique après le délai du fournisseur, puis 5, 15, 30 minutes, puis toutes les heures ;
- autre problème → l'agent principal interroge l'agent bloqué et le relance ; si cela persiste (plafond de budget, clé invalide, modèle introuvable…), **vous recevez une décision** : relancer, mettre en pause ou abandonner.

> Passer manuellement une tâche à « terminée » dans l'interface **court-circuite** la vérification.

### 4.8 Les bugs

Statuts : **ouvert → en correction → corrigé → vérifié** (ou **rouvert**). Déclarer un bug crée (si besoin) une tâche **« Corrections : <module> »** avec des sous-tâches de correction ; quand elles sont toutes terminées, le bug passe à **corrigé** et le **QA** le vérifie. *Un changement de statut fait à la main dans l'interface ne déclenche pas cette mise à jour automatique.*

### 4.9 Modes de travail et git

Chaque agent a une **source de travail** :

| Mode | Principe | Quand l'utiliser |
|---|---|---|
| **Branche GitHub** | L'agent lit/écrit sur sa branche via l'API GitHub ; **merge requests** vers la branche de travail de la release | Projet hébergé sur GitHub, plusieurs agents |
| **Répertoire local sans git** | Les agents modifient les fichiers d'un dossier de votre machine ; chaque fichier est **verrouillé** pendant la modification | Petit projet local, pas de dépôt |
| **Répertoire local avec git** | Chaque agent a son propre **worktree** (copie de travail) dans le dossier local, sa branche, ses commits et des **merge requests internes** | Projet local avec historique git propre |

**Workflow git (modes branche GitHub et git local)** :
- **La branche principale n'est utilisée que pour la release finale.**
- Pour chaque release : **Démarrer une release** crée une **branche de travail** `release/<version>`.
- Chaque agent travaille sur **sa branche**, se synchronise avec la branche de travail au début de chaque tâche et avant sa merge request.
- Quand son travail est prêt, il **soumet une merge request** vers la branche de travail ; l'**agent principal** la relit (le **diff** lui est fourni) et la fusionne, ou la refuse en expliquant ce qu'il faut corriger. Si des **contrôles automatiques** bloquants échouent, la soumission est refusée avec le motif.
- **Publier la release** : fusionne la branche de travail dans la branche principale, pose le **tag** et crée la release GitHub. C'est **vous** qui publiez ; c'est impossible tant qu'une merge request est ouverte.
- **Conflits** : choisissez la règle dans *Git & releases › Conflits de fusion* (*je décide*, *l'auteur de la branche résout*, *un agent désigné résout*). Si l'agent n'y arrive pas, la question vous revient.
- **Blockers fantômes** : l'application compare régulièrement les merge requests ouvertes dans l'outil avec le dépôt réel, sans passer par l'IA, et retire celles qui sont terminées côté GitHub.

**Verrous de fichiers (répertoire local sans git)** : un agent qui veut modifier un fichier déjà tenu par un autre attend (90 s au plus). Les verrous se libèrent tout seuls (inactivité, fin de tâche, redémarrage) ; en cas de besoin, utilisez le panneau *Verrous de fichiers* de l'onglet Équipe.

### 4.10 Les contrôles automatiques

Des **tests, lint, build** exécutés **par l'application** (et non par l'agent) quand un agent soumet son travail :
1. Un agent qui y est autorisé **propose** un contrôle avec une explication **simple**, non technique.
2. L'application calcule elle-même un **niveau de vigilance** (faible à élevée) et affiche la commande exacte.
3. **Vous approuvez** (carte 🧪 dans **Décisions**). Rien n'est exécuté avant. L'application mesure alors l'**état de référence** (vert ou rouge) sur la branche cible.
4. Le contrôle s'exécute à la *validation*, à l'*intégration* ou aux deux ; s'il est **bloquant**, un échec refuse la soumission avec la fin utile de la sortie.

### 4.11 Quotas, reprise et coûts

- **Quota atteint ou service indisponible** : l'agent se **suspend** et reprend seul quand le service redevient disponible. Un redémarrage du serveur interrompt les travaux en cours, mais les reprises après quota sont replanifiées.
- **Coût** : chaque appel est compté (entrée, sortie, lecture du cache). Le coût est estimé avec **vos tarifs** ; le **plafond de budget** met les agents en pause quand il est atteint.
- **Historique envoyé à l'IA** : chaque agent renvoie à son service ses derniers messages ; les plus anciens sont **résumés automatiquement, sans IA**.

### 4.12 Les outils tiers

Un **outil tiers** est une capacité extérieure que vous mettez à disposition des agents : lancer les tests, appeler un service local, utiliser un serveur MCP… **L'agent demande, l'application vérifie et exécute.**

**Types d'outils** :

| Type | Ce que c'est |
|---|---|
| **Ligne de commande** | Un programme installé, avec des arguments fixes et des **paramètres contrôlés** ; lancé **sans shell**, dans l'espace de travail de l'agent |
| **API HTTP** | Une requête vers un service local ; vos jetons/en-têtes restent invisibles des agents |
| **MCP** | Un outil proposé par un **serveur MCP** que vous déclarez (section *Serveurs MCP* du menu Outils) ; *Découvrir les outils* les importe |
| **Socket** | Un message envoyé à un port local ou à un socket Unix |
| **COM** (Windows) | Une méthode d'un objet COM |
| **Interface graphique** | Des clics et touches rejoués sur le bureau (désactivé par défaut, toujours avec accord) |

**Qui peut s'en servir ?** Un outil n'est utilisable que par les rôles dont vous avez coché la case (vue **Rôles**). **Aucun outil n'est accordé par défaut**, même à l'agent principal.

**Niveau de lancement** de chaque outil : **libre**, **avec votre accord** (carte 🛠️ dans **Décisions** montrant la commande **exacte**), ou **interdit**. Si la définition de l'outil, ses droits ou la commande changent entre la demande et votre accord, la demande est annulée.

**Un agent peut proposer** un outil (carte 🧰) : vous l'examinez, l'approuvez, et choisissez si son rôle peut s'en servir. Il ne peut fixer ni en-têtes ni secrets, ni modifier un outil MCP, socket, COM ou graphique.

**Protections** : pas de shell, valeurs de paramètres validées, chemins confinés à l'espace de travail, délai maximal, sortie limitée, environnement nettoyé (aucun jeton transmis), un lancement à la fois par outil, arrêt de l'agent = arrêt de son outil.

> ⚠ Déclarer un outil ou un serveur MCP revient à **autoriser l'exécution de programmes sur la machine du serveur**. N'ouvrez l'application qu'à des utilisateurs de confiance (voir 4.14).

### 4.13 Les skills

Une **skill** est une **fiche de méthode** en Markdown (par exemple « écrire des tests avec pytest », « relire du code Python ») que les agents consultent **à la demande**.
- **Ajouter des skills** : depuis un fichier `.md`, une archive `.zip` / `.skill`, ou un dépôt GitHub (liste et choix).
- Elles sont classées par domaine, langage et fonction.
- Une skill importée depuis un dépôt, ou **proposée par un agent**, arrive « **à valider** » : elle reste invisible des agents tant que vous ne l'avez pas approuvée.
- Les scripts qu'elles contiennent **ne sont jamais exécutés**.

### 4.14 Données et sécurité

- Tout est dans le dossier **`data/`** : comptes (mots de passe hachés), état de chaque utilisateur, **clés API en clair**. **Ne le partagez jamais** ; pour sauvegarder, copiez-le.
- Par défaut, le serveur n'écoute que sur `127.0.0.1` (votre PC). Pour un serveur Linux, placez-le derrière un reverse proxy HTTPS et n'exposez jamais le port en clair sur Internet.
- Le **mot de passe du proxy** (voir [3.3](#33-services-ia)) est stocké en clair dans `data/`, comme les clés API ; il n'est pas inclus dans les exports de projet.
- Un **fichier d'export de projet** (voir [4.15](#415-exporter-et-importer-un-projet)) contient, par défaut, les **clés API** et le **jeton GitHub** en clair : même précaution que pour `data/`. Décochez la case « Inclure les clés API et le jeton GitHub » pour un fichier à partager.
- **Variables d'environnement utiles** :

| Variable | Défaut | Rôle |
|---|---|---|
| `APM_PORT` | `8000` | Port d'écoute |
| `APM_HOST` | `127.0.0.1` | `0.0.0.0` pour écouter sur le réseau |
| `APM_DATA` | `./data` | Dossier de données |
| `APM_ALLOW_REGISTER` | `1` | `0` ferme la création de comptes |
| `APM_SUPERVISE_SECONDS` | `60` | Période du suivi automatique (`0` = désactivé) |
| `APM_ALLOW_GUI` | `0` | `1` autorise les outils de pilotage d'interface graphique |

- **Token GitHub** : donnez-lui seulement les permissions *Contents* et *Pull requests* (lecture/écriture) sur le dépôt concerné, et révoquez-le s'il a été exposé.
- Tout utilisateur connecté peut déclarer des outils : si l'application est accessible sur un réseau, **fermez les inscriptions** (`APM_ALLOW_REGISTER=0`).


### 4.15 Exporter et importer un projet

Un projet peut être **exporté dans un fichier `.json`** et **réimporté dans une autre instance** de myTeam (autre PC, serveur Linux, autre compte), ou dans la même pour le dupliquer.

**Exporter** : liste des **Projets** → **Exporter** sur la ligne du projet. Deux contenus :

| Contenu | Ce qui est dans le fichier |
|---|---|
| **Complet** | Le projet (tâches, bugs, modules, règles, workflows, spécifications, historique…) **et** ses agents configurés, leurs rôles et leurs services IA. |
| **Projet seul** | Le projet **sans agents** : l'équipe sera à recréer. Ce qui dépendait d'un agent repasse **« en attente »** : tâches « en cours » ou « à vérifier », merge requests ouvertes (annulées), bugs « en correction » (→ « ouvert », car un bug n'a pas de statut « en attente »), décisions en attente (non reprises). Les tâches ne sont plus affectées. Une étape de workflow confiée à un agent précis est confiée à son rôle. |

La case **Inclure les clés API et le jeton GitHub** est cochée par défaut : l'import s'en sert pour reconnaître un service déjà présent. **Le fichier est alors sensible, comme un mot de passe.** Décochez-la pour un fichier à partager (il faudra ressaisir les clés).

**Importer** : liste des **Projets** → **Importer un projet**, puis choisissez le fichier. Le projet arrive toujours comme un **nouveau projet** (jamais par-dessus un autre ; s'il porte le nom d'un projet existant, il devient « Nom 2 »). Un compte rendu s'affiche ensuite.

Pour un projet **complet** :
- un **service IA** n'est créé que s'il n'existe pas déjà (même type d'API, même URL, même modèle et même clé) ; sinon les agents sont **rattachés au service existant**. Si le nom est pris par un service **différent**, le service importé s'appelle « Nom 2 », « Nom 3 »… ;
- un **rôle** n'est créé que s'il n'existe pas **rigoureusement à l'identique** (nom, description et droits) ; sinon les agents sont **rattachés au rôle existant**. Si le nom est pris par un rôle **différent**, il devient « Nom 2 », « Nom 3 »… (les instructions destinées à ce rôle suivent) ;
- les tâches « en cours » sont remises « à faire » (l'agent les reprendra là où il s'était arrêté), verrous et attentes sont vidés ;
- le **lancement automatique des tâches est désactivé** : après avoir vérifié clés, jeton et répertoire local, réactivez-le dans la Vue globale.

Pour un projet **seul**, seuls les rôles cités par les workflows sont repris (mêmes règles) ; aucun service n'est créé.

**Non transportés** (à reconfigurer sur la nouvelle instance) : le **répertoire local** (dépend de la machine), les **outils tiers** et leurs droits par rôle, les **skills**.

---

## 5. Cas d'usage pas à pas

### 5.1 Démarrer un nouveau projet

1. **Services IA** → ajoutez un service, **Configurer la clé**, **Tester**. Renseignez le **tarif** pour suivre les coûts.
2. **Projets** → **Nouveau projet** : nom et description.
3. **Git & releases** → **Configurer** : URL du dépôt, branche de base, token. *(Ou définissez un **Répertoire local** si vous n'utilisez pas GitHub.)*
4. **Équipe** → **Recruter un agent** : choisissez un service et le rôle *chef de projet* ; il devient l'agent principal. Recrutez ensuite un architecte, un ou deux développeurs et un testeur QA.
5. **Vue globale** → dans « Dialogue avec l'agent principal », décrivez l'objectif, les contraintes (langage, bibliothèques, qualité attendue) et les critères d'acceptation.
6. **Décisions** → acceptez (ou corrigez) les modules et tâches de premier niveau qu'il propose ; répondez à ses questions.

### 5.2 Développer une fonctionnalité de bout en bout

1. Demandez-la à l'agent principal (Vue globale), ou créez la tâche vous-même dans **Tâches**.
2. Rattachez-la aux **modules** concernés ; découpez-la en **sous-tâches** ; indiquez les **dépendances** (*Dépend de…*) quand l'ordre compte.
3. Affectez chaque tâche à un agent : le **lancement est automatique** dès que les prérequis sont remplis.
4. Quand un agent a fini, la tâche passe à **« à vérifier »** : l'agent principal (ou le QA) contrôle le travail dans le dépôt et la clôture ou la refuse avec la liste de ce qui manque.
5. Suivez l'avancement dans la **Vue globale** et lisez le **Récapitulatif** fonctionnel.

### 5.3 Traiter un bug

1. Onglet **Bugs** → **Déclarer un bug** : titre, gravité, modules concernés, étapes de reproduction.
2. Une tâche **« Corrections : <module> »** apparaît avec des sous-tâches de correction affectées aux agents.
3. Quand toutes les sous-tâches sont terminées, le bug passe à **corrigé**. Le **QA** le **vérifie** ; s'il persiste, il le **rouvre**.

### 5.4 Publier une version (release)

1. **Git & releases** → **Démarrer une release** : l'application crée la branche `release/<version>`.
2. Les agents travaillent sur leurs branches et **soumettent leurs merge requests** ; l'agent principal les valide. En cas de **conflit**, appliquez la règle choisie (ou décidez dans *Décisions*).
3. Quand tout est fusionné et vérifié, **publiez** : la branche de travail est fusionnée dans la branche principale, le **tag** et la **release GitHub** sont créés. Impossible tant qu'une merge request est ouverte.

### 5.5 Automatiser un rituel quotidien

*Exemple : tous les matins à 8 h, démarrer les tâches prêtes et vous prévenir du bilan.*

1. Onglet **Règles** → **Workflows** → **Depuis un modèle** → *Démarrage quotidien des tâches*.
2. Vérifiez les étapes (démarrer les tâches prêtes) et ajoutez, si vous le souhaitez, une étape système **Informer l'utilisateur** pour recevoir le bilan.
3. Réglez la **minuterie** (tous les jours à 8 h 00, jours choisis) et activez le workflow.
4. Cliquez sur **Simuler** pour contrôler le déroulement, puis **Lancer…** pour un essai réel.
5. Les déroulements s'affichent dans la liste ; **Reprendre** ou **Arrêter** si besoin.

### 5.6 Exiger des tests automatiques avant toute fusion

1. Demandez à l'agent principal (ou à un développeur) de **proposer un contrôle automatique** (par exemple `pytest -q`).
2. Dans **Décisions**, la carte 🧪 affiche l'explication, la vigilance et la commande exacte. **Approuvez** : l'application mesure l'état de référence.
3. Désormais, chaque soumission de merge request lance le contrôle ; s'il est **bloquant** et qu'il échoue, l'agent reçoit la fin utile de la sortie et corrige.

### 5.7 Donner un outil à un rôle

*Exemple : permettre aux développeurs de lancer les tests eux-mêmes.*

1. Menu **Outils** → **Nouvel outil** : type *ligne de commande*, nom `tests`, programme `pytest`, arguments `-q` puis `{fichier}`, paramètre `fichier ; chemin ; facultatif ; fichier de test ; existant`.
2. Laissez le niveau **avec votre accord** au début. L'écran vérifie la définition et affiche un aperçu.
3. Menu **Rôles** → ouvrez *Développeur* → cochez l'outil `tests`.
4. Quand un développeur le demandera, une carte 🛠️ apparaîtra dans **Décisions** avec la commande exacte. Approuvez : le résultat revient à l'agent. Passez l'outil à **libre** si vous lui faites confiance.
5. *Pour un serveur MCP* : *Outils › Serveurs MCP › Nouveau serveur MCP*, puis **Découvrir les outils** et cochez ceux à importer ; attribuez-les ensuite aux rôles.

### 5.8 Travailler avec un modèle local ou sans API payante

- **Modèle local (Ollama, LM Studio…)** : *Services IA* → ajouter un service au format compatible OpenAI, adresse `http://localhost:11434/v1`, nom du modèle, et une clé quelconque (l'application exige un champ non vide). Réglez le **contexte du modèle à 16 000 tokens ou plus** côté serveur local. Réservez-le à un rôle de **suivi** aux droits réduits : les petits modèles suivent moins bien les consignes complexes.
- **Chat manuel** : à la création de l'agent, choisissez le mode **Chat manuel**. L'application prépare le message dans un bandeau ; vous le collez dans votre chatbot habituel (abonnement), puis vous collez sa réponse. Aucun coût d'API, mais aucun lancement automatique.

### 5.9 Débloquer une situation

1. Onglet **Équipe** → **Diagnostic des blocages** : il liste les vraies causes (conflit resté ouvert, verrou, question en attente, quota, merge request fantôme).
2. Selon la cause : répondre à la question dans **Décisions** ; **Vérifier / Classer résolu / Relancer** dans *Conflits de fusion* ; **Libérer** un verrou ; **Marquer terminée** une merge request déjà fermée sur GitHub.
3. En dernier recours : **Arrêter l'agent**, puis **Réinitialiser…** (efface sa conversation ; ses commits non fusionnés peuvent être perdus si vous remettez sa branche à zéro).

### 5.10 Changer une règle sans créer de contradiction

1. **Vue globale** → *Instructions partagées* → **Ajouter** : choisissez la portée (globale, rôle, agent, module) et le sujet.
2. Si une règle plus spécifique existe déjà, l'application vous pose une **question** : *remplacer*, *garder la spécifique* ou *sujets différents*.
3. Ouvrez l'onglet **Règles** : le message de **Cohérence** doit être vert ; sinon **Vérifier maintenant**.
4. Les agents concernés sont prévenus automatiquement. De temps en temps, cliquez sur **Consolider**.

### 5.11 Déplacer ou dupliquer un projet vers une autre instance

1. Sur l'instance d'origine : **Projets** → **Exporter** sur la ligne du projet. Choisissez **Complet** pour emporter l'équipe, ou **Projet seul** pour repartir avec une équipe neuve. Enregistrez le fichier.
2. Sur l'autre instance : **Projets** → **Importer un projet** → choisissez le fichier.
3. Lisez le compte rendu : services et rôles réutilisés ou créés, clés ou jeton à saisir, répertoire local à redéfinir.
4. Complet : vérifiez la connexion des services (bouton de test de la vue **Services IA**), puis réactivez le lancement automatique (Vue globale). Projet seul : recrutez les agents (onglet **Équipe**) et affectez les tâches « en attente ».

---

## 6. Conseils : faire ceci plutôt que cela

### 6.1 Économiser des tokens (donc de l'argent)

| Plutôt que… | Faites… | Pourquoi |
|---|---|---|
| Une grosse tâche vague (« fais la facturation ») | Plusieurs **petites tâches précises** avec le résultat attendu | Moins d'allers-retours et d'erreurs ; chaque agent travaille sur un contexte réduit |
| Répéter vos consignes dans le Dialogue | Les consigner en **instruction partagée**, à la **bonne portée** (module ou rôle plutôt que global) | Une consigne est envoyée seulement aux agents concernés ; le Dialogue, lui, alourdit l'historique renvoyé à chaque échange |
| Laisser s'accumuler les instructions | **Consolider** régulièrement | Chaque instruction active est renvoyée à chaque appel : les doublons coûtent à chaque tour |
| Modifier règles et instructions en continu pendant que les agents travaillent | **Grouper** les modifications | Le début du prompt est mis en cache (environ 5 minutes chez Anthropic) ; le modifier fait perdre l'économie |
| Spécifications en un seul bloc de texte | Des **sections à titres clairs** qui citent les modules concernés | Au-delà d'une certaine taille, l'agent reçoit un sommaire et ne lit que les sections liées à sa tâche |
| Une étape de workflow « agent » pour une action mécanique (changer un statut, notifier, lancer une tâche) | Une **étape système** | Zéro token, zéro ambiguïté |
| Des agents qui se marchent dessus ou codent avant que les interfaces soient décidées | Un **propriétaire** et des **fichiers** par module, un **contrat figé** avant le code | L'application refuse les écritures hors périmètre et retient les tâches tant que le contrat n'est pas figé |
| Des merge requests relues une à une alors que les contrôles les valident | **Fusion automatique** (Git > Fusion des merge requests) | 0 token de relecture quand les contrôles bloquants sont verts et qu'aucun fichier protégé n'est touché |
| Un workflow à minuterie qui se lance même quand il n'y a rien à faire | Un **pré-filtre** (tâche sans agent, bug à planifier…) | L'application évalue la condition sans IA : pas de conversation à vide |
| Demander à un agent d'écrire ce qu'un autre doit savoir | Une **notification** entre agents ou une instruction | Une notification se dépose sans appel IA |
| Demander à un agent de « vérifier en relisant » | Un **contrôle automatique** (tests, lint) | L'application l'exécute et ne renvoie que la fin utile de la sortie |
| Tout confier à un modèle puissant | Un modèle **économique** pour le suivi et la coordination, un modèle **fort** pour l'architecture et le code difficile | Les prix varient de plusieurs ordres de grandeur ; notez les points forts et faibles dans *Services IA* |
| Ne pas suivre la consommation | Renseigner les **tarifs**, fixer un **plafond de budget**, lire l'onglet **Coût** | Sans tarif, seuls les tokens sont comptés ; le plafond met les agents en pause avant la mauvaise surprise |
| Discuter longuement avec un agent | Lui confier une **tâche** ; réserver le Dialogue aux précisions | Chaque échange renvoie l'historique récent |
| Garder un agent dont la conversation est « polluée » | **Réinitialiser** l'agent | Repartir d'un contexte propre coûte moins que de traîner un long historique (attention : sa conversation est effacée) |
| De très gros fichiers ou de très grosses merge requests | **Des fichiers cohérents et des MR petites** (une par tâche) | Les agents lisent un plan puis seulement la fonction utile ; le diff fourni aux validateurs est plafonné, au-delà ils doivent relire fichier par fichier |

### 6.2 Obtenir un meilleur travail

| Plutôt que… | Faites… |
|---|---|
| Lancer tout de suite | Écrire d'abord les **spécifications** et les **règles** : langage, style, tests exigés, dossiers interdits |
| Un prompt global flou | Objectif, contraintes, **critères d'acceptation**, ce qui est hors périmètre |
| Lancer en parallèle des tâches qui touchent aux mêmes fichiers | Déclarer les **dépendances** (*Dépend de…*) ou séparer par **modules** |
| Partager une branche entre plusieurs agents (mode git) | **Une branche = un agent** |
| Refuser une validation sans explication | Refuser avec un **motif précis** : il est transmis tel quel à l'agent |
| Valider soi-même une tâche à la main | Laisser l'étape **« à vérifier »** se faire : un statut « terminée » manuel court-circuite la vérification |
| Un bug décrit en une ligne | **Module, gravité, étapes de reproduction**, résultat attendu |
| Un seul agent qui code et relit | Un **QA** avec le droit de vérification et un agent principal qui valide les merge requests |
| Répondre tardivement aux questions | **Répondre vite** : la tâche reste « en attente » tant que vous n'avez pas répondu |
| Autonomie « Autonome » dès le premier jour | Commencer en **Prudent**, passer à **Équilibré** quand vous faites confiance à l'équipe |

### 6.3 Sécurité et prudence

| Plutôt que… | Faites… |
|---|---|
| Un token GitHub aux droits larges | Un token limité au dépôt, avec seulement *Contents* et *Pull requests* ; révoquez-le s'il a été exposé |
| Mettre un secret dans un prompt, une règle ou une tâche | Le placer dans le **service IA** (clé) ou dans l'**environnement / en-têtes fixes** d'un outil : les agents ne le voient jamais |
| Passer tous les outils en « libre » | Garder **« avec accord »** et relire la **commande exacte** ; ne libérer que les outils en lecture seule ou sans effet |
| Exposer l'application sur un réseau sans précaution | Garder `127.0.0.1`, ou un reverse proxy HTTPS et `APM_ALLOW_REGISTER=0` |
| Envoyer un export de projet contenant les clés | Décocher **Inclure les clés API et le jeton GitHub** à l'export, puis ressaisir les clés à l'arrivée ; ne jamais envoyer un export avec clés par un canal non sûr |
| Partager ou envoyer le dossier `data/` | Le traiter comme un secret (il contient les clés API en clair) ; sauvegarder, oui, partager, jamais |
| Activer le pilotage d'interface graphique par défaut | Ne l'activer (`APM_ALLOW_GUI=1`) que sur une machine dédiée ou surveillée |
| Installer n'importe quel serveur MCP | Ne choisir que des serveurs **de confiance** : l'application ne peut pas confiner ce qu'ils font |

---

## 7. Dépannage

| Symptôme | Cause probable | Que faire |
|---|---|---|
| *« python n'est pas reconnu »* | PowerShell ouvert avant l'installation | Rouvrez-le, ou utilisez `py server.py` |
| *Port déjà utilisé* | Autre programme sur le port 8000 | Définissez `APM_PORT` (ex. `8080`) |
| Un agent parle de `MERGE_HEAD` ou d'« environnement bloqué » | Confusion de l'agent : il n'a pas d'environnement local à nettoyer | **Équipe › Diagnostic des blocages** |
| Un agent est **suspendu** | Quota atteint ou service indisponible | Rien : il reprend seul. Sinon vérifiez la clé (**Tester**) et le **plafond de budget** |
| Une tâche reste **« en attente »** | Une question vous attend | Onglet **Décisions** |
| Une merge request reste ouverte alors qu'elle est fermée sur GitHub | Merge request « fantôme » | L'application la rapproche d'elle-même du dépôt ; sinon **Marquer terminée** |
| Un fichier reste **verrouillé** | Agent arrêté ou bloqué | **Équipe › Verrous de fichiers › Libérer** |
| Conflit de fusion qui ne se lève pas | Conflit resté ouvert | **Git & releases › Conflits de fusion › Vérifier / Classer résolu / Relancer / Abandonner** |
| *Clé invalide* ou *modèle introuvable* | Réglage du service | **Services IA › Tester**, puis **Modifier** |
| *« Tunnel connection failed: 407 Proxy authentication required »* (ou *« Proxy : authentification refusée »*) | Le proxy de l'organisation (VPN) refuse la connexion : identifiants absents ou refusés, mot de passe expiré, ou proxy en NTLM / Kerberos | **Services IA › Configurer le proxy** : identifiant et mot de passe, puis **Enregistrer et tester**. En NTLM : relais local Px ou Cntlm. L'application ne retente pas toute seule, pour ne pas verrouiller le compte |
| Un outil est marqué **« à corriger »** | Définition invalide, serveur MCP supprimé, plateforme différente | Lisez les messages sous l'outil dans le menu **Outils** |
| Un outil n'apparaît pas pour un agent | Le rôle n'a pas la case cochée, l'outil est désactivé, ou l'agent n'a pas d'espace de travail (outil en ligne de commande en mode GitHub) | Vérifiez **Rôles** et **Outils** |
| **Importer un projet** affiche *« Ce fichier n'est pas un export de projet myTeam »* | Mauvais fichier (pas un export, ou JSON modifié) | Réexportez depuis l'instance d'origine (**Projets › Exporter**) |
| *« …produit par une version plus récente de myTeam »* | L'export vient d'une version plus récente que celle-ci | Mettez cette instance à jour (`git pull`), puis relancez l'import |
| Après un import complet, **aucune tâche ne démarre** | Le **lancement automatique** est désactivé volontairement à l'import | Vérifiez clés, jeton et répertoire local (compte rendu d'import), puis réactivez-le dans la **Vue globale** |
| Après un import, un agent ou un service est signalé *« clé API à saisir »* | L'export a été fait sans les clés, ou le service est nouveau sur cette instance | **Services IA › Configurer la clé**, puis **Tester** |
| Un agent répond *« Dépôt GitHub ou token non configuré »* ou parle de `main` alors que le projet n'a qu'un répertoire local | Sa « Source de travail » est sur GitHub sans dépôt configuré (corrigé en 1.7.1 : il travaille alors sur le répertoire local) | Mettez à jour (1.7.1) ou **Équipe › Modifier** l'agent → *Source de travail : Répertoire local* ; puis relancez-le |
| Un agent dit qu'il n'existe aucune spécification et ne peut pas en créer | Seul l'**agent principal** écrit les spécifications | Désignez-le agent principal, ou demandez-lui de vous proposer le texte |
| Un agent importé n'a plus de service ou de rôle | Le fichier ne les contenait pas | **Équipe › Modifier** l'agent et choisissez-les |
| Le projet importé s'appelle « Nom 2 », un service « Claude 2 », un rôle « Architecte 2 » | Le nom existait déjà avec un contenu **différent** | Normal ; renommez-le si besoin (le service ou le rôle identique existant est réutilisé, pas dupliqué) |
| Des agents travaillent en « répertoire local » mais rien ne se passe après un import | Le répertoire local n'est jamais exporté | Définissez-le dans **Git & releases** |
| Le lien « Manuel » de *À propos* ne s'ouvre pas | Le manuel n'est pas encore publié sur la branche `main` | Ouvrez `docs/MANUEL.md` dans le dépôt |

---

## 8. Glossaire

| Terme | Définition |
|---|---|
| **Agent** | Un membre IA de l'équipe : prénom, rôle, service IA, droits, branche ou espace de travail |
| **Agent principal** | Coordonne l'équipe, valide les merge requests, tient les spécifications |
| **Autonomie** | Réglage du projet qui décide ce que les agents peuvent faire sans vous |
| **Cache (de prompt)** | Mémoire côté fournisseur qui réduit le prix de la partie stable du prompt |
| **Contrôle automatique** | Test, lint ou build exécuté par l'application à la soumission d'un travail |
| **Export / import de projet** | Transfert d'un projet d'une instance à l'autre par un fichier `.json` (voir [4.15](#415-exporter-et-importer-un-projet)) |
| **Décision** | Demande d'approbation ou question adressée à l'utilisateur |
| **Instruction partagée** | Consigne durable, avec une portée (global, rôle, agent, module), transmise aux agents |
| **Merge request (MR)** | Demande d'intégrer le travail d'un agent dans la branche de travail |
| **MCP** | Protocole standard qui permet de brancher des outils extérieurs ; myTeam peut s'y connecter |
| **Module** | Grand bloc fonctionnel auquel on rattache tâches et bugs |
| **Outil tiers** | Capacité extérieure (programme, API, MCP…) attribuée à des rôles |
| **Projet seul** | Mode d'export sans les agents : ce qui dépendait d'eux repasse « en attente » et l'équipe est à recréer |
| **Release** | Une version livrée : branche de travail `release/<version>`, puis publication, tag et release GitHub |
| **Rôle** | Fonction d'un agent, avec un jeu de droits (défini une fois pour tous les projets) |
| **Service IA** | Fournisseur de modèle (Claude, ChatGPT, Mistral, modèle local…) |
| **Skill** | Fiche de méthode en Markdown que les agents consultent à la demande |
| **Spécifications** | Description du produit, tenue à jour par l'agent principal |
| **Token** | Unité de texte facturée par les services IA (entrée et sortie) |
| **Verrou** | Réservation d'un fichier par un agent en mode répertoire local |
| **Worktree** | Copie de travail git propre à un agent, dans le répertoire local |
| **Workflow** | Enchaînement d'étapes (agent, question, action système) lancé à la demande ou par minuterie |

---

*Ce manuel décrit la version 1.6.1. En cas de doute sur un comportement, le fichier [`CLAUDE.md`](../CLAUDE.md) est la référence technique et le [`CHANGELOG.md`](../CHANGELOG.md) liste les changements de chaque version.*
