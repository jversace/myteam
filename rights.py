"""Droits des agents (capacités par rôle, niveau d'autonomie du projet) et création des éléments de projet.

Les fonctions « create_* » travaillent sur le dictionnaire du projet à l'intérieur d'un store.mutate."""
import re
import secrets
import time
from datetime import datetime

from store import Err
import rulebook

CAPS = ["subtask", "task_top", "module", "bug", "bug_update", "bug_verify", "mr_review", "link", "check", "tool"]
FREE, APPROVE, NO = "free", "approve", "no"
MAX_TASK_DEPTH = 4
STATUS = ("à faire", "en cours", "en attente", "à vérifier", "terminée")
BUG_STATUS = ("ouvert", "en correction", "corrigé", "vérifié", "rouvert", "non reproductible")
BUG_CLOSED = ("vérifié", "résolu")        # « résolu » : ancien statut conservé

BASE_CAPS = _BASE = {"subtask": FREE, "task_top": NO, "module": NO, "bug": FREE, "bug_update": FREE, "bug_verify": NO, "mr_review": NO, "link": FREE, "check": APPROVE, "tool": APPROVE}
# Capacités par défaut des rôles standard : source unique, servie à l'interface avec l'état (GET /api/state : defcaps, defbase)
DEFAULT_CAPS = {
    "Chef de projet": {**_BASE, "task_top": APPROVE, "module": APPROVE, "bug_verify": FREE, "mr_review": FREE},
    "Architecte": {**_BASE, "task_top": APPROVE, "module": APPROVE, "bug_verify": FREE, "mr_review": FREE},
    "Développeur back-end": dict(_BASE),
    "Développeur front-end": dict(_BASE),
    "Testeur QA": {**_BASE, "task_top": APPROVE, "bug_verify": FREE, "mr_review": FREE},
    "DevOps": dict(_BASE),
    "Rédacteur technique": {**_BASE, "bug": NO, "bug_update": NO, "check": NO, "tool": NO},
}
CAP_TXT = {"subtask": "Créer des sous-tâches (sous les tâches dont tu es responsable)",
           "task_top": "Créer des tâches de premier niveau", "module": "Créer des modules",
           "bug": "Déclarer des bugs", "bug_update": "Faire évoluer les bugs (en correction, corrigé)",
           "bug_verify": "Vérifier ou rouvrir un bug",
           "mr_review": "Valider (fusionner) ou refuser les merge requests des autres agents", "link": "Associer tâches et bugs à des modules",
           "check": "Proposer des contrôles automatiques (tests, lint) : toujours soumis à l'approbation de l'utilisateur",
           "tool": "Proposer des outils tiers (programme ou API locale) : toujours soumis à l'approbation de l'utilisateur, qui décide aussi qui peut s'en servir"}
LV_TXT = {FREE: "libre", APPROVE: "soumis à validation (tu proposes, l'utilisateur décide)", NO: "interdit"}
AUTONOMY_TXT = {"prudent": "prudent (toute création est soumise à validation)",
                "balanced": "équilibré", "auto": "autonome (seules les décisions structurantes remontent)"}


def now():
    return datetime.now().strftime("%d/%m/%Y %H:%M:%S")


def uid():
    return secrets.token_hex(4)


def roles_of(p):
    """Rôles utilisables par le projet : les rôles **globaux** (`_roles`, rattachés au chargement), sinon `p["roles"]` (ancien format)."""
    return p["_roles"] if p.get("_roles") is not None else p.get("roles", [])


def by_id(lst, i):
    return next((x for x in lst if x.get("id") == i), None)


def norm(s):
    return " ".join(str(s or "").lower().split())


def mod_ids(p, vals):
    out = []
    for v in vals or []:
        m = next((m for m in p.get("modules", []) if m["id"] == v or m["name"].lower() == str(v).lower()), None)
        if m:
            out.append(m["id"])
    return out


def next_seq(pp):
    pp["seq"] = pp.get("seq", 0) + 1
    return pp["seq"]


def level(p, a, cap, main=False):
    """Niveau effectif d'une capacité pour un agent : libre, soumis à validation ou interdit."""
    r = by_id(roles_of(p), a.get("role")) or {}
    c = (a.get("caps") or {}).get(cap) or (r.get("caps") or {}).get(cap)
    if c is None and cap == "mr_review":             # rôles créés avant ce droit : on reprend « vérifier un bug »
        c = (a.get("caps") or {}).get("bug_verify") or (r.get("caps") or {}).get("bug_verify")
    c = c or DEFAULT_CAPS.get(r.get("name"), _BASE).get(cap, NO)
    if cap in ("check", "tool"):                     # une commande ou un outil n'est JAMAIS activé par un agent n'est JAMAIS activée par un agent : proposition soumise, ou interdite
        return NO if c == NO else APPROVE
    if cap == "mr_review":                           # validation : libre ou interdite (pas de niveau « soumis à validation »)
        return FREE if main or c == FREE else NO
    if main and cap in ("task_top", "module") and c == NO:
        c = APPROVE
    if cap == "bug" and a.get("canBug") and c == NO:
        c = FREE
    au = p.get("autonomy") or "balanced"
    if au == "prudent" and c == FREE and cap in ("subtask", "task_top", "module", "bug"):
        c = APPROVE
    if au == "auto" and c == APPROVE and cap in ("task_top", "module"):
        c = FREE
    return c


def tools_of(p):
    """Registre d'outils global (`_tools`, rattaché au chargement) : jamais modifiable par un agent."""
    return p.get("_tools") or []


def mcp_of(p):
    """Serveurs MCP globaux (`_mcp`, rattachés au chargement) : jamais modifiables par un agent."""
    return p.get("_mcp") or []


def tool_level(p, a, tool):
    """Niveau d'usage d'un outil par un agent : `free`, `approve` (accord de l'utilisateur à chaque lancement) ou `no`.
    Il faut À LA FOIS que le rôle de l'agent y ait droit (`role.tools[id]`) et que l'outil soit activé ; le niveau de l'outil (libre / avec accord /
    interdit) s'applique ensuite : le plus strict l'emporte. Aucun outil par défaut, même pour l'agent principal."""
    r = by_id(roles_of(p), a.get("role")) or {}
    if not (tool or {}).get("id") or not (r.get("tools") or {}).get(tool["id"]) or tool.get("enabled") is False:
        return NO
    lv = tool.get("level")
    if tool.get("kind") == "gui" and lv == FREE:
        return APPROVE                                       # le pilotage du bureau n'est jamais libre
    return lv if lv in (FREE, APPROVE, NO) else APPROVE


def rights_text(p, a, main=False):
    return "\n".join("- %s : %s" % (CAP_TXT[c], LV_TXT[level(p, a, c, main)]) for c in CAPS) \
        + "\n- Niveau d'autonomie du projet : " + AUTONOMY_TXT.get(p.get("autonomy") or "balanced", "équilibré")


def depth(pp, t):
    d = 1
    while t and t.get("parent"):
        t = by_id(pp["tasks"], t["parent"])
        d += 1 if t else 0
    return d


def owns(pp, a, t):
    """L'agent est responsable de la tâche (ou d'un de ses ancêtres), ou l'a créée."""
    while t:
        if t.get("who") == a["id"] or t.get("by") == a["name"]:
            return True
        t = by_id(pp["tasks"], t.get("parent"))
    return False


def is_ancestor(pp, i, t):
    """La tâche `i` est-elle la parente (directe ou indirecte) de `t` ? Une dépendance vers elle serait circulaire : le statut d'une tâche parente
    se déduit de ses sous-tâches, elle ne peut donc pas se terminer avant elles."""
    seen = set()
    while t and t.get("parent") and t["parent"] not in seen:
        if t["parent"] == i:
            return True
        seen.add(t["parent"])
        t = by_id(pp["tasks"], t["parent"])
    return False


def create_task(pp, title, desc="", parent="", who="", modules=(), by="", why="", bug="", system=False, deps=()):
    title = str(title or "").strip()
    if not title:
        raise Err(400, "titre de tâche vide")
    if parent and not by_id(pp["tasks"], parent):
        parent = ""
    if any(t.get("parent", "") == parent and norm(t["title"]) == norm(title) for t in pp["tasks"]):
        raise Err(409, "doublon : la tâche « %s » existe déjà à cet endroit" % title)
    t = {"id": uid(), "parent": parent, "title": title, "desc": str(desc or ""), "who": who, "status": "à faire",
         "modules": list(modules), "by": by, "why": str(why or "")}
    if deps:
        t["deps"] = [i for i in deps if by_id(pp["tasks"], i)]
    if bug:
        t["bug"] = bug
    if system:
        t["system"] = True
    pp["tasks"].append(t)
    par = by_id(pp["tasks"], parent) if parent else None
    if par:
        par["agg"] = True                                  # a désormais des sous-tâches : tâche d'agrégation, jamais exécutée par un agent
    return t


def _tokens(s):
    return {w for w in re.findall(r"\w{3,}", norm(s)) if w not in ("les", "des", "une", "pour", "dans", "avec", "sur", "tâche")}


def similar_open_task(p, title, modules=(), threshold=0.6):
    """Tâche ouverte (ni terminée ni système) dont le titre ressemble fortement à `title` (mots communs / mots au total ≥ seuil) et qui touche les mêmes modules
    (ou dont l'un des deux ne cible aucun module) : candidate au doublon."""
    a = _tokens(title)
    if len(a) < 2:
        return None
    for t in p.get("tasks", []):
        if t["status"] == "terminée" or t.get("system"):
            continue
        b = _tokens(t["title"])
        if not b or len(a & b) / len(a | b) < threshold:
            continue
        if modules and t.get("modules") and not set(modules) & set(t["modules"]):
            continue
        return t
    return None


def create_module(pp, name, desc="", by=""):
    name = str(name or "").strip()
    if not name:
        raise Err(400, "nom de module vide")
    if any(norm(m["name"]) == norm(name) for m in pp["modules"]):
        raise Err(409, "doublon : le module « %s » existe déjà" % name)
    m = {"id": uid(), "name": name, "desc": str(desc or ""), "by": by}
    pp["modules"].append(m)
    return m


def corrections_task(pp, module_id):
    """Tâche conteneur « Corrections : <module> », créée par le système (sans validation)."""
    mod = by_id(pp["modules"], module_id) if module_id else None
    title = "Corrections : %s" % mod["name"] if mod else "Corrections (global)"
    t = next((x for x in pp["tasks"] if x.get("system") and x["title"] == title), None)
    return t or create_task(pp, title, "Conteneur des sous-tâches de correction de bugs.",
                            modules=[module_id] if mod else [], by="Système", system=True)


def create_bug(pp, title, desc="", sev="mineur", modules=(), by=""):
    title = str(title or "").strip()
    if not title:
        raise Err(400, "titre de bug vide")
    b = {"id": uid(), "t": title, "d": str(desc or ""), "sev": sev if sev in ("mineur", "majeur", "critique") else "mineur",
         "status": "ouvert", "by": by, "modules": list(modules), "ts": time.time()}
    pp["bugs"].append(b)
    for m in (list(modules) or [""]):
        corrections_task(pp, m)
    return b


def add_fix_task(pp, bug, title, desc="", who="", by=""):
    """Sous-tâche de correction d'un bug, rangée sous « Corrections : <module> » ; le bug passe en correction."""
    cont = corrections_task(pp, (bug.get("modules") or [""])[0])
    t = create_task(pp, title, desc, parent=cont["id"], who=who, modules=bug.get("modules", []), by=by, bug=bug["id"])
    if bug["status"] in ("ouvert", "rouvert"):
        bug["status"] = "en correction"
    return t


def on_task_done(pp, t):
    """Quand toutes les sous-tâches de correction d'un bug sont terminées, le bug passe à « corrigé »."""
    b = by_id(pp["bugs"], t.get("bug")) if t.get("bug") else None
    if not b or b["status"] not in ("ouvert", "en correction", "rouvert"):
        return None
    if all(x["status"] == "terminée" for x in pp["tasks"] if x.get("bug") == b["id"]):
        b["status"] = "corrigé"
        return b
    return None


def create_from(pp, kind, d, by):
    """Crée l'élément d'une proposition (tâche, module ou bug) ; retourne un message pour l'historique."""
    if kind == "task":
        t = create_task(pp, d.get("title"), d.get("desc", ""), d.get("parent", ""), d.get("who", ""), d.get("modules", []), by, d.get("why", ""), deps=d.get("deps", []))
        return "Tâche créée : %s%s" % (t["title"], " (sous-tâche)" if t["parent"] else "")
    if kind == "module":
        return "Module créé : %s" % create_module(pp, d.get("name"), d.get("desc", ""), by)["name"]
    if kind == "bug":
        return "Bug déclaré : %s" % create_bug(pp, d.get("title"), d.get("desc", ""), d.get("sev", "mineur"), d.get("modules", []), by)["t"]
    raise Err(400, "type de proposition inconnu : %s" % kind)


def instr_applies(p, a, i):
    sc = i.get("scope", "global")
    if sc.startswith("role:"):
        return norm(sc[5:]) == norm((by_id(roles_of(p), a.get("role")) or {}).get("name"))
    if sc.startswith("agent:"):
        return norm(sc[6:]) == norm(a.get("name"))
    return True


def scope_rank(sc):
    """Portée d'une instruction, de la plus spécifique (0) à la plus large : agent, rôle ou module, global."""
    sc = str(sc or "global")
    return 0 if sc.startswith("agent:") else 1 if sc.startswith(("role:", "module:")) else 2


def clean_subject(s):
    """Sujet d'une règle : seulement un sujet modifiable de rulebook.SUBJECTS, sinon vide."""
    return rulebook.clean_subject(s)


def add_instruction(pp, ins, replaces=()):
    """Ajoute une instruction en « annule et remplace » : elle désactive les instructions dont les numéros sont dans `replaces`,
    toute instruction active de même `key` (même décision reposée) et toute instruction active de même `subject` ET de même
    portée (une règle plus récente sur le même sujet et la même portée remplace l'ancienne). Retourne les numéros désactivés."""
    reps = set()
    for r in replaces or ():
        m = re.search(r"\d+", str(r))
        if m:
            reps.add(int(m.group()))
    ins.update(n=next_seq(pp), d=now(), active=True)
    if ins.get("subject") and not clean_subject(ins["subject"]):
        ins.pop("subject")
    off = []
    for i in pp.get("instructions", []):
        same_subject = bool(ins.get("subject")) and i.get("subject") == ins["subject"] and norm(i.get("scope", "global")) == norm(ins.get("scope", "global"))
        if i.get("active", True) and (i.get("n") in reps or (ins.get("key") and i.get("key") == ins["key"]) or same_subject):
            i.update(active=False, replaced_by=ins["n"])
            off.append(i.get("n"))
    pp.setdefault("instructions", []).append(ins)
    inactive = [i for i in pp["instructions"] if not i.get("active", True)]
    for i in inactive[:-30]:                                   # on ne garde que les 30 dernières instructions remplacées
        pp["instructions"].remove(i)
    return off


def rule_candidates(p, a):
    """Toutes les règles de l'utilisateur qui portent un sujet et concernent cet agent : instructions actives, règles du projet
    (texte, portée globale) et règles de l'agent (texte, portée agent). Les règles en texte n'ont pas de date : elles sont plus
    anciennes que toute instruction (n = 0)."""
    out = []
    for i in p.get("instructions", []):
        sj = clean_subject(i.get("subject"))
        if sj and i.get("active", True) and instr_applies(p, a, i):
            out.append({"subject": sj, "scope": i.get("scope", "global"), "n": i.get("n", 0), "kind": "ins", "ref": i, "text": i.get("text", "")})
    for it in rulebook.parse_rules(p.get("rules")):
        if it["subject"]:
            out.append({"subject": it["subject"], "scope": "global", "n": 0, "kind": "global", "ref": it, "text": it["text"]})
    for it in rulebook.parse_rules(a.get("rules")):
        if it["subject"]:
            out.append({"subject": it["subject"], "scope": "agent:" + str(a.get("name", "")), "n": 0, "kind": "agent", "ref": it, "text": it["text"]})
    return out


def subject_winners(p, a):
    """Pour un agent : {sujet: règle effective}. Parmi les règles qui le concernent et portent le même sujet, la portée la plus
    spécifique l'emporte ; à portée égale, la plus récente (numéro le plus élevé ; une règle en texte est plus ancienne)."""
    win = {}
    for c in rule_candidates(p, a):
        cur = win.get(c["subject"])
        if cur is None or (scope_rank(c["scope"]), -c["n"]) < (scope_rank(cur["scope"]), -cur["n"]):
            win[c["subject"]] = c
    return win


def overridden_subjects(p, a):
    """Sujets des règles par défaut remplacées, pour cet agent, par une règle de l'utilisateur."""
    return set(subject_winners(p, a))


def _covers(p, new_sc, old_sc):
    """Une instruction de portée `new_sc` s'applique-t-elle aussi à ceux que vise `old_sc` (plus spécifique) ?"""
    new_sc, old_sc = str(new_sc or "global"), str(old_sc or "global")
    if new_sc == "global" or new_sc.startswith("module:"):
        return True
    if new_sc.startswith("role:") and old_sc.startswith("agent:"):
        ag = next((x for x in p.get("agents", []) if norm(x.get("name")) == norm(old_sc[6:])), None)
        return bool(ag) and norm((by_id(roles_of(p), ag.get("role")) or {}).get("name")) == norm(new_sc[5:])
    return False


def rule_conflicts(p, ins):
    """Règles actives de même sujet, plus spécifiques que la nouvelle instruction et visées aussi par elle : la nouvelle, plus
    récente mais plus large, ne peut pas les remplacer sans l'accord de l'utilisateur. Retourne [{kind: ins|agent, n, scope, text,
    agent, raw}] (instructions ; règles en texte d'un agent)."""
    sj = clean_subject(ins.get("subject"))
    if not sj:
        return []
    out = [{"kind": "ins", "n": i.get("n"), "scope": i.get("scope", "global"), "text": i.get("text", "")} for i in p.get("instructions", [])
           if i.get("active", True) and i.get("subject") == sj and scope_rank(i.get("scope")) < scope_rank(ins.get("scope"))
           and _covers(p, ins.get("scope"), i.get("scope"))]
    if scope_rank(ins.get("scope")) > 0:
        for ag in p.get("agents", []):
            for it in rulebook.parse_rules(ag.get("rules")):
                if it["subject"] == sj and _covers(p, ins.get("scope"), "agent:" + str(ag.get("name", ""))):
                    out.append({"kind": "agent", "n": None, "scope": "agent:" + str(ag.get("name", "")), "text": it["text"], "agent": ag.get("id"), "raw": it["raw"]})
    return out


def instruction_lines(p, a, only_new=False):
    seen = a.get("seen_seq", 0)
    out, win = [], subject_winners(p, a)
    for i in p.get("instructions", []):
        sj = clean_subject(i.get("subject"))
        if sj and (win.get(sj) or {}).get("ref") is not i:     # règle d'un sujet déjà tranchée par une règle plus spécifique ou plus récente
            continue
        if i.get("active", True) and instr_applies(p, a, i) and (not only_new or i.get("n", 0) > seen):
            sc = i.get("scope", "global")
            out.append("- n°%s %s%s" % (i.get("n", "?"), ("[%s] " % sc) if sc != "global" else "", i["text"]))
    return out[-40:]
