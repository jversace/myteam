"""Client MCP (Model Context Protocol) minimal — Lot 3 des outils tiers. Voir « Outils tiers » dans CLAUDE.md.

L'application est le CLIENT : elle se connecte à un serveur MCP déclaré par l'utilisateur (`st.mcp_servers`), liste ses outils (découverte) ou en appelle un
(`tools/call`). Un agent n'ouvre jamais de session MCP : il demande un outil du registre (kind `mcp`) et l'application contrôle, puis appelle.
- transports : `stdio` (l'application lance le programme du serveur, JSON-RPC une ligne par message) et `http` (« streamable HTTP » : POST, réponse JSON ou SSE) ;
- une session par appel (initialize → appel → fermeture) : sans état, donc sans serveur qui reste actif en arrière-plan ;
- stdio : sans shell, environnement nettoyé + variables FIXES de l'utilisateur (clés d'API : jamais visibles des agents) ; http : sans proxy ni redirection, adresse locale
  sauf autorisation explicite, en-têtes FIXES de l'utilisateur ;
- seules les requêtes `ping` du serveur reçoivent une réponse ; échantillonnage, racines… sont refusés (le client ne déclare AUCUNE capacité).
Bibliothèque standard uniquement (+ `checks`).
"""
import hashlib
import json
import os
import queue
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import checks

PROTOCOL = "2025-03-26"
CLIENT = {"name": "myTeam", "version": "1"}
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,39}$")
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
TRANSPORTS = ("stdio", "http")
MAX_BYTES = 200000                                          # taille maximale d'une réponse lue
MAX_TOOLS, MAX_PAGES = 100, 5
DISCOVER_TIMEOUT = 30


class McpError(Exception):
    pass


# ---------------------------------------------------------------------------------------------------------------- définition d'un serveur


def parse_env(text):
    """Une ligne = `NOM=valeur` (valeurs FIXES saisies par l'utilisateur). Retourne (dict, erreurs)."""
    out, errs = {}, []
    for raw in [l for l in str(text or "").replace("\r", "").split("\n") if l.strip()]:
        k, _, v = raw.partition("=")
        k = k.strip()
        if not ENV_RE.match(k) or not _:
            errs.append("variable d'environnement invalide : « %s » (attendu NOM=valeur)" % k[:40])
        else:
            out[k] = v.strip()
    return out, errs


def server_errors(srv):
    """Erreurs de configuration d'un serveur MCP (liste vide = valide). Contrôle statique, sans connexion."""
    import tools                                            # import tardif : tools importe ce module
    s = srv or {}
    errs = []
    if not NAME_RE.match(str(s.get("name") or "")):
        errs.append("nom invalide (2 à 40 caractères : minuscules, chiffres, - _ .)")
    tr = s.get("transport") or "stdio"
    if tr not in TRANSPORTS:
        return errs + ["transport inconnu : %s (stdio ou http)" % tr]
    if tr == "stdio":
        errs += tools._command_errors(s.get("command"))
        for tok in tools.parse_args(s.get("args_text")):
            if tools.PLACE_RE.search(tok):
                errs.append("les arguments d'un serveur sont fixes (pas de {paramètre}) : « %s »" % tok[:60])
        errs += parse_env(s.get("env_text"))[1]
        wd = str(s.get("workdir") or "").strip()
        if wd and not os.path.isabs(wd):
            errs.append("le dossier de travail du serveur doit être un chemin absolu")
    else:
        _, uerrs = tools._api_url({"url": s.get("url"), "remote": s.get("remote")})
        errs += [e for e in uerrs if "paramètre" not in e] + ([] if "{" not in str(s.get("url") or "") else ["l'adresse d'un serveur est fixe (pas de {paramètre})"])
        errs += tools.parse_headers(s.get("headers_text"))[1]
    try:
        if s.get("timeout") not in (None, "") and not (1 <= int(s.get("timeout")) <= tools.MAX_TIMEOUT):
            errs.append("délai invalide (1 à %d secondes)" % tools.MAX_TIMEOUT)
    except (TypeError, ValueError):
        errs.append("délai invalide (nombre de secondes)")
    return errs


def server_hash(srv):
    """Empreinte de ce qui détermine la connexion : un outil approuvé ne s'exécute que si son serveur est inchangé."""
    keys = ("transport", "command", "args_text", "env_text", "workdir", "url", "headers_text", "remote")
    return hashlib.sha256(json.dumps([str((srv or {}).get(k) or "") for k in keys], ensure_ascii=False).encode("utf-8")).hexdigest()[:12]


def server_preview(srv):
    s = srv or {}
    if (s.get("transport") or "stdio") == "http":
        return "HTTP " + str(s.get("url") or "")
    import tools
    return tools._display([str(s.get("command") or "")] + tools.parse_args(s.get("args_text")))


def server_risk(srv):
    s = srv or {}
    if (s.get("transport") or "stdio") == "http":
        return ("élevée", ["serveur MCP distant : des données peuvent quitter la machine"]) if s.get("remote") else ("moyenne", ["serveur MCP local : sa portée dépend du serveur"])
    return "moyenne", ["serveur MCP lancé sur cette machine : l'application ne peut pas confiner ce qu'il fait (fichiers, réseau…)"]


# ---------------------------------------------------------------------------------------------------------------- sessions


class _Stdio:
    def __init__(self, srv, key=None):
        import tools
        exe = tools.resolve_exe(srv.get("command"))
        if not exe:
            raise McpError("programme du serveur introuvable : %s" % str(srv.get("command"))[:80])
        wd = str(srv.get("workdir") or "").strip() or os.path.join(os.environ.get("APM_DATA") or ".", "mcp")
        os.makedirs(wd, exist_ok=True)
        env = {**checks.clean_env(), **parse_env(srv.get("env_text"))[0]}
        kw = {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)} if os.name == "nt" else {"start_new_session": True}
        try:
            self.proc = subprocess.Popen([exe] + tools.parse_args(srv.get("args_text")), shell=False, cwd=wd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, **kw)
        except OSError as e:
            raise McpError("lancement impossible : %s" % e)
        self.key, self.q, self.n = key, queue.Queue(), 0
        if key is not None:
            tools.RUNNING[key] = self.proc
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for line in self.proc.stdout:
                self.q.put(line)
        finally:
            self.q.put(None)

    def _send(self, obj):
        try:
            self.proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except (OSError, ValueError):
            raise McpError("le serveur MCP s'est arrêté")

    def notify(self, method, params=None):
        self._send({"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {})})

    def request(self, method, params, timeout):
        self.n += 1
        rid = self.n
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        deadline = time.time() + timeout
        while True:
            left = deadline - time.time()
            if left <= 0:
                raise TimeoutError()
            try:
                line = self.q.get(timeout=left)
            except queue.Empty:
                raise TimeoutError()
            if line is None:
                raise McpError("le serveur MCP s'est arrêté")
            try:
                msg = json.loads(line)
            except ValueError:
                continue                                    # journaux écrits sur la sortie standard : ignorés
            if not isinstance(msg, dict):
                continue
            if "method" in msg and "id" in msg:             # requête du serveur : seul `ping` est servi
                self._send({"jsonrpc": "2.0", "id": msg["id"], **({"result": {}} if msg["method"] == "ping" else {"error": {"code": -32601, "message": "non pris en charge"}})})
            elif msg.get("id") == rid:
                if "error" in msg:
                    raise McpError(str((msg["error"] or {}).get("message") or msg["error"])[:300])
                return msg.get("result") or {}

    def close(self):
        import tools
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        checks._kill(self.proc)
        try:
            self.proc.wait(timeout=10)
        except Exception:
            pass
        try:
            self.proc.stdout.close()                        # libère le tube (le fil de lecture s'arrête à la fin du flux)
        except Exception:
            pass
        if self.key is not None:
            tools.RUNNING.pop(self.key, None)


class _Http:
    def __init__(self, srv, key=None):
        import tools
        self.url, self.sid, self.n, self.proto = str(srv["url"]).strip(), None, 0, None
        self.headers = tools.parse_headers(srv.get("headers_text"))[0]
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), tools._NoRedirect())

    def _post(self, obj, timeout, rid=None):
        hd = {"User-Agent": "myTeam-mcp", "Content-Type": "application/json", "Accept": "application/json, text/event-stream", **self.headers}
        if self.sid:
            hd["Mcp-Session-Id"] = self.sid
        if self.proto:
            hd["MCP-Protocol-Version"] = self.proto
        rq = urllib.request.Request(self.url, data=json.dumps(obj, ensure_ascii=False).encode("utf-8"), method="POST", headers=hd)
        deadline = time.time() + timeout
        try:
            r = self.opener.open(rq, timeout=timeout)
        except urllib.error.HTTPError as e:
            raise McpError("réponse HTTP %s du serveur MCP" % e.code)
        except (TimeoutError, OSError) as e:
            if isinstance(e, TimeoutError) or "timed out" in str(e).lower():
                raise TimeoutError()
            raise McpError("connexion impossible : %s" % getattr(e, "reason", e))
        with r:
            self.sid = r.headers.get("Mcp-Session-Id") or self.sid
            if rid is None:
                r.read(MAX_BYTES)
                return None
            if "text/event-stream" in (r.headers.get("Content-Type") or ""):
                data, seen = [], 0
                while True:
                    if time.time() > deadline:
                        raise TimeoutError()
                    line = r.readline(MAX_BYTES)
                    seen += len(line)
                    if not line or seen > MAX_BYTES * 4:
                        break
                    line = line.decode("utf-8", errors="replace").rstrip("\r\n")
                    if line.startswith("data:"):
                        data.append(line[5:].lstrip())
                    elif not line and data:
                        msg = self._match(data, rid)
                        data = []
                        if msg is not None:
                            return msg
                return self._match(data, rid) if data else self._none()
            return self._match([r.read(MAX_BYTES).decode("utf-8", errors="replace")], rid)

    def _none(self):
        raise McpError("réponse du serveur MCP vide ou sans résultat")

    @staticmethod
    def _match(chunks, rid):
        try:
            msg = json.loads("\n".join(chunks))
        except ValueError:
            return None
        for m in (msg if isinstance(msg, list) else [msg]):
            if isinstance(m, dict) and m.get("id") == rid and ("result" in m or "error" in m):
                if "error" in m:
                    raise McpError(str((m["error"] or {}).get("message") or m["error"])[:300])
                return m.get("result") or {}
        return None

    def notify(self, method, params=None):
        try:
            self._post({"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {})}, 10)
        except (McpError, TimeoutError):
            pass

    def request(self, method, params, timeout):
        self.n += 1
        res = self._post({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}}, timeout, self.n)
        if method == "initialize":
            self.proto = (res or {}).get("protocolVersion") or PROTOCOL
        return res if res is not None else self._none()

    def close(self):
        if self.sid:
            try:
                rq = urllib.request.Request(self.url, method="DELETE", headers={"Mcp-Session-Id": self.sid, **self.headers})
                self.opener.open(rq, timeout=5).close()
            except Exception:
                pass


def _open(srv, key=None):
    return _Http(srv, key) if (srv.get("transport") or "stdio") == "http" else _Stdio(srv, key)


def _handshake(s, timeout):
    s.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": CLIENT}, timeout)
    s.notify("notifications/initialized")


# ---------------------------------------------------------------------------------------------------------------- opérations


def list_tools(srv, timeout=DISCOVER_TIMEOUT):
    """Découverte : [{name, description, inputSchema}] (jusqu'à MAX_TOOLS). Lève McpError / TimeoutError."""
    errs = server_errors(srv)
    if errs:
        raise McpError("serveur mal configuré : " + " ; ".join(errs[:2]))
    s = _open(srv)
    try:
        _handshake(s, timeout)
        out, cursor = [], None
        for _ in range(MAX_PAGES):
            r = s.request("tools/list", {"cursor": cursor} if cursor else {}, timeout)
            out += [t for t in (r.get("tools") or []) if isinstance(t, dict) and isinstance(t.get("name"), str)]
            cursor = r.get("nextCursor")
            if not cursor or len(out) >= MAX_TOOLS:
                break
        return out[:MAX_TOOLS]
    finally:
        s.close()


def result_text(res):
    """Texte rendu à l'agent : blocs texte ; les autres blocs sont seulement signalés."""
    parts = []
    for c in (res or {}).get("content") or []:
        if not isinstance(c, dict):
            continue
        t = c.get("type")
        parts.append(str(c.get("text") or "") if t == "text" else "[%s]" % ("ressource : %s" % ((c.get("resource") or {}).get("uri") or c.get("uri") or "?") if t in ("resource", "resource_link") else (t or "bloc")))
    if not parts and (res or {}).get("structuredContent") is not None:
        parts.append(json.dumps(res["structuredContent"], ensure_ascii=False))
    return "\n".join(p for p in parts if p)


def call_tool(srv, name, arguments, timeout=60, key=None):
    """Appelle un outil : {ok, rc, secs, timed_out, killed, tail} (même forme que `tools.run`)."""
    import tools
    t0 = time.time()
    res = {"ok": False, "rc": -1, "timed_out": False, "killed": False, "tail": ""}
    s = None
    try:
        s = _open(srv, key)
        _handshake(s, min(timeout, 30))
        r = s.request("tools/call", {"name": name, "arguments": arguments}, timeout)
        err = bool(r.get("isError"))
        res.update(ok=not err, rc=1 if err else 0, tail=checks.compact(result_text(r) or "(aucune sortie)", 2500, keep_numbers=True))
    except TimeoutError:
        res.update(timed_out=True, tail="[délai de %d s dépassé : appel MCP interrompu]" % timeout)
    except McpError as e:
        res.update(tail="Erreur MCP : %s" % e)
    finally:
        if s is not None:
            s.close()
    if key is not None and key in tools.KILLED:
        tools.KILLED.discard(key)
        res.update(ok=False, killed=True, tail="[appel MCP interrompu : l'agent a été arrêté]")
    res["secs"] = round(time.time() - t0, 1)
    return res


# ---------------------------------------------------------------------------------------------------------------- schéma JSON → paramètres


def schema_to_params(schema):
    """(params_text, ignorés, importable) depuis l'`inputSchema` d'un outil. Pris en charge : string, integer, énumérations de chaînes ;
    le reste (nombres, booléens, objets, listes, noms d'arguments en majuscules) est signalé et ignoré ; `importable` est faux si un argument
    OBLIGATOIRE est ignoré."""
    props = (schema or {}).get("properties") if isinstance((schema or {}).get("properties"), dict) else {}
    req = set((schema or {}).get("required") or [])
    lines, skipped, ok = [], [], True
    for k, p in list(props.items())[:40]:
        p = p if isinstance(p, dict) else {}
        reason = ""
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,29}", str(k)):
            reason = "nom d'argument non pris en charge"
        elif len(lines) >= 12:
            reason = "trop d'arguments"
        desc = re.sub(r"[;\n\r]+", ", ", str(p.get("description") or ""))[:100]
        typ, cons = "texte", ""
        if not reason:
            if isinstance(p.get("enum"), list) and p["enum"] and all(isinstance(x, str) and "|" not in x and x.strip() for x in p["enum"]):
                typ, cons = "choix", "|".join(p["enum"][:30])
            elif p.get("type") == "integer":
                typ = "entier"
                lo, hi = p.get("minimum"), p.get("maximum")
                cons = ("%s..%s" % (int(lo) if isinstance(lo, (int, float)) else "", int(hi) if isinstance(hi, (int, float)) else "")) if (lo is not None or hi is not None) else ""
            elif p.get("type") != "string":
                reason = "type « %s » non pris en charge" % (p.get("type") or "?")
        if reason:
            skipped.append("%s : %s" % (k, reason))
            if k in req:
                ok = False
            continue
        lines.append(" ; ".join([k, typ, "obligatoire" if k in req else "facultatif", desc, cons]).rstrip(" ;"))
    return "\n".join(lines), skipped, ok


def discover(srv, timeout=DISCOVER_TIMEOUT):
    """Pour l'interface : {ok, error, tools:[{name, description, params_text, skipped[], importable}]}."""
    try:
        found = list_tools(srv, timeout)
    except TimeoutError:
        return {"ok": False, "error": "délai dépassé (%d s) : le serveur ne répond pas" % timeout, "tools": []}
    except McpError as e:
        return {"ok": False, "error": str(e), "tools": []}
    out = []
    for t in found:
        pt, sk, ok = schema_to_params(t.get("inputSchema"))
        out.append({"name": t["name"], "description": str(t.get("description") or "")[:300], "params_text": pt, "skipped": sk, "importable": ok})
    return {"ok": True, "error": "", "tools": out}
