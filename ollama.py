"""Ollama et serveurs locaux (V1.15.0) : détection, liste des modèles, installation avec progression, modèle à contexte long, préréglages.
Bibliothèque standard seule. Les modèles ne sont JAMAIS livrés avec l'application : ils sont téléchargés par Ollama sur la machine qui l'exécute.
Ollama par défaut limite le contexte à 4 000 tokens sous 24 Go de mémoire vidéo et l'API compatible OpenAI ne permet pas de le changer par requête :
`create_ctx` crée donc un modèle dérivé (même poids, contexte fixé) que le service de l'application utilise."""
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import proxy
from store import Err

DEFAULT_URL = "http://localhost:11434"
# Préréglages modifiables : la liste des modèles évolue vite. `ctx` : contexte demandé (phi4 est limité à 16 000 par son concepteur).
PRESETS = [
    {"id": "light", "label": "Léger", "model": "phi4-mini", "ctx": 16384, "disk_gb": 2.5, "mem_gb": 4,
     "note": "3,8 milliards de paramètres ; tient sur un PC sans carte graphique ; licence MIT ; moins à l'aise en français que les modèles Qwen."},
    {"id": "standard", "label": "Standard", "model": "qwen2.5:7b", "ctx": 16384, "disk_gb": 4.7, "mem_gb": 7,
     "note": "7 milliards, généraliste ; meilleur en français ; licence Apache 2.0 ; carte graphique de 6 Go conseillée."},
    {"id": "comfort", "label": "Confort", "model": "phi4", "ctx": 16384, "disk_gb": 9.1, "mem_gb": 12,
     "note": "14 milliards ; raisonnement plus fiable ; contexte limité à 16 000 tokens ; licence MIT ; carte graphique de 12 Go conseillée."},
]
INSTALLS = {}          # (url, id du préréglage) -> {phase, status, pct, done, error, ts}
_LOCK = threading.Lock()


def root(url):
    u = str(url or DEFAULT_URL).strip().rstrip("/")
    return (u[:-3] if u.endswith("/v1") else u) or DEFAULT_URL


def preset(pid):
    return next((p for p in PRESETS if p["id"] == pid), None)


def derived_name(model, ctx):
    return "myteam-%s-%dk" % (model.replace(":", "-").replace("/", "-"), max(1, ctx // 1024))


def _open(url, path, body=None, timeout=15):
    req = urllib.request.Request(root(url) + path, json.dumps(body).encode() if body is not None else None, {"Content-Type": "application/json", "User-Agent": "myteam/1.0"},
                                 method="POST" if body is not None else "GET")
    try:
        return proxy.urlopen(req, timeout=timeout, direct=True)       # local : jamais de proxy
    except urllib.error.HTTPError as e:
        raise Err(502, "Ollama a refusé la demande (%s) : %s" % (e.code, e.read().decode(errors="replace")[:300]))
    except (urllib.error.URLError, OSError) as e:
        raise Err(502, "Ollama est injoignable à %s : lancez-le (https://ollama.com/download) ou corrigez l'adresse (%s)." % (root(url), getattr(e, "reason", e)))


def _json(url, path, body=None, timeout=15):
    with _open(url, path, body, timeout) as r:
        return json.load(r)


def models(url):
    """Modèles installés : [{name, size_gb, params, quant}]."""
    out = []
    for m in _json(url, "/api/tags").get("models", []):
        d = m.get("details") or {}
        out.append({"name": m.get("name", ""), "size_gb": round((m.get("size") or 0) / 1e9, 1), "params": d.get("parameter_size", ""), "quant": d.get("quantization_level", "")})
    return out


def detect(url):
    """{ok, version, url, models} ; Err 502 si Ollama ne répond pas."""
    ver = ""
    try:
        ver = str(_json(url, "/api/version").get("version", ""))
    except Err:
        raise
    return {"ok": True, "version": ver, "url": root(url), "models": models(url)}


def has_model(installed, name):
    names = {m["name"] for m in installed}
    return name in names or (":" not in name and name + ":latest" in names)


def create_ctx(url, base, new, ctx):
    """Crée le modèle `new` : mêmes poids que `base`, contexte fixé à `ctx` tokens. API récente (from + parameters), repli sur l'ancienne (modelfile)."""
    try:
        _json(url, "/api/create", {"model": new, "from": base, "parameters": {"num_ctx": int(ctx)}, "stream": False}, timeout=300)
    except Err:
        _json(url, "/api/create", {"name": new, "modelfile": "FROM %s\nPARAMETER num_ctx %d\n" % (base, int(ctx)), "stream": False}, timeout=300)


def pull(url, name, progress=None):
    """Télécharge `name` (flux NDJSON d'Ollama) ; `progress(status, pct)` est appelé à chaque ligne."""
    with _open(url, "/api/pull", {"model": name, "name": name, "stream": True}, timeout=3600) as r:
        for raw in r:
            try:
                ev = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            if ev.get("error"):
                raise Err(502, "Téléchargement impossible : %s" % ev["error"])
            if progress:
                tot, done = ev.get("total") or 0, ev.get("completed") or 0
                progress(str(ev.get("status", "")), (done * 100 // tot) if tot else None)


def _install(key, url, p):
    st = INSTALLS[key]

    def upd(**k):
        with _LOCK:
            st.update(k, ts=time.time())
    try:
        if not has_model(models(url), p["model"]):
            upd(phase="pull", status="Téléchargement de %s (%.1f Go)…" % (p["model"], p["disk_gb"]), pct=0)
            pull(url, p["model"], lambda s, pct: upd(status=s, pct=pct if pct is not None else st.get("pct")))
        new = derived_name(p["model"], p["ctx"])
        upd(phase="create", status="Création du modèle « %s » (contexte %d tokens)…" % (new, p["ctx"]), pct=100)
        create_ctx(url, p["model"], new, p["ctx"])
        upd(phase="done", status="Prêt : modèle « %s »." % new, done=True, model=new)
    except Err as e:
        upd(error=e.msg, status="Échec : " + e.msg, done=True)
    except Exception as e:                                          # un fil d'installation ne doit jamais mourir sans le dire
        upd(error="%s : %s" % (type(e).__name__, e), status="Échec inattendu : %s" % e, done=True)


def start_install(url, pid):
    """Lance l'installation d'un préréglage en arrière-plan (téléchargement puis modèle à contexte long). Retourne son état (consulté par `install_status`)."""
    p = preset(pid)
    if not p:
        raise Err(404, "Préréglage inconnu : %s" % pid)
    _json(url, "/api/version")                                     # Ollama répond-il ? sinon erreur immédiate et claire
    key = (root(url), pid)
    with _LOCK:
        cur = INSTALLS.get(key)
        if cur and not cur.get("done"):
            return dict(cur)
        INSTALLS[key] = {"phase": "start", "status": "Démarrage…", "pct": 0, "done": False, "error": "", "model": derived_name(p["model"], p["ctx"]), "ts": time.time()}
    threading.Thread(target=_install, args=(key, url, p), daemon=True).start()
    return dict(INSTALLS[key])


def install_status(url, pid):
    return dict(INSTALLS.get((root(url), pid)) or {})


def hardware():
    """Machine qui exécute l'APPLICATION (pas forcément celle d'Ollama) : {ram_gb, gpu, vram_gb}, None si indéterminé. Aucune dépendance."""
    hw = {"ram_gb": None, "gpu": None, "vram_gb": None}
    try:
        if sys.platform == "win32":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("m", ctypes.c_ulong), ("total", ctypes.c_ulonglong), ("a", ctypes.c_ulonglong), ("tp", ctypes.c_ulonglong),
                            ("ap", ctypes.c_ulonglong), ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ae", ctypes.c_ulonglong)]
            ms = MS()
            ms.l = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
            hw["ram_gb"] = round(ms.total / 2 ** 30)
        else:
            hw["ram_gb"] = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30)
    except (OSError, ValueError, AttributeError, ImportError):
        pass
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=6)
        if r.returncode == 0 and r.stdout.strip():
            name, mem = [x.strip() for x in r.stdout.strip().splitlines()[0].split(",")[:2]]
            hw["gpu"], hw["vram_gb"] = name, round(float(mem) / 1024)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return hw


def recommend(hw):
    """Id du préréglage conseillé d'après la mémoire vidéo, à défaut la mémoire vive (sans carte graphique, un 7B reste utilisable en arrière-plan mais lent)."""
    v, r = hw.get("vram_gb"), hw.get("ram_gb")
    if v:
        return "comfort" if v >= 12 else "standard" if v >= 6 else "light"
    return "standard" if (r or 0) >= 24 else "light"


def service_entry(url, p):
    """Fiche de service IA pour un préréglage installé (compatible OpenAI, sans clé, sans proxy, outils natifs désactivés, tarifs nuls)."""
    return {"name": "Local — %s (%s)" % (p["label"], p["model"]), "kind": "openai", "url": root(url) + "/v1", "model": derived_name(p["model"], p["ctx"]), "apiKey": "",
            "local": True, "tools_native": "off", "proxy": "direct", "pin": "0", "pout": "0", "pcache": "0", "timeout": 900,
            "pros": "Gratuit, hors ligne, rien ne quitte la machine.", "cons": "Lent sans carte graphique ; faible en tâches à plusieurs étapes : réservé aux analyses et assistants."}
