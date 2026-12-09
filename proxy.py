"""Proxy réseau sortant (services IA, GitHub, skills, git local) — bibliothèque standard uniquement.

Réglage global `st.proxy = {mode, url, user, password, no_proxy}` :
- `system` (défaut, comportement historique) : proxy du système (variables HTTP(S)_PROXY / NO_PROXY, registre Windows) ;
  si `user` est renseigné, ces identifiants sont ajoutés aux proxys détectés ;
- `manual` : proxy `url` (http://hôte:port), avec identifiants facultatifs `user` / `password` (authentification « Basic ») ;
- `none` : connexion directe, le proxy du système est ignoré.
`no_proxy` : hôtes, suffixes (.exemple.com), adresses ou réseaux CIDR joints sans proxy (en plus de localhost et des adresses locales).

Le réglage est rafraîchi par `store._attach` à chaque lecture de l'état (`configure`). Un service IA peut ignorer le proxy
(`service.proxy == "direct"`). Les outils tiers de type API et les serveurs MCP http restent SANS proxy (voir tools.py, mcp.py).
Un refus 407 (authentification du proxy) n'est jamais rejoué : `explain` en fait un message clair.
"""
import ipaddress
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from store import Err

MODES = ("system", "manual", "none")
LOCAL = ("localhost", "127.0.0.1", "::1")
DEFAULT = {"mode": "system", "url": "", "user": "", "password": "", "no_proxy": ""}
CONFIG = dict(DEFAULT)


def normalize(cfg):
    """Réglage nettoyé (champs inconnus ignorés, mode par défaut `system`)."""
    c = dict(DEFAULT)
    if isinstance(cfg, dict):
        for k in c:
            v = cfg.get(k)
            if isinstance(v, str):
                c[k] = v.strip() if k != "password" else v
    if c["mode"] not in MODES:
        c["mode"] = "system"
    return c


def errors(cfg):
    """Erreurs de saisie (liste de messages) ; vide si le réglage est utilisable."""
    c = normalize(cfg)
    out = []
    if c["mode"] == "manual":
        if not c["url"]:
            out.append("Adresse du proxy manquante (exemple : http://proxy.entreprise:8080).")
        else:
            u = urllib.parse.urlsplit(c["url"] if "://" in c["url"] else "http://" + c["url"])
            if u.scheme not in ("http", "https"):
                out.append("L'adresse du proxy doit commencer par http:// (ou https://).")
            elif not u.hostname:
                out.append("Adresse du proxy invalide : l'hôte est manquant.")
            else:
                try:
                    u.port
                except ValueError:
                    out.append("Adresse du proxy invalide : numéro de port incorrect.")
            if u.username or u.password:
                out.append("Ne mettez pas l'identifiant ni le mot de passe dans l'adresse : utilisez les champs dédiés.")
    if c["password"] and not c["user"]:
        out.append("Un mot de passe est renseigné sans identifiant.")
    return out


def configure(cfg):
    """Adopte le réglage global (appelé à chaque lecture de l'état)."""
    CONFIG.clear()
    CONFIG.update(normalize(cfg))


def _with_creds(url, user, password):
    if not user:
        return url
    u = urllib.parse.urlsplit(url if "://" in url else "http://" + url)
    if u.username:                                   # identifiants déjà présents dans l'adresse (variable d'environnement) : conservés
        return u.geturl()
    cred = urllib.parse.quote(user, safe="") + (":" + urllib.parse.quote(password, safe="") if password else "")
    host = u.hostname or ""
    if ":" in host:
        host = "[%s]" % host
    return urllib.parse.urlunsplit((u.scheme, "%s@%s%s" % (cred, host, ":%d" % u.port if u.port else ""), u.path, u.query, u.fragment))


def bypass(host, no_proxy):
    """Vrai si `host` doit être joint sans proxy (localhost, adresse locale, ou liste `no_proxy`)."""
    h = (host or "").strip("[]").lower()
    if not h or h in LOCAL:
        return True
    try:
        ip = ipaddress.ip_address(h)
        if ip.is_loopback:
            return True
    except ValueError:
        ip = None
    for e in re.split(r"[,\s;]+", no_proxy or ""):
        e = e.strip().lower()
        if not e:
            continue
        if e == "*":
            return True
        if ip is not None and ("/" in e or e.replace(".", "").isdigit()):
            try:
                if ip in ipaddress.ip_network(e, strict=False):
                    return True
            except ValueError:
                pass
        e = e.split(":")[0] if e.count(":") == 1 else e       # « hôte:port » : le port est ignoré
        e = e.lstrip("*").lstrip(".")
        if e and (h == e or h.endswith("." + e)):
            return True
    return False


def proxies(cfg=None):
    """Dictionnaire {schéma: adresse} pour `urllib.request.ProxyHandler` ; {} = connexion directe."""
    c = normalize(CONFIG if cfg is None else cfg)
    if c["mode"] == "none":
        return {}
    if c["mode"] == "manual":
        if errors(c):
            return {}
        u = _with_creds(c["url"] if "://" in c["url"] else "http://" + c["url"], c["user"], c["password"])
        return {"http": u, "https": u}
    sys = {k: v for k, v in urllib.request.getproxies().items() if k in ("http", "https") and v}
    return {k: _with_creds(v, c["user"], c["password"]) for k, v in sys.items()} if c["user"] else sys


def opener(url="", cfg=None, direct=False, *handlers):
    """Ouvreur urllib pour `url` : via le proxy du réglage, ou direct (`direct=True`, hôte exclu, mode « none »)."""
    c = normalize(CONFIG if cfg is None else cfg)
    host = urllib.parse.urlsplit(url).hostname if url else ""
    px = {} if direct or (host and bypass(host, c["no_proxy"])) else proxies(c)
    if not px and c["mode"] == "system" and not direct and not (host and bypass(host, c["no_proxy"])):
        return urllib.request.build_opener(*handlers)        # comportement historique : urllib lit lui-même le système
    return urllib.request.build_opener(urllib.request.ProxyHandler(px), *handlers)


def urlopen(req, timeout=60, direct=False, cfg=None):
    """Équivalent de `urllib.request.urlopen(req)` qui applique le proxy du réglage."""
    url = req.full_url if hasattr(req, "full_url") else str(req)
    return opener(url, cfg, direct).open(req, timeout=timeout)


def git_env(remote="", cfg=None):
    """Variables d'environnement à donner à un processus git pour qu'il passe par le proxy du réglage (mode manual ou none ;
    en mode system, le proxy détecté par urllib)."""
    c = normalize(CONFIG if cfg is None else cfg)
    host = urllib.parse.urlsplit(remote).hostname if remote else ""
    if c["mode"] == "none" or (host and bypass(host, c["no_proxy"])):
        return {"NO_PROXY": "*", "no_proxy": "*"}
    px = proxies(c)
    if c["mode"] == "manual" and px:
        e = {"HTTPS_PROXY": px["https"], "HTTP_PROXY": px["http"], "https_proxy": px["https"], "http_proxy": px["http"]}
        if c["no_proxy"]:
            e["NO_PROXY"] = e["no_proxy"] = ",".join(x for x in re.split(r"[,\s;]+", c["no_proxy"]) if x)
        return e
    if c["mode"] == "system" and px:             # l'environnement de git est nettoyé : on lui transmet le proxy détecté (avec identifiants éventuels)
        return {"HTTPS_PROXY": px.get("https") or px.get("http", ""), "HTTP_PROXY": px.get("http") or px.get("https", "")}
    return {}


def mask(text, cfg=None):
    """Retire le mot de passe du proxy (brut ou encodé) de tout texte destiné à un message ou un journal."""
    c = normalize(CONFIG if cfg is None else cfg)
    t = str(text)
    for s in {c["password"], urllib.parse.quote(c["password"], safe="")}:
        if s and len(s) > 2:
            t = t.replace(s, "***")
    return t


def is_auth_error(e):
    """Vrai si l'erreur est un refus d'authentification du proxy (HTTP 407, ou échec 407 à l'ouverture du tunnel HTTPS)."""
    if isinstance(e, urllib.error.HTTPError):
        return e.code == 407
    t = " ".join(str(x) for x in (e, getattr(e, "reason", ""))).lower()
    return "407" in t and ("proxy" in t or "tunnel" in t)


def describe(cfg=None):
    c = normalize(CONFIG if cfg is None else cfg)
    if c["mode"] == "none":
        return "connexion directe (sans proxy)"
    if c["mode"] == "manual":
        return "proxy %s%s" % (c["url"] or "?", " (identifiant « %s »)" % c["user"] if c["user"] else " (sans identifiants)")
    sys = proxies(c)
    return "proxy du système%s" % (" : " + ", ".join(sorted(set(re.sub(r"//[^@/]*@", "//", v) for v in sys.values()))) if sys else " (aucun détecté : connexion directe)")


def explain(e, what="le service", cfg=None):
    """Erreur `Err` claire pour un refus 407 du proxy, sinon None. Le message ne contient ni « injoignable » ni « (5xx) » :
    le moteur ne le prend donc pas pour une panne passagère et ne retente pas (des essais répétés peuvent verrouiller le compte du proxy)."""
    if not is_auth_error(e):
        return None
    c = normalize(CONFIG if cfg is None else cfg)
    if c["user"]:
        cause = "L'identifiant « %s » ou son mot de passe est refusé (mot de passe expiré, compte verrouillé, ou proxy en NTLM / Kerberos qui n'accepte pas l'authentification simple)." % c["user"]
    else:
        cause = "Aucun identifiant n'est configuré pour le proxy (ou il demande une authentification NTLM / Kerberos)."
    return Err(502, "Proxy : authentification refusée (code 407) pour joindre %s. %s Ouvrez Services IA > Proxy réseau pour renseigner les identifiants, puis relancez. "
                    "Pas de nouvelle tentative automatique, pour ne pas verrouiller le compte. En cas de NTLM, utilisez un relais local (Px, Cntlm) comme proxy." % (what, cause))


def test(url, cfg=None, timeout=15):
    """Essai de connexion à `url` avec le réglage `cfg` (non enregistré) : {ok, detail}. Aucun secret n'est renvoyé."""
    c = normalize(cfg)
    bad = errors(c)
    if bad:
        return {"ok": False, "detail": " ".join(bad)}
    rq = urllib.request.Request(url, headers={"User-Agent": "myteam/1.0"}, method="HEAD")
    try:
        with urlopen(rq, timeout=timeout, cfg=c) as r:
            return {"ok": True, "detail": "Connexion réussie à %s (HTTP %s) via %s." % (url, r.status, describe(c))}
    except urllib.error.HTTPError as e:
        if e.code == 407:
            return {"ok": False, "detail": explain(e, url, c).msg}
        return {"ok": True, "detail": "Le proxy a laissé passer la requête (le site a répondu HTTP %s) via %s." % (e.code, describe(c))}
    except (urllib.error.URLError, OSError) as e:
        x = explain(e, url, c)
        if x:
            return {"ok": False, "detail": x.msg}
        return {"ok": False, "detail": mask("Échec : %s (via %s)." % (getattr(e, "reason", e), describe(c)), c)}
