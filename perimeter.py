"""Périmètres des modules, contrats d'interface et fusion automatique (V1.10.0) — fonctions pures sur l'état d'un projet, bibliothèque standard seule.

Un module peut porter :
  owner           id de l'agent PROPRIÉTAIRE de ses fichiers : seul lui (et l'agent principal) peut y écrire ;
  paths           motifs de fichiers du module, un par ligne ou séparés par des virgules (`scripts/core/**`, `docs/`, `project.godot`) ;
  contract        chemin du fichier de CONTRAT d'interface du module (API, signaux, invariants…) ;
  contract_owner  id de l'agent qui rédige le contrat (défaut : le propriétaire) ;
  contract_state  « draft » (brouillon, par défaut dès qu'un contrat est déclaré) ou « frozen » (figé) ; contract_ver : version, +1 à chaque figeage.
Règles appliquées par le CODE (pas par des consignes aux agents) :
  - écrire dans les fichiers d'un module dont on n'est pas propriétaire est refusé, avec la marche à suivre (notify au propriétaire) ;
  - un contrat figé ne se modifie pas : son rédacteur doit d'abord le repasser en brouillon (contract_unfreeze, ce qui prévient les agents concernés) ;
  - une tâche liée à un module dont le contrat n'est pas figé ne démarre pas (sauf celle du rédacteur du contrat) ;
  - avec `merge_policy = auto`, une merge request dont les contrôles bloquants sont verts et qui ne touche aucun fichier protégé (contrats,
    `protected`) est fusionnée sans validation par un agent.
"""
import re


def by_id(lst, i):
    return next((x for x in lst or [] if x.get("id") == i), None)


def globs(text):
    """Motifs d'un champ texte : un par ligne ou séparés par des virgules ; lignes vides et commentaires (#) ignorés."""
    out = []
    for line in str(text or "").replace(",", "\n").splitlines():
        g = line.strip()
        if g and not g.startswith("#"):
            out.append(g)
    return out


def match(path, glob):
    """`path` correspond-il au motif ? `dossier/` = tout le dossier ; `*` = dans un dossier ; `**` = à toute profondeur ; sans joker : fichier exact ou dossier."""
    path, g = str(path or "").strip().strip("/"), str(glob or "").strip().lstrip("./")
    if not g or not path:
        return False
    if g.endswith("/"):
        return path.startswith(g) or path == g.rstrip("/")
    if not any(c in g for c in "*?"):
        return path == g or path.startswith(g + "/")
    rx = "".join(".*" if t == "**" else "[^/]*" if t == "*" else "[^/]" if t == "?" else re.escape(t) for t in re.split(r"(\*\*|\*|\?)", g))
    return re.fullmatch(rx, path) is not None


def _name(p, aid):
    return (by_id(p.get("agents", []), aid) or {}).get("name") or "l'agent propriétaire"


def contract_owner(m):
    return m.get("contract_owner") or m.get("owner") or ""


def contract_modules(p):
    return [m for m in p.get("modules", []) if (m.get("contract") or "").strip()]


def check_write(p, a, path, is_main=False):
    """None si `a` peut écrire `path` ; sinon le message de refus (factuel, avec la marche à suivre)."""
    path = str(path or "").strip().strip("/")
    for m in contract_modules(p):
        if path != m["contract"].strip().strip("/"):
            continue
        co = contract_owner(m)
        if m.get("contract_state") == "frozen":
            return ("Contrat figé : « %s » est le contrat du module « %s » (version %s). Il ne se modifie pas directement. %s doit d'abord le repasser en brouillon avec "
                    "contract_unfreeze (en indiquant pourquoi : les agents concernés sont prévenus). Besoin d'un changement ? Décris-le à %s avec notify."
                    % (path, m["name"], m.get("contract_ver") or 1, _name(p, co) if co else "son rédacteur", _name(p, co) if co else "l'agent principal"))
        if co and a.get("id") != co:
            return ("Contrat réservé : « %s » est le contrat du module « %s », rédigé par %s. Décris à %s ce que tu attends du contrat (notify) au lieu de le modifier."
                    % (path, m["name"], _name(p, co), _name(p, co)))
        return None
    hits = [m for m in p.get("modules", []) if m.get("owner") and any(match(path, g) for g in globs(m.get("paths")))]
    if hits and not is_main and a.get("id") not in {m["owner"] for m in hits}:
        m = hits[0]
        return ("Hors périmètre : « %s » appartient au module « %s » (propriétaire : %s). Ne le modifie pas : décris le changement attendu à %s avec notify "
                "(ou message s'il faut une réponse), ou demande une tâche à l'agent principal." % (path, m["name"], _name(p, m["owner"]), _name(p, m["owner"])))
    return None


def contract_unmet(p, t):
    """Contrats à figer avant que la tâche `t` puisse démarrer : un libellé par module concerné dont le contrat est déclaré mais pas figé
    (sauf pour le rédacteur du contrat, dont la tâche écrit justement ce contrat)."""
    out = []
    for mid in t.get("modules") or []:
        m = by_id(p.get("modules", []), mid)
        if m and (m.get("contract") or "").strip() and m.get("contract_state") != "frozen" and contract_owner(m) != t.get("who"):
            co = contract_owner(m)
            out.append("le contrat du module « %s » (à figer%s)" % (m["name"], (" par " + _name(p, co)) if co else ""))
    return out


def module_line(p, m):
    """Ligne du prompt décrivant un module : description, propriétaire, fichiers, contrat."""
    s = "- %s : %s" % (m["name"], m.get("desc", ""))
    bits = []
    if m.get("owner"):
        bits.append("propriétaire : %s" % _name(p, m["owner"]))
    if globs(m.get("paths")):
        bits.append("fichiers : %s" % ", ".join(globs(m["paths"])))
    if (m.get("contract") or "").strip():
        bits.append("contrat : %s (%s)" % (m["contract"].strip(), ("figé v%s" % (m.get("contract_ver") or 1)) if m.get("contract_state") == "frozen" else "brouillon"))
    return s + (" [" + " ; ".join(bits) + "]" if bits else "")


def protected_hits(p, files):
    """Fichiers modifiés qui exigent une validation par un agent : contrats des modules et motifs `p.protected`."""
    pats = globs(p.get("protected"))
    cts = {m["contract"].strip().strip("/") for m in contract_modules(p)}
    return [f for f in files if f.strip("/") in cts or any(match(f, g) for g in pats)]


def auto_merge_decision(p, files, csum, note=""):
    """(ok, raison) : la merge request peut-elle être fusionnée sans validation par un agent ?
    Exige : politique `auto`, au moins un contrôle BLOQUANT (état de référence vert), tous les bloquants réussis, aucun fichier protégé,
    et pas d'échec de contrôle transmis tel quel (`note`)."""
    if p.get("merge_policy") != "auto":
        return False, ""
    blocking = [c for c in csum or [] if c.get("blocking")]
    if not blocking:
        return False, "aucun contrôle bloquant (état de référence vert) : rien ne garantit la qualité sans relecture"
    if note or any(not c.get("ok") for c in blocking):
        return False, "des contrôles bloquants ne sont pas verts"
    hits = protected_hits(p, files)
    if hits:
        return False, "elle touche des fichiers protégés (%s)" % ", ".join(hits[:4])
    return True, ""
