"""Outils tiers, Lot 4 : sockets locaux, objets COM (Windows) et pilotage d'interface graphique. Voir « Outils tiers » dans CLAUDE.md.

Même principe que les autres types : l'agent DEMANDE un outil du registre avec des paramètres, l'application VÉRIFIE (`static_check`, `build`) puis EXÉCUTE (`run`).
- `socket` : envoie un message (modèle fixe, paramètres validés et sans saut de ligne) à un port TCP local ou à un socket Unix, puis lit la réponse ;
- `com` : appelle UNE méthode d'un objet COM (Windows, module optionnel pywin32) ; les objets qui équivalent à un shell ou au système de fichiers sont refusés d'office ;
- `gui` : suite d'étapes FIXES (clics, texte, touches, pauses) rejouées sur le bureau — Windows (ctypes) ou Linux (xdotool). Les touches et les coordonnées sont celles de
  l'utilisateur ; l'agent ne fournit que les valeurs des paramètres. Désactivé tant que `APM_ALLOW_GUI=1` n'est pas défini ; toujours « avec accord » (jamais libre).
Bibliothèque standard uniquement (pywin32 et xdotool sont optionnels, importés/recherchés à l'usage).
"""
import ipaddress
import os
import re
import socket
import subprocess
import threading
import time

import checks

KINDS = ("socket", "com", "gui")
MAX_MESSAGE = 4000
MAX_REPLY = 60000
IDLE = 1.0                                                  # silence (s) qui termine la lecture d'une réponse de socket
PROGID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.]{2,80}$")
METHOD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,60}$")
COM_DENIED = ("wscript.shell", "shell.application", "wscript.network", "scripting.filesystemobject", "wbemscripting.swbemlocator", "scriptcontrol", "msscriptcontrol.scriptcontrol",
              "htmlfile", "internetexplorer.application", "mshta", "scripting.dictionary.shell")
MODS = {"ctrl": "ctrl", "control": "ctrl", "alt": "alt", "shift": "shift", "win": "win", "super": "win", "meta": "win"}
NAMED_KEYS = {"return": "Return", "enter": "Return", "tab": "Tab", "escape": "Escape", "esc": "Escape", "backspace": "BackSpace", "delete": "Delete", "home": "Home", "end": "End",
              "pageup": "Prior", "pagedown": "Next", "up": "Up", "down": "Down", "left": "Left", "right": "Right", "space": "space", **{"f%d" % i: "F%d" % i for i in range(1, 13)}}
MAX_STEPS, MAX_COORD, MAX_WAIT, MAX_TOTAL_WAIT = 30, 10000, 10.0, 30.0
BACKEND = None                                              # remplacé par les tests : callable(étapes) -> (ok, message)


def gui_enabled():
    return os.environ.get("APM_ALLOW_GUI", "0") == "1"


def _places(text):
    import tools
    return set(tools.PLACE_RE.findall(str(text or "")))


def _is_local(host):
    h = str(host or "").strip("[]").lower()
    if h == "localhost":
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


# ---------------------------------------------------------------------------------------------------------------- socket


def parse_address(text):
    """(('tcp', hôte, port) | ('unix', chemin, None) | None, erreur)."""
    t = str(text or "").strip()
    m = re.fullmatch(r"tcp://(\[[0-9a-fA-F:]+\]|[A-Za-z0-9._-]+):(\d{1,5})", t)
    if m:
        port = int(m.group(2))
        return (("tcp", m.group(1).strip("[]"), port), "") if 1 <= port <= 65535 else (None, "port invalide")
    m = re.fullmatch(r"unix:(/[^\0\n\r]{1,200})", t)
    if m:
        return (("unix", m.group(1), None), "") if hasattr(socket, "AF_UNIX") else (None, "les sockets Unix n'existent pas sur cette plateforme")
    return None, "adresse invalide : attendu tcp://hôte:port ou unix:/chemin/absolu"


def parse_options(text):
    """Options d'un socket, une par ligne `cle=valeur` : eol=lf|crlf|none (fin du message, défaut lf) ; read=reply|line|none (défaut reply)."""
    out, errs = {"eol": "lf", "read": "reply"}, []
    allowed = {"eol": ("lf", "crlf", "none"), "read": ("reply", "line", "none")}
    for raw in [l for l in str(text or "").replace("\r", "").split("\n") if l.strip()]:
        k, _, v = raw.partition("=")
        k, v = k.strip().lower(), v.strip().lower()
        if k in allowed and v in allowed[k]:
            out[k] = v
        else:
            errs.append("option invalide « %s » (eol=lf|crlf|none, read=reply|line|none)" % raw.strip()[:40])
    return out, errs


def _check_socket(t, names):
    errs, flags = [], []
    addr, e = parse_address(t.get("url"))
    if e:
        errs.append(e)
    elif addr[0] == "tcp":
        if not t.get("remote") and not _is_local(addr[1]):
            errs.append("adresse non locale (%s) : cochez « autoriser une adresse non locale » si c'est voulu" % addr[1][:60])
    if "{" in str(t.get("url") or ""):
        errs.append("l'adresse d'un socket est fixe (pas de {paramètre})")
    errs += parse_options(t.get("args_text"))[1]
    msg = str(t.get("body_text") or "")
    if len(msg) > MAX_MESSAGE:
        errs.append("message trop long (maximum %d caractères)" % MAX_MESSAGE)
    risk = "moyenne"
    flags = ["envoie des données à un service local : il peut agir selon le message"]
    if t.get("remote") and addr and addr[0] == "tcp" and not _is_local(addr[1]):
        risk, flags = "élevée", ["adresse non locale : des données peuvent quitter la machine"]
    first = re.sub(r"\s+", " ", msg)[:80]
    return {"errors": errs, "used": _places(msg), "risk": risk, "flags": flags, "preview": "%s ← %s" % (str(t.get("url") or "").strip(), first or "(connexion seule)")}


def _build_socket(t, vals):
    msg = re.sub(r"\{([a-z][a-z0-9_]*)\}", lambda m: vals.get(m.group(1), ""), str(t.get("body_text") or ""))
    return {"address": parse_address(t.get("url"))[0], "message": msg, "options": parse_options(t.get("args_text"))[0],
            "display": "SOCKET %s ← %s" % (str(t.get("url")).strip(), re.sub(r"\s+", " ", msg)[:200])}


def _run_socket(b, timeout):
    kind, host, port = b["address"]
    opt = b["options"]
    eol = {"lf": "\n", "crlf": "\r\n", "none": ""}[opt["eol"]]
    data = (b["message"] + (eol if b["message"] else "")).encode("utf-8")
    t0, buf = time.time(), b""
    s = None
    try:
        if kind == "tcp":
            s = socket.create_connection((host, port), timeout=min(timeout, 10))
        else:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(min(timeout, 10))
            s.connect(host)
        if data:
            s.sendall(data)
        if opt["read"] != "none":
            deadline = t0 + timeout
            while len(buf) < MAX_REPLY:
                left = deadline - time.time()
                if left <= 0:
                    break
                s.settimeout(max(0.05, min(left, IDLE if buf or opt["read"] == "reply" else left)))
                try:
                    chunk = s.recv(4096)
                except socket.timeout:
                    break
                if not chunk:
                    break
                buf += chunk
                if opt["read"] == "line" and b"\n" in buf:
                    break
        text = buf.decode("utf-8", errors="replace")
        return {"ok": True, "rc": 0, "secs": round(time.time() - t0, 1), "timed_out": False, "killed": False,
                "tail": checks.compact(text, 2500, keep_numbers=True) if text.strip() else "(message envoyé, aucune réponse lue)"}
    except (socket.timeout, TimeoutError):
        return {"ok": False, "rc": -1, "secs": round(time.time() - t0, 1), "timed_out": True, "killed": False, "tail": "[délai de %d s dépassé]" % timeout}
    except OSError as e:
        return {"ok": False, "rc": -1, "secs": round(time.time() - t0, 1), "timed_out": False, "killed": False, "tail": "Connexion impossible : %s" % e}
    finally:
        if s is not None:
            try:
                s.close()
            except OSError:
                pass


# ---------------------------------------------------------------------------------------------------------------- COM


def _check_com(t, names):
    errs = []
    pid = str(t.get("command") or "").strip()
    if not PROGID_RE.match(pid):
        errs.append("identifiant COM (ProgID) invalide : « %s » (ex. Excel.Application)" % pid[:40])
    elif pid.lower() in COM_DENIED:
        errs.append("l'objet COM « %s » équivaut à un shell ou au système de fichiers : refusé d'office" % pid)
    if not METHOD_RE.match(str(t.get("com_method") or "")):
        errs.append("nom de méthode COM invalide : « %s »" % str(t.get("com_method") or "")[:40])
    if os.name != "nt":
        errs.append("COM n'existe que sous Windows : cet outil est indisponible sur cette machine")
    toks = [l.strip() for l in str(t.get("args_text") or "").replace("\r", "").split("\n") if l.strip()]
    return {"errors": errs, "used": set().union(*[_places(x) for x in toks]) if toks else set(), "risk": "moyenne", "flags": ["appelle un programme Windows : sa portée dépend de l'objet COM"],
            "preview": "COM %s.%s(%s)" % (pid, t.get("com_method") or "?", ", ".join(toks))}


def _build_com(t, vals, types):
    args = []
    for tok in [l.strip() for l in str(t.get("args_text") or "").replace("\r", "").split("\n") if l.strip()]:
        m = re.fullmatch(r"\{([a-z][a-z0-9_]*)\}", tok)
        if m:
            if m.group(1) in vals:
                args.append(int(vals[m.group(1)]) if types.get(m.group(1)) == "int" else vals[m.group(1)])
            continue                                        # paramètre facultatif absent : argument omis
        args.append(re.sub(r"\{([a-z][a-z0-9_]*)\}", lambda mm: vals.get(mm.group(1), ""), tok))
    return {"progid": t["command"].strip(), "method": t["com_method"], "args": args, "display": "COM %s.%s(%s)" % (t["command"].strip(), t["com_method"], ", ".join(repr(a) for a in args)[:300])}


def _run_com(b, timeout):
    t0 = time.time()
    out = {}

    def work():
        try:
            import pythoncom
            import win32com.client
            pythoncom.CoInitialize()
            try:
                obj = win32com.client.Dispatch(b["progid"])
                out["res"] = getattr(obj, b["method"])(*b["args"])
            finally:
                pythoncom.CoUninitialize()
        except ImportError:
            out["err"] = "le module pywin32 n'est pas installé sur le serveur (pip install pywin32)"
        except Exception as e:                              # erreur COM : renvoyée telle quelle à l'agent
            out["err"] = "%s : %s" % (type(e).__name__, e)
    th = threading.Thread(target=work, daemon=True)
    th.start()
    th.join(timeout)
    secs = round(time.time() - t0, 1)
    if th.is_alive():
        return {"ok": False, "rc": -1, "secs": secs, "timed_out": True, "killed": False, "tail": "[délai de %d s dépassé : l'appel COM n'a pas rendu la main]" % timeout}
    if "err" in out:
        return {"ok": False, "rc": -1, "secs": secs, "timed_out": False, "killed": False, "tail": "Erreur COM : %s" % out["err"]}
    return {"ok": True, "rc": 0, "secs": secs, "timed_out": False, "killed": False, "tail": checks.compact(repr(out.get("res")), 2500, keep_numbers=True)}


# ---------------------------------------------------------------------------------------------------------------- GUI


def parse_steps(text):
    """[(op, argument brut)], erreurs. ops : click|rclick|dblclick|move X Y ; type TEXTE ; key COMBO ; wait SECONDES. Les {paramètres} sont admis partout."""
    steps, errs, wait = [], [], 0.0
    for n, raw in enumerate([l for l in str(text or "").replace("\r", "").split("\n") if l.strip()], 1):
        op, _, arg = raw.strip().partition(" ")
        op, arg = op.lower(), arg.strip()
        if op not in ("click", "rclick", "dblclick", "move", "type", "key", "wait"):
            errs.append("étape %d : opération inconnue « %s » (click, rclick, dblclick, move, type, key, wait)" % (n, op[:20]))
            continue
        if op in ("click", "rclick", "dblclick", "move") and not re.fullmatch(r"(\d{1,5}|\{[a-z][a-z0-9_]*\})\s+(\d{1,5}|\{[a-z][a-z0-9_]*\})", arg):
            errs.append("étape %d : « %s X Y » attendu (entiers ou {paramètres})" % (n, op))
        elif op in ("click", "rclick", "dblclick", "move") and any(int(x) > MAX_COORD for x in re.findall(r"\d+", arg)):
            errs.append("étape %d : coordonnée hors écran (maximum %d)" % (n, MAX_COORD))
        elif op == "type" and not arg:
            errs.append("étape %d : texte vide" % n)
        elif op == "key" and not _key_ok(arg):
            errs.append("étape %d : touche invalide « %s » (ex. ctrl+s, Return, F5, alt+Tab)" % (n, arg[:30]))
        elif op == "wait":
            try:
                w = float(arg)
                if not 0 < w <= MAX_WAIT:
                    raise ValueError
                wait += w
            except ValueError:
                errs.append("étape %d : pause invalide (0 à %g s)" % (n, MAX_WAIT))
        steps.append((op, arg))
    if len(steps) > MAX_STEPS:
        errs.append("trop d'étapes (maximum %d)" % MAX_STEPS)
    if wait > MAX_TOTAL_WAIT:
        errs.append("pauses cumulées trop longues (maximum %g s)" % MAX_TOTAL_WAIT)
    if not steps:
        errs.append("aucune étape")
    return steps, errs


def _key_ok(combo):
    parts = [p.strip().lower() for p in str(combo).split("+")]
    if not parts or any(not p for p in parts):
        return False
    *mods, key = parts
    return all(m in MODS for m in mods) and (key in NAMED_KEYS or re.fullmatch(r"[a-z0-9]", key) is not None)


def _check_gui(t, names):
    errs = []
    if not gui_enabled():
        errs.append("le pilotage d'interface graphique est désactivé : l'administrateur doit définir APM_ALLOW_GUI=1 au lancement du serveur")
    if os.name != "nt" and not str(os.environ.get("DISPLAY") or "") and BACKEND is None:
        errs.append("aucun affichage graphique (DISPLAY) sur cette machine")
    steps, e = parse_steps(t.get("args_text"))
    errs += e
    used = set().union(*[_places(a) for _, a in steps]) if steps else set()
    return {"errors": errs, "used": used, "risk": "élevée", "flags": ["pilote le bureau de la machine : clics et touches vont à la fenêtre active"],
            "preview": "; ".join("%s %s" % (o, a) for o, a in steps)[:200] or "(aucune étape)"}


def _build_gui(t, vals, types):
    out = []
    for op, arg in parse_steps(t.get("args_text"))[0]:
        out.append((op, re.sub(r"\{([a-z][a-z0-9_]*)\}", lambda m: vals.get(m.group(1), ""), arg)))
    for op, arg in out:
        if op in ("click", "rclick", "dblclick", "move"):
            xy = arg.split()
            if len(xy) != 2 or not all(x.isdigit() and int(x) <= MAX_COORD for x in xy):
                return {"error": "coordonnées invalides après substitution : « %s »" % arg[:30]}
    return {"steps": out, "display": "GUI " + "; ".join("%s %s" % (o, a) for o, a in out)[:400]}


def xdotool_cmds(steps):
    """Commandes xdotool (listes d'arguments, sans shell) ; `wait` devient ("sleep", secondes)."""
    out = []
    for op, arg in steps:
        if op in ("click", "rclick", "dblclick", "move"):
            x, y = arg.split()
            seq = ["mousemove", x, y]
            if op != "move":
                seq += ["click"] + (["--repeat", "2"] if op == "dblclick" else []) + ["3" if op == "rclick" else "1"]
            out.append(["xdotool"] + seq)
        elif op == "type":
            out.append(["xdotool", "type", "--delay", "20", "--", arg])
        elif op == "key":
            keys = [p.strip().lower() for p in arg.split("+")]
            out.append(["xdotool", "key", "--", "+".join([MODS[m] if m != "win" else "super" for m in keys[:-1]] + [NAMED_KEYS.get(keys[-1], keys[-1])])])
        else:
            out.append(("sleep", float(arg)))
    return out


def _run_linux(steps, deadline):
    import shutil
    exe = shutil.which("xdotool", path=checks.clean_env().get("PATH") or os.defpath)
    if not exe:
        return False, "xdotool est introuvable sur la machine (apt install xdotool)"
    env = {**checks.clean_env(), "DISPLAY": os.environ.get("DISPLAY", ":0"), **({"XAUTHORITY": os.environ["XAUTHORITY"]} if os.environ.get("XAUTHORITY") else {})}
    done = 0
    for cmd in xdotool_cmds(steps):
        if time.time() > deadline:
            return False, "délai dépassé après %d étape(s)" % done
        if cmd[0] == "sleep":
            time.sleep(cmd[1])
        else:
            r = subprocess.run([exe] + cmd[1:], shell=False, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=15)
            if r.returncode != 0:
                return False, "étape %d en échec : %s" % (done + 1, (r.stderr or b"").decode("utf-8", errors="replace").strip()[:200])
        done += 1
    return True, "%d étape(s) exécutée(s)" % done


def _run_windows(steps, deadline):
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    VK = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "Return": 0x0D, "Tab": 0x09, "Escape": 0x1B, "BackSpace": 0x08, "Delete": 0x2E, "Home": 0x24, "End": 0x23,
          "Prior": 0x21, "Next": 0x22, "Up": 0x26, "Down": 0x28, "Left": 0x25, "Right": 0x27, "space": 0x20, **{"F%d" % i: 0x6F + i for i in range(1, 13)}}
    UP, UNI = 2, 4

    class KI(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class IN(ctypes.Structure):
        class _U(ctypes.Union):
            _fields_ = [("ki", KI), ("pad", ctypes.c_byte * 32)]
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    def send(vk=0, scan=0, flags=0):
        i = IN(type=1, ki=KI(vk, scan, flags, 0, 0))
        u.SendInput(1, ctypes.byref(i), ctypes.sizeof(IN))

    def click(btn, n=1):
        down, up = (0x0002, 0x0004) if btn == "l" else (0x0008, 0x0010)
        for _ in range(n):
            u.mouse_event(down, 0, 0, 0, 0)
            u.mouse_event(up, 0, 0, 0, 0)
            time.sleep(0.05)
    done = 0
    for op, arg in steps:
        if time.time() > deadline:
            return False, "délai dépassé après %d étape(s)" % done
        if op in ("click", "rclick", "dblclick", "move"):
            x, y = (int(v) for v in arg.split())
            u.SetCursorPos(x, y)
            if op != "move":
                click("r" if op == "rclick" else "l", 2 if op == "dblclick" else 1)
        elif op == "type":
            for ch in arg:
                send(0, ord(ch), UNI)
                send(0, ord(ch), UNI | UP)
                time.sleep(0.01)
        elif op == "key":
            keys = [NAMED_KEYS.get(p.strip().lower(), p.strip().lower()) for p in arg.split("+")]
            codes = [VK.get(MODS.get(k, k), VK.get(k)) or ord(k.upper()) for k in keys]
            for c in codes:
                send(c)
            for c in reversed(codes):
                send(c, 0, UP)
        else:
            time.sleep(float(arg))
        done += 1
    return True, "%d étape(s) exécutée(s)" % done


def _run_gui(b, timeout):
    t0 = time.time()
    try:
        if BACKEND is not None:
            ok, msg = BACKEND(b["steps"])
        elif os.name == "nt":
            ok, msg = _run_windows(b["steps"], t0 + timeout)
        else:
            ok, msg = _run_linux(b["steps"], t0 + timeout)
    except Exception as e:
        ok, msg = False, "%s : %s" % (type(e).__name__, e)
    return {"ok": ok, "rc": 0 if ok else 1, "secs": round(time.time() - t0, 1), "timed_out": False, "killed": False, "tail": msg}


# ---------------------------------------------------------------------------------------------------------------- points d'entrée


def static_check(tool, names):
    """{errors, used, risk, flags, preview} pour un outil socket / com / gui (appelé par `tools.validate_def`)."""
    return {"socket": _check_socket, "com": _check_com, "gui": _check_gui}[tool.get("kind")](tool, names)


def build(tool, vals, types):
    """Appel exact (valeurs déjà validées) : {ok, display, …}."""
    k = tool["kind"]
    b = _build_socket(tool, vals) if k == "socket" else _build_com(tool, vals, types) if k == "com" else _build_gui(tool, vals, types)
    if b.get("error"):
        return {"ok": False, "error": b["error"]}
    return {"ok": True, "kind": k, **b}


def run(b, timeout):
    return {"socket": _run_socket, "com": _run_com, "gui": _run_gui}[b["kind"]](b, timeout)
