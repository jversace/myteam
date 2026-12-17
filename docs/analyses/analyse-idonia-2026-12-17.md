# Analyse du projet Idonia (export myteam du 17/12/2026)

Période couverte : 11/12 → 17/12/2026 (7 jours). Source : `myteam-Idonia-complet-2026-12-17.json` (app v. de l'export, 5 agents, 23 tâches, 24 MR, 56 décisions, 3 567 lignes de journal).

## 1. Chiffres clés

| Mesure | Valeur | Lecture |
|---|---|---|
| Appels LLM | 1 282 | |
| Tokens en entrée / sortie | 23,9 M / 0,41 M | ratio 58 : 1, l'essentiel du coût est du contexte relu |
| Part de cache | ≈ 2 % (0 sur les 300 derniers appels) | le préfixe du prompt n'est pas stable |
| Coût | 18,88 $ | |
| Exécutions de workflow | 118 (94 minuterie + 24 événement) | quasi toutes « rien à faire » |
| Relances « Tu n'as pas déclaré la tâche terminée » | 67 | l'app interrompt les agents qui travaillent |
| Fuites de format d'outil (`DSML`) / JSON invalides | 32 / 7 | le protocole d'actions en texte est fragile |
| Décisions demandées à l'utilisateur | 56 (20 validations de création, 36 questions) | près de 30 questions sur 36 portent sur un dysfonctionnement, une relance ou un manque d'information, pas sur une décision de conception |
| Plus longue boucle | « Réaligner T2 sur T1 » refusée 10 fois, 8 relances « Suivi » à l'utilisateur | |
| Léna (agent principal) | 639 messages système reçus, 223 appels sur les 300 derniers | goulot d'étranglement |
| Coût de Léna dû aux réponses vides | 186 appels sur 223 ont moins de 150 tokens en sortie : 3,07 M tokens en entrée, 2,04 $ sur 2,57 $ | ≈ 80 % de son coût sert à constater « rien à faire » |

Livré en 7 jours : contrats du socle (T1), implémentation (T2), plan de test (T3), exigences de rendu (T4), debug, harnais headless, rendu, personnage, contrôles, scène jouable. Le contenu est réel, mais une grande partie de l'effort est absorbée par la mécanique.

## 2. Ce qui ne va pas dans l'application

### 2.1 État incohérent : « blockers fantômes » et actions refusées
- MR affichées « en attente de validation » alors que `mr_review` répond « pas en attente » (décisions 20, 21, 38, 62, 72, 80). Léna a posé un diagnostic faux deux fois (« develop ne contient pas T2 », puis correction à la décision 80).
- Même défaut sur `task_review` (décision 52).
- Conséquence : rien n'entre dans develop pendant ~2 jours, malgré la règle « merger régulièrement ». L'utilisateur est sollicité 8 fois pour un problème d'outil.
- Cause racine : l'état de l'app est une copie de l'état git, sans réconciliation.

### 2.2 Boucle d'agent mal conçue
- Les agents émettent des blocs ```` ```action ```` en texte, parfois une seule action par tour. Axel a fait 15 `edit_file` successifs sur un même fichier, chaque tour étant suivi d'une relance « tu n'as pas déclaré la tâche terminée ».
- Les relances (67) coûtent un appel complet chacune et poussent les agents à conclure trop tôt ou à rendre la main.
- DeepSeek laisse fuiter son propre format d'appel (`DSML`, 32 fois) et produit du JSON invalide (7 fois). Un protocole en texte libre n'est pas fiable.

### 2.3 Workflows par minuterie : coût sans valeur
- « Affectation des bugs » et « Affectation des tâches non affectées » tournent toutes les 30 min et sur événement. Chaque exécution ouvre une conversation LLM de 14-19 k tokens, avec deux appels (étape + « conclus avec wf_step »), pour répondre « aucun bug, aucune tâche ».
- Ces workflows interrompent aussi les agents concernés.

### 2.4 Pas de cache, contexte relu en boucle
- `docs/architecture/socle.md` (31 Ko) est lu 54 fois et transmis en « morceaux » (14 fois) ; les tâches de contrat sont réécrites en éditions successives.
- Cache ≈ 0 : le contexte volatil (état du worktree, historiques) est placé avant le préfixe stable.

### 2.5 Les agents écrivent du code sans pouvoir le compiler
- `godot` n'est pas dans le PATH : tous les checks sont rouges (« baseline red », non bloquants), donc ignorés. Résultat : le bug 9c670d67 (mots-clés Godot 3, inférence de type) n'a été vu que quand l'utilisateur a ouvert develop dans Godot 4.7.
- Le bug « Erreur input_manager.md » (13 exécutions de tâche, 5 décisions) n'était pas reproductible : description sans fichier, le titre pointe vers un `.md` inexistant.

### 2.6 Vue limitée en mode git local
- 42 messages « tu ne vois que ton propre worktree ». Les agents ne voient ni develop ni les autres branches : `git_show` renvoie « Introuvable », Léna vérifie sur des diffs de MR plutôt que sur le dépôt.

### 2.7 Revue et validation centralisées sur un seul agent
- Seule Léna a `mr_review`. Elle valide les MR, vérifie les tâches, affecte, crée les modules. Elle utilise le même modèle (DeepSeek) que les implémenteurs : elle refuse parfois à tort (T1, grief « ERRONÉ » retiré par elle-même) ou accepte à la légère.
- 159 mentions de refus dans le journal.

### 2.8 Escalade vers l'utilisateur par répétition
- Une question « Suivi » est générée à chaque refus supplémentaire (refus 3, 4, 5, … 10) : 11 questions quasi identiques.

### 2.9 Communication
- `talk` : seule Jade a `talk = [Léna]` ; les autres sont vides. Les notifications Jade → Hugo et Jade → Axel sont refusées. Les contrats entre agents passent donc par Léna ou par l'utilisateur.

### 2.10 Analyse de cohérence des règles
- Lancée 24 fois ; la dernière a échoué (« service IA injoignable »). Elle repose sur le LLM et sur des règles en langage naturel.

## 3. Ce qui ne va pas dans le paramétrage du projet

### 3.1 Dépendances absentes là où la règle les exige
- La règle « conception par Axel d'abord, puis implémentation par Hugo » n'est pas outillée : T1 à T4 ont été créées au même instant (23:16:35-37), sans `deps`. T2 a démarré avant T1 (le contrat a été rédigé après le code).
- Conséquence : divergence de noms entre T1 et T2 (`hour_changed(int)` vs `float`, `DeferredEventQueue` vs `DeferredEffects`, etc.), puis la tâche « Réaligner » refusée 10 fois.

### 3.2 Règles redondantes, prose et mélange de niveaux
- « Exclure Axel » apparaît 4 fois : règle globale, règle n° 2, instruction n° 24, et dans chacun des 2 workflows. L'analyse de cohérence signale en plus deux portes de validation concurrentes.
- Les règles mélangent permissions (que l'app peut appliquer), procédure git, et conseils. Exemples : « commence par un pull » (aucune commande pull libre : action `sync`), « merge request vers develop » (mais la validation est bloquée).
- Instruction n° 37 (« mergez régulièrement dans develop ») contredit le circuit de validation unique par Léna.
- Les agents reçoivent règles + 9 instructions + 2 workflows + descriptions de rôle, sans hiérarchie.

### 3.3 Rôles et périmètres flous
- Jade (Artiste technique/Shader, « ne crée pas d'assets originaux ») reçoit « Modéliser un personnage humanoïde » : 5 décisions pour retrouver un asset introuvable sur develop.
- Aucun propriétaire de dossier : `scripts/core/*`, `docs/architecture/*`, `project.godot` sont modifiés par plusieurs agents (le changement de `input_manager.gd` par la branche de Hugo a fini dans la MR #18, hors périmètre de sa tâche).
- Axel (Claude Sonnet, le plus cher) n'est utilisé que pour T1 alors que ses contrats sont ceux dont dépendent tous les autres.

### 3.4 Contrats d'interface insuffisants
- Un seul document monolithique (`socle.md`, 31 Ko, 12 sections) est le contrat de tout le socle. Pas de version, pas de stub/mock, pas de tests de contrat, pas de liste de consommateurs. Un agent qui change un nom casse les autres sans le savoir.

### 3.5 Définition de « terminé » absente
- Les refus portent sur le texte du compte rendu (« changer son nom en Erreur input_managed.gd »), pas sur des critères vérifiables. Aucune liste de critères d'acceptation exécutables par les checks.

### 3.6 Bugs
- Le bug saisi par l'utilisateur ne donne pas fichier, version de Godot, étapes. Le workflow « Affectation des bugs » demande à un LLM de créer et d'affecter alors que c'est une table (module → agent).

### 3.7 Démarrage non jouable
- Scène principale = `SocleDemo` (console), d'où l'écran gris (décisions 139, 141) et 3 tâches correctives.

## 4. Propositions pour l'application

Priorités : P0 = débloque tout, P1 = gros gain de coût ou de fiabilité, P2 = confort.

### P0 : fiabiliser avant d'ajouter
1. **Réconciliation d'état par git (blockers fantômes).** Sans IA, toutes les 60 s ou sur webhook : MR fusionnée/fermée dans GitHub → fermée dans l'app ; tâche dont la MR est fusionnée → « terminée ». Toute action « pas en attente » doit être idempotente (succès no-op) et recalculer l'état avant de répondre, jamais « refusé ».
2. **Appels d'outils natifs** (function calling DeepSeek et Anthropic) au lieu de blocs ```` ```action ```` : fin des JSON invalides et des fuites `DSML`, plusieurs actions par tour, validation de schéma côté app.
3. **Une boucle d'agent jusqu'à `finish`.** Un tour = suite d'appels d'outils jusqu'à ce que l'agent appelle `finish(status: terminé|bloqué|question, résumé)`. Supprimer la relance « tu n'as pas déclaré… » ; limites : N tours et budget de tokens par tâche, puis escalade unique.
4. **Supprimer les workflows par minuterie ; pré-filtrer par code.** Déclencher uniquement sur événement (`bug_declared`, `task_status:à faire`) et seulement si la requête SQL/JSON trouve un élément. Aucun appel LLM quand il n'y a rien. Gain estimé : ≈ 2 $ sur 2,6 $ de Léna sur 2 jours, et fin des interruptions.

### P1 : flux git et qualité
5. **Merge automatique dans `develop` si les checks sont verts** (votre idée). Flux : l'agent pousse sa branche de tâche → l'app rebase sur develop → lance les checks → si verts, squash-merge vers `develop` automatiquement. Léna n'intervient que pour : changement de fichiers de contrat, checks rouges après 2 tentatives, conflit. `main` reste réservée à la release.
6. **Checks exécutables et bloquants.** Installer Godot (chemin absolu dans la commande du check), ajouter `godot --headless --check-only` (parsing GDScript) puis les tests headless. Un check qui échoue renvoie à l'agent les 30 dernières lignes utiles. Les checks rouges de base ne doivent plus être « non bloquants » (ils servaient de bruit).
7. **Propriété par module et périmètre appliqué.** Chaque module a : un propriétaire, des globs de fichiers (`scripts/core/**`), un contrat. L'app refuse (ou transforme en demande de changement de contrat) toute écriture hors des chemins de la tâche + modules liés.
8. **Entité « Contrat d'interface ».** Un contrat par module (`contracts/<module>.md`, ≤ 150 lignes : API, signaux, invariants, exemples, version, consommateurs). Une tâche d'implémentation dépend d'une **version figée** du contrat (l'app bloque le démarrage sinon). Génération de stubs/mocks et tests de contrat par Malo avant l'implémentation, ce qui permet de travailler en parallèle sans se marcher dessus. Un changement de contrat = tâche dédiée qui notifie les consommateurs.
9. **Vue lecture seule sur `develop` et `origin/*` pour tous les agents** (`git_show`, `git_log`) et injection automatique de l'état de develop (hash, derniers merges) dans le contexte.

### P2 : contexte, escalade, coûts
10. **Brief de tâche compact** généré par l'app : description, critères d'acceptation, contrats concernés (sections utiles), fichiers du périmètre. Lecture de fichiers par plage de lignes, découpage des gros documents, cache de lecture.
11. **Cache de prompt.** Ordre stable : système + règles + rôle + contrats → puis tâche → puis historique récent. Marqueurs `cache_control` pour Claude ; pour DeepSeek, préfixe identique d'un appel à l'autre. Historique résumé après N tours.
12. **Escalade unique et dédupliquée.** Une seule question « Suivi » par tâche bloquée (mise à jour en place), plafond de 2 refus puis arbitrage : l'auteur et le relecteur exposent chacun leur position en 3 lignes dans une seule décision. Pas de décision pour les erreurs d'outil : elles vont dans un journal « incidents app ».
13. **Bugs structurés.** Formulaire : fichier/ligne, étapes, attendu/obtenu, version Godot, capture. L'app crée la sous-tâche de correction et l'affecte via la table module → agent (workflow « Affectation des bugs » supprimé). Statut « non reproductible » avec preuve.
14. **Lint de règles par code.** Détection de doublons, de références à des actions inexistantes (`pull` vs `sync`), de contradictions de permissions par comparaison avec la configuration. Le LLM n'intervient que sur demande.
15. **Modèles.** Garder DeepSeek pour l'implémentation. Réserver Claude à la revue des changements de contrat et aux arbitrages, pas à un agent « expert » payé en permanence. Un relecteur d'un autre modèle que l'auteur pour les cas non couverts par les checks.

## 5. Propositions pour le paramétrage d'Idonia

### 5.1 Règles globales (remplaçant les 3 règles + 9 instructions)
Garder 8 règles courtes, une idée chacune :

1. Tu travailles dans le périmètre de ta tâche (fichiers et modules indiqués). Hors périmètre : écris un message à l'agent propriétaire du module, ne modifie pas.
2. Tu appelles `sync` avant de commencer, tu commits souvent, tu termines par une MR vers `develop`.
3. Une tâche est terminée quand ses critères d'acceptation sont vrais et que les checks sont verts. Tu ne t'arrêtes pas avant, sauf blocage réel : dans ce cas `finish(bloqué)` avec la question précise.
4. Tu lis les contrats de `contracts/` avant de coder ; tu ne les modifies pas sans tâche de changement de contrat.
5. Tu ne redemandes pas une information déjà donnée : relis la tâche et les contrats d'abord.
6. Les assets et décisions de design manquants sont demandés à l'utilisateur en une seule question, avec le répertoire exact de dépôt.
7. `develop` doit toujours se lancer dans Godot (scène principale jouable). Aucune MR ne casse le démarrage.
8. Axel n'est sollicité que pour rédiger ou arbitrer un contrat. Léna prépare le contexte limité ; pas de validation utilisateur pour ces appels (retirer la double porte).

### 5.2 Workflows
- Supprimer « Affectation des bugs » et « Affectation des tâches non affectées » (remplacés par les points P0.4 et P2.13).
- Ajouter, si utile, un seul workflow par événement : « Revue de contrat » déclenché quand une MR touche `contracts/**`.

### 5.3 Rôles
- Programmeur Godot : `mr_review` = no, mais merge automatique si checks verts ; `talk` vers Malo, Jade, Axel (notification sans réponse requise).
- Testeur QA (Malo) : écrit les tests de contrat en premier, propriétaire de `tests/**` et du check.
- Artiste technique (Jade) : ne reçoit plus de tâches de création d'asset ; une tâche d'import uniquement si l'asset existe dans le dépôt (précondition vérifiée à la création).
- Chef de projet (Léna) : arbitre et découpe ; ne valide plus les MR ordinaires.
- Expert technique (Axel) : propriétaire de `contracts/**` uniquement.

### 5.4 Modules, propriétaires, dossiers

| Module | Propriétaire | Dossiers |
|---|---|---|
| socle-temps-cycles | Hugo | `scripts/core/game_clock*`, `weather*`, `deferred*` |
| socle-monde-zones | Hugo | `scripts/core/zone*` |
| socle-persistance-corps | Hugo | `scripts/core/world_state*`, `incarnation*` |
| rendu-environnement | Jade | `scripts/rendu/**` |
| qualite-tests | Malo | `tests/**`, `docs/plan-de-test*` |
| outils-debug | Hugo | `debug/**` |
| contrats | Axel | `contracts/**` |
| personnage / contrôles | Hugo (+ Malo tests) | `scripts/personnage/**`, `scripts/core/input_manager.gd` |

### 5.5 Structure des tâches
Pour chaque module : une tâche « contrat » (Axel) → versions figées → deux tâches parallèles « implémentation » (Hugo) et « tests de contrat » (Malo) qui dépendent de la même version. Rendu (Jade) dépend du contrat, pas de l'implémentation. Le critère d'acceptation est la liste des checks.

### 5.6 Nettoyage immédiat dans Idonia
- Fusionner les 12 modules en deux familles (socle / lot 1) et rattacher les tâches « Lot 1 » aux modules Personnage/UI.
- Fermer la tâche « Corriger input_manager.md » comme non reproductible et corriger le titre du bug.
- Mettre `SocleVisuel` en scène principale (fait par la tâche 25817f37) et ajouter un check « scène principale chargeable ».
- Mettre `godot` dans le PATH de la machine de l'application ou donner le chemin absolu dans les checks.

## 6. Ordre de mise en œuvre conseillé
1. Semaine 1 : réconciliation git, workflows par événement + pré-filtre, appels d'outils natifs + boucle `finish`.
2. Semaine 2 : checks Godot bloquants, merge automatique vers develop, propriété par module.
3. Semaine 3 : contrats versionnés + dépendances de tâche, brief de tâche, cache de prompt, escalade unique.
4. Ensuite : bugs structurés, lint de règles par code.

## 7. Limites de l'analyse
- Je n'ai pas le code de l'application, seulement l'export : certaines causes (réconciliation, cache) sont déduites des symptômes.
- Le ledger ne couvre que les 300 derniers appels (15→17/12) ; les coûts par agent sont donc partiels. Les totaux (1 282 appels, 18,88 $) viennent de `usage`.
- Les historiques d'agents sont limités à 30 messages chacun.
