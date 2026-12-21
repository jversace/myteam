# Historique des versions — myTeam

Numérotation `MAJEUR.MINEUR.CORRECTIF` : **correctif** (3e chiffre) = bug ; **mineur** (2e chiffre) = évolution ;
**majeur** (1er chiffre) = refonte complète du projet uniquement.
Le numéro courant est défini dans `version.py` ; l'entrée la plus récente ci-dessous doit toujours lui correspondre.

## [1.15.1] — 2026-12-21
Blocage circulaire entre une sous-tâche et sa tâche parente. Correctif.
- Une sous-tâche qui **dépendait de sa tâche parente** (directe ou indirecte) ne démarrait jamais : la parente tire son statut de ses sous-tâches, et toutes les tâches qui dépendaient d'elle restaient bloquées aussi. Cette dépendance est maintenant **ignorée** au lancement, y compris dans les projets existants.

## [1.15.0] — 2026-12-19
Modèles locaux (Ollama et serveurs compatibles OpenAI) et modèle dédié aux analyses. Évolution.
- **Service IA local** (`ai.is_local`) : un service de type OpenAI dont l'adresse est locale (localhost, 127.x) ou marqué `local` (case « Service local » de la fiche, pour un Ollama sur un autre PC) n'exige plus de **clé API**, n'utilise jamais de proxy, a un délai de réponse de 900 s (réglable : champ « Délai maximal d'une réponse »), et a les **appels d'outils natifs désactivés par défaut** (un petit modèle les gère mal). Mode **JSON** (`call_ai(json_mode=True)` → `response_format`), avec repli automatique si le serveur le refuse (`ai.JSON_OFF`).
- **Paramètres** (nouvelle entrée du menu de gauche, réglages globaux de l'application dans `state.settings`) : **Assistants et analyses** (`utility.py`) : un service IA dédié par tâche : vérification des règles, consolidation des instructions partagées, propositions d'amélioration et de correction des règles et assistants de paramétrage (ces deux derniers réservés pour la suite : réglables mais pas encore utilisés). **Sans réglage, un agent du projet s'en charge comme avant.** Si le modèle dédié échoue (réponse invalide après une reprise, serveur éteint), la tâche est confiée à l'agent du projet, ou s'arrête avec un message (choix).
- **Chemin léger** (`engine.utility_run`, `utility.run_json`) : prompt système de 3 lignes + la demande + « FORMAT DE SORTIE », sortie JSON validée par le code (une reprise avec le motif de l'erreur), appels sérialisés par service. À la place de l'agent et de son prompt de 15 000 à 25 000 tokens. Appliqué à `rules_analysis` (même effet que l'action `rules_report`) et à `instr_consolidate` : avec un modèle dédié, la consolidation devient une **proposition à valider** (carte « Proposition de consolidation » dans les instructions : *Appliquer* ou *Ignorer*, jobs `instr_consol_apply` / `instr_consol_discard`) : rien n'est désactivé sans votre accord. L'analyse porte la mention « faite par le modèle … : à confirmer ». Tokens comptés (coût nul), libellé « Assistant (nom du service) ».
- **Modèles locaux** (`ollama.py`, routes `/api/ollama/detect`, `/install`, `/service`) : détection d'Ollama (version, modèles installés), **trois préréglages** modifiables (Léger = phi4-mini, Standard = qwen2.5:7b, Confort = phi4), préréglage conseillé d'après la mémoire vidéo ou vive de la machine de l'application (`nvidia-smi`), **installation en arrière-plan avec progression** (téléchargement puis création d'un modèle dérivé au **contexte de 16 384 tokens**, car Ollama limite par défaut le contexte à 4 000 tokens et l'API compatible OpenAI ne permet pas de le changer par requête), bouton « Ajouter comme service IA » (fiche prête : sans clé, sans proxy, outils natifs coupés, tarifs nuls). Les modèles ne sont pas livrés avec l'application.
- Service IA : nouveau champ « Délai maximal d'une réponse ».
- Tests : classes `FakeLocal` (faux serveur Ollama et OpenAI) et `P15Local` (18 tests) ; total 812 tests.

## [1.14.0] — 2026-12-19
Lot « P2 » de l'analyse d'Idonia : escalades utiles, contrôle des textes de règles, bugs reproductibles. Évolution.
- **Escalade utile** (`add_escalation(..., validate=True)`, `decide`) : quand une tâche est refusée à la vérification `MAX_REVIEWS` fois, la question qui vous est posée montre **les deux avis** (dernier motif du vérificateur et compte rendu de l'agent) et propose une 4e option, **« Valider la tâche telle quelle »** (l'utilisateur tranche contre le vérificateur ; `apply_review` « accepted » par « Vous »). Un compteur `esc_n` indique combien de fois la tâche vous a été soumise : dès la 2e, la réponse recommandée est de valider plutôt que de relancer (sur Idonia, une tâche a ainsi bouclé 3 fois sur « Relancer », 10 refus au total). La décision en attente reste unique par tâche (remplacée, jamais dupliquée) ; les escalades pour échec technique gardent leurs 3 options.
- **Contrôle des textes de règles** (`project_rules.lint_texts`, ajouté à `lint(p, known)`) : quasi-doublons entre instructions actives et règles globales (mots communs ≥ 70 %, car chaque doublon est envoyé à tous les agents à chaque appel) et références à des actions inexistantes (`mot_en_snake_case` entre apostrophes inverses qui n'est pas une action de l'application, `engine.known_actions()`) ; niveau « info ». Sans IA.
- **Bugs reproductibles** : l'action `bug` accepte `file`, `steps`, `expected`, `actual`, `version`, assemblés dans la description ; un bug déclaré par un agent sans fichier, sans étapes et sans description étoffée (60 caractères) est **refusé** avec le modèle à remplir (cas Idonia : « Erreur input_manager.md », 13 exécutions pour un bug introuvable). Nouveau statut **« non reproductible »** (`bug_status`, note de 20 caractères minimum, ajoutée à la description) : le bug est clos sans tâche de correction automatique. Le formulaire de déclaration de l'interface rappelle les informations utiles.
- Déjà en place, donc non recodé : relecture d'un fichier « INCHANGÉ » (`read_file`), remplacement des décisions en attente identiques, compteurs de cache (1.11.0), ordre stable du prompt.
- Tests : classe `P14Qualite` (6 tests) ; total 794 tests.

## [1.13.0] — 2026-12-19
Tâches parentes : responsable et statut automatiques, sans IA. Évolution.
- **Une tâche qui a des sous-tâches est une tâche d'agrégation** (champ `agg`, posé par `rights.create_task` et rafraîchi par `mark_agg` à chaque passage du suivi, même sans le réglage) : aucun agent ne l'exécute. Elle est exclue de tout ce qui comptait le travail d'un agent : occupation dans `dispatch`, tâche en cours (`git_task_of`, `finish`, outils, contexte), arrêt et reprise d'un agent, interruptions, détection de blocage, **vérification par l'agent principal** (`review_task` ne la prend plus : aucun appel IA).
- **Responsable automatique** (réglage « Affectation et statuts automatiques », ex-« Affectation automatique » ; `engine.parent_assignee`) : (1) le **propriétaire du module** si la tâche ne touche qu'un seul module ; (2) sinon l'agent auquel **toutes** les sous-tâches sont affectées ; (3) sinon (sous-tâches réparties entre plusieurs agents, ou plusieurs modules sans règle 1) le **chef de projet**. On attend tant qu'une sous-tâche n'a pas d'agent. Un responsable choisi à la main est conservé ; un responsable déduit (`agg_who`) est recalculé quand les sous-tâches changent. Une sous-tâche n'hérite jamais d'un responsable déduit (pas de travail confié au chef de projet par ricochet).
- **Statut automatique** (`rollup_status`, des tâches les plus profondes aux plus hautes, en un seul passage) : toutes terminées → **terminée** ; toutes terminées ou à vérifier → **à vérifier** ; au moins une entamée (en cours, en attente, à vérifier, terminée) → **en cours** ; sinon **à faire**. Une sous-tâche ajoutée ou rouverte rouvre la tâche parente. Une tâche parente en cours d'exécution par son agent (conversion d'une tâche déjà lancée) est laissée telle quelle.
- **Action `task_split`** (proposée à l'agent principal ; le responsable de la tâche reste autorisé à l'appeler) : quand une tâche parente contient aussi du travail propre, crée la sous-tâche « <titre> — travail propre » qui reprend sa description, son responsable (s'il n'est pas déduit) et ses modules ; la tâche n'agrège plus que l'état de ses sous-tâches. Refusée si la tâche est terminée ou en cours d'exécution par son agent.
- Tests : classe `P13Parentes` (16 tests) ; total 788 tests.

## [1.12.0] — 2026-12-19
Répartition des modules par l'agent principal et cache copié dans les nouveaux espaces de travail. Évolution.
- **Action `module_set`** (agent principal seulement ; `engine.module_set_act`) : propose **en un seul lot** la répartition des modules entre agents : `{"do":"module_set","items":[{"module","owner","paths"}],"why"}`. Rien n'est appliqué avant votre validation : une décision de type `modset` (« Répartition des modules ») apparaît dans l'onglet Décisions avec le tableau ancien → nouveau propriétaire et les fichiers ; **Accepter** applique tout le lot (puis `tick` : l'affectation automatique donne aux propriétaires les tâches de leurs modules), **Refuser** ne change rien et prévient l'agent. Modules et agents inconnus refusés avec la liste des noms valides ; « rien à changer » si le lot est déjà en place ; une proposition identique en attente n'est pas dupliquée. Les fichiers (`paths`) n'ont d'effet qu'avec un propriétaire (périmètres, 1.10.0). Les contrats ne sont pas modifiables par cette action.
- **Cache copié dans les nouveaux espaces de travail** (`project.seed_dirs`, bouton « Cache copié dans les nouveaux espaces de travail » de l'onglet Git ; `gitlocal.LocalGit.seed`) : les dossiers non versionnés listés (ex. `.godot`) sont copiés, à la création d'un **nouveau** worktree, depuis le worktree d'intégration (sinon le dépôt racine). Un dossier déjà présent n'est jamais écrasé, toute erreur de copie est ignorée, les chemins absolus, `..`, `.git` et `.myteam` sont refusés (5 dossiers au plus). Évite de tout réimporter dans chaque worktree ; `godot-import` reste utile pour les ressources modifiées depuis.
- Tests : classe `P12Repartition` (7 tests) ; total 772 tests.

## [1.11.0] — 2026-12-19
Automatismes issus de l'analyse du projet Idonia : plus besoin de demander la création, l'affectation et le lancement des tâches. Évolution.
- **Affectation automatique** (`auto_assign = on`, bouton « Affectation automatique » de l'onglet Git ; `engine.auto_work`, appelé par le suivi avant `dispatch`, **sans IA**) : chaque tâche « à faire » sans agent (feuille, hors tâche système) est affectée par le code : au **propriétaire de l'un de ses modules**, sinon au **responsable de sa tâche parente**, sinon à l'**agent par défaut** (`default_assignee`) ; les agents en mode manuel sont ignorés. Sans choix possible, une seule alerte est journalisée (`auto_noassign`). Le lancement reste celui du suivi automatique. Remplace les workflows d'affectation.
- **Correction automatique des bugs** (même réglage) : un bug ouvert ou rouvert resté sans tâche de correction non terminée reçoit sa sous-tâche (`Corriger : …`, `Corriger (nouvelle tentative N) : …`) sous « Corrections : <module> », affectée comme ci-dessus. Délai de grâce de 90 s (`BUG_GRACE`, `bug.ts`) pour que l'agent qui déclare le bug crée lui-même sa tâche.
- **Doublons** : proposer un module qui existe déjà est refusé à la proposition (avec son id) ; accepter une proposition devenue un doublon **close la décision** (« rien à créer, … ») au lieu d'une erreur qui la laissait en attente. Une tâche dont le titre ressemble fortement à une tâche **ouverte** des mêmes modules (`rights.similar_open_task`, mots communs ≥ 60 %) est refusée avec la tâche existante, sauf justification dans le champ facultatif `distinct`.
- **JSON tolérant** : retours à la ligne et tabulations bruts dans les chaînes (DeepSeek) acceptés dans les appels d'outils natifs et dans les blocs `action` (`json.loads(strict=False)`) : fin des « bloc(s) action illisible(s) ».
- **Compteurs de cache** : lectures du cache des services compatibles OpenAI (DeepSeek `prompt_cache_hit_tokens`, OpenAI `prompt_tokens_details.cached_tokens`) désormais comptées (`usage.cache_read`) ; coût calculé avec le **tarif de cache** du service (nouveau champ « Tarif des tokens lus en cache », défaut 10 % du tarif d'entrée). Les coûts DeepSeek affichés étaient jusqu'ici surestimés.
- Tests : classe `P11Automatismes` (13 tests) ; total 765 tests.

## [1.10.0] — 2026-12-18
Travail en parallèle sans se marcher dessus (lot « P1 » issu de l'analyse du projet Idonia) : périmètres des modules, contrats d'interface, fusion automatique, contrôles inexécutables. Évolution.
- **Périmètre des modules** (`perimeter.py`, appliqué par le code) : un module peut avoir un **propriétaire**, des **fichiers** (motifs `scripts/core/**`, `docs/`, un par ligne) et un **contrat**. Écrire dans les fichiers d'un module dont on n'est pas propriétaire est refusé (`file_act`, donc `write_file`, `edit_file`, `write_chunk`, `delete_file`) avec la marche à suivre : décrire le changement au propriétaire par `notify`. L'agent principal est exempt. Sans propriétaire, aucune restriction : rien ne change pour les projets existants. Le prompt et le contexte de travail indiquent propriétaire, fichiers et contrat de chaque module.
- **Contrats d'interface** : un module déclare un fichier de contrat et son rédacteur (défaut : le propriétaire). État **brouillon** (seul le rédacteur y écrit) ou **figé** (nul ne le modifie ; version +1 à chaque figeage). Nouvelles actions `contract_freeze{module}` et `contract_unfreeze{module, why}` (rédacteur ou agent principal) : les agents dont une tâche non terminée est liée au module sont prévenus dans leur boîte de réception. **Une tâche liée à un module dont le contrat n'est pas figé ne démarre pas** (dépendance `deps_unmet`), sauf celle du rédacteur du contrat : fin des implémentations écrites avant leurs interfaces. Les actions n'apparaissent dans le prompt que si un contrat existe et que l'agent peut les utiliser. Réglages dans la fenêtre du module (propriétaire, fichiers, contrat, rédacteur, état) ; la liste des modules les affiche.
- **Fusion automatique des merge requests** (`merge_policy = auto`, réglage « Fusion des merge requests » de l'onglet Git) : en mode git local, une MR est fusionnée dans la cible **sans validateur** (0 token) quand tous les contrôles bloquants sont verts (au moins un, état de référence vert) et qu'elle ne touche aucun **fichier protégé** (contrats des modules, motifs `protected`). Sinon, validation par un agent comme avant, et la raison est journalisée. Option `task_check = auto` : la tâche dont la MR a été fusionnée automatiquement est acceptée sans vérificateur. Par défaut rien ne change (`review`).
- **Contrôles inexécutables** : un contrôle dont le programme est introuvable (`'godot' n'est pas reconnu…`, `command not found`) est repéré (`UNRUNNABLE`), jamais bloquant, signalé **une seule fois** à l'utilisateur avec la correction à faire (chemin complet de l'exécutable), et affiché comme tel dans la liste des contrôles : fini les agents qui tentent de « corriger » un échec qui n'est pas le leur.
- Vue en lecture seule de la cible pour tous les agents : déjà disponible (`git_log` / `git_show` avec `rev`), inchangée.
- Tests : classe `P1Perimetres` (13 tests) ; total 752 tests.

## [1.9.0] — 2026-12-18
Fiabilité des agents (lot « P0 » issu de l'analyse du projet Idonia) : appels d'outils natifs, tâches sans relances inutiles, `finish`, validations idempotentes, pré-filtre des workflows. Évolution.
- **Appels d'outils natifs** (`ai.py`) : l'application propose au modèle un outil `action` (function calling Anthropic et compatible OpenAI) ; les appels sont ramenés au format historique (blocs ```` ```action ````), donc moteur, historique et tests inchangés. Les arguments sont du JSON structuré valide, plusieurs appels dans une même réponse : fin des « bloc action invalide » et des fuites du format d'appel de DeepSeek (`DSML`) observées sur Idonia (32 et 7 occurrences en 7 jours). Une réponse tronquée au milieu d'un appel est signalée à l'agent. Si l'API refuse les outils (400/422), repli automatique en texte pour ce service (une seule fois, `ai.NATIVE_OFF`). Réglage par service : **Appels d'outils natifs** = Automatique (défaut) ou Désactivés.
- **Boucle de tâche sans relances inutiles** (`engine.ask(task=…)`, `run_task`) : tant que la tâche est « en cours », un tour d'actions réussies sans retour à lire ne termine plus l'échange (accusé court « ✔ … », l'agent continue). Avant, chaque écriture réussie coûtait une relance « Tu n'as pas déclaré la tâche terminée » (67 sur Idonia). Une tâche conclue (`finish`, `submit_task`, `task_status`, `ask_user`) n'ouvre plus de tour pour « lire » la confirmation. Relance (`NUDGE`) raccourcie, réservée au tour sans action.
- **Action `finish`** : `{"do":"finish","status":"done|blocked","summary":"…","options":[…]}`, sans identifiant (tâche en cours de l'agent). `done` = `submit_task` ; `blocked` = question à l'utilisateur liée à la tâche (`ask_user`). Règle par défaut « actions » mise à jour ; l'en-tête des actions demande de regrouper les actions indépendantes dans une même réponse.
- **Validations idempotentes** : `mr_review` / `task_review` sur un élément déjà traité renvoient une information (« déjà traitée : statut … ») et non un refus ; `mr_review` aligne d'abord la MR sur le dépôt (`sync_mrs`), et `review_mr` ne dérange plus le validateur si la MR est déjà fusionnée ou fermée dans git/GitHub (0 appel IA).
- **Pré-filtre de workflow** (`guard`) : un workflow déclenché par minuterie ou par événement n'est lancé que s'il y a matière, **évalué par le code** (`project_rules.guard_met`) : `unassigned_todo`, `bug_to_plan`, `mr_open`, `task_to_verify`. Sinon : aucun déroulement, aucune ligne de journal, aucun appel IA (`wf_state[id].skips`). Les déclenchements à la demande ne sont jamais filtrés. Réglage dans la fenêtre du workflow ; `lint` signale un pré-filtre inconnu ou sans effet.
- Tests : classe `P0Fiabilite` (17 tests : conversion Anthropic/OpenAI, JSON illisible, appel tronqué, repli, boucle, `finish`, idempotence, pré-filtre) ; total 739 tests.

## [1.8.5] — 2026-12-14
Plan et lecture ciblée du code : prise en charge de GDScript (Godot). Correction.
- **Problème** : l'outil `outline` (plan d'un fichier ou du dépôt, sans IA) ne reconnaissait pas `.gd`. Sur un projet Godot, il répondait « langage non reconnu » pour un fichier et « (aucun fichier source reconnu) » pour le dépôt : un agent y voyait du vide et en concluait que sa lecture était cassée (Hugo, projet de jeu). Le dossier `.godot` (cache d'import) n'était pas non plus exclu.
- **Correction** : `outline`, la lecture d'un symbole (`read_symbol`) et le plan du dépôt reconnaissent GDScript : `class_name`, classes internes, `func` (dont `static`), `signal`, `enum`, `const` et variables du niveau fichier, avec leurs lignes ; la fin d'un bloc se déduit de l'indentation (lignes vides et commentaires ignorés). Le dossier `.godot` est exclu du plan.
- Quand rien n'est reconnu, le plan dit comment continuer (« liste les dossiers avec list_files et lis les fichiers avec read_file ») au lieu de rester muet.
- Les scènes et ressources (`.tscn`, `.tres`, `project.godot`) restent lisibles avec `read_file` ; elles ne sont pas analysées.
- Tests : symboles GDScript, bornes d'un bloc, exclusion de `.godot`, message sans fichier reconnu.

## [1.8.4] — 2026-12-14
Git local : `git_log` / `git_show` ne laissent plus un agent lire sa propre branche sans le savoir. Correction.
- **Problème** : seul le paramètre exact `rev` était reconnu. Un agent qui écrivait `"branch":"develop"` ou `"ref":"develop"` voyait son paramètre **ignoré en silence** et lisait l'historique de sa propre branche, en retard sur la cible. Il en concluait à tort qu'une MR n'était pas fusionnée (Léna sur la MR #4 : sa branche s'arrêtait à la fusion de la MR #7).
- **Correction** : `rev`, `ref`, `branch`, `branche`, `target` et `cible` sont acceptés pour `git_log` et `git_show`. Sans paramètre, `git_log` nomme la branche lue (« Historique de TA branche (task/lena/libre) ») et ajoute, si elle est en retard sur la cible, un avertissement chiffré avec la commande à utiliser (`rev`) et `sync`. `git_show` nomme la révision lue.
- Tests : alias de paramètre, avertissement de retard, absence d'avertissement avec `rev` (719 tests).

## [1.8.3] — 2026-12-14
Vérification d'une tâche en mode git local. Correction.
- **Problème** : le message envoyé au vérificateur nommait la branche historique de l'agent (« agent/hugo ») au lieu de sa vraie branche de tâche (`task/hugo/<id>-<titre>`), ne fournissait aucun diff, et lui demandait de relire le travail avec `read_file` + `"agent":"Hugo"`, action **refusée** en mode git local. Le vérificateur ne pouvait donc pas lire le travail (« branche agent/hugo non résoluble ») et se rabattait sur les seules preuves.
- **Correction** : en mode git local, le message donne la branche réelle de la tâche (ou la branche héritée de l'agent), fournit le diff contre la cible, et indique `git_show` avec `rev` pour un fichier tronqué. Si aucune branche n'existe, il le dit au lieu d'inventer une consigne inapplicable. Les preuves nomment aussi la bonne branche. Les autres modes (GitHub, répertoire partagé) sont inchangés.
- Tests : message de vérification avec branche réelle, diff, `git_show`, sans `read_file` « agent » (719 tests).

## [1.8.2] — 2026-12-13
Git local : éviter que la confusion « MR non fusionnée » revienne. Amélioration.
- **Règle par défaut (mode git local)** : pour savoir si une MR est fusionnée, fait foi son statut dans l'application, ou `git_log` avec `rev=<cible>` ; `git_log` sans `rev` montre la branche de l'agent et n'autorise jamais à conclure qu'une MR n'est pas fusionnée ; vérifier avant de bloquer les autres. Elle est recalculée à chaque tour : elle s'applique aussi aux projets existants, sans migration. Règle fixe du mode git local (non remplaçable par une règle du projet).
- **Contexte de travail** (`get_work_context`) : nouvelle ligne « Merge requests déjà fusionnées (statut de l'application, il fait foi) : #3 → develop, … », avec le moyen de vérifier dans git.
- **Résultat d'une fusion** : indique le commit obtenu dans la cible (« fusionnée dans develop (commit 4608b4c) »), que l'agent peut retrouver avec `git_log` + `rev`.
- Texte de la règle volontairement court (budget de tokens des règles respecté).
- Tests : commit dans le message de fusion, MR fusionnées dans le contexte de travail (718 tests).

## [1.8.1] — 2026-12-13
Git local : un agent peut lire l'historique de `develop`. Correction.
- **Problème** : l'action `git_log` ne montre que les commits de la **branche de l'agent** (son worktree). Léna, qui valide les merge requests, la lisait comme l'historique de `develop`, n'y voyait aucune fusion (sa propre branche ne les contient qu'après `sync`) et en concluait que les fusions n'avaient pas eu lieu, alors que l'application les avait faites (MR « fusionnée dans develop (git local) »).
- **Correction** : `git_log` accepte un paramètre facultatif `rev` (ex. `{"do":"git_log","rev":"develop"}`) pour lire l'historique d'une autre branche, notamment la cible des merge requests. Sans `rev`, comportement inchangé. Un `rev` inconnu ou commençant par `-` est refusé. L'aide donnée aux agents précise la différence.
- Tests : `git_log` avec `rev` (branche différente, `HEAD`, valeurs refusées).

## [1.8.0] — 2026-12-13
Onglet Tâches : filtre d'affichage. Évolution.
- **Filtre** : deux boutons en haut de l'onglet, **Toutes (n)** et **Non terminées (n)**. Le second masque les tâches au statut « terminée ».
- Une tâche terminée reste affichée tant qu'une de ses sous-tâches (à tout niveau) n'est pas terminée, pour ne jamais couper l'arborescence. Si tout est terminé, un message l'indique avec le nombre de tâches masquées.
- Le choix est mémorisé dans le navigateur (par appareil, pas par projet) ; il ne modifie aucune donnée ni l'avancement (%) affiché ailleurs.
- Aucun changement côté serveur ni côté agents.

## [1.7.2] — 2026-12-13
Validation des merge requests par un agent. Correction.
- **Problème** : l'agent chargé de valider (ex. Léna) répondait à chaque validation « Cette merge request n'est pas en attente de validation », pour toutes les MR et tous les verdicts, alors que les MR étaient bien ouvertes. Le message de validation ne montrait que le **numéro** (`MR #1`) alors que l'action `mr_review` cherchait l'**identifiant interne** : l'agent renvoyait « 1 » ou « #1 », la MR n'était pas trouvée et le refus était présenté comme « pas en attente ». Les MR restaient ouvertes (et bloquaient les agents via `get_blockers`).
- **Correction** : `mr_review` accepte désormais l'identifiant **ou** le numéro affiché (`2`, `#2`, `MR #2`) (`engine.find_mr`). Le message de validation, `get_work_context` et `get_blockers` indiquent maintenant le numéro **et** l'id. Les refus sont précis : « introuvable » (avec la liste des MR en attente et leur id) ou « statut X » (au lieu d'un faux « pas en attente »).
- Tests : `test_mr_review_accepte_le_numero_affiche` (717 → 718 tests).

## [1.7.1] — 2026-12-09
Agents sur répertoire local sans dépôt GitHub. Correction.
- **Problème** : dans un projet créé sur un répertoire local (sans dépôt GitHub ni jeton), un agent dont la « Source de travail » était restée sur **GitHub** (valeur par défaut du formulaire) répondait « Dépôt GitHub ou token non configuré » et se croyait obligé de passer par `main`, sans pouvoir lire le code.
- **Correction** : un agent réglé sur GitHub dans un projet qui a un **répertoire local** mais **aucun dépôt GitHub utilisable** (adresse ou jeton manquant) travaille désormais sur le répertoire local (lecture, écriture, verrous, règles du mode « local »). Dès qu'un dépôt et son jeton sont renseignés, il repasse sur GitHub. Le formulaire de recrutement propose aussi « Répertoire local » par défaut dans ce cas.
- Les spécifications ne peuvent toujours être créées ou modifiées que par l'**agent principal** (le premier agent recruté, ou celui désigné comme tel).
- Tests : `RepliLocal` (5 tests) ; les fixtures de 8 tests qui simulent un agent GitHub déclarent désormais un dépôt (712 → 717 tests).

## [1.7.0] — 2026-12-09
Proxy réseau. Évolution (nouvelle fonction ; voir « Proxy réseau » dans `CLAUDE.md`).
- **Réglage de proxy** (vue **Services IA** → carte **Proxy réseau** → **Configurer le proxy**) : trois modes. **Proxy du système** (défaut, comportement d'avant : variables `HTTP_PROXY` / `HTTPS_PROXY`, réglages Windows), **Proxy manuel** (adresse saisie) et **Sans proxy**. Identifiant et mot de passe du proxy (authentification « Basic ») en champs dédiés — plus besoin de les encoder dans une adresse —, liste d'hôtes joints sans proxy (noms, suffixes `.interne.local`, réseaux `10.0.0.0/8`) ; `localhost` et les adresses locales passent toujours en direct. Bouton **Enregistrer et tester**, et bouton **Tester** seul.
- **S'applique** aux appels aux services IA, à GitHub (API REST) et aux skills, ainsi qu'aux commandes git du mode git local (le proxy leur est transmis par l'environnement, sans écrire de mot de passe dans `.git/config`). Un service IA peut être réglé sur **Toujours sans proxy** (Services IA → Modifier → « Proxy pour ce service »).
- **Erreur 407** (« Tunnel connection failed: 407 Proxy authentication required ») : message clair (identifiants absents ou refusés, NTLM / Kerberos → relais local Px ou Cntlm), et **plus aucune nouvelle tentative automatique** (trois essais pouvaient verrouiller le compte du proxy) ; l'agent concerné n'est pas relancé en boucle.
- Les outils tiers de type API et les serveurs MCP http restent **sans proxy** (adresses locales).
- Nouveau module `proxy.py` (bibliothèque standard), route `POST /api/proxy/test`, `tests/test_proxy.py` (21 tests, avec un faux proxy qui exige une authentification), manuel (§ 3.3, 4.14 et dépannage).

## [1.6.1] — 2026-12-08
Documentation utilisateur. Correction (manuel uniquement, aucun changement de comportement).
- **Manuel** : l'export / import de projet est repris dans l'introduction (tableau « Ce que l'application fait pour vous »), le démarrage rapide, la sécurité (§ 4.14 et 6.3 : le fichier d'export contient les clés par défaut), le dépannage (7 nouvelles lignes : fichier refusé, version trop récente, aucune tâche qui démarre après un import, clé à saisir, service ou rôle manquant, noms suffixés d'un chiffre, répertoire local) et le glossaire.
- Correction : la dernière ligne du manuel annonçait encore la version 1.5.0.

## [1.6.0] — 2026-12-08
Export et import de projet. Évolution (nouvelle fonction ; voir « Export / import de projet » dans `CLAUDE.md`).
- **Exporter** (liste des Projets → **Exporter**) : un fichier `.json` réimportable dans une autre instance de myTeam. Deux contenus : **Complet** (le projet avec ses agents, leurs rôles et leurs services IA) ou **Projet seul** (sans agents : l'équipe est à recréer ; ce qui était « en cours » ou « à vérifier » repasse « en attente », les bugs « en correction » repassent « ouvert », les merge requests ouvertes sont annulées, les décisions en attente ne sont pas reprises, les étapes de workflow confiées à un agent précis passent à son rôle). Case « Inclure les clés API et le jeton GitHub » (cochée par défaut ; à décocher pour un fichier partageable).
- **Importer** (liste des Projets → **Importer un projet**) : crée toujours un **nouveau projet** (nouvel identifiant ; « Nom 2 » si le nom existe déjà), puis affiche un compte rendu. Un **service IA** n'est créé que s'il n'existe pas déjà (même type d'API, même URL, même modèle et même clé) ; sinon les agents sont rattachés à l'existant ; si le nom est pris par un service différent : « Nom 2 », « Nom 3 »… Un **rôle** n'est créé que s'il n'existe pas rigoureusement à l'identique (nom, description, droits) ; sinon les agents sont rattachés à l'existant ; nom pris par un rôle différent : « Nom 2 »… (les instructions `role:<nom>` du projet suivent le renommage).
- **Import d'un projet complet** : l'exécution en cours n'est pas reprise telle quelle : les tâches « en cours » sont remises « à faire » (reprise là où l'agent s'était arrêté, comme après un redémarrage), verrous et attentes sont vidés, et le **lancement automatique des tâches est désactivé** (à réactiver dans la Vue globale une fois clés, jeton et répertoire local vérifiés).
- Ne sont pas transportés : le répertoire local (propre à la machine), les outils tiers et les droits d'outils des rôles (identifiants propres à chaque instance), les skills.
- Nouveau module `transfer.py` (fonctions pures), routes `GET /api/project/export` et `POST /api/project/import` (atomique : un fichier refusé ne modifie rien), `tests/test_transfer.py` (26 tests), manuel (§ 4.15 et cas d'usage 5.11).

## [1.5.1] — 2026-12-07
Correctifs d'interface. Correction (2 points).
- **Brouillons conservés** : le texte saisi dans un champ de dialogue (agent, vue globale), de réponse ou de motif de refus d'une décision, ou dans un champ de proposition, mais pas encore envoyé, n'est plus perdu quand on change d'onglet, de vue ou de projet (mémoire du navigateur, par projet et par agent ; vidé à la déconnexion). L'envoi, l'effacement du champ ou la disparition de la carte le font oublier.
- **Titre des tâches, bugs et modules au survol de leur id** : dans les messages des agents, les questions de décision, leur impact et leur recommandation, un id connu (tâche, bug, module) est souligné en pointillés et une info-bulle affiche le titre et le statut. Seuls les ids existant dans le projet sont reconnus.
- **Consigne aux agents** (règle de socle `coordination`) : citer une tâche, un bug ou un module par son titre suivi de son id entre parenthèses.

## [1.5.0] — 2026-11-29
Manuel utilisateur. Évolution (documentation et menu « À propos »).
- **Manuel utilisateur** `docs/MANUEL.md` : introduction, démarrage rapide, description de l'interface et de chaque onglet, mécanismes (agents, droits et autonomie, décisions, instructions et règles, workflows, cycle de vie des tâches, bugs, modes de travail et git, contrôles automatiques, outils tiers, skills, sécurité), 10 cas d'usage pas à pas, conseils « faire ceci plutôt que cela » (économie de tokens, qualité, sécurité), dépannage et glossaire.
- Menu **À propos** : nouveau lien « lire le manuel sur GitHub » (`GET /api/version` renvoie aussi `manual`).
- `README.md` : lien vers le manuel.
- `tests/test_version.py` : le manuel doit exister, avoir ses sections, des liens internes valides et déclarer une version présente dans le CHANGELOG.
- Règle ajoutée à `CLAUDE.md` : mettre à jour le manuel à chaque évolution visible de l'interface ou du comportement.

## [1.4.0] — 2026-11-28
Outils tiers, Lot 4 : API locales (socket, COM) et pilotage d'interface graphique ; release notes. Évolution : voir « Outils tiers » dans `CLAUDE.md`.
- **Socket** : un outil envoie un message (modèle fixe, paramètres validés et sans saut de ligne) à un port TCP local ou à un socket Unix, puis lit la réponse (options `eol`, `read`).
- **COM (Windows)** : un outil appelle UNE méthode d'un objet COM (pywin32 optionnel) ; `WScript.Shell`, `Shell.Application`, `Scripting.FileSystemObject`… sont refusés d'office.
- **Pilotage d'interface graphique** : suite d'étapes fixes (`click`, `type`, `key`, `wait`) rejouées sur le bureau (Windows : ctypes ; Linux : xdotool). Désactivé tant que `APM_ALLOW_GUI=1` n'est pas défini, **toujours « avec accord »** (jamais libre), vigilance « élevée ».
- Menu Outils : types Socket, COM et Interface graphique ; un agent ne peut ni créer ni modifier un outil de ces types.
- **Release notes** : un fichier `release-notes/vX.Y.Z.md` par version (de la 1.0.0 à la 1.4.0), exigé par `tests/test_version.py` ; règle ajoutée à `CLAUDE.md`.
- Corrigé (introduit pendant les lots 1 à 3, jamais publié) : la sortie d'un outil réduite à un nombre (« 42 ») était prise pour une barre de progression et supprimée ; `checks.compact(…, keep_numbers=True)`.
- 119 tests dans `tests/test_tools.py` (dont faux xdotool, faux modules COM, serveurs TCP et Unix).

## [1.3.0] — 2026-11-28
Outils tiers, Lot 3 : client MCP. Évolution : voir « Outils tiers » dans `CLAUDE.md`.
- **Serveurs MCP** (menu Outils) : l'application se connecte à un serveur MCP en `stdio` (programme lancé sans shell, environnement nettoyé + variables fixes invisibles des agents) ou en `http` (JSON ou SSE, sans proxy ni redirection, adresse locale par défaut). « Découvrir les outils » les liste et les importe au registre (niveau « avec accord », aucun rôle tant que vous ne les attribuez pas).
- **Outils de type MCP** : mêmes droits par rôle, mêmes niveaux, mêmes cartes d'approbation, mêmes étapes de workflow et même journal que les autres outils ; un agent n’ouvre jamais de session MCP et ne peut ni créer ni modifier un outil MCP ; une demande approuvée est annulée si son serveur a changé ; sortie du serveur signalée à l'agent comme donnée, jamais comme consigne ; interruption à l'arrêt d'un agent (stdio).
- Route `POST /api/mcp/discover`, `POST /api/tools/check` étendue aux serveurs ; 95 tests dans `tests/test_tools.py` (faux serveurs MCP stdio et HTTP).
- Documentation : note de sécurité d'exploitation (exécution de programmes par tout utilisateur connecté : fermer l'inscription si l'application est exposée).

## [1.2.0] — 2026-11-28
Outils tiers, Lot 2. Évolution : voir « Outils tiers » dans `CLAUDE.md`.
- **Type API** : un outil peut appeler une API HTTP installée sur la machine (méthode, adresse à `{paramètres}` encodés, corps JSON, en-têtes fixes saisis par l'utilisateur et invisibles des agents). Adresse locale par défaut, sans proxy ni redirection, réponse limitée ; utilisable aussi par les agents en mode GitHub (pas d'espace de travail requis).
- **Propositions d'outils par les agents** : nouvelle action `tool_propose` et nouveau droit de rôle « Proposer des outils tiers » (toujours soumis à approbation). Carte « 🧰 Outil proposé » dans les Décisions : l'utilisateur approuve (outil ajouté ou modifié, niveau « avec accord ») et choisit s'il autorise le rôle de l'agent. Un agent ne fixe ni en-têtes ni adresse non locale.
- **Workflows** : nouvelle étape système `run_tool` (sans IA) ; confirmation par défaut, obligatoire si l'outil demande l'accord de l'utilisateur ; ok/ko selon le code de sortie (ou HTTP 2xx).
- Menu Outils : sélecteur de type (ligne de commande / API) et champs API ; journal : colonne « Accord » (libre / vous / workflow) ; 67 tests dans `tests/test_tools.py`.

## [1.1.0] — 2026-11-28
Outils tiers pilotés par les agents (Lot 1 : type CLI). Évolution : voir « Outils tiers » dans `CLAUDE.md`.
- Nouveau menu **Outils** (niveau application) : registre d'outils (nom, description, programme, arguments avec `{paramètres}` typés, plateforme, délai, niveau libre / avec accord / interdit, activation) avec contrôle statique affiché (erreurs, avertissements, vigilance, aperçu de la commande).
- Nouveau droit **par rôle** : outils autorisés (cases dans la vue « Rôles »). Aucun outil par défaut.
- Nouvelles actions d'agent `tools_list` et `tool_run` (proposées seulement aux agents ayant au moins un outil, en répertoire local ou mode git) ; l'application construit la commande **sans shell**, valide chaque paramètre (type, motif, choix, chemin confiné, pas d'option déguisée) et exécute dans l'espace de travail de l'agent.
- Niveau « avec accord » : carte « 🛠️ Outil demandé » dans les Décisions (commande exacte) ; approbation → exécution par l'application puis résultat remis à l'agent (relance de sa tâche ou boîte de notifications, sans appel IA) ; la demande est annulée si l'outil, les droits ou la commande ont changé entre-temps.
- Exécuteur confiné (`tools.py`) : programme jamais dans l'espace de travail des agents, shells et élévation de privilèges refusés d'office, délai maximal, sortie limitée, environnement nettoyé (ni jeton ni clé), un lancement à la fois par outil, interruption à l'arrêt/annulation d'un agent.
- Journal : `p.tool_runs` (carte dans l'onglet Équipe) et ligne dans l'historique du projet.
- Route `POST /api/tools/check` ; 42 tests (`tests/test_tools.py`).

## [1.0.0] — 2026-11-27
Version initiale figée (tag `v1.0.0` sur `main`). Les évolutions et corrections suivantes se font sur la branche `DEV`.
- Mise en place du versionnement : `version.py`, route publique `GET /api/version`, version affichée dans le titre de l'application (onglet du navigateur, barre de menu, écran de connexion).
- Menu « À propos » : numéro de version et lien vers le dépôt GitHub.
