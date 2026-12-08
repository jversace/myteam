"""Export / import d'un projet complet entre deux instances de myTeam (V1.6.0).

Fonctions **pures** sur l'état d'un utilisateur (`st`, tel que renvoyé par `store.load`) : aucune écriture disque,
aucun réseau, aucun appel IA. `server.py` les appelle (routes `/api/project/export` et `/api/project/import`) ;
l'import s'exécute dans `store.mutate` donc de façon atomique.

Fichier d'échange : un JSON `{format, schema, app_version, exported_at, mode, secrets, source, project, services, roles, stats}`
(`stats` : `changed` = ce que le mode « projet seul » a remis « en attente », `counts` = totaux ; informatif, jamais nécessaire à l'import).

Deux modes d'export :
- `full`    : tout le projet, avec les agents configurés, leurs rôles et leurs services IA ;
- `project` : le projet seul, **sans agents** (l'équipe sera à recréer) ; ce qui était porté par un agent
              (tâches en cours ou à vérifier, merge requests ouvertes, décisions en attente…) repasse « en attente ».

Règles d'import (projet complet) :
- un **service IA** n'est créé que s'il n'existe pas déjà (même type d'API, même URL, même modèle et même clé) ;
  sinon les agents sont rattachés au service existant. Si le NOM est déjà pris par un service différent : « Nom 2 », « Nom 3 »… ;
- un **rôle** n'est créé que s'il n'existe pas rigoureusement à l'identique (nom, description et droits) ; sinon les agents
  sont rattachés au rôle existant. Si le NOM est déjà pris par un rôle différent : « Nom 2 », « Nom 3 »… (les instructions
  `role:<nom>` du projet suivent le renommage) ;
- le projet reçoit toujours un **nouvel identifiant** (« Nom 2 » si le nom existe déjà) : importer deux fois ne mélange rien.
Ne sont jamais transportés : le répertoire local (propre à la machine), les outils tiers et leurs droits par rôle
(identifiants propres à chaque instance), les skills (hors état du projet).
"""
import copy
import re
import secrets
import time

FORMAT = "myteam-project"
SCHEMA = 1
MODES = ("full", "project")

LISTS = ("agents", "tasks", "bugs", "modules", "log", "commits", "releases", "mrs")
ID_LISTS = ("agents", "tasks", "bugs", "modules", "mrs", "decisions", "instructions")
ITEM_LISTS = ("agents", "tasks", "bugs", "modules", "mrs", "decisions", "instructions", "workflows", "conflicts", "checks")
# Champs d'exécution d'une tâche (écrits par le serveur) : sans objet quand l'agent qui les portait n'est plus là.
TASK_RUNTIME = ("running", "retry_at", "started", "touched", "retries", "fail", "reviewing", "reviews", "review_note", "reviewed",
                "review_fail", "review_asked", "review_err", "sup_n", "sup_ts", "relaunch_n", "resume", "resume_n", "interrupted",
                "auto_n", "auto_escalated", "submit_fail", "stopped", "blocked")
# Champs d'exécution du projet à vider dans l'export « projet seul ».
PROJECT_RUNTIME_LISTS = ("pending", "locks", "lock_wait", "wf_runs", "tool_runs", "ledger")
PROJECT_RUNTIME_KEYS = ("wf_state", "usage", "check_history", "check_tries", "branches", "instr_consol")
MR_ACTIVE = ("ouverte", "conflit")
CONFLICT_OPEN = ("ouvert", "escalade", "pause")


def _norm(x):
    return " ".join(str(x or "").lower().split())


def _unique(name, taken):
    """`name` s'il est libre, sinon « name 2 », « name 3 »… (`taken` : noms normalisés déjà pris, complété par l'appelant)."""
    base = str(name or "").strip() or "Sans nom"
    if _norm(base) not in taken:
        return base
    n = 2
    while _norm("%s %d" % (base, n)) in taken:
        n += 1
    return "%s %d" % (base, n)


def _new_id(used):
    while True:
        i = secrets.token_hex(4)
        if i not in used:
            used.add(i)
            return i


def _public(d):
    """Copie d'un dictionnaire sans les clés internes (`_roles`, `_tools`…, jamais écrites sur disque)."""
    return {k: copy.deepcopy(v) for k, v in d.items() if not str(k).startswith("_")}


def _role_core(r):
    """Ce qui définit un rôle : tout sauf son id (propre à l'instance) et ses outils (ids du registre d'outils de l'instance)."""
    return {k: v for k, v in r.items() if k not in ("id", "tools") and not str(k).startswith("_")}


def _service_identity(s):
    return (str(s.get("kind") or "openai"), str(s.get("url") or "").strip().rstrip("/").lower(), str(s.get("model") or "").strip())


def _same_service(bundle_svc, existing):
    """Même type d'API, même URL, même modèle et même clé. Une clé absente du fichier (export sans secrets) ne départage pas."""
    if _service_identity(bundle_svc) != _service_identity(existing):
        return False
    kb = str(bundle_svc.get("apiKey") or "")
    return not kb or kb == str(existing.get("apiKey") or "")


def _workflow_roles(p):
    out = []
    for w in p.get("workflows") or []:
        for s in (w.get("steps") or []) if isinstance(w, dict) else []:
            who = str((s or {}).get("who") or "") if isinstance(s, dict) else ""
            if who.startswith("role:") and who[5:] not in out:
                out.append(who[5:])
    return out


def detach_team(p, agents=None):
    """Retire l'équipe d'un projet (copie de travail `p`) et remet « en attente » ce qui dépendait d'elle. Idempotente.
    Renvoie les compteurs `{tasks, bugs, mrs, conflicts, decisions}` de ce qui a été modifié."""
    amap = {a.get("id"): a for a in (agents if agents is not None else p.get("agents") or []) if isinstance(a, dict)}
    n = {"tasks": 0, "bugs": 0, "mrs": 0, "conflicts": 0, "decisions": 0}
    for w in p.get("workflows") or []:                      # une étape confiée à un agent précis passe à son rôle (sinon à l'agent principal)
        for s in (w.get("steps") or []) if isinstance(w, dict) else []:
            who = str(s.get("who") or "") if isinstance(s, dict) else ""
            if who.startswith("agent:"):
                a = amap.get(who[6:])
                s["who"] = ("role:" + a["role"]) if a and a.get("role") else "principal"
    for t in p.get("tasks") or []:
        if t.get("status") in ("en cours", "à vérifier"):
            t["status"] = "en attente"
            n["tasks"] += 1
        for k in TASK_RUNTIME:
            t.pop(k, None)
        t["who"] = ""
    for b in p.get("bugs") or []:
        if b.get("status") == "en correction":              # les bugs n'ont pas de statut « en attente » : « ouvert » est le plus proche
            b["status"] = "ouvert"
            n["bugs"] += 1
    for m in p.get("mrs") or []:
        m.pop("reviewing", None)
        if m.get("status") in MR_ACTIVE:
            m["status"], m["note"] = "annulée", "Annulée : projet exporté sans son équipe."
            n["mrs"] += 1
    for c in p.get("conflicts") or []:
        if c.get("status") in CONFLICT_OPEN:
            c["status"] = "abandonné"
            n["conflicts"] += 1
    if isinstance(p.get("decisions"), list):                # une décision en attente est adressée à un agent ou concerne son travail
        keep = [d for d in p["decisions"] if not (isinstance(d, dict) and d.get("status") == "attente")]
        n["decisions"] = len(p["decisions"]) - len(keep)
        p["decisions"] = keep
    p["agents"], p["mainId"] = [], ""
    for k in PROJECT_RUNTIME_LISTS:
        p[k] = []
    for k in PROJECT_RUNTIME_KEYS:
        p.pop(k, None)
    p["releasing"] = False
    return n


def export_bundle(st, pid, mode="full", with_secrets=True):
    """Fichier d'échange du projet `pid` de l'état `st`. `ValueError` si le projet ou le mode est inconnu."""
    if mode not in MODES:
        raise ValueError("Mode d'export inconnu (full ou project).")
    src = next((x for x in st.get("projects") or [] if isinstance(x, dict) and x.get("id") == pid), None)
    if src is None:
        raise ValueError("Projet introuvable.")
    p = _public(src)
    p["localdir"] = ""                                      # chemin propre à la machine
    changed = {}
    agents = copy.deepcopy(p.get("agents") or [])
    if mode == "project":
        changed = detach_team(p, agents)
    else:
        for a in p.get("agents") or []:
            for k in [k for k in a if str(k).startswith("_")]:
                a.pop(k)
    role_ids = [a.get("role") for a in p.get("agents") or []] + _workflow_roles(p)
    svc_ids = [a.get("service") for a in p.get("agents") or []]
    roles = [{**_role_core(r), "id": r["id"]} for r in st.get("roles") or [] if isinstance(r, dict) and r.get("id") in role_ids]
    services = [{**_public(s)} for s in st.get("services") or [] if isinstance(s, dict) and s.get("id") in svc_ids]
    if not with_secrets:
        for s in services:
            s["apiKey"] = ""
        if isinstance(p.get("repo"), dict):
            p["repo"]["token"] = ""
    stats = {"changed": changed, "agents_left_out": len(agents) if mode == "project" else 0,
             "counts": {k: len(p.get(k) or []) for k in ("agents", "tasks", "bugs", "modules")}}
    return {"format": FORMAT, "schema": SCHEMA, "app_version": _version(), "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "mode": mode, "secrets": bool(with_secrets), "source": {"project_id": src.get("id"), "project_name": src.get("name")},
            "project": p, "services": services, "roles": roles, "stats": stats}


def _version():
    try:
        import version
        return version.VERSION
    except Exception:                                       # pragma: no cover
        return ""


def validate(b):
    """Contrôle la structure d'un fichier d'échange (rien n'est modifié). Renvoie `b`. `ValueError` avec un message clair sinon."""
    if not isinstance(b, dict) or b.get("format") != FORMAT:
        raise ValueError("Ce fichier n'est pas un export de projet myTeam.")
    if not isinstance(b.get("schema"), int) or b["schema"] < 1:
        raise ValueError("Numéro de format illisible.")
    if b["schema"] > SCHEMA:
        raise ValueError("Ce fichier a été produit par une version plus récente de myTeam (format %d, celui-ci gère jusqu'au %d) : mettez l'application à jour." % (b["schema"], SCHEMA))
    if b.get("mode") not in MODES:
        raise ValueError("Mode d'export inconnu dans le fichier.")
    p = b.get("project")
    if not isinstance(p, dict) or not str(p.get("name") or "").strip():
        raise ValueError("Projet absent ou sans nom dans le fichier.")
    for k in ("services", "roles"):
        if k in b and (not isinstance(b[k], list) or not all(isinstance(x, dict) for x in b[k])):
            raise ValueError("Section « %s » invalide." % k)
    for k in LISTS + ITEM_LISTS:
        if k in p and not isinstance(p[k], list):
            raise ValueError("Champ « %s » du projet invalide." % k)
    for k in ITEM_LISTS:
        for x in p.get(k) or []:
            if not isinstance(x, dict) or (k in ID_LISTS and not x.get("id")):
                raise ValueError("Élément sans identifiant dans « %s »." % k)
    for k in ("agents", "tasks", "bugs", "modules"):
        ids = [x.get("id") for x in p.get(k) or []]
        if len(ids) != len(set(ids)):
            raise ValueError("Identifiants en double dans « %s »." % k)
    if not isinstance(p.get("repo", {}), dict):
        raise ValueError("Champ « repo » du projet invalide.")
    return b


def import_bundle(st, bundle):
    """Importe `bundle` dans l'état `st` (modifié sur place, à appeler dans `store.mutate`). Renvoie le compte rendu
    `{project, mode, services, roles, notes}` ; lève `ValueError` (rien n'est modifié) si le fichier est invalide."""
    b = validate(bundle)
    p = _public(b["project"])
    mode = b["mode"]
    notes, rep_svc, rep_roles = [], [], []
    services = st["services"] if isinstance(st.get("services"), list) else st.setdefault("services", [])
    roles = st["roles"] if isinstance(st.get("roles"), list) else st.setdefault("roles", [])
    projects = st["projects"] if isinstance(st.get("projects"), list) else st.setdefault("projects", [])
    for k in LISTS:
        p.setdefault(k, [])
    agents = p["agents"]

    # --- projet seul : on retire l'équipe (même si le fichier avait été retouché à la main) -------------------------------------
    if mode == "project":
        detach_team(p, copy.deepcopy(agents))
        agents = p["agents"]
        st_in = (b.get("stats") or {}).get("changed") or {}
        if st_in.get("tasks"):
            notes.append("%d tâche(s) « en cours » ou « à vérifier » sont passées « en attente »." % st_in["tasks"])
        if st_in.get("bugs"):
            notes.append("%d bug(s) « en correction » sont repassés « ouvert » (les bugs n'ont pas de statut « en attente »)." % st_in["bugs"])
        if st_in.get("mrs"):
            notes.append("%d merge request(s) ouverte(s) ont été annulées." % st_in["mrs"])
        if st_in.get("decisions"):
            notes.append("%d décision(s) en attente n'ont pas été reprises." % st_in["decisions"])
        notes.append("Aucun agent : recrutez l'équipe (onglet Équipe) puis affectez les tâches.")

    # --- services IA (projet complet) ----------------------------------------------------------------------------------------
    svc_map, taken = {}, {_norm(s.get("name")) for s in services if isinstance(s, dict)}
    used_ids = {s.get("id") for s in services if isinstance(s, dict)}
    wanted = {a.get("service") for a in agents}
    for bs in b.get("services") or []:
        if bs.get("id") not in wanted or bs.get("id") in svc_map:
            continue
        same = [s for s in services if isinstance(s, dict) and _same_service(bs, s)]
        hit = next((s for s in same if _norm(s.get("name")) == _norm(bs.get("name"))), same[0] if same else None)
        if hit:
            svc_map[bs["id"]] = hit["id"]
            rep_svc.append({"name": bs.get("name"), "action": "reused", "as": hit.get("name")})
            continue
        ns = _public(bs)
        ns["id"] = _new_id(used_ids)
        ns["name"] = _unique(bs.get("name"), taken)
        taken.add(_norm(ns["name"]))
        services.append(ns)
        svc_map[bs["id"]] = ns["id"]
        rep_svc.append({"name": bs.get("name"), "action": "created", "as": ns["name"]})
        if not ns.get("apiKey"):
            notes.append("Service « %s » : clé API à saisir (vue Services IA)." % ns["name"])

    # --- rôles (projet complet, et rôles cités par les workflows) --------------------------------------------------------------
    role_map, renamed = {}, {}
    taken_r = {_norm(r.get("name")) for r in roles if isinstance(r, dict)}
    used_r = {r.get("id") for r in roles if isinstance(r, dict)}
    wanted_r = {a.get("role") for a in agents} | set(_workflow_roles(p))
    for br in b.get("roles") or []:
        if br.get("id") not in wanted_r or br.get("id") in role_map:
            continue
        core = _role_core(br)
        hit = next((r for r in roles if isinstance(r, dict) and _role_core(r) == core), None)
        if hit:
            role_map[br["id"]] = hit["id"]
            rep_roles.append({"name": br.get("name"), "action": "reused", "as": hit.get("name")})
            continue
        nr = dict(core)
        nr["id"] = _new_id(used_r)
        nr["name"] = _unique(br.get("name"), taken_r)
        taken_r.add(_norm(nr["name"]))
        roles.append(nr)
        role_map[br["id"]] = nr["id"]
        if _norm(nr["name"]) != _norm(br.get("name")):
            renamed[str(br.get("name") or "")] = nr["name"]
        rep_roles.append({"name": br.get("name"), "action": "created", "as": nr["name"]})

    # --- rattachement du projet aux services et rôles de l'instance ------------------------------------------------------------
    for a in agents:
        for k in [k for k in a if str(k).startswith("_")]:
            a.pop(k)
        if a.get("service") in svc_map:
            a["service"] = svc_map[a["service"]]
        else:
            notes.append("Agent %s : service IA introuvable dans le fichier, à choisir (modifier l'agent)." % a.get("name"))
            a["service"] = ""
        if a.get("role") in role_map:
            a["role"] = role_map[a["role"]]
        else:
            notes.append("Agent %s : rôle introuvable dans le fichier, à choisir (modifier l'agent)." % a.get("name"))
            a["role"] = ""
    for w in p.get("workflows") or []:
        for s in (w.get("steps") or []) if isinstance(w, dict) else []:
            who = str(s.get("who") or "") if isinstance(s, dict) else ""
            if who.startswith("role:"):
                if who[5:] in role_map:
                    s["who"] = "role:" + role_map[who[5:]]
                else:
                    s["who"] = "principal"
                    notes.append("Workflow « %s » : un rôle cité est introuvable, l'étape est confiée à l'agent principal." % w.get("name"))
    for ins in p.get("instructions") or []:                  # `role:<nom>` : le nom du rôle a pu changer à l'import
        sc = str(ins.get("scope") or "")
        if sc.startswith("role:") and sc[5:] in renamed:
            ins["scope"] = "role:" + renamed[sc[5:]]

    # --- ce qui ne se transporte pas ----------------------------------------------------------------------------------------
    p["localdir"] = ""
    if any(a.get("source") == "local" for a in agents):
        notes.append("Répertoire local : à redéfinir sur cette machine (des agents travaillent en « répertoire local »).")
    if isinstance(p.get("repo"), dict) and p["repo"].get("url") and not p["repo"].get("token"):
        notes.append("Dépôt GitHub : jeton à saisir (il n'était pas dans le fichier).")

    # --- projet complet : l'exécution en cours n'a plus de sens sur la nouvelle instance --------------------------------------------
    if mode == "full":
        back = 0
        for t in p.get("tasks") or []:
            t.pop("running", None), t.pop("retry_at", None), t.pop("reviewing", None), t.pop("interrupted", None)
            if t.get("status") == "en cours":                # même traitement qu'au redémarrage du serveur : reprise « là où l'agent s'est arrêté »
                t["status"], t["resume"] = "à faire", True
                back += 1
        for a in agents:
            a["work"] = 0
            a.pop("session", None)                           # conversation d'un chat manuel : propre à l'ancienne instance
            if a.get("state") == "suspendu":
                a["state"] = "actif"
        for k in ("pending", "locks", "lock_wait"):
            p[k] = []
        p["releasing"] = False
        for c in p.get("conflicts") or []:
            if c.get("status") == "ouvert":
                c["status"] = "pause"
        for m in p.get("mrs") or []:
            m.pop("reviewing", None)
        p["autopilot"] = "off"
        notes.append("Lancement automatique des tâches désactivé : vérifiez les clés, le jeton et le répertoire local, puis réactivez-le (Vue globale).")
        if back:
            notes.append("%d tâche(s) « en cours » sont remises « à faire » : l'agent les reprendra là où il s'était arrêté." % back)

    # --- nouvel identifiant et nom libre -----------------------------------------------------------------------------------------
    names = {_norm(x.get("name")) for x in projects if isinstance(x, dict)}
    old_name = str(p.get("name") or "").strip()
    p["name"] = _unique(old_name, names)
    p["id"] = _new_id({x.get("id") for x in projects if isinstance(x, dict)})
    p.setdefault("open", True)
    p.setdefault("repo", {"url": "", "branch": "main", "token": ""})
    projects.append(p)
    return {"project": {"id": p["id"], "name": p["name"], "renamed": p["name"] != old_name}, "mode": mode,
            "services": rep_svc, "roles": rep_roles, "notes": notes,
            "counts": {k: len(p.get(k) or []) for k in ("agents", "tasks", "bugs", "modules")}}
