"""Assistant de dimensionnement de projet (V1.16.0) : prompt, normalisation de la proposition du modèle, préparation de la création. Fonctions pures, bibliothèque standard seule.
Le modèle (service dédié « assistant » ou, à défaut, l'agent principal) propose modules, rôles manquants, composition de l'équipe (rôle + service IA), outils et compétences
RECOMMANDÉS ; l'utilisateur coche ce qu'il garde, choisit le service de chaque agent, puis l'application crée modules, rôles et agents (outils et compétences restent des
recommandations : ils demandent une configuration que seul l'utilisateur peut faire)."""
import re
import unicodedata

NAMES = ["Camille", "Louis", "Inès", "Hugo", "Jade", "Noah", "Léna", "Adam", "Zoé", "Théo", "Maëlle", "Axel", "Éva", "Malo", "Lucie", "Nils"]     # synchronisé avec index.html
MAX_AGENTS_DEFAULT, MAX_AGENTS_LIMIT = 6, 12


def norm(s):
    return " ".join(str(s or "").lower().split())


def slug(s):
    return re.sub(r"[^a-z0-9._-]+", "-", unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()).strip("-") or "agent"


def _txt(v, n):
    return " ".join(str(v or "").split())[:n]


def build_prompt(p, st, brief, max_agents):
    roles = "\n".join("- %s : %s" % (r["name"], _txt(r.get("desc"), 120)) for r in st.get("roles", [])) or "(aucun)"
    mods = "\n".join("- %s" % m["name"] for m in p.get("modules", [])) or "(aucun)"
    rname = {r["id"]: r["name"] for r in st.get("roles", [])}
    ags = "\n".join("- %s (%s)" % (a["name"], rname.get(a.get("role"), "?")) for a in p.get("agents", [])) or "(aucun)"
    svcs = "\n".join("- %s : %s | limites : %s" % (s["name"], _txt(s.get("pros"), 100), _txt(s.get("cons"), 100)) for s in st.get("services", [])) or "(aucun)"
    tools = "\n".join("- %s" % t["name"] for t in st.get("tools", [])) or "(aucun)"
    return ("Tu aides à dimensionner l'équipe d'agents IA d'un projet de développement.\n\nBESOIN DE L'UTILISATEUR :\n%s\n\nÉQUIPE MAXIMALE : %d agents.\n\n"
            "ÉLÉMENTS DÉJÀ PRÉSENTS (ne les propose pas à nouveau) :\nRôles existants :\n%s\nModules existants :\n%s\nAgents existants :\n%s\nOutils déjà déclarés :\n%s\n\n"
            "SERVICES IA DISPONIBLES (utilise leur nom exact) :\n%s\n\n"
            "CONSIGNES :\n- Propose le MINIMUM nécessaire : une petite équipe vaut mieux qu'une grande. Un seul chef de projet.\n"
            "- Réutilise les rôles existants quand ils conviennent ; ne crée un rôle (champ « roles ») que s'il manque vraiment.\n"
            "- Pour chaque entrée de « team » : le rôle, le service IA le plus adapté parmi ceux disponibles, la raison en une phrase, et « count » (nombre d'agents, 1 à 3).\n"
            "- Découpe le projet en 3 à 10 modules : nom court en minuscules, description d'une phrase.\n"
            "- « tools » et « skills » : outils tiers et compétences UTILES (nom + raison). Ce sont des recommandations, rien n'est créé automatiquement.\n\n"
            "Réponds UNIQUEMENT par ce JSON : {\"summary\": \"...\", \"modules\": [{\"name\": \"\", \"desc\": \"\"}], \"roles\": [{\"name\": \"\", \"desc\": \"\"}], "
            "\"team\": [{\"role\": \"\", \"service\": \"\", \"why\": \"\", \"count\": 1}], \"tools\": [{\"name\": \"\", \"why\": \"\"}], \"skills\": [{\"name\": \"\", \"why\": \"\"}]}"
            % (brief, max_agents, roles, mods, ags, tools, svcs))


def _items(v, cap, keys):
    out = []
    for it in (v if isinstance(v, list) else [])[:cap]:
        if isinstance(it, str):
            it = {keys[0]: it}
        if isinstance(it, dict) and _txt(it.get(keys[0]), 80):
            out.append({k: _txt(it.get(k), 80 if i == 0 else 240) for i, k in enumerate(keys)})
    return out


def normalize(p, st, data, max_agents):
    """Proposition nettoyée : listes bornées, doublons avec l'existant marqués (`exists`) ou retirés, rôles et services de l'équipe rattachés à leurs identifiants,
    effectif total borné à `max_agents`."""
    roles_ex = {norm(r["name"]): r for r in st.get("roles", [])}
    mods_ex = {norm(m["name"]) for m in p.get("modules", [])}
    seen, modules = set(), []
    for m in _items(data.get("modules"), 12, ("name", "desc")):
        k = norm(m["name"])
        if k not in seen:
            seen.add(k)
            modules.append(dict(m, exists=k in mods_ex))
    new_roles = []
    for r in _items(data.get("roles"), 6, ("name", "desc")):
        if norm(r["name"]) not in roles_ex and norm(r["name"]) not in {norm(x["name"]) for x in new_roles}:
            new_roles.append(r)
    svc_by = {norm(s["name"]): s for s in st.get("services", [])}
    team, left = [], max(0, int(max_agents) - len(p.get("agents", [])))
    for t in (data.get("team") if isinstance(data.get("team"), list) else [])[:12]:
        if not isinstance(t, dict) or not _txt(t.get("role"), 60) or left <= 0:
            continue
        role, sv = _txt(t.get("role"), 60), norm(t.get("service"))
        svc = svc_by.get(sv) or next((s for k, s in svc_by.items() if sv and (sv in k or k in sv)), None)
        try:
            cnt = max(1, min(3, int(t.get("count") or 1)))
        except (TypeError, ValueError):
            cnt = 1
        cnt = min(cnt, left)
        left -= cnt
        known = roles_ex.get(norm(role))
        if not known and norm(role) not in {norm(x["name"]) for x in new_roles}:
            new_roles.append({"name": role, "desc": ""})                      # l'équipe cite un rôle absent de la liste des rôles à créer : on l'ajoute
        team.append({"role": role, "role_id": known["id"] if known else "", "service": svc["name"] if svc else _txt(t.get("service"), 60), "service_id": svc["id"] if svc else "",
                     "why": _txt(t.get("why"), 240), "count": cnt})
    return {"summary": _txt(data.get("summary"), 600), "modules": modules, "roles": new_roles, "team": team,
            "tools": _items(data.get("tools"), 8, ("name", "why")), "skills": _items(data.get("skills"), 8, ("name", "why"))}


def free_names(p, n):
    used = {norm(a["name"]) for a in p.get("agents", [])}
    free = [x for x in NAMES if norm(x) not in used]
    out = free[:n]
    k = 2
    while len(out) < n:                                                       # plus de prénoms libres : suffixe numérique
        out.append("%s%d" % (NAMES[len(out) % len(NAMES)], k))
        k += 1
    return out


def agent_record(p, name, role_id, service_id, uid):
    local = bool(p.get("localdir")) and not ((p.get("repo") or {}).get("url") and (p.get("repo") or {}).get("token"))
    return {"id": uid, "name": name, "service": service_id, "mode": "api", "role": role_id, "branch": "agent/" + slug(name), "source": "local" if local else "github",
            "canBug": False, "talk": [], "state": "actif", "history": [], "notes": ""}
