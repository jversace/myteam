"""Appels « utilitaires » à un modèle dédié (V1.15.0) : vérification des règles, consolidation des instructions, propositions de correction, assistants.
Chemin LÉGER, distinct du prompt des agents (15 000 à 25 000 tokens avec tout le catalogue d'actions, inutilisable sur un petit modèle local) : un prompt système court,
une demande, une sortie JSON validée par le code (une reprise avec le motif de l'erreur, puis échec explicite). Réglage global : `state.settings.utility[<tâche>]` = id d'un
service IA ; sans réglage (ou service supprimé), l'application utilise un agent du projet comme avant."""
import json
import re
import threading

import ai
from store import Err

TASKS = (("rules_check", "Vérification des règles", "Analyse de cohérence des règles, workflows et instructions."),
         ("consolidate", "Consolidation des instructions partagées", "Fusion des doublons, suppression des instructions contredites ou obsolètes (proposition à valider)."),
         ("rules_fix", "Propositions d'amélioration et de correction des règles", "Pas encore utilisé : prévu pour proposer une correction de chaque point relevé."),
         ("assistant", "Assistants de paramétrage (dimensionnement de projet)", "Propose modules, rôles, équipe, outils et compétences d'après la description du besoin."),
         ("logs", "Condensation des sorties d'outils volumineuses", "Résumé indicatif sous la sortie condensée (jamais à sa place)."))
SYSTEM = ("Tu es un assistant d'analyse de texte intégré à une application de gestion de projets de développement. Tu réponds en français. "
          "Tu réponds UNIQUEMENT par un objet JSON valide, sans texte avant ni après, sans bloc de code, sans commentaire.")
_LOCKS = {}
_GUARD = threading.Lock()


def settings(st):
    return (st.get("settings") or {}).get("utility") or {}


def fallback(st):
    """Repli sur l'agent du projet quand le modèle dédié échoue (par défaut : oui)."""
    return (st.get("settings") or {}).get("utility_fallback", True) is not False


def service_for(st, task):
    sid = settings(st).get(task) or ""
    return next((s for s in st.get("services", []) if s.get("id") == sid), None) if sid else None


def extract_json(text):
    """Premier objet JSON d'une réponse (tolère bloc de code, texte autour, balises <think>, retours à la ligne bruts) ; None s'il n'y en a pas."""
    t = re.sub(r"<think>.*?</think>", "", str(text or ""), flags=re.S).strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.S).strip()
    for cand in (t, t[t.find("{"):t.rfind("}") + 1] if "{" in t and "}" in t else ""):
        if cand:
            try:
                d = json.loads(cand, strict=False)
                if isinstance(d, dict):
                    return d
            except ValueError:
                pass
    return None


def run_json(svc, user, key, max_tokens=3000, retries=1):
    """(dict, usage) : réponse JSON du modèle dédié contenant la liste `key` ; une reprise avec le motif de l'erreur ; Err 502 sinon.
    Les appels à un même service sont sérialisés (un modèle local ne fait qu'une chose à la fois)."""
    with _GUARD:
        lock = _LOCKS.setdefault(ai.service_key(svc), threading.Lock())
    usage = {"in": 0, "out": 0}
    msg, why = user, ""
    with lock:
        for n in range(retries + 1):
            reply = ai.call_ai(svc, SYSTEM, [{"role": "user", "content": msg}], max_tokens, native=False, json_mode=True)
            for k in ("in", "out"):
                usage[k] += int((getattr(reply, "usage", None) or {}).get(k) or 0)
            d = extract_json(reply)
            if d is None:
                why = "ce n'est pas un objet JSON"
            elif not isinstance(d.get(key), list):
                why = "le champ « %s » (liste) est absent" % key
            else:
                return d, usage
            msg = user + "\n\n[Correction] Ta réponse précédente est invalide : %s. Réponds de nouveau par le seul objet JSON demandé." % why
    raise Err(502, "Réponse invalide du modèle « %s » après %d essai(s) : %s." % (svc.get("name") or svc.get("model"), retries + 1, why))
