"""Appel des API des services IA : format Anthropic ou compatible OpenAI."""
import http.client
import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

import proxy
from store import Err


class System(str):
    """Prompt système en blocs (`.blocks`, du plus stable au plus changeant) : l'API Anthropic met en cache les blocs stables
    (prompt caching). Se comporte comme une chaîne ordinaire pour les autres usages (OpenAI, chat manuel, tests)."""
    blocks = ()
    tools = ()          # outils natifs à proposer au modèle (voir NATIVE_TOOL) ; vide = actions en blocs texte seulement

    @classmethod
    def of(cls, blocks):
        blocks = [b for b in blocks if b]
        s = cls("\n\n".join(blocks))
        s.blocks = tuple(blocks)
        return s


class Reply(str):
    """Texte de la réponse ; .usage = {"in": tokens d'entrée, "out": tokens de sortie} quand le fournisseur les donne."""
    usage = None
    tool_calls = 0      # nombre d'appels d'outils natifs convertis en blocs action


# Appels d'outils natifs (function calling) : UN outil générique « action » dont le champ `do` nomme l'action du catalogue de l'application.
# Les arguments sont produits par l'API sous forme structurée (JSON valide, plusieurs appels possibles dans une réponse) puis ramenés au format
# historique (blocs ```action) : le moteur, l'historique et les tests restent inchangés, seule la façon dont le modèle émet l'action change.
NATIVE_TOOL = {"name": "action",
               "description": "Exécute UNE action du projet. `do` = nom de l'action ; les autres champs sont ses paramètres (voir la liste des actions du prompt système). "
                              "Plusieurs appels dans la même réponse pour les actions indépendantes.",
               "schema": {"type": "object", "properties": {"do": {"type": "string", "description": "nom de l'action, ex. read_file, edit_file, task_status, finish"}},
                          "required": ["do"], "additionalProperties": True}}
JSON_OFF = {}        # services dont l'API a refusé le mode JSON (response_format) : identifiant -> réponse du fournisseur
LOCAL_TIMEOUT = 900  # secondes : un modèle local sur CPU peut mettre des minutes à répondre


def is_local(s):
    """Service local : clé API facultative, jamais de proxy, délai long, outils natifs désactivés par défaut (un petit modèle les gère mal).
    Repéré automatiquement pour une adresse de BOUCLE LOCALE (localhost, 127.x) d'un service de type OpenAI ; pour un serveur d'un autre PC du réseau (Ollama sur un PC
    à carte graphique), cochez « Service local » dans la fiche du service (champ `local`) : on ne devine pas d'après une adresse privée, qui peut aussi être
    une passerelle d'entreprise vers un service distant."""
    if s.get("local"):
        return True
    if s.get("kind") == "anthropic":
        return False
    host = urllib.parse.urlparse(str(s.get("url") or "")).hostname or ""
    return host in ("localhost", "::1") or host.startswith("127.")


NATIVE_OFF = {}      # services dont l'API a refusé les outils : identifiant -> réponse du fournisseur (repli en blocs texte pour la suite du processus)
TRUNCATED = "\n```action\n{"      # bloc volontairement non refermé : parse_acts le signale à l'agent comme « réponse tronquée »


def service_key(s):
    return s.get("id") or "%s|%s" % (s.get("url", ""), s.get("model", ""))


def native_ok(s):
    """Les outils natifs sont proposés sauf si le service les désactive (`tools_native` = off) ou si son API les a déjà refusés."""
    return bool(s) and (s.get("tools_native") or ("off" if is_local(s) else "auto")) != "off" and service_key(s) not in NATIVE_OFF


def tool_block(args):
    """Ramène un appel d'outil au format historique : bloc ```action contenant le JSON (déjà valide, ou brut s'il ne l'est pas : l'agent en sera informé)."""
    if isinstance(args, str):
        try:
            args = json.loads(args or "{}", strict=False)       # retours à la ligne et tabulations bruts dans les chaînes : tolérés
        except ValueError:
            return "\n```action\n%s\n```" % args
    return "\n```action\n%s\n```" % json.dumps(args, ensure_ascii=False)


NET_RETRIES, NET_BACKOFF = 2, (2, 6)     # coupures réseau (connexion fermée sans réponse, délai dépassé…) : nouvelles tentatives avant d'abandonner


def _post(req, direct=False, timeout=300):
    """Envoie la requête ; en cas de coupure réseau (RemoteDisconnected, reset, délai dépassé, hôte injoignable), réessaie après une courte attente.
    Les erreurs HTTP (quota, 4xx/5xx) ne sont jamais rejouées ici : elles sont traitées par l'appelant."""
    for n in range(NET_RETRIES + 1):
        try:
            with proxy.urlopen(req, timeout=timeout, direct=direct) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            x = proxy.explain(e, "le service IA")
            if x:
                raise x                      # 407 du proxy : jamais rejoué
            raise
        except (urllib.error.URLError, http.client.HTTPException, ConnectionError, socket.timeout, TimeoutError, OSError) as e:
            x = proxy.explain(e, "le service IA")
            if x:
                raise x                      # tunnel refusé par le proxy (407) : pas de nouvelle tentative
            if n >= NET_RETRIES:
                why = e.reason if isinstance(e, urllib.error.URLError) else "%s : %s" % (type(e).__name__, e)
                raise Err(502, "Service IA injoignable après %d tentatives : %s" % (n + 1, why))
            time.sleep(NET_BACKOFF[min(n, len(NET_BACKOFF) - 1)])


def call_ai(s, system, messages, max_tokens=8192, native=True, json_mode=False):
    key, url, model = s.get("apiKey", ""), s.get("url", "").rstrip("/"), s.get("model", "")
    if not key and not is_local(s):
        raise Err(400, "Clé API manquante pour le service « %s » : ouvrez l’onglet Services IA et cliquez sur « Configurer la clé »" % s.get("name", "?"))
    anth = s.get("kind") == "anthropic"
    tools = getattr(system, "tools", ()) if native and native_ok(s) else ()
    if anth:
        u = url + "/messages"
        hd = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        blocks = getattr(system, "blocks", ())
        if len(blocks) > 1:       # tous les blocs sauf le dernier (le plus changeant) sont mis en cache
            sysb = [{"type": "text", "text": b} for b in blocks]
            for b in sysb[:-1]:
                b["cache_control"] = {"type": "ephemeral"}
        else:
            sysb = system
        body = {"model": model, "max_tokens": max_tokens, "system": sysb, "messages": messages}
        if tools:
            body["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["schema"]} for t in tools]
            body["tool_choice"] = {"type": "auto"}
    else:
        u = url + "/chat/completions"
        hd = {"Authorization": "Bearer " + key} if key else {}
        body = {"model": model, "messages": [{"role": "system", "content": system}] + messages}
        if json_mode and service_key(s) not in JSON_OFF:
            body["response_format"] = {"type": "json_object"}      # sortie JSON garantie par le serveur (Ollama, OpenAI, vLLM…) ; repli automatique s'il le refuse
        if tools:
            body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["schema"]}} for t in tools]
            body["tool_choice"] = "auto"
    hd.update({"Content-Type": "application/json", "User-Agent": "myteam/1.0"})
    req = urllib.request.Request(u, json.dumps(body).encode(), hd, method="POST")
    try:
        res = _post(req, direct=s.get("proxy") == "direct" or is_local(s), timeout=int(s.get("timeout") or (LOCAL_TIMEOUT if is_local(s) else 300)))
    except urllib.error.HTTPError as e:
        txt = e.read().decode(errors="replace")[:400]
        if json_mode and "response_format" in body and e.code in (400, 422) and re.search(r"response_format|json", txt, re.I):
            JSON_OFF[service_key(s)] = txt[:200]
            return call_ai(s, system, messages, max_tokens, native, json_mode)
        if tools and e.code in (400, 422) and re.search(r"tool|function", txt, re.I):
            NATIVE_OFF[service_key(s)] = txt[:200]     # ce service n'accepte pas les outils : repli en blocs texte, sans bruit
            return call_ai(s, system, messages, max_tokens, native=False)
        if e.code in (429, 529):  # quota / surcharge : l'agent se suspend puis reprend
            try:
                wait = int(e.headers.get("retry-after", "60"))
            except ValueError:
                wait = 60
            raise Err(429, "Quota atteint : " + txt, wait)
        if e.code == 404:
            raise Err(502, "Modèle ou URL introuvable (404) : vérifiez les champs « Modèle » et « URL de base » dans Services IA > Modifier (les noms de modèles changent souvent). Réponse du fournisseur : %s" % txt)
        raise Err(502, "Erreur du service IA (%s) : %s" % (e.code, txt))
    us = res.get("usage") or {}
    calls, cut = 0, False
    if anth:
        text = ""
        for b in res.get("content", []):
            if b.get("type") == "tool_use":
                text, calls = text + tool_block(b.get("input") or {}), calls + 1
            else:
                text += b.get("text", "")
        cut = bool(calls) and res.get("stop_reason") == "max_tokens"
        cr, cw = us.get("cache_read_input_tokens", 0) or 0, us.get("cache_creation_input_tokens", 0) or 0
        usage = {"in": us.get("input_tokens", 0) + cr + cw, "out": us.get("output_tokens", 0)}
        if cr or cw:                  # détail du cache : lectures (tarif réduit) et écritures (tarif majoré)
            usage.update(cache_read=cr, cache_write=cw)
    else:
        msg = res["choices"][0]["message"]
        text = msg.get("content") or ""
        for tc in msg.get("tool_calls") or []:
            text, calls = text + tool_block((tc.get("function") or {}).get("arguments")), calls + 1
        cut = bool(calls) and res["choices"][0].get("finish_reason") == "length"
        usage = {"in": us.get("prompt_tokens", 0), "out": us.get("completion_tokens", 0)}
        # lectures du cache : DeepSeek (prompt_cache_hit_tokens) ou OpenAI et compatibles (prompt_tokens_details.cached_tokens) ; elles sont déjà comprises dans prompt_tokens
        cr = us.get("prompt_cache_hit_tokens") or (us.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        if cr:
            usage["cache_read"] = int(cr)
    r = Reply(text + (TRUNCATED if cut else ""))
    r.usage = usage
    r.tool_calls = calls
    return r
