"""Tests du moteur d'agents : faux GitHub local + IA scriptée (aucun réseau, aucune clé)."""
import base64
import hashlib
import json
from datetime import datetime
import os
import re
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock
from urllib.parse import parse_qs, unquote, urlparse

COMMITS, BRANCHES, TREES, BLOBS, PRS, REL, CNT = {}, {}, {}, {}, {}, [], [0]


def _hash(s):
    return hashlib.sha1(s.encode()).hexdigest()


def mk_commit(files, parents, msg="c", tree=None):
    files = dict(files)
    if tree is None:
        tree = _hash(json.dumps(files, sort_keys=True))
        TREES[tree] = files
    CNT[0] += 1
    sha = _hash("%s|%s|%d" % (tree, parents, CNT[0]))
    COMMITS[sha] = {"tree": tree, "parents": list(parents), "msg": msg}
    return sha


def files_of(sha):
    return TREES[COMMITS[sha]["tree"]]


def reset():
    for d in (COMMITS, BRANCHES, TREES, BLOBS, PRS):
        d.clear()
    REL.clear()
    BRANCHES["main"] = mk_commit({"README.md": "# demo"}, [], "init")


class _BR:
    """Vue en lecture seule : nom de branche -> fichiers courants."""
    def __getitem__(self, b):
        return files_of(BRANCHES[b])

    def __contains__(self, b):
        return b in BRANCHES


BR = _BR()


def ancestors(sha):
    seen, todo = set(), [sha]
    while todo:
        x = todo.pop()
        if x not in seen:
            seen.add(x)
            todo += COMMITS[x]["parents"]
    return seen


def merge_base(a, b):
    common = ancestors(a) & ancestors(b)
    return next(c for c in common if not any(c in ancestors(o) and o != c for o in common))


def three_way(b, o, t):
    out, conf = {}, []
    for k in set(b) | set(o) | set(t):
        bv, ov, tv = b.get(k), o.get(k), t.get(k)
        if ov == tv:
            v = ov
        elif bv == ov:
            v = tv
        elif bv == tv:
            v = ov
        else:
            conf.append(k)
            continue
        if v is not None:
            out[k] = v
    return out, conf


def git_merge(into, head_sha):
    """Fusion `head_sha` dans la branche `into` : 'noop', 'merged' ou 'conflict'."""
    cur = BRANCHES[into]
    if head_sha in ancestors(cur):
        return "noop"
    if cur in ancestors(head_sha):
        BRANCHES[into] = head_sha
        return "merged"
    mb = merge_base(cur, head_sha)
    files, conf = three_way(files_of(mb), files_of(cur), files_of(head_sha))
    if conf:
        return "conflict"
    BRANCHES[into] = mk_commit(files, [cur, head_sha], "merge")
    return "merged"


def resolve_ref(ref):
    return BRANCHES.get(ref) or (ref if ref in COMMITS else None)


class GH(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, obj=None):
        b = json.dumps(obj if obj is not None else {}).encode()
        self.send_response(code)
        if code == 204:
            self.end_headers()
            return
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def handle_any(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n)) if n else {}
        rest, m = re.match(r"/repos/o/r(/.*)", unquote(u.path)).group(1), self.command
        if rest.startswith("/git/ref/heads/") and m == "GET":
            b = rest[len("/git/ref/heads/"):]
            return self.send(200, {"object": {"sha": BRANCHES[b]}}) if b in BRANCHES else self.send(404, {"message": "Not Found"})
        if rest.startswith("/git/refs/heads/") and m == "PATCH":
            BRANCHES[rest[len("/git/refs/heads/"):]] = body["sha"]
            return self.send(200, {})
        if rest == "/git/refs" and m == "POST":
            BRANCHES[body["ref"][len("refs/heads/"):]] = body["sha"]
            return self.send(201, {})
        if rest == "/git/blobs":
            h = _hash(body["content"])
            BLOBS[h] = body["content"]
            return self.send(201, {"sha": h})
        if rest == "/git/trees":
            files = dict(TREES[body["base_tree"]])
            for e in body["tree"]:
                if e["sha"] is None:
                    files.pop(e["path"], None)
                else:
                    files[e["path"]] = BLOBS[e["sha"]]
            tree = _hash(json.dumps(files, sort_keys=True))
            TREES[tree] = files
            return self.send(201, {"sha": tree})
        if rest == "/git/commits":
            return self.send(201, {"sha": mk_commit({}, body["parents"], body["message"], tree=body["tree"])})
        mm = re.match(r"/git/commits/(\w+)", rest)
        if mm:
            return self.send(200, {"tree": {"sha": COMMITS[mm.group(1)]["tree"]}})
        mm = re.match(r"/compare/(.+)\.\.\.(.+)", rest)
        if mm:
            a, b = resolve_ref(mm.group(1)), resolve_ref(mm.group(2))
            if not a or not b:
                return self.send(404, {"message": "Not Found"})
            mb = merge_base(a, b)
            fb, fh = files_of(mb), files_of(b)
            files = []
            for k in sorted(set(fb) | set(fh)):
                if fb.get(k) != fh.get(k):
                    if k in fh:
                        BLOBS[_hash(fh[k])] = fh[k]
                    files.append({"filename": k, "status": "removed" if k not in fh else ("added" if k not in fb else "modified"), "sha": _hash(fh.get(k, "")),
                                  "additions": len((fh.get(k) or "").splitlines()), "deletions": len((fb.get(k) or "").splitlines()),
                                  "patch": "".join("-%s\n" % l for l in (fb.get(k) or "").splitlines()) + "".join("+%s\n" % l for l in (fh.get(k) or "").splitlines())})
            mine = ancestors(b) - ancestors(a)
            return self.send(200, {"merge_base_commit": {"sha": mb}, "files": files, "ahead_by": len(mine), "behind_by": len(ancestors(a) - ancestors(b)),
                                   "commits": [{"sha": c, "commit": {"message": COMMITS[c]["msg"]}} for c in mine if len(COMMITS[c]["parents"]) < 2]})
        if rest == "/merges":
            if body["base"] not in BRANCHES or body["head"] not in BRANCHES:
                return self.send(404, {"message": "Not Found"})
            r = git_merge(body["base"], BRANCHES[body["head"]])
            return self.send({"noop": 204, "merged": 201, "conflict": 409}[r], {"sha": BRANCHES[body["base"]]} if r == "merged" else {"message": "Merge conflict"})
        if rest.startswith("/contents"):
            path = rest[len("/contents"):].lstrip("/")
            ref = (q.get("ref") or [None])[0] or body.get("branch")
            sha = resolve_ref(ref)
            if m == "GET":
                if sha is None:
                    return self.send(404, {})
                files = files_of(sha)
                if path in files:
                    return self.send(200, {"type": "file", "sha": "x", "encoding": "base64", "content": base64.b64encode(files[path].encode()).decode()})
                pre = path + "/" if path else ""
                names = sorted({k[len(pre):].split("/")[0] for k in files if k.startswith(pre)})
                if not names:
                    return self.send(404, {})
                return self.send(200, [{"name": x, "type": "dir" if any(k.startswith(pre + x + "/") for k in files) else "file", "size": len(files.get(pre + x, ""))} for x in names])
            files = dict(files_of(BRANCHES[ref]))
            if m == "PUT":
                files[path] = base64.b64decode(body["content"]).decode()
            else:
                files.pop(path, None)
            BRANCHES[ref] = mk_commit(files, [BRANCHES[ref]], body.get("message", "c"))
            return self.send(200, {"commit": {"sha": BRANCHES[ref]}})
        if rest == "/pulls" and m == "POST":
            if BRANCHES[body["head"]] in ancestors(BRANCHES[body["base"]]):
                return self.send(422, {"message": "Validation Failed: No commits between"})
            if any(x["head"] == body["head"] and x["base"] == body["base"] and x["open"] for x in PRS.values()):
                return self.send(422, {"message": "A pull request already exists"})
            PRS[len(PRS) + 1] = {"head": body["head"], "base": body["base"], "open": True}
            return self.send(201, {"number": len(PRS)})
        if rest == "/pulls" and m == "GET":
            return self.send(200, [{"number": k} for k, x in PRS.items() if x["open"] and x["head"] == (q.get("head") or [":"])[0].split(":", 1)[1] and x["base"] == q["base"][0]])
        mg = re.fullmatch(r"/pulls/(\d+)", rest)
        if mg and m == "GET":
            pr = PRS.get(int(mg.group(1)))
            if not pr:
                return self.send(404, {"message": "Not Found"})
            return self.send(200, {"number": int(mg.group(1)), "state": "open" if pr["open"] else "closed", "merged": bool(pr.get("merged"))})
        mm = re.match(r"/pulls/(\d+)/merge", rest)
        if mm:
            pr = PRS[int(mm.group(1))]
            r = git_merge(pr["base"], BRANCHES[pr["head"]])
            if r == "conflict":
                return self.send(405, {"message": "Pull Request is not mergeable"})
            pr["open"], pr["merged"] = False, True
            return self.send(200, {"merged": True})
        if rest == "/releases":
            REL.append(body)
            return self.send(201, {"html_url": "http://x/release"})
        self.send(404, {"message": "?"})

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = handle_any


srv = HTTPServer(("127.0.0.1", 0), GH)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["APM_GITHUB_API"] = "http://127.0.0.1:%d" % srv.server_port
os.environ["APM_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai, assistant, engine, github, ollama, perimeter, rights, store, utility  # noqa: E402
import project_rules as prules  # noqa: E402
import project_rules as prules  # noqa: E402
from ai import Reply  # noqa: E402
from store import Err  # noqa: E402


def make_state():
    ag = lambda i, n, **k: {**dict(id=i, name=n, service="s1", role="r1", branch="agent/" + n.lower(), canBug=False, talk=[], history=[], notes=""), **k}
    return {"services": [{"id": "s1", "name": "S", "kind": "openai", "url": "x", "model": "m", "apiKey": "k"}],
            "projects": [{"id": "p1", "name": "Demo", "rules": "Toujours des tests.", "spec": "", "mainId": "a1",
                          "repo": {"url": "https://github.com/o/r", "branch": "main", "token": "t"},
                          "roles": [{"id": "r1", "name": "Chef de projet", "desc": "Coordonne"}, {"id": "r2", "name": "Développeur back-end", "desc": "Développe"}, {"id": "r3", "name": "Testeur QA", "desc": "Teste"}],
                          "agents": [ag("a1", "Alice", canBug=True), ag("a2", "Bob", role="r2", talk=["a1"])],
                          "tasks": [], "bugs": [], "modules": [{"id": "m1", "name": "Auth", "desc": ""}],
                          "log": [], "commits": [], "releases": [], "mrs": []}]}


def proj():
    return store.load("u")["projects"][0]


def scripted(s, system, msgs):
    me = re.search(r"Prénom : (\w+)", system).group(1)
    last = msgs[-1]["content"]
    if me == "Alice":
        if last.startswith("[Vous]"):
            return 'Je regarde.\n```action\n{"do":"list_files","path":""}\n```\n```action\n{"do":"message","to":"Bob","text":"écris hello.txt"}\n```'
        if last.startswith("[Application] Résultats"):
            return 'Terminé.\n```action\n{"do":"task","title":"Suivi hello","assignee":"Bob","modules":["Auth"]}\n```\n```action\n{"do":"spec","text":"# Spec\\nhello"}\n```'
    if me == "Bob":
        if last.startswith("[Alice]"):
            return 'OK\n```action\n{"do":"write_file","path":"hello.txt","content":"salut","message":"feat: hello"}\n```\n```action\n{"do":"read_file","path":"hello.txt"}\n```\n```action\n{"do":"task","title":"interdit"}\n```'
        if last.startswith("[Application] Résultats"):
            assert "salut" in last and "refusée" in last      # lecture renvoyée + refus de droits renvoyé
            return "Fichier écrit et relu."
    return "ok"


class Usage(unittest.TestCase):
    """call_ai : lecture des tokens consommés (formats Anthropic et compatible OpenAI)."""
    def test_formats(self):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                anth = self.path.endswith("/messages")
                b = json.dumps({"content": [{"type": "text", "text": "salut"}], "usage": {"input_tokens": 21, "output_tokens": 9, "cache_read_input_tokens": 4}}
                               if anth else {"choices": [{"message": {"content": "hello"}}], "usage": {"prompt_tokens": 11, "completion_tokens": 7}}).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        sv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=sv.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d/v1" % sv.server_port
        r = ai.call_ai({"apiKey": "k", "url": base, "kind": "anthropic", "model": "m"}, "s", [{"role": "user", "content": "x"}])
        self.assertEqual((str(r), r.usage), ("salut", {"in": 25, "out": 9, "cache_read": 4, "cache_write": 0}))
        r = ai.call_ai({"apiKey": "k", "url": base, "kind": "openai", "model": "m"}, "s", [{"role": "user", "content": "x"}])
        self.assertEqual((str(r), r.usage), ("hello", {"in": 11, "out": 7}))
        sv.shutdown()


class Merge(unittest.TestCase):
    def test_three_way(self):
        base = {"tasks": [{"id": "t1", "title": "a", "status": "à faire"}, {"id": "t3", "title": "c"}], "log": []}
        theirs = {"tasks": [{"id": "t1", "title": "a", "status": "terminée"}, {"id": "t3", "title": "c"}, {"id": "t2", "title": "créée par agent"}], "log": [{"x": 1}]}
        mine = {"tasks": [{"id": "t1", "title": "renommée", "status": "à faire"}], "log": []}   # t3 supprimée localement
        m = store.merge3(base, theirs, mine)
        ids = [t["id"] for t in m["tasks"]]
        self.assertEqual(ids, ["t1", "t2"])
        self.assertEqual(m["tasks"][0], {"id": "t1", "title": "renommée", "status": "terminée"})
        self.assertEqual(m["log"], [{"x": 1}])


class Engine(unittest.TestCase):
    def setUp(self):
        reset()
        store.wj(store.state_path("u"), make_state())
        self.p = mock.patch.object(engine, "call_ai", scripted)
        self.p.start()
        self.sp = mock.patch.object(engine, "spawn", lambda *a, **k: None)   # pas de thread d'arrière-plan dans les tests
        self.sp.start()
        engine.TIMERS.clear()

    def tearDown(self):
        self.p.stop()
        self.sp.stop()

    def test_onboarding_cree_branche_et_contexte(self):
        engine.onboard("u", "p1", "a2")
        self.assertIn("agent/bob", BR)
        ctx = BR["agent/bob"][".agents/Bob.md"]
        self.assertIn("Toujours des tests.", ctx)
        self.assertIn("write_file", ctx)
        self.assertTrue(any("Onboarding de Bob" in m["text"] for m in proj()["log"]))

    def test_dialogue_principal_fichiers_et_droits(self):
        engine.ask("u", "p1", "a1", "fais hello", "Vous")
        p = proj()
        self.assertEqual(BR["agent/bob"]["hello.txt"], "salut")             # écriture sur la branche de Bob
        self.assertNotIn("hello.txt", BR["main"])                           # jamais sur la base
        self.assertEqual(p["tasks"], [])                                     # 1er niveau : soumis à validation (même pour le principal) ; Bob n'a pas pu créer « interdit »
        self.assertEqual([(d["kind"], d["payload"]["title"], d["status"]) for d in p["decisions"]], [("task", "Suivi hello", "attente")])
        engine.decide("u", "p1", p["decisions"][0]["id"], "accept")
        p = proj()
        self.assertEqual([(t["title"], t["who"], t["modules"], t["by"]) for t in p["tasks"]], [("Suivi hello", "a2", ["m1"], "Alice")])
        self.assertEqual(p["spec"], "# Spec\nhello")
        self.assertEqual(BR["agent/alice"]["SPEC.md"], "# Spec\nhello")
        texts = [(m["from"], m["to"], m["text"]) for m in p["log"]]
        self.assertIn(("Alice", "Bob", "écris hello.txt"), texts)
        self.assertIn(("Bob", "Alice", "Fichier écrit et relu."), texts)
        self.assertTrue(any("refusée" in t for _, _, t in texts))
        self.assertTrue(any(c["m"] == "feat: hello" for c in p["commits"]))
        self.assertEqual(p["agents"][0]["work"], 0)

    def test_ecriture_sur_branche_de_base_refusee(self):
        p = store.load("u"); p["projects"][0]["agents"][1]["branch"] = "main"; store.wj(store.state_path("u"), p)
        note, back = engine.repo_act("u", "p1", proj(), proj()["agents"][1], {"path": "x.txt", "content": "1"}, "write_file")
        self.assertIn("refusée", note)
        self.assertNotIn("x.txt", BR["main"])

    def test_chemins_dangereux(self):
        for bad in ("../x", ".github/workflows/ci.yml", ".agents/Alice.md", "a b$c"):
            with self.assertRaises(Err):
                engine.safe_path(bad, write=True)

    def test_quota_suspend_puis_reprise_planifiee(self):
        def quota(s, system, msgs):
            raise Err(429, "quota", 7)
        t = {"id": "t9", "title": "x", "desc": "", "who": "a2", "status": "à faire", "modules": [], "parent": ""}
        st = store.load("u"); st["projects"][0]["tasks"].append(t); store.wj(store.state_path("u"), st)
        with mock.patch.object(engine, "call_ai", quota), mock.patch.object(engine.threading, "Timer") as T:
            engine.run_task("u", "p1", "t9")
        p = proj()
        self.assertEqual(p["agents"][1]["state"], "suspendu")
        self.assertEqual(p["tasks"][0]["status"], "à faire")
        self.assertIn("retry_at", p["tasks"][0])
        self.assertEqual(T.call_args[0][0], 7)                               # reprise planifiée au délai demandé
        self.assertFalse(p["tasks"][0]["running"])


class Droits(unittest.TestCase):
    """Capacités par rôle, validations, bugs, questions à l'utilisateur, instructions partagées, budget."""
    def setUp(self):
        reset()
        st = make_state()
        pr = st["projects"][0]
        pr["agents"].append({"id": "a3", "name": "Carol", "service": "s1", "role": "r3", "branch": "agent/carol", "canBug": False, "talk": [], "history": [], "notes": ""})
        pr["tasks"] = [{"id": "t1", "parent": "", "title": "Login", "desc": "", "who": "a2", "status": "en cours", "modules": [], "by": ""},
                       {"id": "t2", "parent": "", "title": "Autre", "desc": "", "who": "a1", "status": "à faire", "modules": [], "by": ""}]
        store.wj(store.state_path("u"), st)

        self.spawned = []
        self.sp = mock.patch.object(engine, "spawn", lambda fn, *a, **k: self.spawned.append((fn.__name__, a, k)))
        self.sp.start()
        engine.TIMERS.clear()

    def tearDown(self):
        self.sp.stop()

    def act(self, aid, **x):
        return engine.do_act("u", "p1", aid, x, 0)

    def set_task(self, tid, **kw):
        st = store.load("u")
        next(x for x in st["projects"][0]["tasks"] if x["id"] == tid).update(kw)
        store.wj(store.state_path("u"), st)

    def set(self, **kw):
        st = store.load("u"); st["projects"][0].update(kw); store.wj(store.state_path("u"), st)

    def test_sous_taches_selon_responsabilite(self):
        note, back = self.act("a2", do="task", title="Écrire l'API", parent="t1")            # sous sa tâche : libre
        self.assertIn("Tâche créée", note)
        self.assertIsNone(back)
        note, back = self.act("a2", do="task", title="Intrus", parent="t2")                   # tâche d'un autre : refusé
        self.assertIn("pas responsable", back)
        note, back = self.act("a1", do="task", title="Sous Autre", parent="t2")              # le principal : partout
        self.assertIn("Tâche créée", note)
        self.assertEqual([t["title"] for t in proj()["tasks"] if t.get("parent")], ["Écrire l'API", "Sous Autre"])
        self.assertIn("déjà", self.act("a2", do="task", title="écrire l'api", parent="t1")[1])         # doublon : refusé (garde-fou de tâche semblable depuis la 1.11.0)

    def test_autonomie_du_projet(self):
        self.set(autonomy="prudent")
        self.assertIn("Proposition", self.act("a2", do="task", title="Sous prudent", parent="t1")[0])   # tout à valider
        self.assertEqual(proj()["decisions"][0]["kind"], "task")
        self.set(autonomy="auto")
        self.assertIn("Tâche créée", self.act("a1", do="task", title="Direct")[0])                       # 1er niveau libre en mode autonome

    def test_module_propose_puis_accepte(self):
        self.assertIn("refusée", self.act("a2", do="module", name="Paiement")[1])                          # un dév. ne crée pas de module
        self.assertIn("Proposition", self.act("a1", do="module", name="Paiement", desc="CB", why="besoin")[0])
        did = proj()["decisions"][0]["id"]
        engine.decide("u", "p1", did, "accept", fields={"name": "Paiements"})                              # modifié puis accepté
        self.assertEqual([m["name"] for m in proj()["modules"]], ["Auth", "Paiements"])
        self.assertEqual(proj()["decisions"][0]["status"], "acceptée")

    def test_cycle_de_vie_d_un_bug(self):
        note, _ = self.act("a2", do="bug", title="Crash login", file="auth.py:42", sev="majeur", modules=["Auth"])      # un bug sans fichier ni étapes est refusé depuis la 1.14.0
        p = proj()
        bug = p["bugs"][0]
        self.assertEqual((bug["status"], bug["modules"]), ("ouvert", ["m1"]))
        cont = [t for t in p["tasks"] if t.get("system")]
        self.assertEqual([t["title"] for t in cont], ["Corrections : Auth"])                               # conteneur créé sans validation
        note, _ = self.act("a1", do="bug_fix", bug=bug["id"], title="Corriger le crash", assignee="Bob")
        fix = [t for t in proj()["tasks"] if t.get("bug")][0]
        self.assertEqual((fix["parent"], fix["who"], proj()["bugs"][0]["status"]), (cont[0]["id"], "a2", "en correction"))
        self.assertIn("à vérifier", self.act("a2", do="task_status", id=fix["id"], status="terminée")[0])  # le dév. ne clôture pas lui-même
        self.assertEqual(proj()["bugs"][0]["status"], "en correction")
        self.assertIn("corrigé", self.act("a1", do="task_review", id=fix["id"], verdict="accepted", comment="ok")[0])  # vérifiée -> bug corrigé
        self.assertEqual(proj()["bugs"][0]["status"], "corrigé")
        self.assertIn("refusé", self.act("a2", do="bug_status", id=bug["id"], status="vérifié")[1])       # un dév. ne vérifie pas
        self.assertIn("vérifié", self.act("a3", do="bug_status", id=bug["id"], status="vérifié")[0])      # le QA oui
        self.assertEqual(proj()["bugs"][0]["status"], "vérifié")

    def test_question_bloquante_et_reponse(self):
        self.act("a2", do="ask_user", question="REST ou GraphQL ?", options=["REST", "GraphQL"], recommendation="REST", impact="coût", structural=True, task="t1")
        p = proj()
        d = p["decisions"][0]
        self.assertEqual((p["tasks"][0]["status"], p["tasks"][0]["blocked"], d["kind"], d["status"]), ("en attente", d["id"], "question", "attente"))
        vus = []

        def fake(s, system, msgs):
            vus.append((system, msgs[-1]["content"]))
            return "Compris."
        with mock.patch.object(engine, "call_ai", fake):
            engine.decide("u", "p1", d["id"], "answer", answer="REST")
        p = proj()
        self.assertEqual((p["decisions"][0]["status"], p["decisions"][0]["answer"], p["tasks"][0]["status"]), ("répondue", "REST", "à vérifier"))   # l'agent a repris sa tâche seul puis l'a soumise
        self.assertIn("REST", vus[0][1])                                                                  # l'agent reçoit la réponse
        self.assertTrue(any("REST ou GraphQL" in i["text"] for i in p["instructions"]))                   # décision structurante -> instructions

    def test_precision_saisie_avec_une_option(self):
        self.act("a2", do="ask_user", question="Le module est-il prêt ?", options=["A — Oui", "B — Pas encore, il manque quelque chose (précise)"], task="t1")
        d = proj()["decisions"][0]
        vus = []

        def fake(s, system, msgs):
            vus.append(msgs[-1]["content"])
            return "Compris."
        with mock.patch.object(engine, "call_ai", fake):
            engine.decide("u", "p1", d["id"], "answer", answer="B — Pas encore, il manque quelque chose (précise)", note="la validation des mots de passe")
        d = proj()["decisions"][0]
        self.assertIn("la validation des mots de passe", d["answer"])             # la précision est conservée dans le journal
        self.assertTrue(d["answer"].startswith("B — Pas encore"))
        self.assertIn("la validation des mots de passe", vus[0])                  # et transmise à l'agent

    def test_decision_recente_remplace_les_anciennes(self):
        self.act("a2", do="ask_user", question="Faut-il utiliser REST ou GraphQL pour l’API des projets ?", options=["REST", "GraphQL"], task="t1")
        self.act("a1", do="ask_user", question="Quelle technologie utiliser pour l’API des projets : REST ou GraphQL ?", options=["REST", "GraphQL"], task="t1")
        self.act("a1", do="ask_user", question="Quelle couleur pour le bouton principal ?", options=["Bleu", "Vert"])
        dec = proj()["decisions"]
        self.assertEqual([x["status"] for x in dec], ["remplacée", "attente", "attente"])   # la plus ancienne est remplacée par la plus récente
        self.assertEqual(dec[0]["replaced_by"], dec[1]["id"])
        self.assertEqual(proj()["tasks"][0]["blocked"], dec[1]["id"])                       # la tâche attend désormais la nouvelle décision
        self.act("a1", do="ask_user", question="Choix final, sans rapport de mots", options=["X", "Y"], replaces=[dec[2]["n"]])
        self.assertEqual([x["status"] for x in proj()["decisions"]], ["remplacée", "attente", "remplacée", "attente"])   # remplacement explicite
        with self.assertRaises(engine.Err):
            engine.decide("u", "p1", dec[0]["id"], "answer", answer="REST")                  # une décision remplacée n'est plus traitable

    def test_refus_renvoye_a_l_agent(self):
        self.act("a1", do="module", name="X", why="y")
        vus = []
        with mock.patch.object(engine, "call_ai", lambda s, sy, m: vus.append(m[-1]["content"]) or "ok"):
            engine.decide("u", "p1", proj()["decisions"][0]["id"], "refuse", note="pas maintenant")
        self.assertEqual(proj()["decisions"][0]["status"], "refusée")
        self.assertTrue("refusé" in vus[0] and "pas maintenant" in vus[0])
        with self.assertRaises(Err):
            engine.decide("u", "p1", proj()["decisions"][0]["id"], "accept")                              # déjà traitée

    def test_avancement_sans_ia(self):
        with mock.patch.object(engine, "call_ai", lambda *a: self.fail("aucun appel IA attendu")):
            back = self.act("a1", do="get_progress", agent="Bob")[1]
        self.assertIn("Bob", back)
        self.assertIn("1 en cours", back)

    def test_instructions_et_specs_partagees(self):
        self.assertIn("refusé", self.act("a2", do="instruction", text="x")[1])                              # réservé au principal
        self.act("a1", do="instruction", text="Toujours en Python 3.12", scope="global")
        self.act("a1", do="instruction", text="Style strict", scope="role:Développeur back-end")
        self.act("a1", do="spec", text="# Cahier des charges\nLogin")
        p = proj()
        bob, carol = p["agents"][1], p["agents"][2]
        sb, sc = engine.sys_prompt(p, bob), engine.sys_prompt(p, carol)
        self.assertIn("Toujours en Python 3.12", sb)
        self.assertIn("Style strict", sb)
        self.assertNotIn("Style strict", sc)                                                              # portée « rôle »
        self.assertIn("Cahier des charges", sc)                                                           # spécifications partagées
        self.assertIn("Nouveautés depuis ta dernière activité", sb)
        with mock.patch.object(engine, "call_ai", lambda *a: "ok"):
            engine.ask("u", "p1", "a2", "salut", "Vous")
        self.assertNotIn("Nouveautés depuis", engine.sys_prompt(proj(), proj()["agents"][1]))              # vu : plus signalé

    def test_plafond_de_budget(self):
        self.set(budget="0.01", usage={"calls": 1, "in": 1, "out": 1, "cost": 0.02})
        with mock.patch.object(engine, "call_ai", lambda *a: self.fail("pas d'appel au-delà du plafond")):
            with self.assertRaises(Err) as c:
                engine.ask("u", "p1", "a2", "x", "Vous")
        self.assertEqual(c.exception.code, 402)

    def test_limite_de_creations_par_echange(self):
        ctx = {"n": 0}
        for i in range(engine.MAX_CREATE):
            engine.do_act("u", "p1", "a2", {"do": "task", "title": "T%d" % i, "parent": "t1"}, 0, ctx)
        self.assertIn("Trop de créations", engine.do_act("u", "p1", "a2", {"do": "task", "title": "T9", "parent": "t1"}, 0, ctx)[1])


    # ---------- vérification des tâches, relances et suivi ----------
    def test_fin_de_tache_passe_a_verifier(self):
        with mock.patch.object(engine, "call_ai", lambda *a: "Livrable prêt."):
            engine.run_task("u", "p1", "t1")
        t = proj()["tasks"][0]
        self.assertEqual((t["status"], t["result"], t["running"]), ("à vérifier", "Livrable prêt.", False))   # jamais « terminée » d'office
        self.assertEqual([s[0] for s in self.spawned], ["review_task"])

    def test_un_agent_ne_cloture_pas_lui_meme(self):
        self.assertIn("à vérifier", self.act("a2", do="task_status", id="t1", status="terminée")[0])
        self.assertEqual(proj()["tasks"][0]["status"], "à vérifier")
        self.assertIn("refusée", self.act("a2", do="task_review", id="t1", verdict="accepted")[1])      # un dév. ne vérifie pas
        self.set_task("t2", status="à vérifier")
        self.assertIn("propre tâche", self.act("a1", do="task_review", id="t2", verdict="accepted")[1])  # ni sa propre tâche
        self.assertIn("Verdict invalide", self.act("a3", do="task_review", id="t1", verdict="rejected")[1])  # refus sans motif

    def test_verification_par_l_agent_principal(self):
        self.act("a2", do="task_status", id="t1", status="à vérifier", note="Fait : API login")
        vus = []

        def fake(s, system, msgs):
            vus.append(msgs[-1]["content"])
            return 'Je vérifie.\n```action\n{"do":"task_review","id":"t1","verdict":"accepted","comment":"conforme"}\n```'
        with mock.patch.object(engine, "call_ai", fake):
            engine.review_task("u", "p1", "t1")
        t = proj()["tasks"][0]
        self.assertEqual((t["status"], t["reviewed"]["by"], t.get("reviewing")), ("terminée", "Alice", None))
        self.assertTrue("Aucune écriture" in vus[0] and '"agent":"Bob"' in vus[0] and "Fait : API login" in vus[0])   # preuves + consigne de relire les fichiers

    def test_rejet_relance_puis_escalade(self):
        for i in range(2):
            self.set_task("t1", status="à vérifier")
            engine.apply_review("u", "p1", "t1", "Alice", "rejected", "Il manque les tests")
            t = proj()["tasks"][0]
            self.assertEqual((t["status"], t["review_note"], t["reviews"]), ("à faire", "Il manque les tests", i + 1))
        runs = [s for s in self.spawned if s[0] == "run_task"]
        self.assertEqual(len(runs), 2)
        self.assertIn("Il manque les tests", runs[0][1][4])                                            # l'agent reçoit le motif
        self.set_task("t1", status="à vérifier")
        engine.apply_review("u", "p1", "t1", "Alice", "rejected", "Toujours pas")
        d = proj()["decisions"][-1]
        self.assertEqual((proj()["tasks"][0]["status"], d["escalation"], d["task"]), ("en attente", True, "t1"))   # 3e refus : l'utilisateur décide

    def test_preuves_de_travail(self):
        st = store.load("u"); pr = st["projects"][0]
        pr["tasks"][0]["started"] = 1000
        pr["commits"] = [{"m": "feat: login", "by": "Bob", "ts": 2000, "sha": "abc1234", "d": ""},
                         {"m": "chore(Bob) : contexte agent", "by": "Bob", "ts": 2000, "sha": "x", "d": ""},
                         {"m": "ancien", "by": "Bob", "ts": 500, "sha": "y", "d": ""}]
        store.wj(store.state_path("u"), st)
        txt = engine.evidence(proj(), proj()["tasks"][0], proj()["agents"][1])
        self.assertTrue("1 commit(s)" in txt and "feat: login" in txt and "ancien" not in txt)

    def test_classification_et_delais(self):
        c = engine.classify
        self.assertEqual([c(Err(429, "q")), c(Err(402, "b")), c(Err(400, "Clé API manquante")), c(Err(502, "Erreur du service IA (401) : x")),
                          c(Err(502, "Modèle ou URL introuvable (404) : x")), c(Err(502, "Service IA injoignable : x")),
                          c(Err(502, "Erreur du service IA (503) : x")), c(Err(502, "Erreur du service IA (400) : x"))],
                         ["quota", "budget", "auth", "auth", "model", "temp", "temp", "other"])
        self.assertEqual([engine.backoff(0), engine.backoff(0, 7200), engine.backoff(1), engine.backoff(2), engine.backoff(3), engine.backoff(9)],
                         [60, 3600, 300, 900, 1800, 3600])

    def test_erreur_temporaire_relancee_puis_remontee(self):
        def down(*a):
            raise Err(502, "Service IA injoignable : timeout")
        with mock.patch.object(engine, "call_ai", down), mock.patch.object(engine.threading, "Timer") as T:
            engine.run_task("u", "p1", "t1")
        t = proj()["tasks"][0]
        self.assertEqual((t["retries"], "fail" in t, t["status"], T.call_args[0][0]), (1, False, "à faire", 60))
        engine.TIMERS.clear()
        self.set_task("t1", retries=engine.MAX_TEMP)
        with mock.patch.object(engine, "call_ai", down):
            engine.run_task("u", "p1", "t1")
        t = proj()["tasks"][0]
        self.assertEqual((t["fail"]["kind"], "retry_at" in t), ("temp", False))                        # trop d'échecs : on remonte

    def test_quota_reessaye_toutes_les_heures(self):
        def quota(*a):
            raise Err(429, "quota", 60)
        self.set_task("t1", retries=4)
        with mock.patch.object(engine, "call_ai", quota), mock.patch.object(engine.threading, "Timer") as T:
            engine.run_task("u", "p1", "t1")
        self.assertEqual((proj()["tasks"][0]["retries"], T.call_args[0][0]), (5, 3600))                # plus aucune escalade pour un simple quota
        self.assertNotIn("fail", proj()["tasks"][0])

    def test_suivi_budget_remonte_a_l_utilisateur(self):
        self.set_task("t1", status="à faire", fail={"kind": "budget", "msg": "Plafond de budget atteint", "ts": 1})
        with mock.patch.object(engine, "call_ai", lambda *a: self.fail("pas d'appel IA pour un plafond atteint")):
            engine.tick("u", "p1")
        p = proj()
        d = p["decisions"][0]
        self.assertEqual((d["escalation"], d["task"], p["tasks"][0]["status"], p["tasks"][0]["blocked"]), (True, "t1", "en attente", d["id"]))
        self.assertEqual(d["options"][0], "Relancer la tâche")

    def test_suivi_interroge_le_principal_puis_escalade(self):
        self.set_task("t1", status="à faire", fail={"kind": "other", "msg": "réponse incohérente", "ts": 1})
        vus = []
        with mock.patch.object(engine, "call_ai", lambda s, sy, m: vus.append(m[-1]["content"]) or "Je regarde."):
            engine.tick("u", "p1")
        self.assertTrue(len(vus) == 1 and "semblent bloquées" in vus[0] and "Login" in vus[0] and "relaunch" in vus[0])
        self.assertEqual(proj()["tasks"][0]["sup_n"], 1)
        with mock.patch.object(engine, "call_ai", lambda *a: self.fail("délai de carence : pas de nouvel appel")):
            engine.tick("u", "p1")
        self.assertEqual(proj().get("decisions", []), [])
        self.set_task("t1", sup_n=2)                                                                    # déjà relancé deux fois sans succès
        with mock.patch.object(engine, "call_ai", lambda *a: self.fail("escalade directe")):
            engine.tick("u", "p1")
        self.assertTrue(proj()["decisions"][0]["escalation"])

    def test_suivi_tache_inactive(self):
        self.set_task("t1", status="en cours", started=1, touched=time.time() - 4000)
        vus = []
        with mock.patch.object(engine, "call_ai", lambda s, sy, m: vus.append(m[-1]["content"]) or "ok"):
            engine.tick("u", "p1")
        self.assertIn("aucune activité", vus[0])

    def test_suivi_relances_et_verifications_planifiees(self):
        self.set_task("t1", status="à faire", retry_at=time.time() + 100)
        self.set_task("t2", status="à vérifier")
        recorded = []
        with mock.patch.object(engine, "schedule", lambda u, pid, tid, w: recorded.append((tid, round(w)))):
            engine.tick("u", "p1")
        self.assertEqual(recorded[0][0], "t1")
        self.assertTrue(90 <= recorded[0][1] <= 100)
        self.assertIn(("review_task", ("u", "p1", "t2"), {}), self.spawned)

    def test_suivi_desactive(self):
        self.set(supervision="off")
        self.set_task("t1", status="à faire", fail={"kind": "budget", "msg": "x", "ts": 1})
        engine.tick("u", "p1")
        self.assertEqual(proj().get("decisions", []), [])

    def test_principal_manuel_escalade_sans_ia(self):
        st = store.load("u"); st["projects"][0]["agents"][0]["mode"] = "manual"; store.wj(store.state_path("u"), st)
        self.set_task("t1", status="à faire", fail={"kind": "other", "msg": "bizarre", "ts": 1})
        with mock.patch.object(engine, "call_ai", lambda *a: self.fail("le principal est en chat manuel")):
            engine.tick("u", "p1")
        self.assertTrue(proj()["decisions"][0]["escalation"])

    def test_validation_par_l_utilisateur_sans_verificateur(self):
        st = store.load("u")
        for ag in st["projects"][0]["agents"]:
            if ag["id"] in ("a1", "a3"):
                ag["mode"] = "manual"
        store.wj(store.state_path("u"), st)
        self.set_task("t1", status="à vérifier", result="Terminé selon l'agent")
        engine.review_task("u", "p1", "t1")
        engine.review_task("u", "p1", "t1")                                                             # pas de doublon de question
        d = proj()["decisions"]
        self.assertEqual((len(d), d[0]["review"], proj()["tasks"][0]["status"]), (1, "t1", "à vérifier"))
        engine.decide("u", "p1", d[0]["id"], "answer", answer="Oui, la valider")
        t = proj()["tasks"][0]
        self.assertEqual((t["status"], t["reviewed"]["by"]), ("terminée", "Vous"))

    def test_reponses_a_une_escalade(self):
        def escalade():
            self.set_task("t1", status="à faire", fail={"kind": "budget", "msg": "x", "ts": 1}, blocked=None)
            engine.tick("u", "p1")
            return proj()["decisions"][-1]
        d = escalade()
        engine.decide("u", "p1", d["id"], "answer", answer=d["options"][1])                            # pause
        self.assertEqual(proj()["tasks"][0]["status"], "en attente")
        d = escalade()
        vus = []
        with mock.patch.object(engine, "call_ai", lambda s, sy, m: vus.append(m[-1]["content"]) or "Fait."):
            engine.decide("u", "p1", d["id"], "answer", answer="Utilise plutôt SQLite")                 # relance avec consigne libre
        self.assertIn("Utilise plutôt SQLite", vus[0])
        self.assertEqual(proj()["tasks"][0]["status"], "à vérifier")
        d = escalade()
        engine.decide("u", "p1", d["id"], "answer", answer=d["options"][2])                            # abandon
        t = proj()["tasks"][0]
        self.assertEqual((t["status"], t["abandoned"]), ("terminée", True))

    def test_relance_par_le_principal(self):
        self.assertIn("Relance", self.act("a1", do="relaunch", task="t1", note="Reprends avec SQLite")[0])
        self.assertEqual([s[0] for s in self.spawned], ["run_task"])
        self.assertIn("réservée", self.act("a2", do="relaunch", task="t1")[1])
        for _ in range(engine.MAX_RELAUNCH):
            self.act("a1", do="relaunch", task="t1")
        self.assertIn("Trop de relances", self.act("a1", do="relaunch", task="t1")[1])

    def test_lecture_de_la_branche_d_un_autre_agent(self):
        engine.repo_act("u", "p1", proj(), proj()["agents"][1], {"path": "api.py", "content": "print(1)", "message": "feat"}, "write_file")
        _, back = engine.repo_act("u", "p1", proj(), proj()["agents"][0], {"path": "api.py", "agent": "Bob"}, "read_file")
        self.assertIn("print(1)", back)
        self.assertIn("Agent inconnu", engine.repo_act("u", "p1", proj(), proj()["agents"][0], {"path": "api.py", "agent": "Zed"}, "read_file")[1])
        self.assertIn("introuvable", engine.repo_act("u", "p1", proj(), proj()["agents"][0], {"path": "api.py"}, "read_file")[1])   # sa propre branche


class Integration(unittest.TestCase):
    """Release avec branche de travail : pull, merge requests validées par l'agent principal, conflits, dépendances."""
    def setUp(self):
        reset()
        st = make_state()
        pr = st["projects"][0]
        pr["agents"].append({"id": "a3", "name": "Carol", "service": "s1", "role": "r3", "branch": "agent/carol", "canBug": False, "talk": [], "history": [], "notes": ""})
        pr["tasks"] = [{"id": "t1", "parent": "", "title": "Login", "desc": "", "who": "a2", "status": "en cours", "modules": [], "by": ""},
                       {"id": "t3", "parent": "", "title": "Suite", "desc": "", "who": "a2", "status": "à faire", "modules": [], "by": "", "deps": ["t1"]}]
        store.wj(store.state_path("u"), st)
        self.spawned = []
        self.sp = mock.patch.object(engine, "spawn", lambda fn, *a, **k: self.spawned.append((fn.__name__, a, k)))
        self.sp.start()
        engine.TIMERS.clear()

    def tearDown(self):
        self.sp.stop()

    # -- aides
    def start(self):
        engine.cycle_start("u", "p1", "v1.0.0")

    def write(self, idx, path, content):
        return engine.repo_act("u", "p1", proj(), proj()["agents"][idx], {"path": path, "content": content, "message": "feat: " + path}, "write_file")

    def on_release(self, path, content):
        github.Repo(proj()).put_file(proj()["cycle"]["branch"], path, content, "chore: " + path)

    def conflict_setup(self):
        self.start()
        self.on_release("app.py", "v0")
        self.write(1, "app.py", "version Bob")
        self.on_release("app.py", "version release")

    def set(self, **kw):
        st = store.load("u"); st["projects"][0].update(kw); store.wj(store.state_path("u"), st)

    def set_wf(self, wfid, **kw):
        st = store.load("u"); next(w for w in st["projects"][0]["workflows"] if w["id"] == wfid).update(kw); store.wj(store.state_path("u"), st)

    def logs(self):
        return " ¦ ".join(m["text"] for m in proj()["log"])

    def resolver(self, who):
        """IA scriptée : renvoie resolve_merge avec le contenu fusionné ; vérifie que les 3 versions sont fournies."""
        def fake(s, system, msgs):
            last = msgs[-1]["content"]
            self.assertTrue("version Bob" in last and "version release" in last and "v0" in last)
            cid = re.search(r"\(id (\w+)\)", last).group(1)
            return "Je fusionne.\n```action\n%s\n```" % json.dumps({"do": "resolve_merge", "conflict": cid, "files": [{"path": "app.py", "content": "version Bob + release"}], "message": "merge"})
        return fake

    # -- release et branches
    def test_demarrer_une_release(self):
        self.start()
        p = proj()
        self.assertEqual((p["cycle"]["branch"], p["cycle"]["version"]), ("release/v1.0.0", "v1.0.0"))
        self.assertEqual(BR["release/v1.0.0"], BR["main"])
        engine.cycle_start("u", "p1", "v2")                                                        # une seule release à la fois
        self.assertEqual(proj()["cycle"]["version"], "v1.0.0")
        self.assertIn("déjà en cours", self.logs())
        engine.provision("u", "p1", "a2")                                                          # branche d'agent créée depuis la branche de travail
        self.assertEqual(set(BR["agent/bob"]) - {".agents/Bob.md"}, set(BR["release/v1.0.0"]))

    def test_branches_protegees(self):
        self.start()
        for protegee in ("release/v1.0.0", "main"):
            st = store.load("u"); st["projects"][0]["agents"][1]["branch"] = protegee; store.wj(store.state_path("u"), st)
            self.assertIn("refusée", self.write(1, "x.py", "1")[0])
            self.assertIn("refusé", engine.provision("u", "p1", "a2"))
        self.assertNotIn("x.py", BR["main"])

    def test_pull(self):
        self.assertEqual(engine.pull("u", "p1", "a2")[0], "skip")                                  # pas de release en cours
        self.start()
        engine.provision("u", "p1", "a2")
        self.on_release("shared.py", "x = 1")
        self.assertEqual(engine.pull("u", "p1", "a2")[0], "merged")
        self.assertEqual(BR["agent/bob"]["shared.py"], "x = 1")
        self.assertEqual(engine.pull("u", "p1", "a2")[0], "uptodate")

    # -- merge requests
    def test_pas_de_release_pas_de_merge_request(self):
        st, msg = engine.submit_mr("u", "p1", "a2", "x")
        self.assertEqual(st, "skip")
        self.assertIn("Aucune release en cours", msg)

    def test_merge_request_validee_par_l_agent_principal(self):
        self.start()
        self.write(1, "api.py", "print(1)")
        st, _ = engine.submit_mr("u", "p1", "a2", "Login", "corps", "t1")
        m = proj()["mrs"][0]
        self.assertEqual((st, m["status"], m["from"], m["to"], m["task"]), ("submitted", "ouverte", "agent/bob", "release/v1.0.0", "t1"))
        self.assertIn(("review_mr", ("u", "p1", m["id"]), {}), self.spawned)
        self.assertEqual(engine.submit_mr("u", "p1", "a2", "Login")[0], "exists")                   # pas de doublon
        self.assertNotIn("api.py", BR["release/v1.0.0"])                                           # rien n'est fusionné avant validation
        self.set_task_status("t1", "terminée")
        vus = []

        def fake(s, system, msgs):
            vus.append(msgs[-1]["content"])
            return 'Je valide.\n```action\n{"do":"mr_review","id":"%s","verdict":"approved","comment":"ok"}\n```' % m["id"]
        with mock.patch.object(engine, "call_ai", fake):
            engine.review_mr("u", "p1", m["id"])
        m = proj()["mrs"][0]
        self.assertEqual(m["status"], "fusionnée")
        self.assertEqual(BR["release/v1.0.0"]["api.py"], "print(1)")
        self.assertNotIn("api.py", BR["main"])                                                     # la branche principale reste intacte
        self.assertTrue("api.py" in vus[0] and "feat: api.py" in vus[0] and "Login" in vus[0])    # le validateur voit fichiers, commits, tâche
        self.assertIn("débloquées", self.logs())                                                   # la tâche dépendante « Suite » est débloquée

    def set_task_status(self, tid, status):
        st = store.load("u")
        next(x for x in st["projects"][0]["tasks"] if x["id"] == tid)["status"] = status
        store.wj(store.state_path("u"), st)

    def test_merge_request_refusee(self):
        self.start()
        self.write(1, "api.py", "print(1)")
        engine.submit_mr("u", "p1", "a2", "Login")
        mid = proj()["mrs"][0]["id"]
        self.assertIn("refusée", engine.apply_mr_review("u", "p1", mid, "Alice", "rejected", "il manque les tests"))
        self.assertEqual((proj()["mrs"][0]["status"], proj()["mrs"][0]["note"]), ("refusée", "il manque les tests"))
        ask = [s for s in self.spawned if s[0] == "ask"][0]
        self.assertTrue(ask[1][2] == "a2" and "il manque les tests" in ask[1][3])                  # l'auteur reçoit le motif
        self.assertNotIn("api.py", BR["release/v1.0.0"])

    def test_droits_de_validation(self):
        self.start()
        self.write(1, "api.py", "print(1)")
        engine.submit_mr("u", "p1", "a2", "Login")
        mid = proj()["mrs"][0]["id"]
        do = lambda aid, **x: engine.do_act("u", "p1", aid, x, 0)
        self.assertIn("refusée pour ton rôle", do("a2", do="mr_review", id=mid, verdict="approved")[1])   # un dév. ne valide pas
        self.assertIn("Verdict invalide", do("a1", do="mr_review", id=mid, verdict="rejected")[1])        # refus sans motif
        self.set(mrs=[dict(proj()["mrs"][0], by_id="a1")])
        self.assertIn("propre merge request", do("a1", do="mr_review", id=mid, verdict="approved")[1])

    def test_mr_review_accepte_le_numero_affiche(self):
        """V1.7.2 : le validateur voit « MR #1 » ; renvoyer 1, « #1 » ou « MR #1 » doit désigner la même MR (avant : « pas en attente de validation »)."""
        self.start()
        self.write(1, "api.py", "print(1)")
        engine.submit_mr("u", "p1", "a2", "Login")
        m = proj()["mrs"][0]
        do = lambda aid, **x: engine.do_act("u", "p1", aid, x, 0)
        self.assertEqual(engine.find_mr(proj(), m["id"])["id"], m["id"])
        for ref in (m["n"], str(m["n"]), "#%s" % m["n"], "MR #%s" % m["n"]):
            self.assertEqual(engine.find_mr(proj(), ref)["id"], m["id"])
        self.assertIsNone(engine.find_mr(proj(), "inconnu"))
        self.assertIsNone(engine.find_mr(proj(), ""))
        self.assertIn("Verdict invalide", do("a1", do="mr_review", id="#%s" % m["n"], verdict="rejected")[1])   # la MR est trouvée : on passe aux contrôles suivants
        r = do("a1", do="mr_review", id="#99", verdict="approved")[1]
        self.assertIn("introuvable", r)
        self.assertIn(m["id"], r)                                                                                # l'agent reçoit les MR en attente avec leur id

    def test_diff_fourni_au_validateur_de_mr(self):
        self.start()
        self.write(1, "api.py", "print(1)")
        engine.submit_mr("u", "p1", "a2", "Login", "", "t1")
        mid = proj()["mrs"][0]["id"]
        vus = []

        def fake(s, system, msgs):
            vus.append(msgs[-1]["content"])
            return "ok"
        with mock.patch.object(engine, "call_ai", fake):
            engine.review_mr("u", "p1", mid)
        self.assertIn("Diff :", vus[0])
        self.assertIn("+print(1)", vus[0])                                                        # le contenu modifié est dans le message
        self.assertIn("le diff ci-dessus est fourni", vus[0])

    def test_diff_fourni_au_verificateur_de_tache(self):
        self.start()
        self.write(1, "api.py", "print(1)")
        self.set_task_status("t1", "à vérifier")
        vus = []

        def fake(s, system, msgs):
            vus.append(msgs[-1]["content"])
            return "ok"
        with mock.patch.object(engine, "call_ai", fake):
            engine.review_task("u", "p1", "t1")
        self.assertIn("+print(1)", vus[0])
        self.assertIn("le diff ci-dessus est fourni", vus[0])

    def test_diff_text_troncature(self):
        class Rp:
            def compare(self, b, h):
                return {"files": [{"filename": "a.py", "status": "added", "patch": "x" * 5000},
                                  {"filename": "b.bin", "status": "added"},
                                  {"filename": "c.py", "status": "added", "patch": "y" * 100}]}
        d = engine.diff_text(Rp(), "base", "head", budget=3100, per_file=3000)
        self.assertIn("diff tronqué", d)                                                         # fichier trop long coupé
        self.assertIn("b.bin (pas de diff", d)                                                   # binaire listé, non détaillé
        self.assertIn("c.py (budget de diff atteint)", d)                                        # budget total respecté
        self.assertLess(len(d), 3700)

        class Boom:
            def compare(self, b, h):
                raise engine.Err(502, "x")
        self.assertEqual(engine.diff_text(Boom(), "b", "h"), "")                                 # comparaison impossible : pas de diff, pas d'erreur

    def test_droit_valider_les_mr_par_role(self):
        """Le droit « mr_review » s'accorde par rôle ; l'auteur ne valide jamais sa propre MR."""
        self.start()
        self.write(1, "api.py", "print(1)")
        engine.submit_mr("u", "p1", "a2", "Login")
        mid = proj()["mrs"][0]["id"]
        do = lambda aid, **x: engine.do_act("u", "p1", aid, x, 0)
        self.assertIn("refusée pour ton rôle", do("a2", do="mr_review", id=mid, verdict="approved")[1])
        st = store.load("u")                                                                     # on accorde le droit au rôle « Développeur back-end »
        for r in st["roles"]:                                                                    # rôles globaux
            if r["id"] == "r2":
                r["caps"] = {"mr_review": "free"}
        pr = st["projects"][0]
        pr["agents"].append({"id": "a4", "name": "Dave", "service": "s1", "role": "r2", "branch": "agent/dave", "canBug": False, "talk": [], "history": [], "notes": ""})
        store.wj(store.state_path("u"), st)
        self.assertIn("propre merge request", do("a2", do="mr_review", id=mid, verdict="approved")[1])  # a2 est l'auteur
        self.assertEqual(engine.rights.level(proj(), proj()["agents"][-1], "mr_review"), engine.rights.FREE)
        self.assertEqual(engine.rights.level(proj(), proj()["agents"][2], "mr_review"), engine.rights.FREE)    # QA : droit par défaut
        self.assertEqual(engine.pick_mr_reviewer(proj(), "a1")["id"], "a2")                      # a1 (principal) est l'auteur → un autre agent habilité
        self.assertNotEqual(engine.pick_mr_reviewer(proj(), "a2")["id"], "a2")

    def test_validation_par_l_utilisateur_sans_validateur(self):
        st = store.load("u")
        for ag in st["projects"][0]["agents"]:
            if ag["id"] in ("a1", "a3"):
                ag["mode"] = "manual"
        store.wj(store.state_path("u"), st)
        self.start()
        self.write(1, "api.py", "print(1)")
        engine.submit_mr("u", "p1", "a2", "Login")
        mid = proj()["mrs"][0]["id"]
        engine.review_mr("u", "p1", mid)
        engine.review_mr("u", "p1", mid)                                                           # pas de doublon de question
        d = proj()["decisions"]
        self.assertEqual((len(d), d[0]["mr_review"]), (1, mid))
        engine.decide("u", "p1", d[0]["id"], "answer", answer="Oui, fusionner")
        self.assertEqual(proj()["mrs"][0]["status"], "fusionnée")
        self.assertEqual(BR["release/v1.0.0"]["api.py"], "print(1)")

    # -- dépendances
    def test_dependances_entre_taches(self):
        with mock.patch.object(engine, "call_ai", lambda *a: self.fail("tâche non lancée : pas d'appel IA")):
            engine.run_task("u", "p1", "t3")
        t3 = proj()["tasks"][1]
        self.assertEqual(t3["waiting"], ["Login"])
        self.assertIn("attend", self.logs())
        self.set_task_status("t1", "terminée")
        self.set(mrs=[{"id": "m1", "n": 1, "task": "t1", "status": "ouverte", "from": "x", "to": "y", "by": "Bob", "by_id": "a2"}])
        self.assertEqual(engine.deps_unmet(proj(), proj()["tasks"][1]), ["Login"])                  # sa merge request n'est pas encore fusionnée
        self.set(mrs=[{"id": "m1", "n": 1, "task": "t1", "status": "fusionnée", "from": "x", "to": "y", "by": "Bob", "by_id": "a2"}])
        self.assertEqual(engine.deps_unmet(proj(), proj()["tasks"][1]), [])

    def test_creation_de_tache_avec_dependances(self):
        note, _ = engine.do_act("u", "p1", "a1", {"do": "task", "title": "Suite 2", "parent": "t1", "depends_on": ["t1", "inconnue"]}, 0)
        self.assertIn("Tâche créée", note)
        self.assertEqual(proj()["tasks"][-1]["deps"], ["t1"])

    def test_tache_pull_automatique_puis_merge_request(self):
        self.start()
        self.on_release("shared.py", "x = 1")
        vus = []

        def fake(s, system, msgs):
            vus.append(msgs[-1]["content"])
            if len(vus) == 1:
                return 'Fait.\n```action\n{"do":"write_file","path":"x.py","content":"1","message":"feat: x"}\n```'
            return 'Je conclus.\n```action\n{"do":"task_status","id":"t1","status":"à vérifier","note":"x.py écrit"}\n```'
        with mock.patch.object(engine, "call_ai", fake):
            engine.run_task("u", "p1", "t1")
        self.assertTrue("Pull automatique" in vus[0] and "merge_request" in vus[0])
        self.assertEqual(BR["agent/bob"]["shared.py"], "x = 1")                                    # le pull a eu lieu avant le travail
        t, m = proj()["tasks"][0], proj()["mrs"][0]
        self.assertEqual((t["status"], m["status"], m["task"]), ("à vérifier", "ouverte", "t1"))   # la MR est soumise à la fin de la tâche
        self.assertEqual([s[0] for s in self.spawned], ["review_mr", "review_task"])

    # -- conflits
    def test_conflit_decision_de_l_utilisateur(self):
        self.conflict_setup()
        st, msg = engine.submit_mr("u", "p1", "a2", "Login", "", "t1")
        p = proj()
        c, d = p["conflicts"][0], p["decisions"][0]
        self.assertTrue(st == "conflict" and "app.py" in msg)
        self.assertEqual((c["files"], c["status"], c["origin"], d["conflict"], d["options"]), (["app.py"], "ouvert", "mr", c["id"], engine.CONFLICT_OPTS))
        self.assertEqual(p["mrs"], [])                                                             # pas de MR tant que le conflit n'est pas résolu
        with mock.patch.object(engine, "call_ai", self.resolver("Bob")):
            engine.decide("u", "p1", d["id"], "answer", answer=d["options"][0])                    # l'auteur de la branche résout
        c = proj()["conflicts"][0]
        self.assertEqual((c["status"], c["resolved_by"], BR["agent/bob"]["app.py"]), ("résolu", "Bob", "version Bob + release"))
        self.assertEqual(len(COMMITS[BRANCHES["agent/bob"]]["parents"]), 2)                         # vrai commit de fusion
        self.assertIn("after_conflict", [s[0] for s in self.spawned])
        engine.after_conflict("u", "p1", c["id"])                                                  # la soumission reprend
        self.assertEqual(proj()["mrs"][0]["status"], "ouverte")

    def test_conflit_agent_designe_par_la_regle_du_projet(self):
        self.set(conflict_policy="agent:a3")
        self.conflict_setup()
        engine.submit_mr("u", "p1", "a2", "Login", "", "t1")
        self.assertEqual(proj().get("decisions", []), [])                                          # pas de question : la règle désigne Carol
        run = [s for s in self.spawned if s[0] == "resolve_conflict"][0]
        self.assertEqual(run[1][3], "a3")
        appels = []

        def carol(s, system, msgs):
            appels.append(msgs[-1]["content"])
            if len(appels) == 1:                                                                    # 1re réponse : incomplète
                cid = re.search(r"\(id (\w+)\)", msgs[-1]["content"]).group(1)
                return '```action\n{"do":"resolve_merge","conflict":"%s","files":[]}\n```' % cid
            return self.resolver("Carol")(s, system, msgs[:-1] + [{"role": "user", "content": appels[0]}])
        with mock.patch.object(engine, "call_ai", carol):
            engine.resolve_conflict("u", "p1", run[1][2], "a3")
        c = proj()["conflicts"][0]
        self.assertEqual((c["status"], c["resolved_by"], c["tries"], len(appels)), ("résolu", "Carol", 1, 2))   # refus renvoyé à l'agent, qui se corrige dans le même échange

    def test_conflit_non_resolu_remonte_a_l_utilisateur(self):
        self.set(conflict_policy="agent:a3")
        self.conflict_setup()
        engine.submit_mr("u", "p1", "a2", "Login", "", "t1")
        cid = proj()["conflicts"][0]["id"]
        with mock.patch.object(engine, "call_ai", lambda *a: "Je ne sais pas."):
            engine.resolve_conflict("u", "p1", cid, "a3")
        p = proj()
        self.assertEqual((p["conflicts"][0]["status"], p["decisions"][0]["conflict"]), ("escalade", cid))   # deux échecs : l'utilisateur tranche

    def test_validations_de_resolve_merge(self):
        self.conflict_setup()
        engine.submit_mr("u", "p1", "a2", "Login", "", "t1")
        cid = proj()["conflicts"][0]["id"]
        st = store.load("u"); st["projects"][0]["conflicts"][0]["resolver"] = "a2"; store.wj(store.state_path("u"), st)
        do = lambda aid, files: engine.do_act("u", "p1", aid, {"do": "resolve_merge", "conflict": cid, "files": files}, 0)[1]
        self.assertIn("ne t’est confié", do("a1", [{"path": "app.py", "content": "x"}]))             # seul le résolveur désigné
        self.assertIn("incomplète", do("a2", [{"path": "autre.py", "content": "x"}]))
        self.assertIn("marqueurs", do("a2", [{"path": "app.py", "content": "<<<<<<< a\nx\n>>>>>>> b"}]))
        self.assertEqual(proj()["conflicts"][0]["status"], "ouvert")

    def test_conflit_au_moment_de_la_fusion_puis_principal_resout(self):
        self.start()
        self.on_release("app.py", "v0")
        self.write(1, "app.py", "version Bob")
        engine.submit_mr("u", "p1", "a2", "Login", "", "t1")                                        # MR ouverte sans conflit
        mid = proj()["mrs"][0]["id"]
        self.on_release("app.py", "version release")                                               # la branche de travail bouge ensuite
        engine.apply_mr_review("u", "p1", mid, "Alice", "approved", "ok")
        p = proj()
        c, d = p["conflicts"][0], p["decisions"][0]
        self.assertEqual((p["mrs"][0]["status"], c["origin"], c["mr"]), ("conflit", "mr", mid))
        with mock.patch.object(engine, "call_ai", self.resolver("Alice")):
            engine.decide("u", "p1", d["id"], "answer", answer=d["options"][1])                    # l'agent principal résout
        self.assertEqual(proj()["conflicts"][0]["resolved_by"], "Alice")
        engine.after_conflict("u", "p1", c["id"])                                                  # la MR est alors fusionnée
        self.assertEqual(proj()["mrs"][0]["status"], "fusionnée")
        self.assertEqual(BR["release/v1.0.0"]["app.py"], "version Bob + release")

    def test_conflit_en_pause_puis_reessayer(self):
        self.start()
        self.on_release("app.py", "v0")
        self.write(1, "app.py", "version Bob")
        engine.submit_mr("u", "p1", "a2", "Login")
        mid = proj()["mrs"][0]["id"]
        self.on_release("app.py", "version release")
        engine.apply_mr_review("u", "p1", mid, "Alice", "approved", "ok")
        d = proj()["decisions"][0]
        engine.decide("u", "p1", d["id"], "answer", answer=d["options"][2])                        # « je m'en occupe »
        self.assertEqual(proj()["conflicts"][0]["status"], "pause")
        github.Repo(proj()).merge_with_resolution("agent/bob", "release/v1.0.0", {"app.py": "résolu à la main"}, "fix")   # résolu sur GitHub
        engine.mr_retry("u", "p1", mid)
        self.assertEqual((proj()["mrs"][0]["status"], proj()["conflicts"][0]["status"]), ("fusionnée", "résolu"))

    def test_conflit_au_demarrage_d_une_tache(self):
        self.conflict_setup()
        with mock.patch.object(engine, "call_ai", lambda *a: self.fail("la tâche ne démarre pas tant que le conflit n'est pas résolu")):
            engine.run_task("u", "p1", "t1")
        p = proj()
        self.assertEqual((p["tasks"][0]["status"], p["tasks"][0]["running"], p["conflicts"][0]["origin"], p["conflicts"][0]["task"]), ("en attente", False, "pull", "t1"))
        self.assertEqual(len(p["decisions"]), 1)
        with mock.patch.object(engine, "call_ai", lambda *a: self.fail("pas d'appel IA")):
            engine.run_task("u", "p1", "t1")                                                       # relancée à la main : toujours refusée
        self.assertIn("aucun état local", self.logs())

    def test_fusion_avec_resolution_conserve_les_autres_changements(self):
        self.start()
        for path, content in (("a.txt", "a0"), ("d.txt", "d0")):
            self.on_release(path, content)
        self.write(1, "a.txt", "a Bob")
        self.write(1, "b.txt", "b Bob")
        self.on_release("a.txt", "a release")
        self.on_release("c.txt", "c release")
        rp = github.Repo(proj())
        self.assertEqual([i["path"] for i in rp.conflict_info("agent/bob", "release/v1.0.0")], ["a.txt"])   # seul a.txt est un vrai conflit
        rp.merge_with_resolution("agent/bob", "release/v1.0.0", {"a.txt": "a résolu"}, "merge")
        f = BR["agent/bob"]
        self.assertEqual((f["a.txt"], f["b.txt"], f["c.txt"], f["d.txt"]), ("a résolu", "b Bob", "c release", "d0"))

    # -- autonomie : tâches persistantes, lancement automatique, reprise, coordination
    def set_task(self, tid, **kw):
        st = store.load("u")
        next(x for x in st["projects"][0]["tasks"] if x["id"] == tid).update(kw)
        store.wj(store.state_path("u"), st)

    def launched(self):
        return [s[1][2] for s in self.spawned if s[0] == "run_task"]

    def notes(self):
        return [s[1][4] for s in self.spawned if s[0] == "run_task"]

    def test_l_agent_n_abandonne_pas_apres_une_erreur(self):
        calls = []

        def fake(s, system, msgs):
            calls.append(msgs[-1]["content"])
            if len(calls) == 1:
                return 'Je lis.\n```action\n{"do":"read_file","path":"absent.py"}\n```'
            if len(calls) == 2:
                return "Je ne trouve pas le fichier, je m'arrête là."                                   # l'agent renonce après l'erreur
            return ('Je crée le fichier.\n```action\n{"do":"write_file","path":"x.py","content":"1","message":"feat: x"}\n```\n'
                    '```action\n{"do":"task_status","id":"t1","status":"à vérifier","note":"x.py créé"}\n```')
        with mock.patch.object(engine, "call_ai", fake):
            engine.run_task("u", "p1", "t1")
        self.assertEqual(len(calls), 3)
        self.assertIn("Fichier introuvable", calls[1])                                                 # l'erreur est renvoyée à l'agent
        self.assertTrue(calls[2].startswith("[Application] Tu n’as pas déclaré la tâche terminée"))   # puis il est relancé sans intervention
        t = proj()["tasks"][0]
        self.assertEqual((t["status"], t["result"], BR["agent/bob"]["x.py"]), ("à vérifier", "x.py créé", "1"))

    def test_etapes_epuisees_le_travail_continue(self):
        calls = []

        def fake(s, system, msgs):
            calls.append(msgs[-1]["content"])
            if len(calls) <= engine.MAX_ROUND_STEPS:
                return '```action\n{"do":"read_file","path":"README.md"}\n```'
            return '```action\n{"do":"task_status","id":"t1","status":"à vérifier","note":"relu"}\n```'
        with mock.patch.object(engine, "call_ai", fake):
            engine.run_task("u", "p1", "t1")
        self.assertIn("Poursuis ta tâche", calls[engine.MAX_ROUND_STEPS])                              # le retour non traité n'est pas perdu
        self.assertEqual(proj()["tasks"][0]["status"], "à vérifier")

    def test_deux_tours_sans_action_valent_rendu(self):
        calls = []
        with mock.patch.object(engine, "call_ai", lambda s, sy, m: calls.append(1) or "Voici le livrable."):
            engine.run_task("u", "p1", "t1")
        self.assertEqual((len(calls), proj()["tasks"][0]["status"]), (2, "à vérifier"))                # une relance, puis on considère le travail rendu

    def test_travail_sans_fin_reprend_automatiquement(self):
        with mock.patch.object(engine, "call_ai", lambda *a: '```action\n{"do":"write_file","path":"x.py","content":"1"}\n```'):
            engine.run_task("u", "p1", "t1")                                                           # l'agent agit sans jamais conclure
        t = proj()["tasks"][0]
        self.assertEqual((t["status"], t.get("resume"), "fail" in t, t["running"]), ("à faire", True, False, False))
        engine.tick("u", "p1")
        self.assertIn("reprends là où tu t’es arrêté", self.notes()[0])                             # le pilote automatique la relance

    def test_pilote_automatique(self):
        st = store.load("u")
        pr = st["projects"][0]
        pr["agents"][0]["mode"] = "manual"                                                             # Alice : chat manuel, jamais lancée seule
        pr["tasks"] = [
            {"id": "t1", "parent": "", "title": "Login", "who": "a2", "status": "à faire", "modules": [], "by": ""},
            {"id": "t3", "parent": "", "title": "Suite", "who": "a2", "status": "à faire", "modules": [], "by": "", "deps": ["t1"]},
            {"id": "t4", "parent": "", "title": "Tests", "who": "a3", "status": "à faire", "modules": [], "by": ""},
            {"id": "t5", "parent": "", "title": "Cadrage", "who": "a1", "status": "à faire", "modules": [], "by": ""},
            {"id": "t6", "parent": "", "title": "Doc", "who": "a2", "status": "à faire", "modules": [], "by": ""},
            {"id": "t7", "parent": "", "title": "Parent", "who": "a3", "status": "à faire", "modules": [], "by": ""},
            {"id": "t8", "parent": "t7", "title": "Enfant", "who": "a3", "status": "terminée", "modules": [], "by": ""}]
        store.wj(store.state_path("u"), st)
        engine.tick("u", "p1")
        self.assertEqual(self.launched(), ["t1", "t4"])           # une tâche par agent ; ni dépendance non satisfaite, ni agent en chat manuel, ni tâche parente
        self.assertEqual([x.get("auto_n") for x in proj()["tasks"][:3]], [1, None, 1])

    def test_pilote_automatique_garde_fous(self):
        def lances(**projet):
            self.spawned.clear()
            self.set(**projet)
            engine.tick("u", "p1")
            return [s[1][2] for s in self.spawned if s[0] == "run_task"]
        self.set_task("t1", status="à faire")
        self.assertEqual(lances(), ["t1"])
        self.assertEqual(lances(autopilot="off"), [])                                                  # désactivé par l'utilisateur
        self.assertEqual(lances(autopilot="on", budget="0.01", usage={"cost": 0.5}), [])               # plafond de budget atteint
        self.set(budget="", usage={})
        self.set_task("t1", fail={"kind": "other", "msg": "x", "ts": 1}, sup_ts=time.time())           # en échec : pas relancée aveuglément
        self.assertEqual(lances(), [])
        self.set_task("t1", fail=None, auto_n=engine.MAX_AUTO)
        self.assertEqual(lances(), [])
        d = proj()["decisions"]
        self.assertTrue(len(d) == 1 and d[0]["escalation"])                                            # trop de relances automatiques : l'utilisateur décide
        lances()
        self.assertEqual(len(proj()["decisions"]), 1)                                                  # une seule question

    def test_execution_fantome_reinitialisee(self):
        self.set_task("t1", running=True, touched=time.time() - 5000)
        engine.tick("u", "p1")
        t = proj()["tasks"][0]
        self.assertFalse(t["running"])
        self.assertEqual(t["fail"]["kind"], "internal")
        self.assertTrue(proj()["decisions"][0]["escalation"])                                          # et l'utilisateur est prévenu

    def test_erreur_inattendue_ne_bloque_pas_la_tache(self):
        with mock.patch.object(engine, "pull", side_effect=RuntimeError("boom")):
            engine.run_task("u", "p1", "t1")
        t = proj()["tasks"][0]
        self.assertEqual((t["running"], t["status"], t["fail"]["kind"]), (False, "à faire", "internal"))
        self.assertIn("Erreur interne", self.logs())

    def test_erreur_inconnue_reessayee_puis_remontee(self):
        def bizarre(*a):
            raise Err(502, "Erreur du service IA (400) : requête invalide")
        for n in range(engine.MAX_OTHER):
            engine.TIMERS.clear()
            with mock.patch.object(engine, "call_ai", bizarre), mock.patch.object(engine.threading, "Timer") as T:
                engine.run_task("u", "p1", "t1")
            t = proj()["tasks"][0]
            self.assertEqual((t["retries"], "fail" in t, T.call_args[0][0]), (n + 1, False, engine.backoff(n)))
            self.set_task("t1", retry_at=None)
        with mock.patch.object(engine, "call_ai", bizarre):
            engine.run_task("u", "p1", "t1")
        self.assertEqual(proj()["tasks"][0]["fail"]["kind"], "other")                                  # puis l'agent principal est sollicité

    def test_contexte_trop_long_compacte_l_historique(self):
        st = store.load("u")
        st["projects"][0]["agents"][1]["history"] = [{"role": "user" if i % 2 == 0 else "assistant", "content": "x" * 5000} for i in range(20)]
        store.wj(store.state_path("u"), st)
        appels = []

        def fake(s, system, msgs):
            appels.append(len(msgs))
            if len(appels) == 1:
                raise Err(502, "Erreur du service IA (400) : prompt is too long: 250000 tokens > 200000 maximum")
            return "ok"
        with mock.patch.object(engine, "call_ai", fake):
            engine.ask("u", "p1", "a2", "salut", "Vous")
        h = proj()["agents"][1]["history"]
        self.assertTrue(appels[0] > 20 and appels[1] <= 5)                                             # 2e appel avec un historique réduit
        self.assertTrue(len(h) <= 6 and all(len(m["content"]) < 1700 for m in h))
        self.assertIn("Contexte trop long", self.logs())

    def test_historique_allege(self):
        with mock.patch.object(engine, "call_ai", lambda *a: "y" * 20000):
            engine.ask("u", "p1", "a2", "salut", "Vous")
        self.assertLess(len(proj()["agents"][1]["history"][-1]["content"]), 6100)                       # pas de gros fichiers dans l'historique

    def test_conversation_reessayee_apres_quota(self):
        def quota(*a):
            raise Err(429, "quota", 5)
        with mock.patch.object(engine, "call_ai", quota), mock.patch.object(engine.threading, "Timer") as T:
            engine.say("u", "p1", "a1", "bonjour")
        self.assertEqual(T.call_args[0][0], 5)
        self.assertIn("nouvelle tentative automatique", self.logs())
        with mock.patch.object(engine, "call_ai", lambda *a: "Re-bonjour"):
            T.call_args[0][1]()                                                                        # le minuteur se déclenche
        msgs = [m for m in proj()["log"] if m["from"] == "Vous" and m["to"] == "Alice"]
        self.assertEqual([m["text"] for m in msgs], ["bonjour"])                                       # le message n'est pas journalisé deux fois
        self.assertTrue(any(m["from"] == "Alice" and m["text"] == "Re-bonjour" for m in proj()["log"]))

    def test_les_agents_peuvent_se_contacter_par_defaut(self):
        self.set_task("t3", who="a3")
        st = store.load("u"); st["projects"][0]["tasks"].append({"id": "t4", "parent": "", "title": "Tests e2e", "who": "a3", "status": "en cours", "modules": [], "by": ""}); store.wj(store.state_path("u"), st)
        with mock.patch.object(engine, "call_ai", lambda *a: "Reçu."):
            note, back = engine.do_act("u", "p1", "a3", {"do": "message", "to": "Bob", "text": "quelle interface ?"}, 0)   # Carol : aucune restriction
        self.assertEqual(back, "[Réponse de Bob] Reçu.")
        for talk, attendu in ((["none"], "ne peut pas écrire"), (["a1"], "ne peut pas écrire")):
            st = store.load("u"); st["projects"][0]["agents"][2]["talk"] = talk; store.wj(store.state_path("u"), st)
            self.assertIn(attendu, engine.do_act("u", "p1", "a3", {"do": "message", "to": "Bob", "text": "x"}, 0)[1])
        bob = proj()["agents"][1]
        prompt = engine.sys_prompt(proj(), bob)
        self.assertTrue("Travail des autres agents" in prompt and "Carol : « Tests e2e »" in prompt)    # il sait qui fait quoi
        self.assertNotIn("Carol : « Login »", prompt)
        self.assertIn("Agents joignables : tous", engine.ctx_text(proj(), proj()["agents"][0]))      # le principal
        self.assertIn("Agents joignables : Alice", engine.ctx_text(proj(), bob))                          # restriction explicite

    def test_message_de_tache_dependances_et_coordination(self):
        self.set_task("t1", status="terminée", result="API login prête : POST /login", who="a2")
        st = store.load("u"); st["projects"][0]["tasks"].append({"id": "t4", "parent": "", "title": "Tests e2e", "who": "a3", "status": "en cours", "modules": [], "by": ""}); store.wj(store.state_path("u"), st)
        vus = []
        with mock.patch.object(engine, "call_ai", lambda s, sy, m: vus.append((sy, m[-1]["content"])) or "ok"):
            engine.run_task("u", "p1", "t3")
        sy, msg = vus[0]
        self.assertTrue("API login prête : POST /login" in msg and "Tâches dont tu dépends" in msg and "Coordination" in msg)   # compte rendu de la dépendance transmis
        self.assertIn("Tests e2e", sy)

    def test_creation_de_tache_declenche_le_pilote(self):
        self.set(autonomy="auto")
        engine.do_act("u", "p1", "a1", {"do": "task", "title": "Nouvelle", "assignee": "Carol"}, 0)
        self.assertIn("tick", [s[0] for s in self.spawned])                                            # lancée sans attendre le prochain passage

    # -- déblocage : conflits obsolètes, actions de l'utilisateur, réinitialisation d'un agent, diagnostic
    def stuck_conflict(self):
        self.conflict_setup()
        engine.submit_mr("u", "p1", "a2", "Login", "", "t1")                                       # conflit réel + question à l'utilisateur
        return proj()["conflicts"][0]

    def fix_outside(self):
        github.Repo(proj()).merge_with_resolution("agent/bob", "release/v1.0.0", {"app.py": "résolu à la main"}, "fix")

    def test_conflit_obsolete_leve_automatiquement(self):
        c = self.stuck_conflict()
        self.assertTrue(engine.open_conflict_for(proj(), "a2"))
        self.assertEqual(engine.reconcile_conflicts("u", "p1", force=True), [])                    # toujours un vrai conflit : on n'y touche pas
        self.fix_outside()                                                                         # résolu à la main sur GitHub
        self.assertEqual(engine.reconcile_conflicts("u", "p1", force=True), [c["id"]])
        p = proj()
        self.assertEqual((p["conflicts"][0]["status"], p["decisions"][0]["status"]), ("résolu", "répondue"))   # conflit ET question closes
        self.assertFalse(engine.open_conflict_for(p, "a2"))
        self.assertEqual(p["mrs"][0]["status"], "ouverte")                                         # la merge request reprend toute seule

    def test_tache_debloquee_quand_le_conflit_est_leve(self):
        self.stuck_conflict()
        self.set_task_status("t1", "à faire")
        self.fix_outside()
        with mock.patch.object(engine, "call_ai", lambda *a: "Livrable."):
            engine.run_task("u", "p1", "t1")                                                       # plus besoin d'attendre ni de relancer à la main
        self.assertEqual((proj()["conflicts"][0]["status"], proj()["tasks"][0]["status"]), ("résolu", "à vérifier"))

    def test_message_de_blocage_explicite_sans_doublon(self):
        self.stuck_conflict()
        st, msg = engine.submit_mr("u", "p1", "a2", "Login")
        self.assertEqual(st, "skip")
        for attendu in ("Conflit de fusion n°", "app.py", "onglet Décisions", "aucun état local"):
            self.assertIn(attendu, msg)
        self.assertEqual(engine.pull("u", "p1", "a2")[0], "conflict")
        self.assertEqual(len(proj()["conflicts"]), 1)                                              # pas de second enregistrement

    def test_utilisateur_abandonne_un_conflit(self):
        c = self.stuck_conflict()
        self.set_task_status("t1", "en attente")
        engine.conflict_action("u", "p1", c["id"], "abandon")
        p = proj()
        self.assertEqual((p["conflicts"][0]["status"], p["decisions"][0]["status"], p["tasks"][0]["status"]), ("abandonné", "répondue", "à faire"))
        self.assertFalse(engine.open_conflict_for(p, "a2"))                                        # l'agent n'est plus bloqué

    def test_utilisateur_declare_un_conflit_resolu(self):
        c = self.stuck_conflict()
        engine.conflict_action("u", "p1", c["id"], "resolved")
        self.assertEqual(proj()["conflicts"][0]["status"], "résolu")
        self.assertEqual(proj()["conflicts"][1]["status"], "ouvert")                               # s'il persiste vraiment, il est signalé de nouveau

    def test_utilisateur_revérifie_un_conflit(self):
        c = self.stuck_conflict()
        engine.conflict_action("u", "p1", c["id"], "check")
        self.assertIn("toujours présent", self.logs())
        self.assertEqual(proj()["conflicts"][0]["status"], "ouvert")

    def test_utilisateur_relance_la_resolution(self):
        self.set(conflict_policy="author")
        self.conflict_setup()
        engine.submit_mr("u", "p1", "a2", "Login", "", "t1")
        c = proj()["conflicts"][0]
        with mock.patch.object(engine, "call_ai", self.resolver("Bob")):
            engine.conflict_action("u", "p1", c["id"], "retry")
        self.assertEqual((proj()["conflicts"][0]["status"], BR["agent/bob"]["app.py"]), ("résolu", "version Bob + release"))

    def test_reinitialiser_un_agent(self):
        self.stuck_conflict()
        st = store.load("u"); pr = st["projects"][0]
        pr["agents"][1].update(history=[{"role": "user", "content": "x"}, {"role": "assistant", "content": "y"}], notes="n", work=2, state="suspendu")
        pr["tasks"][0].update(running=True, status="en cours", retry_at=1, retries=3)
        pr["pending"] = [{"id": "px", "agent": "a2", "name": "Bob", "service": "S", "full": "f", "short": "s", "new": True, "d": ""}]
        pr["mrs"] = [{"id": "m9", "n": 9, "from": "agent/bob", "to": "release/v1.0.0", "by": "Bob", "by_id": "a2", "status": "ouverte", "task": "t1"}]
        store.wj(store.state_path("u"), st)
        ev = threading.Event()
        engine.WAIT["px"] = {"u": "u", "ev": ev, "text": None}
        engine.agent_reset("u", "p1", "a2", history=True, notes=True, branch=True, onboard_after=True)
        p = proj(); bob = p["agents"][1]; t = p["tasks"][0]
        self.assertEqual((bob["history"], bob["notes"], bob["work"], bob["state"]), ([], "", 0, "actif"))
        self.assertEqual((t["status"], t["running"], "retry_at" in t, p["pending"], ev.is_set()), ("à faire", False, False, [], True))   # attente manuelle annulée
        self.assertEqual(([c["status"] for c in p["conflicts"]], p["decisions"][0]["status"], p["mrs"][0]["status"]), (["abandonné"], "répondue", "annulée"))
        self.assertEqual(set(BR["agent/bob"]) - {".agents/Bob.md"}, set(BR["release/v1.0.0"]))     # branche remise sur la branche de travail + contexte rejoué
        self.assertEqual(BR["agent/bob"]["app.py"], "version release")                            # les commits de l'agent sont écartés
        self.assertIn("réinitialisé", self.logs())

    def test_reinitialiser_sans_toucher_a_la_branche(self):
        self.start()
        self.write(1, "api.py", "print(1)")
        st = store.load("u"); st["projects"][0]["agents"][1]["history"] = [{"role": "user", "content": "x"}]; store.wj(store.state_path("u"), st)
        engine.agent_reset("u", "p1", "a2", history=True, notes=False, branch=False, onboard_after=False)
        self.assertEqual(proj()["agents"][1]["history"], [])
        self.assertEqual(BR["agent/bob"]["api.py"], "print(1)")                                    # le travail versionné est conservé

    def test_diagnostic_factuel(self):
        self.stuck_conflict()
        texts = " ¦ ".join(i["text"] for i in engine.diagnose(proj()))
        for attendu in ("Conflit de fusion n°", "« Suite » attend : Login", "décision(s) vous attendent"):
            self.assertIn(attendu, texts)
        self.assertTrue(any(i.get("conflict") for i in engine.diagnose(proj())))
        _, back = engine.do_act("u", "p1", "a2", {"do": "get_blockers"}, 0)                      # les agents voient les mêmes faits
        self.assertTrue("Blocages actuels" in back and "Conflit de fusion" in back)

    def test_diagnostic_tolere_un_etat_incomplet(self):
        pr = {"agents": [{"id": "a", "name": "Bob"}], "tasks": [{"id": "t", "title": "X", "who": "a", "status": "à faire", "fail": {}}], "mrs": [{"id": "m", "status": "ouverte"}],
              "conflicts": [{"id": "c", "agent": "a", "status": "pause"}]}
        texts = " ¦ ".join(i["text"] for i in engine.diagnose(pr))
        self.assertTrue("Conflit de fusion n°?" in texts and "Merge request #?" in texts)               # aucun plantage, même sans numéro ni détails

    def test_consigne_contre_les_causes_inventees(self):
        regles = "\n".join(engine.RULES)
        self.assertTrue("MERGE_HEAD" in regles and "n’invente aucune cause" in regles and "get_blockers" in regles)
        self.assertIn("get_blockers", engine.sys_prompt(proj(), proj()["agents"][1]))

    def test_classer_une_question_sans_objet(self):
        self.set_task("t1", status="en cours")
        engine.do_act("u", "p1", "a2", {"do": "ask_user", "question": "Peux-tu nettoyer mon environnement ?", "options": ["Oui", "Non"], "task": "t1"}, 0)
        d = proj()["decisions"][0]
        self.assertEqual(proj()["tasks"][0]["status"], "en attente")
        engine.decide("u", "p1", d["id"], "dismiss", note="sans objet")
        p = proj()
        self.assertEqual((p["decisions"][0]["status"], p["tasks"][0]["status"], "blocked" in p["tasks"][0]), ("ignorée", "à faire", False))

    # -- release finale
    def test_publier_la_release(self):
        engine.release("u", "p1", "v1.0.0", "notes")
        self.assertIn("Aucune release en cours", self.logs())                                      # rien à publier sans cycle
        self.start()
        self.write(1, "api.py", "print(1)")
        engine.submit_mr("u", "p1", "a2", "Login")
        mid = proj()["mrs"][0]["id"]
        engine.release("u", "p1", "v1.0.0", "notes")
        self.assertIn("encore ouverte", self.logs())                                               # une MR ouverte bloque la publication
        self.assertNotIn("api.py", BR["main"])
        engine.apply_mr_review("u", "p1", mid, "Alice", "approved", "ok")
        engine.release("u", "p1", "v1.0.0", "notes")
        p = proj()
        self.assertEqual(BR["main"]["api.py"], "print(1)")                                         # la release finale arrive sur la branche principale
        self.assertEqual([r["tag_name"] for r in REL], ["v1.0.0"])
        self.assertTrue("cycle" not in p and p["releases"][0]["v"] == "v1.0.0" and not p["releasing"])
        self.assertEqual(p["mrs"][-1]["status"], "fusionnée")

    # -- « blockers fantômes » : MR closes sur GitHub mais encore ouvertes dans l'application
    def open_mr(self):
        self.start()
        self.write(1, "api.py", "print(1)")
        engine.submit_mr("u", "p1", "a2", "Login", "corps", "t1")
        return proj()["mrs"][0]

    def blockers(self):
        return engine.blockers_text(proj())

    def test_mr_fusionnee_sur_github_retiree_des_blocages(self):
        m = self.open_mr()
        self.set_task_status("t1", "terminée")
        self.assertIn("Merge request #%s" % m["n"], self.blockers())
        self.assertEqual(engine.deps_unmet(proj(), proj()["tasks"][1]), ["Login"])                 # t1 terminée, mais sa MR est encore « ouverte » dans l'application
        PRS[m["n"]].update(open=False, merged=True)                                                 # fusionnée à la main sur GitHub
        self.assertEqual(engine.sync_mrs("u", "p1", force=True), [(m["n"], "fusionnée")])
        p = proj()
        self.assertEqual(p["mrs"][0]["status"], "fusionnée")
        self.assertNotIn("Merge request #", self.blockers())
        self.assertEqual(engine.deps_unmet(p, p["tasks"][1]), [])                                  # la tâche dépendante n'attend plus
        self.assertIn("débloquées", self.logs())

    def test_mr_fermee_sans_fusion_est_annulee(self):
        m = self.open_mr()
        PRS[m["n"]]["open"] = False                                                                # abandonnée sur GitHub
        self.assertEqual(engine.sync_mrs("u", "p1", force=True), [(m["n"], "annulée")])
        self.assertEqual(proj()["mrs"][0]["status"], "annulée")
        self.assertNotIn("Merge request #", self.blockers())

    def test_mr_toujours_ouverte_n_est_pas_touchee_et_verification_espacee(self):
        m = self.open_mr()
        self.assertEqual(engine.sync_mrs("u", "p1", force=True), [])
        self.assertEqual(proj()["mrs"][0]["status"], "ouverte")
        PRS[m["n"]].update(open=False, merged=True)
        self.assertEqual(engine.sync_mrs("u", "p1"), [])                                           # vérifiée il y a moins de MR_SYNC_EVERY s : pas d'appel GitHub
        self.assertEqual(proj()["mrs"][0]["status"], "ouverte")
        self.assertEqual(len(engine.sync_mrs("u", "p1", force=True)), 1)

    def test_mr_introuvable_ou_github_en_panne_ne_conclut_rien(self):
        m = self.open_mr()
        PRS.pop(m["n"])                                                                            # 404 : accès ou numéro
        self.assertEqual(engine.sync_mrs("u", "p1", force=True), [])
        self.assertEqual(proj()["mrs"][0]["status"], "ouverte")
        self.set(repo={"url": "", "branch": "main", "token": ""})                                 # dépôt non configuré
        self.assertEqual(engine.sync_mrs("u", "p1", force=True), [])

    def test_le_suivi_retire_les_mr_closes_meme_sans_suivi_actif(self):
        m = self.open_mr()
        self.set(supervision="off")
        PRS[m["n"]].update(open=False, merged=True)
        engine.tick("u", "p1")
        self.assertEqual(proj()["mrs"][0]["status"], "fusionnée")

    def test_get_blockers_donne_un_etat_frais(self):
        m = self.open_mr()
        PRS[m["n"]].update(open=False, merged=True)
        r = engine.do_act("u", "p1", "a2", {"do": "get_blockers"}, 0)
        self.assertNotIn("Merge request #", r[1])                                                  # plus de blocage fantôme dans la réponse de l'outil
        self.assertEqual(proj()["mrs"][0]["status"], "fusionnée")

    def test_mr_introuvable_avertit_l_utilisateur_sans_rien_conclure(self):
        m = self.open_mr()
        del PRS[m["n"]]                                                                             # GitHub répond 404 : accès ou numéro
        for _ in range(engine.MISSING_WARN + 2):
            engine.sync_mrs("u", "p1", force=True)
        p = proj()
        self.assertEqual(p["mrs"][0]["status"], "ouverte")                                         # rien n'est conclu à la légère
        avert = [x for x in p["log"] if "introuvable sur GitHub" in x["text"]]
        self.assertEqual(len(avert), 1)                                                            # un seul avertissement
        self.assertIn("introuvable sur GitHub", self.blockers())                                   # et visible dans get_blockers

    def test_bouton_marquer_terminee_libere_tout(self):
        m = self.open_mr()
        self.set_task_status("t1", "terminée")
        st = store.load("u")                                                                       # MR en conflit + question de validation en attente
        pr = st["projects"][0]
        pr["mrs"][0]["status"] = "conflit"
        pr["conflicts"] = [{"id": "c1", "n": 1, "agent": "a2", "branch": "agent/bob", "target": "release/v1.0.0", "files": ["x"], "origin": "mr", "mr": m["id"], "task": "t1", "status": "ouvert", "d": "x"}]
        pr["decisions"] = [{"id": "d1", "n": 2, "kind": "question", "status": "attente", "mr_review": m["id"], "question": "?", "options": ["Oui", "Non"], "task": ""}]
        store.wj(store.state_path("u"), st)
        self.assertIn("Merge request #", self.blockers())
        engine.mr_done("u", "p1", m["id"])                                                         # GitHub n'est pas consulté : le bouton est le secours
        p = proj()
        self.assertEqual((p["mrs"][0]["status"], p["mrs"][0]["note"]), ("terminée", "Marquée terminée par l’utilisateur."))
        self.assertEqual((p["conflicts"][0]["status"], p["decisions"][0]["status"]), ("résolu", "répondue"))
        self.assertNotIn("Merge request #", self.blockers())
        self.assertEqual(engine.deps_unmet(p, p["tasks"][1]), [])
        engine.mr_done("u", "p1", m["id"])                                                         # deuxième clic : sans effet
        self.assertIn("déjà close", self.logs())
        self.assertEqual(engine.sync_mrs("u", "p1", force=True), [])                               # le mécanisme automatique ne la rouvre pas

    def test_la_release_n_est_plus_bloquee_par_une_mr_close(self):
        m = self.open_mr()
        PRS[m["n"]].update(open=False, merged=True)
        engine.release("u", "p1", "v1.0.0", "notes")
        self.assertNotIn("encore ouverte", self.logs())
        self.assertEqual(proj()["mrs"][0]["status"], "fusionnée")


class Economie(unittest.TestCase):
    """Économie de tokens : blocs de prompt mis en cache, historique abrégé, coût du cache."""
    def test_blocs_systeme_et_cache(self):
        seen = {}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                b = json.dumps({"content": [{"type": "text", "text": "ok"}], "usage": {"input_tokens": 1, "output_tokens": 1}}).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        sv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=sv.serve_forever, daemon=True).start()
        svc = {"apiKey": "k", "url": "http://127.0.0.1:%d/v1" % sv.server_port, "kind": "anthropic", "model": "m"}
        sysm = ai.System.of(["commun", "agent", "", "volatile"])
        self.assertEqual(str(sysm), "commun\n\nagent\n\nvolatile")                                   # reste une chaîne ordinaire
        ai.call_ai(svc, sysm, [{"role": "user", "content": "x"}], max_tokens=300)
        sb = seen["body"]["system"]
        self.assertEqual([b["text"] for b in sb], ["commun", "agent", "volatile"])
        self.assertEqual([("cache_control" in b) for b in sb], [True, True, False])              # le dernier bloc (changeant) n'est pas mis en cache
        self.assertEqual(seen["body"]["max_tokens"], 300)
        ai.call_ai(svc, "texte simple", [{"role": "user", "content": "x"}])
        self.assertEqual((seen["body"]["system"], seen["body"]["max_tokens"]), ("texte simple", 8192))
        sv.shutdown()

    def test_prompt_en_trois_blocs(self):
        st = make_state()
        p = st["projects"][0]
        sp = engine.sys_prompt(p, p["agents"][1])
        self.assertEqual(len(sp.blocks), 3)
        self.assertIn("Actions (un objet JSON", sp.blocks[0])                                    # ACTIONS fait partie du bloc commun
        self.assertIn("# Tes droits", sp.blocks[1])
        self.assertIn("# Tâches", sp.blocks[2])
        self.assertNotIn("# Tâches", sp.blocks[0] + sp.blocks[1])
        sp2 = engine.sys_prompt(p, p["agents"][0])
        self.assertEqual(sp.blocks[0], sp2.blocks[0])                                            # bloc commun identique d'un agent à l'autre

    def test_historique_abrege(self):
        big = "[Application] Résultats de tes actions :\n\n" + "x" * 5000
        h = [{"role": "user", "content": big}, {"role": "assistant", "content": "a"}, {"role": "user", "content": big}, {"role": "assistant", "content": "b"}]
        r = engine.shrink_history(h, budget=6000)                                                 # budget serré : seul le dernier retour tient
        self.assertTrue(len(r[0]["content"]) < 600 and "abrégé" in r[0]["content"])
        self.assertEqual(r[2]["content"], big)                                                   # les 2 derniers messages restent intacts
        self.assertEqual(h[0]["content"], big)                                                   # l'original n'est pas modifié

    def test_cout_avec_cache(self):
        reset()
        st = make_state()
        store.wj(store.state_path("u"), st)
        engine.record_usage("u", "p1", "a2", {"pin": "10", "pout": "0", "model": "m"}, {"in": 1000, "out": 0, "cache_read": 800, "cache_write": 100})
        u = proj()["usage"]
        self.assertEqual((u["in"], u["cached"]), (1000, 800))
        self.assertAlmostEqual(u["cost"], (100 + 800 * 0.1 + 100 * 1.25) * 10 / 1e6, places=9)


class Regles(unittest.TestCase):
    """Règles du projet : communication aux agents, workflows (déclencheurs, étapes, échecs), minuteries, cohérence."""
    def setUp(self):
        reset()
        st = make_state()
        pr = st["projects"][0]
        pr["agents"].append({"id": "a3", "name": "Carol", "service": "s1", "role": "r3", "branch": "agent/carol", "canBug": False, "talk": [], "history": [], "notes": ""})
        pr["tasks"] = [{"id": "t1", "parent": "", "title": "Login", "desc": "", "who": "a2", "status": "en cours", "modules": [], "by": ""}]
        store.wj(store.state_path("u"), st)
        self.spawned = []
        self.sp = mock.patch.object(engine, "spawn", lambda fn, *a, **k: self.spawned.append((fn.__name__, a, k)))
        self.sp.start()
        engine.TIMERS.clear()
        self.n = 0

    def tearDown(self):
        self.sp.stop()

    # -- aides
    def set(self, **kw):
        st = store.load("u"); st["projects"][0].update(kw); store.wj(store.state_path("u"), st)

    def set_agent(self, idx, **kw):
        st = store.load("u"); st["projects"][0]["agents"][idx].update(kw); store.wj(store.state_path("u"), st)

    def step(self, who="principal", text="Fais-le", kind="ask", on_ko="stop", **kw):
        self.n += 1
        return dict({"id": "s%d" % self.n, "kind": kind, "who": who, "text": text, "on_ko": on_ko}, **kw)

    def add_wf(self, name="Validation", steps=None, **kw):
        st = store.load("u"); pr = st["projects"][0]
        w = {"id": "w%d" % (len(pr.get("workflows", [])) + 1), "name": name, "desc": "", "enabled": True, "allow_agent": True, "schedule": {"mode": "off"}, "steps": steps or []}
        w.update(kw)
        pr.setdefault("workflows", []).append(w)
        store.wj(store.state_path("u"), st)
        return w["id"]

    def set_wf(self, wfid, **kw):
        st = store.load("u"); next(w for w in st["projects"][0]["workflows"] if w["id"] == wfid).update(kw); store.wj(store.state_path("u"), st)

    def logs(self):
        return " ¦ ".join(m["text"] for m in proj()["log"])

    def run_wf(self, wfid, ai, **kw):
        """Démarre un workflow et le déroule avec une IA scriptée ; retourne le déroulement."""
        with mock.patch.object(engine, "call_ai", ai):
            rid = engine.workflow_start("u", "p1", wfid, "utilisateur", **kw)
            engine.wf_continue("u", "p1", rid)
        return next(r for r in proj()["wf_runs"] if r["id"] == rid)

    @staticmethod
    def verdicts(*outs):
        """IA qui conclut chaque étape avec les issues données, dans l'ordre (la dernière se répète)."""
        calls = []

        def f(s, system, msgs):
            calls.append(msgs[-1]["content"])
            o = outs[min(len(calls) - 1, len(outs) - 1)]
            return 'Étape traitée.\n```action\n{"do":"wf_step","outcome":"%s","comment":"commentaire %d"}\n```' % (o, len(calls))
        f.calls = calls
        return f

    # -- communication des modifications
    def test_modification_communiquee_aux_agents_concernes(self):
        self.set(rules="Toujours écrire des tests.")
        self.set_agent(1, rules="Réponds toujours en JSON.")
        entries = engine.rules_changed("u", "p1")
        self.assertEqual([e["scope"] for e in entries], ["global", "agent:a2"])
        for nom in ("Alice", "Bob", "Carol"):                                                      # règle globale : tous
            self.assertRegex(self.logs(), "Règles mises à jour : Les règles globales ont été modifiées")
        bob_log = [m["text"] for m in proj()["log"] if m["to"] == "Bob" and "Règles mises à jour" in m["text"]][0]
        carol_log = [m["text"] for m in proj()["log"] if m["to"] == "Carol" and "Règles mises à jour" in m["text"]][0]
        self.assertIn("Tes règles spécifiques", bob_log)
        self.assertNotIn("Tes règles spécifiques", carol_log)                                       # règle d'un agent : lui seul
        bob, carol = proj()["agents"][1], proj()["agents"][2]
        pb, pc = engine.sys_prompt(proj(), bob), engine.sys_prompt(proj(), carol)
        self.assertTrue("Règles spécifiques à toi (Bob)" in pb and "Réponds toujours en JSON." in pb and "Toujours écrire des tests." in pb)
        self.assertNotIn("Réponds toujours en JSON.", pc)
        self.assertIn("Nouveautés depuis ta dernière activité", pb)
        self.assertTrue("Tes règles spécifiques ont été modifiées" in pb and "Tes règles spécifiques" not in pc)   # nouveautés ciblées
        self.assertIn("Les règles globales ont été modifiées", pc)
        self.assertIn("Réponds toujours en JSON.", BR["agent/bob"][".agents/Bob.md"])               # fichier de contexte de l'agent
        self.assertNotIn("Réponds toujours en JSON.", BR["agent/carol"][".agents/Carol.md"])
        self.assertIn("Toujours écrire des tests.", BR["agent/carol"][".agents/Carol.md"])
        self.assertIn("rules_analysis", [s[0] for s in self.spawned])                               # contrôle de cohérence relancé
        with mock.patch.object(engine, "call_ai", lambda *a: "ok"):
            engine.ask("u", "p1", "a2", "salut", "Vous")
        self.assertNotIn("Nouveautés depuis", engine.sys_prompt(proj(), proj()["agents"][1]))      # vues : plus signalées

    def test_pas_de_communication_sans_changement(self):
        self.set(rules="R1")
        engine.rules_changed("u", "p1")
        n = len(proj()["log"])
        self.spawned.clear()
        self.assertEqual(engine.rules_changed("u", "p1"), [])
        self.assertEqual((len(proj()["log"]), self.spawned), (n, []))

    def test_workflows_communiques(self):
        engine.rules_changed("u", "p1")
        self.add_wf("Validation", [self.step()])
        entries = engine.rules_changed("u", "p1")
        self.assertEqual([e["text"] for e in entries], ["Workflow « Validation » créé."])
        prompt = engine.sys_prompt(proj(), proj()["agents"][1])
        self.assertTrue("« Validation »" in prompt and "run_workflow" in prompt and "Workflow « Validation » créé." in prompt)
        st = store.load("u"); st["projects"][0]["workflows"][0]["steps"][0]["text"] = "Autre consigne"; store.wj(store.state_path("u"), st)
        self.assertEqual([e["text"] for e in engine.rules_changed("u", "p1")], ["Workflow « Validation » modifié."])
        st = store.load("u"); st["projects"][0]["workflows"] = []; store.wj(store.state_path("u"), st)
        self.assertEqual([e["text"] for e in engine.rules_changed("u", "p1")], ["Workflow « Validation » supprimé."])
        self.add_wf("Caché", [self.step()], enabled=False)
        self.assertNotIn("Caché", engine.sys_prompt(proj(), proj()["agents"][1]))                  # un workflow désactivé n'est pas proposé

    # -- exécution des workflows
    def test_workflow_lance_par_l_utilisateur(self):
        w = self.add_wf("Validation", [self.step("principal", "Vérifie le travail"), self.step("role:r2", "Corrige si besoin")])
        ai = self.verdicts("ok")
        run = self.run_wf(w, ai, task="t1", note="urgent")
        self.assertEqual((run["status"], [r["outcome"] for r in run["results"]], run["results"][0]["comment"]), ("terminé", ["ok", "ok"], "commentaire 1"))
        self.assertTrue("« Validation » — étape 1/2" in ai.calls[0] and "Vérifie le travail" in ai.calls[0] and "Login" in ai.calls[0] and "urgent" in ai.calls[0])
        self.assertIn("Résultats des étapes précédentes", ai.calls[1])                              # l'étape 2 connaît le résultat de l'étape 1
        self.assertIn("wf_step", ai.calls[1])
        self.assertNotIn("wf_ctx", proj()["agents"][0])

    def test_echec_arret(self):
        w = self.add_wf("W", [self.step(on_ko="stop"), self.step()])
        ai = self.verdicts("ko")
        run = self.run_wf(w, ai)
        self.assertEqual((run["status"], len(ai.calls)), ("arrêté", 1))
        self.assertIn("étape 1 en échec", run["note"])

    def test_echec_continue(self):
        run = self.run_wf(self.add_wf("W", [self.step(on_ko="continue"), self.step()]), self.verdicts("ko", "ok"))
        self.assertEqual((run["status"], [r["outcome"] for r in run["results"]]), ("terminé", ["ko", "ok"]))

    def test_echec_saut_vers_une_etape(self):
        ai = self.verdicts("ko", "ok")
        run = self.run_wf(self.add_wf("W", [self.step(on_ko="goto", goto=3), self.step(text="ignorée"), self.step(text="finale")]), ai)
        self.assertEqual((run["status"], [r["i"] for r in run["results"]]), ("terminé", [1, 3]))
        self.assertFalse(any("ignorée" in c for c in ai.calls))

    def test_echec_question_a_l_utilisateur(self):
        w = self.add_wf("W", [self.step(on_ko="ask_user"), self.step(text="suite")])
        ai = self.verdicts("ko", "ok")
        run = self.run_wf(w, ai)
        d = proj()["decisions"][0]
        self.assertEqual((run["status"], run["waiting"], d["wf_run"], d["options"]), ("en cours", d["id"], run["id"], ["Continuer malgré l’échec", "Relancer cette étape", "Arrêter le workflow"]))
        engine.wf_continue("u", "p1", run["id"])                                                    # en pause : rien ne bouge tant que l'utilisateur n'a pas répondu
        self.assertEqual(len(ai.calls), 1)
        with mock.patch.object(engine, "call_ai", ai):
            engine.decide("u", "p1", d["id"], "answer", answer="Relancer cette étape")             # l'étape est rejouée (cette fois : ok), puis la suite
        run = proj()["wf_runs"][0]
        self.assertEqual((run["status"], len(ai.calls), [r["outcome"] for r in run["results"]]), ("terminé", 3, ["ko", "ok", "ok"]))

    def test_echec_reponses_continuer_ou_arreter(self):
        for reponse, statut, nb in (("Continuer malgré l’échec", "terminé", 2), ("Arrêter le workflow", "arrêté", 1)):
            st = store.load("u"); st["projects"][0].update(workflows=[], wf_runs=[], decisions=[]); store.wj(store.state_path("u"), st)
            w = self.add_wf("W" + reponse[:3], [self.step(on_ko="ask_user"), self.step(text="suite")])
            ai = self.verdicts("ko", "ok")
            run = self.run_wf(w, ai)
            with mock.patch.object(engine, "call_ai", ai):
                engine.decide("u", "p1", proj()["decisions"][-1]["id"], "answer", answer=reponse)
            self.assertEqual((proj()["wf_runs"][-1]["status"], len(ai.calls)), (statut, nb))

    def test_etape_question_a_l_utilisateur(self):
        w = self.add_wf("Contrôle", [self.step(kind="ask_user", text="Valides-tu le périmètre ?"), self.step(text="suite")])
        ai = self.verdicts("ok")
        run = self.run_wf(w, ai)
        d = proj()["decisions"][0]
        self.assertTrue("Valides-tu le périmètre ?" in d["question"] and d["options"] == ["Continuer", "Arrêter le workflow"] and len(ai.calls) == 0)
        with mock.patch.object(engine, "call_ai", ai):
            engine.decide("u", "p1", d["id"], "answer", answer="Oui, avec la réserve X")           # une réponse libre vaut « continuer »
        run = proj()["wf_runs"][0]
        self.assertEqual((run["status"], run["results"][0]["comment"], len(ai.calls)), ("terminé", "Oui, avec la réserve X", 1))

    def test_etape_sans_verdict_reclamee_puis_acceptee(self):
        calls = []

        def muet(s, system, msgs):
            calls.append(msgs[-1]["content"])
            return "Fait, rien d'autre."
        run = self.run_wf(self.add_wf("W", [self.step()]), muet)
        self.assertEqual((len(calls), run["status"], run["results"][0]["comment"]), (2, "terminé", "sans verdict explicite de l’agent"))
        self.assertIn("Conclus l’étape avec l’action wf_step", calls[1])

    def test_etape_demarrer_les_taches(self):
        self.set(autopilot="off")
        self.set_task_status = None
        st = store.load("u"); st["projects"][0]["tasks"][0]["status"] = "à faire"; store.wj(store.state_path("u"), st)
        run = self.run_wf(self.add_wf("Matin", [self.step(kind="start_tasks")]), lambda *a: self.fail("aucun appel IA pour cette étape"))
        self.assertEqual((run["status"], run["results"][0]["comment"]), ("terminé", "1 tâche(s) démarrée(s)"))
        self.assertIn("run_task", [s[0] for s in self.spawned])                                    # démarrage forcé, même avec le lancement automatique désactivé

    def test_etape_sans_agent_ou_sans_tache(self):
        run = self.run_wf(self.add_wf("W1", [self.step(who="assignee")]), self.verdicts("ok"))     # « agent assigné » sans tâche cible
        self.assertEqual((run["status"], run["results"][0]["outcome"]), ("arrêté", "ko"))
        self.assertIn("aucune tâche cible", run["results"][0]["comment"])
        run = self.run_wf(self.add_wf("W2", [self.step(who="agent:zzz")]), self.verdicts("ok"))
        self.assertIn("agent introuvable", run["results"][0]["comment"])

    def test_workflow_declenche_par_un_agent(self):
        w = self.add_wf("Validation", [self.step()])
        do = lambda aid, **x: engine.do_act("u", "p1", aid, x, 0)
        note, back = do("a2", do="run_workflow", workflow="validation", task="t1", note="fini")    # insensible à la casse
        self.assertIn("déclenché", note)
        self.assertEqual(self.spawned[-1][0], "wf_continue")
        run = proj()["wf_runs"][0]
        self.assertEqual((run["trigger"], run["requester"], run["task"], run["note"]), ("agent Bob", "a2", "t1", "fini"))
        self.assertIn("déjà en cours", do("a2", do="run_workflow", workflow="Validation", task="t1")[1])   # pas de doublon sur la même tâche
        self.assertIn("introuvable", do("a2", do="run_workflow", workflow="Inconnu")[1])
        st = store.load("u"); st["projects"][0]["workflows"][0]["allow_agent"] = False; store.wj(store.state_path("u"), st)
        self.assertIn("ne peut pas être déclenché par un agent", do("a3", do="run_workflow", workflow="Validation")[1])

    def test_limite_de_declenchements_par_heure(self):
        w = self.add_wf("W", [self.step()])
        for _ in range(prules.WF_MAX_PER_HOUR):
            engine._wf_end("u", "p1", engine.workflow_start("u", "p1", w, "utilisateur"), "terminé", "")
        with self.assertRaises(Err) as c:
            engine.workflow_start("u", "p1", w, "utilisateur")
        self.assertEqual(c.exception.code, 429)

    def test_workflow_supprime_pendant_l_execution_et_reprise(self):
        w = self.add_wf("W", [self.step(), self.step(text="suite")])

        def quota(*a):
            raise Err(429, "quota", 5)
        run = self.run_wf(w, quota)
        self.assertEqual((run["status"], run["step"]), ("échoué", 0))
        self.assertIn("étape 1", run["note"])
        with mock.patch.object(engine, "call_ai", self.verdicts("ok")):
            engine.wf_resume("u", "p1", run["id"])                                                  # « Reprendre » : repart de l'étape en échec
        self.assertEqual(proj()["wf_runs"][0]["status"], "terminé")
        st = store.load("u"); st["projects"][0]["workflows"] = []; store.wj(store.state_path("u"), st)
        rid = proj()["wf_runs"][0]["id"]
        self.assertIsNone(engine.wf_resume("u", "p1", rid))                                         # un déroulement terminé ne se reprend pas

    def test_arret_par_l_utilisateur(self):
        w = self.add_wf("W", [self.step(kind="ask_user", text="Continuer ?")])
        self.run_wf(w, self.verdicts("ok"))
        rid = proj()["wf_runs"][0]["id"]
        engine._wf_end("u", "p1", rid, "arrêté", "arrêté par l’utilisateur")
        self.assertEqual(proj()["wf_runs"][0]["status"], "arrêté")

    def test_boucle_limitee(self):
        w = self.add_wf("Boucle", [self.step(on_ko="goto", goto=1)])
        run = self.run_wf(w, self.verdicts("ko"))
        self.assertEqual(run["status"], "arrêté")
        self.assertIn("limite de %d étapes" % prules.WF_MAX_STEPS, run["note"])

    # -- minuteries
    def test_minuterie_quotidienne(self):
        w = {"enabled": True, "schedule": {"mode": "daily", "time": "08:00"}}
        lun = lambda h, m: datetime(2026, 11, 9, h, m)                                              # un lundi
        self.assertEqual(prules.due(w, {}, lun(7, 59)), (False, None))                             # pas encore
        self.assertEqual(prules.due(w, {}, lun(8, 1))[0], True)
        self.assertEqual(prules.due(w, {"last_day": "2026-11-09"}, lun(9, 0)), (False, None))     # déjà fait aujourd'hui
        self.assertEqual(prules.due(w, {}, lun(15, 0)), (False, {"last_day": "2026-11-09"}))       # serveur arrêté : trop tard, on saute
        self.assertEqual(prules.due(dict(w, schedule={"mode": "daily", "time": "08:00", "days": [1, 2]}), {}, lun(8, 1)), (False, None))   # lundi exclu
        self.assertEqual(prules.due(dict(w, enabled=False), {}, lun(8, 1)), (False, None))

    def test_minuterie_par_intervalle(self):
        w = {"enabled": True, "schedule": {"mode": "interval", "every": 30}}
        t0 = datetime(2026, 11, 9, 10, 0)
        due, st = prules.due(w, {}, t0)
        self.assertEqual(due, False)                                                                # 1re observation : le compte à rebours démarre
        self.assertEqual(prules.due(w, st, datetime(2026, 11, 9, 10, 29))[0], False)
        self.assertEqual(prules.due(w, st, datetime(2026, 11, 9, 10, 30))[0], True)

    def test_minuterie_declenche_le_workflow_une_fois_par_jour(self):
        self.add_wf("Matin", [self.step(kind="start_tasks")], schedule={"mode": "daily", "time": "08:00"})

        class Horloge:
            @staticmethod
            def now():
                return datetime(2026, 11, 9, 8, 5)
        with mock.patch.object(engine, "datetime", Horloge):
            engine.wf_timers("u", "p1")
            engine.wf_timers("u", "p1")                                                             # 2e passage du suivi : pas de doublon
        runs = proj()["wf_runs"]
        self.assertEqual((len(runs), runs[0]["trigger"]), (1, "minuterie"))
        self.assertEqual(proj()["wf_state"]["w1"]["last_day"], "2026-11-09")
        self.assertEqual([s[0] for s in self.spawned if s[0] == "wf_continue"], ["wf_continue"])

    def test_minuteries_independantes_du_suivi(self):
        self.set(supervision="off")
        self.add_wf("Matin", [self.step(kind="start_tasks")], schedule={"mode": "daily", "time": "00:00"})

        class Horloge:
            @staticmethod
            def now():
                return datetime(2026, 11, 9, 0, 30)
        with mock.patch.object(engine, "datetime", Horloge):
            engine.tick("u", "p1")
        self.assertEqual(len(proj()["wf_runs"]), 1)                                                 # le suivi est désactivé, la minuterie fonctionne

    # -- cohérence
    def test_controle_de_coherence(self):
        p = {"mainId": "", "autopilot": "on", "rules": "",
             "agents": [{"id": "a", "name": "Bob", "role": "r", "mode": "manual"}], "roles": [{"id": "r", "name": "Dev"}], "tasks": [],
             "conflict_policy": "agent:zzz",
             "workflows": [
                 {"id": "1", "name": "", "steps": []},
                 {"id": "2", "name": "Doublon", "steps": [{"id": "x", "kind": "ask", "who": "principal", "text": "a"}]},
                 {"id": "3", "name": "doublon", "schedule": {"mode": "daily", "time": "25:99"}, "steps": [
                     {"id": "y", "kind": "ask", "who": "assignee", "text": ""},
                     {"id": "z", "kind": "ask", "who": "agent:a", "text": "t", "on_ko": "goto", "goto": 9},
                     {"id": "w", "kind": "ask", "who": "role:inconnu", "text": "t", "on_ko": "goto", "goto": 1},
                     {"id": "v", "kind": "start_tasks"}]},
                 {"id": "4", "name": "Court", "enabled": False, "schedule": {"mode": "interval", "every": 2}, "steps": [{"id": "u", "kind": "ask_user", "text": "ok ?", "on_ko": "ask_user"}]}]}
        out = prules.lint(p)
        texts = " ¦ ".join("%s|%s|%s" % (i["level"], i["where"], i["text"]) for i in out)
        for attendu in ("n’a pas de nom", "Aucune étape définie", "même nom", "Heure de déclenchement invalide", "Instruction vide", "aucun agent principal n’est défini",
                        "minuterie, qui ne fournit aucune tâche", "Saut vers une étape inexistante", "Aucun agent n’a le rôle désigné", "Retour vers l’étape 1 : boucle possible",
                        "Intervalle très court", "désactivé : elle ne se déclenchera pas", "La règle désigne un agent qui n’existe plus", "Aucun agent principal", "Aucune règle globale",
                        "est en chat manuel", "déjà actif"):
            self.assertIn(attendu, texts)
        self.assertEqual({i["level"] for i in out}, {"erreur", "avertissement", "info"})

    def test_workflow_coherent_sans_erreur(self):
        self.add_wf("Valide", [self.step("principal", "Vérifie"), self.step("role:r3", "Teste")], schedule={"mode": "daily", "time": "08:00", "days": [0, 1, 2, 3, 4]})
        self.set(rules="Règle claire.")
        self.assertEqual([i for i in prules.lint(proj()) if i["level"] == "erreur"], [])

    def act(self, aid, **x):
        return engine.do_act("u", "p1", aid, x, 0)

    def test_analyse_sans_memoire_et_avec_instructions(self):
        """L'analyse ne voit que l'état courant (pas l'historique de l'agent) et reçoit les précisions de l'utilisateur."""
        self.set(rules="Version ANCIENNE des règles.")
        self.act("a1", do="instruction", text="Précision : les merges se font le lundi.", scope="global")
        vus = []

        def analyste(s, system, msgs):
            vus.append(msgs)
            return "RAS"
        with mock.patch.object(engine, "call_ai", analyste):
            engine.rules_analysis("u", "p1")
            hist1 = list(proj()["agents"][0].get("history", []))
            self.set(rules="Version NOUVELLE des règles.")
            engine.rules_analysis("u", "p1")
        self.assertEqual(len(vus[1]), 1)                                                            # aucun historique envoyé
        self.assertNotIn("ANCIENNE", vus[1][0]["content"])
        self.assertIn("NOUVELLE", vus[1][0]["content"])
        self.assertIn("Précision : les merges se font le lundi.", vus[1][0]["content"])             # instructions dans le dump
        self.assertEqual(hist1, list(proj()["agents"][0].get("history", [])))                      # l'historique de l'agent n'est pas alourdi

    def test_instruction_annule_et_remplace(self):
        self.act("a1", do="instruction", text="Merges le lundi", scope="global")
        self.act("a1", do="instruction", text="Merges le mardi", scope="global")
        n1 = [i for i in proj()["instructions"] if i["text"] == "Merges le lundi"][0]["n"]
        back = self.act("a1", do="instruction", text="Merges le vendredi", scope="global", replaces=[n1])[0]
        self.assertIn("remplace n° %d" % n1, back)
        actives = [i["text"] for i in proj()["instructions"] if i.get("active", True)]
        self.assertEqual(actives, ["Merges le mardi", "Merges le vendredi"])
        self.assertNotIn("Merges le lundi", "\n".join(engine.rights.instruction_lines(proj(), proj()["agents"][1])))
        engine.instr_add("u", "p1", "global", "Merges le jeudi", [int(proj()["instructions"][1]["n"])])    # remplacement par l'utilisateur
        self.assertNotIn("Merges le mardi", [i["text"] for i in proj()["instructions"] if i.get("active", True)])

    def test_consolidation_des_instructions(self):
        for tx in ("Zoé merge dans release", "Merges réalisés par l'utilisateur", "Style strict"):
            self.act("a1", do="instruction", text=tx, scope="global")
        ns = {i["text"]: i["n"] for i in proj()["instructions"]}

        def consolide(s, system, msgs):
            rep = {"do": "instr_rewrite", "items": [{"text": "Les merges sont faits par l'utilisateur", "scope": "global",
                                                      "replaces": [ns["Zoé merge dans release"], ns["Merges réalisés par l'utilisateur"], 9999]}], "obsolete": []}
            return "OK\n```action\n" + json.dumps(rep) + "\n```"
        with mock.patch.object(engine, "call_ai", consolide):
            engine.instr_consolidate("u", "p1")
        act = [i["text"] for i in proj()["instructions"] if i.get("active", True)]
        self.assertEqual(sorted(act), ["Les merges sont faits par l'utilisateur", "Style strict"])
        self.assertEqual(proj()["instr_consol"]["analyzing"], "")
        self.assertIn("refusé" if False else "Aucune consolidation", engine.do_act("u", "p1", "a1", {"do": "instr_rewrite", "items": []}, 0)[1])   # pas de consolidation non demandée

    def test_dump_politique_de_conflit_lisible(self):
        self.set(conflict_policy="agent:a2")
        d = engine.prules.dump(proj(), engine.RULES)
        self.assertIn("l'agent %s résout" % proj()["agents"][1]["name"], d)
        self.assertNotIn("agent:a2", d)

    def test_analyse_de_coherence_par_un_agent(self):
        self.set(rules="Les agents ne doivent jamais fusionner dans la branche principale.")
        self.set_agent(1, rules="Tu peux fusionner directement dans main quand tu as fini.")
        self.add_wf("Validation", [self.step("principal", "Vérifie")])
        vus = []

        def analyste(s, system, msgs):
            vus.append(msgs[-1]["content"])
            return ('Voici mon analyse.\n```action\n' + json.dumps({"do": "rules_report", "issues": [
                {"severity": "erreur", "where": "Règles de Bob", "text": "Contredit la règle globale sur la branche principale.", "suggestion": "Retirer la phrase."},
                {"severity": "n'importe quoi", "where": "Workflow", "text": "Étape imprécise.", "suggestion": ""}, {"severity": "info", "text": ""}]}) + '\n```')
        with mock.patch.object(engine, "call_ai", analyste):
            engine.rules_analysis("u", "p1")
        rr = proj()["rules_report"]
        self.assertEqual([(i["level"], i["where"]) for i in rr["ai"]], [("erreur", "Règles de Bob"), ("info", "Workflow")])   # niveau invalide ramené à info, point vide ignoré
        self.assertEqual((rr["analyzing"], rr["ai_note"]), ("", ""))
        for attendu in ("Règles intégrées", "Les agents ne doivent jamais fusionner", "Tu peux fusionner directement", "« Validation »", "Autonomie des agents"):
            self.assertIn(attendu, vus[0])                                                          # l'agent reçoit toutes les règles et les réglages
        self.assertIn("refusée" if False else "Aucune analyse", engine.do_act("u", "p1", "a2", {"do": "rules_report", "issues": []}, 0)[1])   # personne d'autre ne peut écrire le rapport

    def test_analyse_reponse_non_structuree_ou_impossible(self):
        self.set(rules="R")
        with mock.patch.object(engine, "call_ai", lambda *a: "Tout me semble cohérent."):
            engine.rules_analysis("u", "p1")
        rr = proj()["rules_report"]
        self.assertTrue(rr["ai"][0]["text"] == "Tout me semble cohérent." and "non structurée" in rr["ai_note"] and rr["analyzing"] == "")
        for ag in range(3):
            self.set_agent(ag, mode="manual")
        engine.rules_analysis("u", "p1")
        self.assertIn("aucun agent en mode API", proj()["rules_report"]["ai_note"])
        self.set(rules="")
        engine.rules_analysis("u", "p1")
        self.assertEqual(proj()["rules_report"]["ai_note"], "Aucune règle à analyser.")

    def test_verification_a_la_demande(self):
        self.add_wf("Vide", [])
        with mock.patch.object(engine, "call_ai", lambda *a: "RAS"):
            engine.rules_check("u", "p1")
        rr = proj()["rules_report"]
        self.assertTrue(any("Aucune étape définie" in i["text"] for i in rr["static"]) and rr["ai"])
        self.assertEqual(proj().get("rules_log", []), [])                                           # un simple contrôle ne notifie personne

    # -- étapes système (sans IA)
    def sys(self, action, on_ko=None, **kw):
        self.n += 1
        st = dict({"id": "s%d" % self.n, "kind": "system", "action": action}, **kw)
        if on_ko:
            st["on_ko"] = on_ko
        return st

    @staticmethod
    def no_ai():
        calls = []

        def f(s, system, msgs):
            calls.append(msgs[-1]["content"])
            raise AssertionError("une étape système ne doit appeler aucune IA")
        f.calls = calls
        return f

    def test_systeme_statut_affectation_notes_sans_ia(self):
        self.set(bugs=[{"id": "b1", "t": "Plantage", "status": "ouvert", "modules": []}])
        w = self.add_wf("Sys", [self.sys("set_task_status", target="t1", value="en attente"), self.sys("assign_task", target="t1", who="agent:a3"),
                                self.sys("add_task_note", text="Repris par {task.assignee} : {step.1.comment}", target="t1"),
                                self.sys("set_bug_status", target="b1", value="en correction"), self.sys("notify_user", text="Fini pour {task.title}"),
                                self.sys("notify_agent", who="agent:a2", text="Info")])
        ai = self.no_ai()
        run = self.run_wf(w, ai, task="t1")
        t = proj()["tasks"][0]
        self.assertEqual((run["status"], len(ai.calls), [r["outcome"] for r in run["results"]]), ("terminé", 0, ["ok"] * 6))
        self.assertEqual((t["status"], t["who"]), ("en attente", "a3"))
        self.assertIn("« Login » : en attente", t["result"])
        self.assertEqual(proj()["bugs"][0]["status"], "en correction")
        self.assertIn("Fini pour Login", self.logs())
        self.assertTrue(any(m["to"] == "Bob" and "Info" in m["text"] for m in proj()["log"]))

    def test_systeme_cloture_exige_confirmation_par_defaut(self):
        w = self.add_wf("Clôture", [self.sys("set_task_status", target="t1", value="terminée"), self.sys("notify_user", text="fait")])
        ai = self.no_ai()
        run = self.run_wf(w, ai)
        d = proj()["decisions"][0]
        self.assertEqual((run["waiting"], d["options"], d["wf_after"], proj()["tasks"][0]["status"]), (d["id"], ["Exécuter", "Arrêter le workflow"], "sysconfirm", "en cours"))
        with mock.patch.object(engine, "call_ai", ai):
            engine.decide("u", "p1", d["id"], "answer", answer="Exécuter")
        run = proj()["wf_runs"][0]
        self.assertEqual((run["status"], proj()["tasks"][0]["status"], len(proj()["decisions"])), ("terminé", "terminée", 1))   # confirmée une seule fois
        self.assertIn("Clôturée par le workflow", proj()["tasks"][0]["reviewed"]["note"])

    def test_systeme_confirmation_refusee_ou_decochee(self):
        w = self.add_wf("Clôture", [self.sys("set_task_status", target="t1", value="terminée")])
        run = self.run_wf(w, self.no_ai())
        engine.decide("u", "p1", proj()["decisions"][0]["id"], "answer", answer="Arrêter le workflow")
        self.assertEqual((proj()["wf_runs"][0]["status"], proj()["tasks"][0]["status"]), ("arrêté", "en cours"))
        st = store.load("u"); st["projects"][0].update(workflows=[], wf_runs=[], decisions=[]); store.wj(store.state_path("u"), st)
        w = self.add_wf("Clôture2", [self.sys("set_task_status", target="t1", value="terminée", confirm="0")])
        run = self.run_wf(w, self.no_ai())
        self.assertEqual((run["status"], proj()["tasks"][0]["status"], proj()["decisions"]), ("terminé", "terminée", []))

    def test_systeme_echec_question_par_defaut_ou_arret(self):
        w = self.add_wf("Défaut", [self.sys("set_bug_status", target="inconnu", value="vérifié", confirm="0"), self.sys("notify_user", text="suite")])
        run = self.run_wf(w, self.no_ai())
        d = proj()["decisions"][0]
        self.assertEqual((run["status"], run["waiting"], d["wf_after"]), ("en cours", d["id"], "ko"))
        self.assertIn("bug introuvable", d["question"])
        st = store.load("u"); st["projects"][0].update(workflows=[], wf_runs=[], decisions=[]); store.wj(store.state_path("u"), st)
        w = self.add_wf("Arrêt", [self.sys("set_bug_status", on_ko="stop", target="inconnu", value="corrigé"), self.sys("notify_user", text="suite")])
        run = self.run_wf(w, self.no_ai())
        self.assertEqual((run["status"], len(run["results"]), proj()["decisions"]), ("arrêté", 1, []))

    def test_systeme_on_ok_saut_et_fin(self):
        w = self.add_wf("Saut", [self.sys("notify_user", text="un", on_ok="goto", goto_ok=3), self.sys("notify_user", text="deux"),
                                 self.sys("end_workflow", value="ok", text="terminé tôt"), self.sys("notify_user", text="quatre")])
        run = self.run_wf(w, self.no_ai())
        self.assertEqual((run["status"], [r["i"] for r in run["results"]]), ("terminé", [1, 3]))
        self.assertNotIn("deux", self.logs().replace("Workflow « Saut »", ""))
        self.assertIn("terminé tôt", run["note"])

    def test_systeme_synchronisation_des_mr_et_marquage(self):
        self.set(mrs=[{"id": "m1", "n": 7, "title": "Login", "task": "t1", "status": "ouverte", "from": "Bob"}])
        w = self.add_wf("MR", [self.sys("mark_mr_done"), self.sys("sync_mrs")])
        with mock.patch.object(engine, "sync_mrs", lambda *a, **k: []):
            run = self.run_wf(w, self.no_ai(), task="t1")
        self.assertEqual((run["status"], proj()["mrs"][0]["status"]), ("terminé", "terminée"))
        self.assertIn("aucune merge request à retirer", run["results"][1]["comment"])

    def test_systeme_synchro_branche_github(self):
        calls = []

        class Rp:
            base, work = "main", "release/1"
            def ensure_branch(self, b): calls.append(("ensure", b))
            def merge_branch(self, into, src): calls.append((into, src)); return {"state": "merged"} if src == "main" else {"state": "conflict"}
        w = self.add_wf("Sync", [self.sys("sync_agent_branch", who="agent:a2", value="main", on_ko="continue"), self.sys("sync_agent_branch", who="agent:a2", value="release", on_ko="continue")])
        with mock.patch.object(engine.sysact.github, "Repo", lambda p: Rp()):
            run = self.run_wf(w, self.no_ai())
        self.assertEqual([r["outcome"] for r in run["results"]], ["ok", "ko"])
        self.assertIn(("agent/bob", "main"), calls)
        self.assertIn("conflit", run["results"][1]["comment"])

    def test_systeme_coherence_et_prompt(self):
        w = self.add_wf("Contrôle", [self.sys("inconnue"), self.sys("set_task_status", target="t1", value="nimporte"), self.sys("wait", value="9999"),
                                      self.sys("set_task_status", value="terminée", confirm="0"), self.sys("assign_task", target="t1", who="agent:zz"),
                                      self.sys("notify_user", text="ok", on_ok="goto", goto_ok=42)],
                       schedule={"mode": "interval", "every": 60})
        txt = " ¦ ".join(i["text"] for i in engine.prules.lint(proj()) if "Contrôle" in i["where"])
        for frag in ("Action système inconnue", "Statut de tâche invalide", "Durée invalide", "minuterie", "sans confirmation", "n’existe plus", "étape inexistante"):
            self.assertIn(frag, txt)
        self.add_wf("Visible", [self.sys("set_task_status", target="t1", value="à faire")])
        prompt = engine.sys_prompt(proj(), proj()["agents"][1])
        self.assertIn("[automatique, sans IA", prompt)
        self.assertIn("Changer le statut d’une tâche", prompt)

    def test_systeme_v2_sous_taches_modules_dependances(self):
        self.set(bugs=[{"id": "b1", "t": "Plantage", "status": "ouvert", "modules": ["m1"]}])
        w = self.add_wf("V2", [self.sys("create_subtask", target="t1", text="Écrire les tests de {task.title}", who="agent:a3"),
                               self.sys("create_bug_fix_subtask", target="b1", text="Corriger le plantage", who="agent:a2"),
                               self.sys("link_modules", target="t1", value="Auth"),
                               self.sys("run_workflow", value="Cible")])
        self.add_wf("Cible", [self.sys("notify_user", text="lancé")])
        run = self.run_wf(w, self.no_ai(), task="t1")
        P = proj()
        sub = next(t for t in P["tasks"] if t["parent"] == "t1")
        fix = next(t for t in P["tasks"] if t.get("bug") == "b1")
        self.assertEqual((run["status"], sub["title"], sub["who"], fix["who"], P["bugs"][0]["status"], P["tasks"][0]["modules"]), ("terminé", "Écrire les tests de Login", "a3", "a2", "en correction", ["m1"]))
        self.assertEqual(self.spawned[-1][0], "wf_continue")                                     # le workflow cible a été lancé

    def test_systeme_v2_dependance_et_cloture_des_sous_taches(self):
        st = store.load("u"); st["projects"][0]["tasks"] += [{"id": "t2", "parent": "t1", "title": "A", "desc": "", "who": "a3", "status": "à faire", "modules": [], "by": ""},
                                                             {"id": "t3", "parent": "t2", "title": "B", "desc": "", "who": "a3", "status": "à faire", "modules": [], "by": ""}]
        store.wj(store.state_path("u"), st)
        w = self.add_wf("Deps", [self.sys("set_task_dependency", target="t3", value="add:t2"), self.sys("set_task_dependency", target="t2", value="add:t3", on_ko="continue"),
                                 self.sys("close_subtasks", target="t1", value="en attente")])
        run = self.run_wf(w, self.no_ai())
        P = proj()
        self.assertEqual([r["outcome"] for r in run["results"]], ["ok", "ko", "ok"])             # la dépendance circulaire est refusée
        self.assertIn("circulaire", run["results"][1]["comment"])
        self.assertEqual((P["tasks"][2]["deps"], [t["status"] for t in P["tasks"][1:]]), (["t2"], ["en attente", "en attente"]))

    def test_systeme_condition_aiguillage(self):
        w = self.add_wf("Si", [self.sys("if", value="task_status=en cours", on_ok="goto", goto_ok=3, target="t1"), self.sys("notify_user", text="faux"),
                               self.sys("notify_user", text="vrai")])
        run = self.run_wf(w, self.no_ai())
        self.assertEqual((run["status"], [r["i"] for r in run["results"]], run["results"][0]["comment"]), ("terminé", [1, 3], "vrai : « Login » est « en cours »"))
        st = store.load("u"); st["projects"][0].update(workflows=[], wf_runs=[]); st["projects"][0]["tasks"][0]["status"] = "à faire"; store.wj(store.state_path("u"), st)
        w = self.add_wf("Si2", [self.sys("if", value="task_status=en cours", target="t1"), self.sys("notify_user", text="suite")])
        run = self.run_wf(w, self.no_ai())
        self.assertEqual((run["status"], [r["outcome"] for r in run["results"]], proj().get("decisions", [])), ("terminé", ["ko", "ok"], []))   # faux : on continue, sans question

    def test_systeme_synchro_de_tous_les_agents_et_arret(self):
        calls = []

        class Rp:
            base, work = "main", "main"
            def ensure_branch(self, b): pass
            def merge_branch(self, into, src): calls.append(into); return {"state": "conflict"} if into == "agent/bob" else {"state": "merged"}
        w = self.add_wf("Tous", [self.sys("sync_all_agent_branches", value="main", on_ko="continue"), self.sys("stop_agent", who="agent:a2")])
        with mock.patch.object(engine.sysact.github, "Repo", lambda p: Rp()), mock.patch.object(engine, "stop_agent", lambda *a, **k: "arrêté"):
            run = self.run_wf(w, self.no_ai())
        self.assertEqual((sorted(calls), [r["outcome"] for r in run["results"]]), (["agent/alice", "agent/bob", "agent/carol"], ["ko", "ok"]))
        self.assertIn("Bob", run["results"][0]["comment"])

    def test_systeme_simulation_sans_effet(self):
        w = self.add_wf("Sim", [self.sys("if", value="task_status=en cours", target="t1"), self.sys("set_task_status", target="t1", value="terminée"),
                                self.sys("inconnue"), self.step(text="Vérifie")])
        engine.wf_simulate("u", "p1", w)
        txt = proj()["log"][-1]["text"]
        for frag in ("actuellement VRAIE", "confirmation de l’utilisateur demandée", "PROBLÈME", "[agent, consomme des tokens]"):
            self.assertIn(frag, txt)
        self.assertEqual((proj()["tasks"][0]["status"], proj().get("wf_runs", [])), ("en cours", []))

    def test_systeme_v2_coherence(self):
        self.add_wf("Contrôle2", [self.sys("if", value="n_importe_quoi"), self.sys("set_task_dependency", target="t1", value="add:t1"), self.sys("run_workflow", value="Contrôle2"),
                                  self.sys("link_modules", target="t1", value="Zzz"), self.sys("close_subtasks", target="t1", value="terminée", confirm="0")])
        txt = " ¦ ".join(i["text"] for i in engine.prules.lint(proj()) if "Contrôle2" in i["where"])
        for frag in ("Condition inconnue", "identique à la cible", "ne peut pas se relancer lui-même", "Module(s) inconnu(s)", "sans confirmation"):
            self.assertIn(frag, txt)

    # -- lot v3
    def test_systeme_v3_fusion_de_mr_et_confirmations(self):
        self.set(mrs=[{"id": "m1", "n": 7, "title": "Login", "task": "t1", "status": "ouverte", "by_id": "a2"}])

        def fake_merge(u, pid, mid):
            engine.mp(u, pid, lambda pp: by_id(pp["mrs"], mid).update(status="fusionnée"))
            return "MR #7 fusionnée"
        by_id = engine.by_id
        w = self.add_wf("Fusion", [self.sys("merge_mr"), self.sys("log_history", text="MR de {task.title} fusionnée")])
        with mock.patch.object(engine, "merge_mr", fake_merge):
            run = self.run_wf(w, self.no_ai(), task="t1")
        self.assertEqual((run["status"], proj()["mrs"][0]["status"], run["results"][0]["comment"]), ("terminé", "fusionnée", "MR #7 fusionnée"))
        self.assertTrue(any("Workflow « Fusion »" in m["from"] and "Login" in m["text"] for m in proj()["log"]))
        for act, v in (("release_publish", ""), ("push_release", ""), ("cleanup_merged_branches", ""), ("force_unlock", "a.txt"), ("reset_usage", "")):
            self.assertTrue(engine.sysact.needs_confirm({"action": act, "value": v}), act)
        self.assertFalse(engine.sysact.needs_confirm({"action": "merge_mr"}))
        self.assertFalse(engine.sysact.needs_confirm({"action": "reset_usage", "confirm": "0"}))

    def test_systeme_v3_release_et_reset(self):
        calls = []
        w = self.add_wf("Release", [self.sys("release_start", value="1.2"), self.sys("release_publish", value="", text="Notes {task.id}", confirm="0"), self.sys("reset_usage", confirm="0")])

        def start(u, pid, v):
            calls.append(("start", v)); engine.mp(u, pid, lambda pp: pp.__setitem__("cycle", {"version": v, "branch": "release/" + v}))
        def publish(u, pid, v, notes):
            calls.append(("pub", v, notes)); engine.mp(u, pid, lambda pp: pp.pop("cycle", None)); engine.log(u, pid, "Système", "Vous", "Release publiée")
        with mock.patch.object(engine, "cycle_start", start), mock.patch.object(engine, "release", publish):
            run = self.run_wf(w, self.no_ai(), task="t1")
        self.assertEqual((run["status"], calls, proj().get("usage")), ("terminé", [("start", "1.2"), ("pub", "1.2", "Notes t1")], {}))
        w2 = self.add_wf("Refus", [self.sys("release_start", value="2.0", on_ko="stop")])
        with mock.patch.object(engine, "cycle_start", lambda u, pid, v: engine.log(u, pid, "Système", "Vous", "Version vide : release non démarrée.")):
            run = self.run_wf(w2, self.no_ai())
        self.assertEqual(run["status"], "arrêté")

    def test_systeme_v3_boucle_sur_les_sous_taches(self):
        st = store.load("u"); st["projects"][0]["tasks"] += [{"id": "t2", "parent": "t1", "title": "A", "desc": "", "who": "a3", "status": "à faire", "modules": [], "by": ""},
                                                             {"id": "t3", "parent": "t1", "title": "B", "desc": "", "who": "a3", "status": "terminée", "modules": [], "by": ""},
                                                             {"id": "t4", "parent": "t1", "title": "C", "desc": "", "who": "a3", "status": "en cours", "modules": [], "by": ""}]
        store.wj(store.state_path("u"), st)
        self.add_wf("Par sous-tâche", [self.sys("notify_user", text="{task.title}")])
        w = self.add_wf("Boucle", [self.sys("for_each_subtask", target="t1", value="Par sous-tâche")])
        run = self.run_wf(w, self.no_ai())
        runs = [r for r in proj()["wf_runs"] if r["name"] == "Par sous-tâche"]
        self.assertEqual((run["status"], sorted(r["task"] for r in runs)), ("terminé", ["t2", "t4"]))
        self.assertIn("2 sous-tâche(s)", run["results"][0]["comment"])

    def test_evenements_declenchent_les_workflows_abonnes(self):
        w = self.add_wf("Réaction", [self.sys("notify_user", text="{task.title} à vérifier")])
        self.set_wf(w, events=["task_status:à vérifier", "bug_declared"])
        spawned = []
        with mock.patch.object(engine, "spawn", lambda fn, *a, **k: spawned.append((fn.__name__, a))):
            engine.mp("u", "p1", lambda pp: pp["tasks"][0].update(status="à vérifier"))
            engine.mp("u", "p1", lambda pp: pp["bugs"].append({"id": "b9", "t": "Nouveau", "status": "ouvert", "modules": []}))
            engine.mp("u", "p1", lambda pp: pp["tasks"][0].update(status="à vérifier"))      # inchangé : aucun événement
        self.assertEqual([x[0] for x in spawned], ["fire_events", "fire_events"])
        self.assertEqual([[e["e"] for e in x[1][2]] for x in spawned], [["task_status:à vérifier"], ["bug_declared"]])
        with mock.patch.object(engine, "spawn", lambda *a, **k: None):
            engine.fire_events("u", "p1", spawned[0][1][2])
            engine.fire_events("u", "p1", spawned[1][1][2])
        runs = proj()["wf_runs"]
        self.assertEqual([(r["trigger"], r["task"], r.get("bug")) for r in runs], [("événement : une tâche passe à « à vérifier »", "t1", None), ("événement : un bug est déclaré", "", "b9")])

    def test_evenements_pas_de_boucle_sur_soi_meme_et_coherence(self):
        w = self.add_wf("Auto", [self.sys("set_task_status", target="t1", value="à vérifier", confirm="0")])
        self.set_wf(w, events=["task_status:à vérifier"])
        fired = []
        with mock.patch.object(engine, "spawn", lambda fn, *a, **k: fired.append(a)):
            engine.sysact.run_step(engine, "u", "p1", proj(), proj()["workflows"][0], {"id": "r", "task": "t1"}, 0, proj()["workflows"][0]["steps"][0])
        self.assertEqual([(x[2][0]["e"], x[3]) for x in fired if len(x) > 3 and isinstance(x[2], list)], [("task_status:à vérifier", w)])   # l'événement porte son origine
        with mock.patch.object(engine, "spawn", lambda *a, **k: None):
            engine.fire_events("u", "p1", [{"e": "task_status:à vérifier", "task": "t1"}], src=w)       # le workflow à l'origine du changement est ignoré
        self.assertEqual(proj().get("wf_runs", []), [])
        self.add_wf("Mauvais", [self.sys("set_task_status", value="terminée", confirm="0")])
        self.set_wf(proj()["workflows"][1]["id"], events=["n_importe_quoi", "bug_declared"])
        txt = " ¦ ".join(i["text"] for i in engine.prules.lint(proj()) if "Mauvais" in i["where"])
        for frag in ("Événement de déclenchement inconnu", "n’en fournit aucune"):
            self.assertIn(frag, txt)
        self.assertIn("quand un bug est déclaré", engine.prules.trigger_text({"events": ["bug_declared"], "allow_agent": False}))


class Http(unittest.TestCase):
    """Routes HTTP réelles : comptes, état révisionné avec fusion, travaux."""
    @classmethod
    def setUpClass(cls):
        import server
        cls.sv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=cls.sv.serve_forever, daemon=True).start()
        cls.url = "http://127.0.0.1:%d" % cls.sv.server_port

    @classmethod
    def tearDownClass(cls):
        cls.sv.shutdown()

    def call(self, m, path, body=None, tok=None):
        import urllib.request, urllib.error
        r = urllib.request.Request(self.url + path, json.dumps(body).encode() if body is not None else None,
                                   {"Authorization": "Bearer " + tok} if tok else {}, method=m)
        try:
            return json.load(urllib.request.urlopen(r))
        except urllib.error.HTTPError as e:
            return dict(json.load(e), _code=e.code)

    def test_comptes_etat_et_fusion(self):
        self.assertIn("token", self.call("POST", "/api/register", {"user": "h1", "password": "x"}))
        self.assertEqual(self.call("POST", "/api/register", {"user": "h1", "password": "x"})["_code"], 409)
        self.assertEqual(self.call("POST", "/api/login", {"user": "h1", "password": "bad"})["_code"], 401)
        t = self.call("POST", "/api/login", {"user": "h1", "password": "x"})["token"]
        r0 = self.call("GET", "/api/state", tok=t)
        self.assertEqual(r0["state"], {})
        r1 = self.call("PUT", "/api/state", {"rev": r0["rev"], "state": {"projects": [{"id": "p", "tasks": [{"id": "t1", "title": "a"}]}]}}, t)
        # le serveur (agent) crée une tâche pendant que le navigateur renomme t1 sans avoir reçu cette création
        store.mutate("h1", lambda st: st["projects"][0]["tasks"].append({"id": "t2", "title": "agent"}))
        r2 = self.call("PUT", "/api/state", {"rev": r1["rev"], "state": {"projects": [{"id": "p", "tasks": [{"id": "t1", "title": "b"}]}]}}, t)
        self.assertEqual([(x["id"], x["title"]) for x in r2["state"]["projects"][0]["tasks"]], [("t1", "b"), ("t2", "agent")])
        self.assertEqual(self.call("GET", "/api/state?ser=%d" % r2["ser"], tok=t), {"same": True})
        self.assertEqual(self.call("GET", "/api/state")["_code"], 401)

    def test_diagnostic_http(self):
        self.call("POST", "/api/register", {"user": "h3", "password": "x"})
        tk = self.call("POST", "/api/login", {"user": "h3", "password": "x"})["token"]
        r0 = self.call("GET", "/api/state", tok=tk)
        self.call("PUT", "/api/state", {"rev": r0["rev"], "state": {"projects": [{"id": "p", "name": "P", "agents": [{"id": "a", "name": "Bob"}], "tasks": [], "mrs": [], "decisions": [],
                  "conflicts": [{"id": "c", "n": 1, "agent": "a", "files": ["x.py"], "status": "pause"}]}]}}, tk)
        r = self.call("GET", "/api/diagnostic?project=p", tok=tk)
        self.assertTrue(r["items"][0]["level"] == "bloquant" and r["items"][0]["conflict"] == "c" and "x.py" in r["items"][0]["text"])
        self.assertEqual(self.call("GET", "/api/diagnostic?project=zzz", tok=tk)["_code"], 404)
        self.assertEqual(self.call("GET", "/api/diagnostic?project=p")["_code"], 401)

    def test_test_de_cle(self):
        import server
        self.call("POST", "/api/register", {"user": "h2", "password": "x"})
        t = self.call("POST", "/api/login", {"user": "h2", "password": "x"})["token"]
        r0 = self.call("GET", "/api/state", tok=t)
        self.call("PUT", "/api/state", {"rev": r0["rev"], "state": {"services": [{"id": "s1", "name": "S", "kind": "openai", "url": "x", "model": "m", "apiKey": ""}], "projects": []}}, t)
        r = self.call("POST", "/api/service/test", {"serviceId": "s1"}, t)          # sans clé : message actionnable
        self.assertEqual(r["_code"], 400)
        self.assertIn("Configurer la clé", r["error"])
        with mock.patch.object(server, "call_ai", lambda s, sy, m: "OK"):
            self.assertEqual(self.call("POST", "/api/service/test", {"serviceId": "s1"}, t)["sample"], "OK")



class RolesGlobaux(unittest.TestCase):
    """Les rôles sont globaux (st[\"roles\"]) et réutilisables dans plusieurs projets ; migration des anciens états."""

    def setUp(self):
        reset()

    def test_migration_depuis_les_roles_de_projet(self):
        st = make_state()                                   # ancien format : p1 a ses propres rôles
        p2 = json.loads(json.dumps(st["projects"][0]))
        p2.update(id="p2", name="Autre")
        for r in p2["roles"]:
            r["id"] = "x" + r["id"]                         # mêmes noms, autres identifiants
        p2["agents"][1]["role"] = "xr2"
        p2["workflows"] = [{"id": "w", "name": "W", "steps": [{"id": "s", "kind": "ask", "who": "role:xr2", "text": "t"}]}]
        st["projects"].append(p2)
        store.wj(store.state_path("u"), st)
        g = store.load("u")
        self.assertTrue(all("roles" not in p for p in g["projects"]))
        self.assertEqual(sorted(r["name"] for r in g["roles"]), sorted(set(r["name"] for r in g["roles"])))   # pas de doublon
        self.assertEqual(g["projects"][1]["agents"][1]["role"], "r2")                                         # remappé sur le rôle global
        self.assertEqual(g["projects"][1]["workflows"][0]["steps"][0]["who"], "role:r2")
        on_disk = json.loads(store.state_path("u").read_text(encoding="utf-8"))
        self.assertNotIn("_roles", json.dumps(on_disk))                                                       # rattachement jamais écrit

    def test_un_role_sert_a_plusieurs_projets(self):
        st = make_state()
        st["roles"] = st["projects"][0].pop("roles")
        p2 = json.loads(json.dumps(st["projects"][0]))
        p2["id"] = "p2"
        st["projects"].append(p2)
        store.wj(store.state_path("u"), st)
        for p in store.load("u")["projects"]:
            self.assertEqual(engine.rights.level(p, p["agents"][0], "mr_review"), engine.rights.FREE)          # Chef de projet
            self.assertEqual(engine.role(p, p["agents"][1])["name"], "Développeur back-end")
        st = store.load("u")
        for r in st["roles"]:
            if r["id"] == "r2":
                r["caps"] = {"subtask": "no"}
        store.wj(store.state_path("u"), st)                  # une seule modification du rôle vaut pour les deux projets
        for p in store.load("u")["projects"]:
            self.assertEqual(engine.rights.level(p, p["agents"][1], "subtask"), engine.rights.NO)

    def test_put_navigateur_ancien_format_reste_global(self):
        store.wj(store.state_path("u"), {"roles": [{"id": "r1", "name": "Chef de projet", "desc": "", "caps": {}}], "projects": []})
        rev, ser, st = store.get("u")
        st["projects"] = [{"id": "p", "name": "P", "agents": [{"id": "a", "name": "A", "role": "z9"}], "tasks": [],
                           "roles": [{"id": "z9", "name": "Chef de projet", "desc": ""}]}]    # vieux navigateur : rôles dans le projet
        _, _, merged = store.put("u", rev, st)
        self.assertEqual(len(merged["roles"]), 1)
        self.assertNotIn("roles", merged["projects"][0])
        self.assertEqual(merged["projects"][0]["agents"][0]["role"], "r1")


class Chantier0(unittest.TestCase):
    """Agents « en attente » : aucun retour d'action ne doit se perdre (reprise en dialogue, blocs illisibles, erreurs internes, limites GitHub)."""
    def setUp(self):
        reset()
        store.wj(store.state_path("u"), make_state())
        self.sp = mock.patch.object(engine, "spawn", lambda *a, **k: None)
        self.sp.start()
        engine.TIMERS.clear()

    def tearDown(self):
        self.sp.stop()

    def logs(self):
        return "\n".join(m["text"] for m in proj()["log"])

    def test_parse_acts_ne_perd_rien_en_silence(self):
        clean, acts, errs = engine.parse_acts('Salut\n```action\n{"do":"read_file","path":"a"}\n```')
        self.assertEqual((clean, [x["do"] for x in acts], errs), ("Salut", ["read_file"], []))
        _, acts, errs = engine.parse_acts('```action\n[{"do":"read_file","path":"a"},{"do":"read_file","path":"b"}]\n```')      # liste dans un bloc
        self.assertEqual([x["path"] for x in acts], ["a", "b"])
        self.assertEqual(errs, [])
        _, acts, errs = engine.parse_acts('```action\n{"do":"write_file","content":"ligne 1\nligne 2"}\n```')                  # retour à la ligne non échappé : toléré depuis la 1.11.0
        self.assertEqual((acts, errs), ([{"do": "write_file", "content": "ligne 1\nligne 2"}], []))
        _, acts, errs = engine.parse_acts('```action\n{"do":"write_file","content":"ligne 1", oups}\n```')                       # vraiment illisible : signalé
        self.assertEqual((acts, len(errs)), ([], 1))
        self.assertIn("n° 1 invalide", errs[0])
        clean, acts, errs = engine.parse_acts('Début\n```action\n{"do":"write_file","content":"tronqué')                       # réponse coupée
        self.assertEqual((clean, acts, len(errs)), ("Début", [], 1))
        self.assertIn("pas refermé", errs[0])
        _, acts, errs = engine.parse_acts('```action\n"read_file"\n```')                                                       # pas un objet
        self.assertEqual((acts, len(errs)), ([], 1))

    def test_bloc_illisible_renvoye_a_l_agent(self):
        vus = []

        def fake(s, system, msgs):
            vus.append(msgs[-1]["content"])
            if len(vus) == 1:
                return 'Je lis.\n```action\n{"do":"read_file","path":"README.md"\n```'          # accolade manquante
            return "Compris."
        with mock.patch.object(engine, "call_ai", fake):
            engine.ask("u", "p1", "a1", "lis le README", "Vous")
        self.assertEqual(len(vus), 2)
        self.assertTrue(vus[1].startswith("[Application] Résultats"))
        self.assertIn("invalide", vus[1])
        self.assertIn("illisible", self.logs())

    def test_liste_d_actions_dans_un_bloc_executee(self):
        vus = []

        def fake(s, system, msgs):
            vus.append(msgs[-1]["content"])
            if len(vus) == 1:
                return '```action\n[{"do":"list_files","path":""},{"do":"read_file","path":"README.md"}]\n```'
            return "Fait."
        with mock.patch.object(engine, "call_ai", fake):
            engine.ask("u", "p1", "a1", "regarde", "Vous")
        self.assertIn("# demo", vus[1])                                                  # le contenu du fichier a bien été renvoyé

    def test_erreur_interne_d_action_renvoyee_a_l_agent(self):
        vus = []

        def fake(s, system, msgs):
            vus.append(msgs[-1]["content"])
            return '```action\n{"do":"read_file","path":"README.md"}\n```' if len(vus) == 1 else "ok"

        def boom(*a, **k):
            raise AttributeError("bogue simulée")
        with mock.patch.object(engine, "call_ai", fake), mock.patch.object(engine, "repo_act", boom):
            engine.ask("u", "p1", "a1", "lis", "Vous")
        self.assertEqual(len(vus), 2)
        self.assertIn("erreur interne", vus[1])
        self.assertIn("AttributeError", vus[1])

    def test_dialogue_reprend_le_retour_non_traite(self):
        calls = []
        n = engine.MAX_STEPS + 2                                                          # plus d'étapes qu'un seul échange n'en permet

        def fake(s, system, msgs):
            calls.append(msgs[-1]["content"])
            return '```action\n{"do":"list_files","path":""}\n```' if len(calls) < n else "Terminé."
        with mock.patch.object(engine, "call_ai", fake):
            engine.say("u", "p1", "a1", "explore")
        self.assertEqual(len(calls), n)                                                   # avant : l'échange s'arrêtait à MAX_STEPS, retour perdu
        self.assertTrue(calls[-1].startswith("[Application] Résultats"))                   # le dernier retour est bien délivré
        self.assertIn("Terminé.", self.logs())
        self.assertNotIn("travaille encore", self.logs())

    def test_dialogue_borne_et_previent_l_utilisateur(self):
        calls = []

        def fake(s, system, msgs):
            calls.append(1)
            return '```action\n{"do":"list_files","path":""}\n```'
        with mock.patch.object(engine, "call_ai", fake):
            engine.say("u", "p1", "a1", "boucle")
        self.assertEqual(len(calls), engine.SAY_ROUNDS * engine.MAX_STEPS)
        self.assertIn("travaille encore", self.logs())
        self.assertIn("continue", self.logs())


class Interruptions(unittest.TestCase):
    """Un agent interrompu (utilisateur, workflow, autre agent) n'oublie pas sa tâche et la reprend sans qu'on la lui redemande."""
    def setUp(self):
        reset()
        st = make_state()
        st["projects"][0]["tasks"].append({"id": "t9", "title": "Écrire le module X", "desc": "CONSIGNE-ORIGINALE : le module X doit gérer les cas A et B.", "who": "a2",
                                           "status": "en cours", "modules": [], "parent": "", "result": ""})
        store.wj(store.state_path("u"), st)
        self.spawned = []
        self.sp = mock.patch.object(engine, "spawn", lambda fn, *a, **k: self.spawned.append((fn.__name__, a)))
        self.sp.start()
        engine.TIMERS.clear()

    def tearDown(self):
        self.sp.stop()

    def task(self):
        return next(t for t in proj()["tasks"] if t["id"] == "t9")

    def logs(self):
        return "\n".join(m["text"] for m in proj()["log"])

    def test_la_consigne_de_la_tache_est_dans_le_prompt_meme_sans_historique(self):
        p = proj()
        a = engine.by_id(p["agents"], "a2")
        a["history"] = []                                                        # historique perdu (borné à 30 messages, compacté, remis à zéro)
        sp = engine.sys_prompt(p, a)
        self.assertIn("CONSIGNE-ORIGINALE", sp.blocks[-1] if hasattr(sp, "blocks") else str(sp))
        self.assertIn("Ta tâche en cours", sp.blocks[-1] if hasattr(sp, "blocks") else str(sp))
        # un autre agent ne voit pas la consigne dans son bloc « tâche en cours »
        other = engine.sys_prompt(p, engine.by_id(p["agents"], "a1"))
        self.assertNotIn("Ta tâche en cours", other.blocks[-1] if hasattr(other, "blocks") else str(other))

    def test_la_consigne_n_est_pas_dans_les_blocs_mis_en_cache(self):
        p = proj()
        sp = engine.sys_prompt(p, engine.by_id(p["agents"], "a2"))
        for b in sp.blocks[:-1]:
            self.assertNotIn("CONSIGNE-ORIGINALE", b)                            # sinon le cache du prompt serait perdu à chaque changement de tâche

    def test_une_sollicitation_marque_la_tache_interrompue(self):
        with mock.patch.object(engine, "call_ai", lambda s, system, msgs: "Je réponds."):
            engine.ask("u", "p1", "a2", "analyse seule", "Vous", fresh=True)      # appel sans mémoire : pas une interruption
            self.assertNotIn("interrupted", self.task())
            engine.ask("u", "p1", "a2", "où en es-tu ?", "Vous")
        self.assertEqual(self.task()["interrupted"]["by"], "Vous")

    def test_sans_interruption_pas_de_marque(self):
        with mock.patch.object(engine, "call_ai", lambda s, system, msgs: "ok"):
            engine.ask("u", "p1", "a2", "continue", "Application")
        self.assertNotIn("interrupted", self.task())

    def test_dialogue_puis_reprise_automatique_de_la_tache(self):
        with mock.patch.object(engine, "call_ai", lambda s, system, msgs: "Voici où j'en suis."):
            engine.say("u", "p1", "a2", "où en es-tu ?")
        self.assertIn(("run_task", ("u", "p1", "t9", False, mock.ANY)), self.spawned)
        note = next(a for n, a in self.spawned if n == "run_task")[4]
        self.assertIn("CONSIGNE-ORIGINALE", note)                               # la consigne est redonnée à l'agent
        self.assertIn("Reprise après interruption", note)
        self.assertEqual(self.task()["resume_n"], 1)
        self.assertIn("reprise automatique", self.logs())

    def test_pas_de_reprise_si_une_decision_l_explique(self):
        st = store.load("u")
        st["projects"][0].setdefault("decisions", []).append({"id": "d1", "n": 1, "kind": "question", "status": "attente", "task": "t9", "question": "A ou B ?", "options": ["A", "B"], "byName": "Bob", "payload": {}})
        store.wj(store.state_path("u"), st)
        with mock.patch.object(engine, "call_ai", lambda s, system, msgs: "Je pose la question."):
            engine.say("u", "p1", "a2", "salut")
        self.assertEqual([n for n, _ in self.spawned if n == "run_task"], [])

    def test_pas_de_reprise_si_arretee_par_l_utilisateur(self):
        with mock.patch.object(engine, "call_ai", lambda s, system, msgs: "ok"):
            engine.say("u", "p1", "a2", "salut")
        self.spawned.clear()
        engine.stop_agent("u", "p1", "a2")
        engine.resume_interrupted("u", "p1")
        self.assertEqual(self.spawned, [])

    def test_reprise_bornee(self):
        for _ in range(engine.MAX_RESUME + 2):
            with mock.patch.object(engine, "call_ai", lambda s, system, msgs: "ok"):
                engine.say("u", "p1", "a2", "salut")
            def f(pp):                                                           # la reprise « échoue » : la tâche reste en cours, non lancée
                t = engine.by_id(pp["tasks"], "t9")
                t["running"], t["status"] = False, "en cours"
            engine.mp("u", "p1", f)
        self.assertEqual(len([n for n, _ in self.spawned if n == "run_task"]), engine.MAX_RESUME)

    def test_tache_mise_en_attente_par_l_agent_reprise_une_fois_la_decision_levee(self):
        with mock.patch.object(engine, "call_ai", lambda s, system, msgs: "ok"):
            engine.say("u", "p1", "a2", "salut")
        self.spawned.clear()
        engine.mp("u", "p1", lambda pp: engine.by_id(pp["tasks"], "t9").update(status="en attente", running=False))
        engine.resume_interrupted("u", "p1")
        self.assertEqual([n for n, _ in self.spawned], ["run_task"])
        self.assertEqual(self.task()["status"], "à faire")

    def test_le_suivi_relance_une_tache_interrompue(self):
        with mock.patch.object(engine, "call_ai", lambda s, system, msgs: "ok"):
            engine.ask("u", "p1", "a2", "salut", "Vous")
        engine.mp("u", "p1", lambda pp: engine.by_id(pp["tasks"], "t9").update(running=False))
        with mock.patch.object(engine, "sync_mrs", lambda *a, **k: 0):
            engine._tick("u", "p1")
        self.assertIn("run_task", [n for n, _ in self.spawned])

    def test_boucle_de_tache_rappelle_la_consigne_apres_interruption(self):
        vus = []

        def fake(s, system, msgs):
            vus.append(msgs[-1]["content"])
            if len(vus) == 1:                                                    # pendant le 1er tour de la tâche, l'utilisateur écrit à l'agent
                engine.mark_interrupted("u", "p1", "a2", "Vous")
                return '```action\n{"do":"list_files","path":""}\n```'
            if len(vus) == 2:
                return "Je continue."
            return '```action\n{"do":"task_status","id":"t9","status":"à vérifier","note":"fait"}\n```'
        with mock.patch.object(engine, "call_ai", fake), mock.patch.object(engine, "submit_mr", lambda *a, **k: ("none", "")):
            engine.mp("u", "p1", lambda pp: engine.by_id(pp["tasks"], "t9").update(status="à faire"))
            engine.run_task("u", "p1", "t9")
        self.assertTrue(any("Reprise après interruption" in v and "CONSIGNE-ORIGINALE" in v for v in vus))
        self.assertNotIn("interrupted", self.task())


class LimitesGithub(unittest.TestCase):
    """github.call_status : nouvelles tentatives sur limite de débit et pannes temporaires (lecture seule pour les 5xx)."""
    def setUp(self):
        import github
        self.gh = github
        self.sleeps = []
        self.s = mock.patch.object(github, "SLEEP", self.sleeps.append)
        self.s.start()

    def tearDown(self):
        self.s.stop()

    def run_calls(self, method, seq):
        with mock.patch.object(self.gh, "_once", side_effect=seq) as m:
            try:
                r = self.gh.call_status("t", method, "/x")
            except Err as e:
                r = e
        return r, m.call_count

    def test_429_reessaye_avec_retry_after(self):
        r, n = self.run_calls("POST", [(429, {"message": "slow", "_retry_after": 7}), (201, {"ok": 1})])
        self.assertEqual((r, n, self.sleeps), ((201, {"ok": 1}), 2, [7]))

    def test_403_limite_secondaire_reessaye_mais_pas_403_de_droits(self):
        r, n = self.run_calls("GET", [(403, {"message": "You have exceeded a secondary rate limit"}), (200, [])])
        self.assertEqual((r[0], n), (200, 2))
        r, n = self.run_calls("GET", [(403, {"message": "Resource not accessible by personal access token"})])
        self.assertEqual((r[0], n), (403, 1))                                              # permission manquante : inutile de réessayer

    def test_5xx_reessaye_seulement_en_lecture(self):
        r, n = self.run_calls("GET", [(502, {}), (200, {"a": 1})])
        self.assertEqual((r[0], n), (200, 2))
        r, n = self.run_calls("PUT", [(502, {})])                                          # une écriture a pu être appliquée : pas de rejeu
        self.assertEqual((r[0], n), (502, 1))

    def test_reseau_injoignable_reessaye_en_lecture_et_abandon_borne(self):
        r, n = self.run_calls("GET", [Err(502, "GitHub injoignable : x"), (200, {})])
        self.assertEqual((r[0], n), (200, 2))
        r, n = self.run_calls("GET", [Err(502, "GitHub injoignable : x")] * 10)
        self.assertIsInstance(r, Err)
        self.assertEqual(n, self.gh.RETRIES + 1)
        r, n = self.run_calls("POST", [Err(502, "GitHub injoignable : x")] * 3)
        self.assertEqual(n, 1)

    def test_delai_plafonne(self):
        self.run_calls("GET", [(429, {"_retry_after": 3600})] * 2 + [(200, {})])
        self.assertTrue(all(w <= self.gh.MAX_WAIT for w in self.sleeps))


class EconomieLectureGithub(unittest.TestCase):
    """Plan, lecture ciblée et mise en cache du plan sur le faux GitHub."""
    def setUp(self):
        reset()
        BRANCHES["main"] = mk_commit({"README.md": "# demo", "src/app.py": "def demarrer():\n    return 1\n\n\nclass Serveur:\n    def run(self):\n        return 2\n",
                                      "src/util.js": "function aide(x) {\n  return x;\n}\n", "node_modules/x.js": "function inutile() {}\n"}, [], "init")
        store.wj(store.state_path("u"), make_state())
        engine.SYM_CACHE.clear()
        engine.SYM_MAPS.clear()

    def act(self, who, kind, **x):
        return engine.do_act("u", "p1", who, {"do": kind, **x}, 0, {"n": 0, "t0": time.time()})

    def test_plan_recherche_et_lecture_de_symbole(self):
        n, back = self.act("a2", "outline", path="")
        self.assertIn("src/app.py", back)
        self.assertIn("Serveur{1}", back)
        self.assertIn("aide", back)
        self.assertNotIn("inutile", back)
        n, back = self.act("a2", "read_symbol", path="src/app.py", symbol="Serveur.run")
        self.assertIn("return 2", back)
        self.assertNotIn("demarrer", back)
        self.assertIn("src/util.js:L1-3", self.act("a2", "find_symbol", name="aide")[1])
        self.assertIn("introuvable", self.act("a2", "outline", path="nexiste/pas")[1].lower())

    def test_plan_en_cache_tant_que_la_branche_ne_bouge_pas(self):
        self.act("a2", "outline", path="")
        n, back = self.act("a2", "outline", path="")
        self.assertIn("en cache", n)
        self.act("a2", "write_file", path="src/new.py", content="def nouveau():\n    pass\n", message="m")      # la branche avance : plan recalculé
        n, back = self.act("a2", "outline", path="")
        self.assertNotIn("en cache", n)
        self.assertIn("nouveau", back)

    def test_lecture_de_la_branche_d_un_autre_agent_et_de_base(self):
        self.act("a2", "write_file", path="src/b.py", content="def de_bob():\n    pass\n", message="m")
        self.assertIn("de_bob", self.act("a1", "outline", path="src/b.py", agent="Bob")[1])
        self.assertIn("introuvable", self.act("a1", "outline", path="src/b.py", agent="base")[1].lower())
        self.assertIn("inconnu", self.act("a1", "outline", path="", agent="Zoé")[1])


class P0Fiabilite(unittest.TestCase):
    """V1.9.0 — P0 : appels d'outils natifs, boucle de tâche sans relances inutiles, `finish`, validations idempotentes, pré-filtre des workflows."""
    def setUp(self):
        reset()
        st = make_state()
        st["projects"][0]["tasks"] = [{"id": "t1", "parent": "", "title": "Login", "desc": "", "who": "a2", "status": "en cours", "modules": [], "by": ""}]
        store.wj(store.state_path("u"), st)
        self.spawned = []
        self.sp = mock.patch.object(engine, "spawn", lambda fn, *a, **k: self.spawned.append((fn.__name__, a, k)))
        self.sp.start()
        engine.TIMERS.clear()
        ai.NATIVE_OFF.clear()

    def tearDown(self):
        self.sp.stop()
        ai.NATIVE_OFF.clear()

    def act(self, aid, **x):
        return engine.do_act("u", "p1", aid, x, 0)

    # -- boucle de tâche
    def test_succes_silencieux_sans_relance_puis_finish(self):
        calls = []

        def fake(s, system, msgs):
            calls.append(msgs[-1]["content"])
            if len(calls) == 1:                                                    # deux écritures indépendantes dans la même réponse
                return ('```action\n{"do":"write_file","path":"x.py","content":"1","message":"feat: x"}\n```\n'
                        '```action\n{"do":"write_file","path":"y.py","content":"2","message":"feat: y"}\n```')
            return '```action\n{"do":"finish","status":"done","summary":"x et y créés"}\n```'
        with mock.patch.object(engine, "call_ai", fake):
            engine.run_task("u", "p1", "t1")
        self.assertEqual(len(calls), 2)                                            # pas de tour de relance entre les écritures et la conclusion
        self.assertTrue(calls[1].startswith("[Application] Résultats de tes actions"))
        self.assertIn("Actions réussies", calls[1])
        self.assertFalse(any("Tu n’as pas déclaré" in c for c in calls))
        t = proj()["tasks"][0]
        self.assertEqual((t["status"], t["result"]), ("à vérifier", "x et y créés"))
        self.assertEqual((BR["agent/bob"]["x.py"], BR["agent/bob"]["y.py"]), ("1", "2"))

    def test_finish_blocked_pose_la_question_et_met_la_tache_en_attente(self):
        calls = []

        def fake(s, system, msgs):
            calls.append(1)
            return '```action\n{"do":"finish","status":"blocked","summary":"Quel format de date ?","options":["ISO","FR"]}\n```'
        with mock.patch.object(engine, "call_ai", fake):
            engine.run_task("u", "p1", "t1")
        self.assertEqual(len(calls), 1)
        p = proj()
        d = [x for x in p["decisions"] if x["status"] == "attente"]
        self.assertEqual((p["tasks"][0]["status"], len(d), d[0]["question"], d[0]["options"]), ("en attente", 1, "Quel format de date ?", ["ISO", "FR"]))

    def test_finish_refuse_sans_tache_ou_sans_statut(self):
        n, back = self.act("a1", do="finish", status="done", summary="x")          # Alice n'a aucune tâche en cours
        self.assertIn("aucune tâche en cours", back)
        n, back = self.act("a2", do="finish", status="peut-être", summary="x")
        self.assertIn("done", back)
        n, back = self.act("a2", do="finish", status="blocked")
        self.assertIn("question précise", back)

    def test_finish_fait_partie_des_actions_toujours_proposees(self):
        self.assertIn("finish", engine.ACTIONS_ALWAYS)
        self.assertIn("finish", engine.ACTIONS)

    # -- validations idempotentes
    def test_task_review_deja_traitee_n_est_pas_un_refus(self):
        st = store.load("u")
        st["projects"][0]["tasks"][0].update(status="terminée", reviewed={"by": "Alice", "d": "x", "note": ""})
        store.wj(store.state_path("u"), st)
        note, back = self.act("a1", do="task_review", id="t1", verdict="accepted")
        self.assertEqual(note, "")
        self.assertIn("déjà traitée", back)
        self.assertIn("Rien à faire", back)

    def test_mr_review_deja_traitee_n_est_pas_un_refus(self):
        st = store.load("u")
        st["projects"][0]["mrs"] = [{"id": "m1", "n": 7, "from": "agent/bob", "to": "develop", "by": "Bob", "by_id": "a2", "task": "t1", "status": "refusée", "note": "tests manquants"}]
        store.wj(store.state_path("u"), st)
        note, back = self.act("a1", do="mr_review", id="#7", verdict="approved")
        self.assertEqual(note, "")
        self.assertIn("déjà traitée", back)
        self.assertIn("refusée", back)
        self.assertEqual(proj()["mrs"][0]["status"], "refusée")                       # rien n'est modifié

    # -- pré-filtre des workflows
    def wf(self, **kw):
        return {**{"id": "w1", "name": "Affectation", "desc": "", "enabled": True, "allow_agent": False, "guard": "unassigned_todo",
                   "schedule": {"mode": "interval", "every": 30}, "steps": [{"kind": "ask", "who": "principal", "text": "Affecte"}]}, **kw}

    def test_garde_fausse_aucun_deroulement_aucun_appel_ni_journal(self):
        st = store.load("u")
        st["projects"][0]["workflows"] = [self.wf()]
        store.wj(store.state_path("u"), st)
        n_log = len(proj()["log"])
        with mock.patch.object(engine, "call_ai", lambda *a: self.fail("aucun appel IA attendu")):
            for trig in ("minuterie", "événement : Un bug est déclaré"):
                self.assertIsNone(engine.workflow_start("u", "p1", "w1", trig))
        p = proj()
        self.assertEqual((p.get("wf_runs", []), len(p["log"]), p["wf_state"]["w1"]["skips"]), ([], n_log, 2))
        self.assertEqual([s for s in self.spawned if s[0] == "wf_continue"], [])

    def test_garde_vraie_ou_declenchement_manuel_demarre(self):
        st = store.load("u")
        pr = st["projects"][0]
        pr["workflows"] = [self.wf()]
        pr["tasks"].append({"id": "t9", "parent": "", "title": "Orpheline", "desc": "", "who": "", "status": "à faire", "modules": [], "by": ""})
        store.wj(store.state_path("u"), st)
        self.assertTrue(engine.workflow_start("u", "p1", "w1", "minuterie"))        # une tâche à faire sans agent : le workflow se déroule
        st = store.load("u")
        st["projects"][0]["tasks"] = [x for x in st["projects"][0]["tasks"] if x["id"] != "t9"]
        st["projects"][0]["wf_runs"] = []
        store.wj(store.state_path("u"), st)
        self.assertTrue(engine.workflow_start("u", "p1", "w1", "utilisateur"))      # à la demande : jamais filtré

    def test_gardes(self):
        base = {"tasks": [{"id": "t1", "status": "à faire", "who": ""}, {"id": "t2", "status": "à faire", "who": "a2", "parent": "t1"}], "bugs": [], "mrs": []}
        self.assertFalse(prules.guard_met(base, "unassigned_todo"))                 # t1 est une tâche parente (on n'affecte pas un parent) ; t2 a un agent
        self.assertTrue(prules.guard_met({**base, "tasks": base["tasks"] + [{"id": "t3", "status": "à faire", "who": ""}]}, "unassigned_todo"))
        self.assertFalse(prules.guard_met({"tasks": [{"id": "a", "status": "à faire", "who": "", "bug": "b1"}]}, "unassigned_todo"))
        bug = {"id": "b1", "status": "ouvert"}
        self.assertTrue(prules.guard_met({"tasks": [], "bugs": [bug]}, "bug_to_plan"))
        self.assertFalse(prules.guard_met({"tasks": [{"id": "f", "bug": "b1", "who": "a2", "status": "à faire"}], "bugs": [bug]}, "bug_to_plan"))
        self.assertTrue(prules.guard_met({"tasks": [{"id": "f", "bug": "b1", "who": "", "status": "à faire"}], "bugs": [bug]}, "bug_to_plan"))
        self.assertTrue(prules.guard_met({"mrs": [{"status": "ouverte"}]}, "mr_open"))
        self.assertFalse(prules.guard_met({"mrs": [{"status": "fusionnée"}]}, "mr_open"))
        self.assertTrue(prules.guard_met({"tasks": [{"status": "à vérifier"}]}, "task_to_verify"))
        self.assertTrue(prules.guard_met({}, "") and prules.guard_met({}, "inconnue"))

    def test_lint_signale_un_pre_filtre_inconnu_ou_sans_effet(self):
        p = {"agents": [], "workflows": [self.wf(guard="zzz"), self.wf(id="w2", name="B", schedule={"mode": "off"}, events=[])]}
        texts = " ".join(i["text"] for i in prules.lint(p))
        self.assertIn("Pré-filtre inconnu", texts)
        self.assertIn("sans effet", texts)

    # -- appels d'outils natifs
    def test_prompt_natif_et_tools_attache(self):
        p = engine.snap("u", "p1")
        a = p["agents"][1]
        sp = engine.sys_prompt(p, a, native=True)
        self.assertEqual(sp.tools, (ai.NATIVE_TOOL,))
        self.assertIn("appelle l’outil `action`", sp)
        self.assertFalse(engine.sys_prompt(p, a).tools)
        self.assertEqual(sp.blocks[0].replace(engine.ACTION_HEAD_NATIVE, engine.ACTION_HEAD), engine.sys_prompt(p, a).blocks[0])   # seul l'en-tête des actions change

    def test_ask_propose_les_outils_au_service_sauf_si_desactives(self):
        seen = []
        with mock.patch.object(engine, "call_ai", lambda s, sy, m: seen.append(bool(sy.tools)) or "ok"):
            engine.ask("u", "p1", "a2", "bonjour", "Vous")
            st = store.load("u")
            st["services"][0]["tools_native"] = "off"
            store.wj(store.state_path("u"), st)
            engine.ask("u", "p1", "a2", "encore", "Vous")
        self.assertEqual(seen, [True, False])

    def serveur(self, handler):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                code, res = handler(self.path, body)
                b = json.dumps(res).encode()
                self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        sv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=sv.serve_forever, daemon=True).start()
        self.addCleanup(sv.shutdown)
        return "http://127.0.0.1:%d/v1" % sv.server_port

    def sys_natif(self):
        sp = ai.System.of(["a", "b"])
        sp.tools = (ai.NATIVE_TOOL,)
        return sp

    def test_anthropic_tool_use_devient_des_blocs_action(self):
        got = []

        def h(path, body):
            got.append(body)
            return 200, {"content": [{"type": "text", "text": "Je lis."}, {"type": "tool_use", "id": "1", "name": "action", "input": {"do": "read_file", "path": "a.py"}},
                                     {"type": "tool_use", "id": "2", "name": "action", "input": {"do": "note", "text": "é \"q\"\nligne"}}],
                         "stop_reason": "tool_use", "usage": {"input_tokens": 5, "output_tokens": 3}}
        r = ai.call_ai({"apiKey": "k", "url": self.serveur(h), "kind": "anthropic", "model": "m", "id": "sa"}, self.sys_natif(), [{"role": "user", "content": "x"}])
        self.assertEqual(got[0]["tools"][0]["name"], "action")
        self.assertEqual(got[0]["tools"][0]["input_schema"]["required"], ["do"])
        self.assertEqual(got[0]["tool_choice"], {"type": "auto"})
        clean, acts, errs = engine.parse_acts(r)
        self.assertEqual((clean, errs, r.tool_calls), ("Je lis.", [], 2))
        self.assertEqual(acts, [{"do": "read_file", "path": "a.py"}, {"do": "note", "text": "é \"q\"\nligne"}])     # JSON valide par construction (pas d'échappement à la main)

    def test_openai_tool_calls_devient_des_blocs_action(self):
        got = []

        def h(path, body):
            got.append(body)
            calls = [{"id": "c1", "type": "function", "function": {"name": "action", "arguments": json.dumps({"do": "list_files", "path": ""})}},
                     {"id": "c2", "type": "function", "function": {"name": "action", "arguments": "{pas du json"}}]
            return 200, {"choices": [{"message": {"content": None, "tool_calls": calls}, "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 5, "completion_tokens": 3}}
        r = ai.call_ai({"apiKey": "k", "url": self.serveur(h), "kind": "openai", "model": "m", "id": "so", "tools_native": "on"}, self.sys_natif(), [{"role": "user", "content": "x"}])
        self.assertEqual(got[0]["tools"][0]["function"]["name"], "action")
        self.assertEqual(got[0]["tool_choice"], "auto")
        clean, acts, errs = engine.parse_acts(r)
        self.assertEqual(acts, [{"do": "list_files", "path": ""}])
        self.assertEqual(len(errs), 1)                                              # un argument illisible est signalé à l'agent, jamais perdu en silence
        self.assertIn("JSON illisible", errs[0])

    def test_appel_tronque_signale_a_l_agent(self):
        h = lambda path, body: (200, {"content": [{"type": "tool_use", "id": "1", "name": "action", "input": {"do": "note", "text": "début"}}], "stop_reason": "max_tokens", "usage": {}})
        r = ai.call_ai({"apiKey": "k", "url": self.serveur(h), "kind": "anthropic", "model": "m", "id": "st"}, self.sys_natif(), [{"role": "user", "content": "x"}])
        clean, acts, errs = engine.parse_acts(r)
        self.assertEqual(len(acts), 1)
        self.assertTrue(any("pas refermé" in e for e in errs))

    def test_service_qui_refuse_les_outils_repli_en_texte(self):
        got = []

        def h(path, body):
            got.append("tools" in body)
            if "tools" in body:
                return 400, {"error": {"message": "tools is not supported by this model"}}
            return 200, {"choices": [{"message": {"content": "ok texte"}}], "usage": {}}
        sv = {"apiKey": "k", "url": self.serveur(h), "kind": "openai", "model": "m", "id": "sx", "tools_native": "on"}
        self.assertEqual(str(ai.call_ai(sv, self.sys_natif(), [{"role": "user", "content": "x"}])), "ok texte")
        self.assertIn("sx", ai.NATIVE_OFF)
        ai.call_ai(sv, self.sys_natif(), [{"role": "user", "content": "x"}])
        self.assertEqual(got, [True, False, False])                                 # un seul essai avec outils, puis plus jamais pour ce service

    def test_outils_desactives_par_le_service(self):
        got = []
        h = lambda path, body: got.append("tools" in body) or (200, {"choices": [{"message": {"content": "ok"}}], "usage": {}})
        ai.call_ai({"apiKey": "k", "url": self.serveur(h), "kind": "openai", "model": "m", "tools_native": "off"}, self.sys_natif(), [{"role": "user", "content": "x"}])
        self.assertEqual(got, [False])


class P1Perimetres(unittest.TestCase):
    """V1.10.0 — P1 : périmètres des modules, contrats d'interface, fusion automatique, contrôles inexécutables."""
    def setUp(self):
        reset()
        st = make_state()
        pr = st["projects"][0]
        pr["agents"].append({"id": "a3", "name": "Carl", "service": "s1", "role": "r2", "branch": "agent/carl", "canBug": False, "talk": [], "history": [], "notes": ""})
        pr["modules"] = [{"id": "m1", "name": "Socle", "desc": "Noyau", "owner": "a2", "paths": "scripts/core/**\ndocs/socle.md", "contract": "contracts/socle.md",
                          "contract_owner": "a3", "contract_state": "draft"},
                         {"id": "m2", "name": "Libre", "desc": ""}]
        pr["tasks"] = [{"id": "t1", "parent": "", "title": "Impl socle", "desc": "", "who": "a2", "status": "à faire", "modules": ["m1"], "by": ""},
                       {"id": "t2", "parent": "", "title": "Contrat socle", "desc": "", "who": "a3", "status": "à faire", "modules": ["m1"], "by": ""}]
        store.wj(store.state_path("u"), st)
        self.sp = mock.patch.object(engine, "spawn", lambda *a, **k: None)
        self.sp.start()

    def tearDown(self):
        self.sp.stop()

    def act(self, aid, **x):
        n, back = engine.do_act("u", "p1", aid, x, 0)
        return n, back or ""

    def test_motifs(self):
        m = perimeter.match
        self.assertTrue(m("scripts/core/a/b.gd", "scripts/core/**") and m("scripts/core/a.gd", "scripts/core/*.gd") and m("docs/x.md", "docs/") and m("project.godot", "project.godot"))
        self.assertFalse(m("scripts/core/a/b.gd", "scripts/core/*.gd") or m("scripts/other/a.gd", "scripts/core/**") or m("docsx/a", "docs/") or m("a.gd", ""))
        self.assertTrue(m("docs/sub/x.md", "docs") and not m("docsx/x.md", "docs"))
        self.assertEqual(perimeter.globs("a/**, b/\n# commentaire\n\n c.md "), ["a/**", "b/", "c.md"])

    def test_ecriture_hors_perimetre_refusee_avec_la_marche_a_suivre(self):
        n, back = self.act("a3", do="write_file", path="scripts/core/clock.gd", content="x", message="m")
        self.assertIn("Hors périmètre", back)
        self.assertIn("Socle", back)
        self.assertIn("Bob", back)
        self.assertIn("notify", back)
        n, back = self.act("a3", do="write_file", path="README.md", content="x", message="m")            # hors de tout module : libre
        self.assertNotIn("Hors périmètre", back)

    def test_proprietaire_et_agent_principal_peuvent_ecrire(self):
        for aid in ("a2", "a1"):
            n, back = self.act(aid, do="write_file", path="scripts/core/clock.gd", content="x", message="m")
            self.assertNotIn("Hors périmètre", back)

    def test_contrat_brouillon_reserve_au_redacteur_puis_fige_pour_tous(self):
        n, back = self.act("a2", do="write_file", path="contracts/socle.md", content="v1", message="m")
        self.assertIn("Contrat réservé", back)
        self.assertIn("Carl", back)
        n, back = self.act("a3", do="write_file", path="contracts/socle.md", content="# Contrat v1", message="docs: contrat")
        self.assertNotIn("Contrat", back.split(":")[0])
        n, back = self.act("a3", do="contract_freeze", module="Socle")
        self.assertIn("figé en version 1", back)
        p = proj()
        self.assertEqual((p["modules"][0]["contract_state"], p["modules"][0]["contract_ver"]), ("frozen", 1))
        self.assertTrue(any("FIGÉ en version 1" in i["text"] for i in next(a for a in p["agents"] if a["id"] == "a2")["inbox"]))   # le consommateur est prévenu
        for aid in ("a3", "a2"):                                                                               # figé : personne n'écrit, pas même le rédacteur
            n, back = self.act(aid, do="write_file", path="contracts/socle.md", content="v2", message="m")
            self.assertIn("Contrat figé", back)

    def test_unfreeze_exige_une_raison_previent_et_autorise_la_modification(self):
        self.act("a3", do="contract_freeze", module="Socle")
        n, back = self.act("a3", do="contract_unfreeze", module="Socle")
        self.assertIn("pourquoi", back)
        n, back = self.act("a2", do="contract_unfreeze", module="Socle", why="x")
        self.assertIn("seul le rédacteur", back)
        n, back = self.act("a3", do="contract_unfreeze", module="Socle", why="ajout d'un signal")
        self.assertIn("brouillon", back)
        self.assertEqual(proj()["modules"][0]["contract_state"], "draft")
        self.assertTrue(any("BROUILLON" in i["text"] for i in next(a for a in proj()["agents"] if a["id"] == "a2")["inbox"]))
        n, back = self.act("a3", do="contract_freeze", module="Socle")
        self.assertEqual(proj()["modules"][0]["contract_ver"], 2)                                               # +1 à chaque figeage
        self.assertIn("déjà figé", self.act("a3", do="contract_freeze", module="Socle")[1])
        self.assertIn("aucun module", self.act("a3", do="contract_freeze", module="Libre")[1])

    def test_tache_liee_a_un_contrat_brouillon_attend_sauf_celle_du_redacteur(self):
        p = proj()
        t1, t2 = p["tasks"]
        self.assertEqual(engine.deps_unmet(p, t1), ["le contrat du module « Socle » (à figer par Carl)"])
        self.assertEqual(engine.deps_unmet(p, t2), [])                                                           # le rédacteur écrit justement ce contrat
        self.act("a3", do="contract_freeze", module="Socle")
        p = proj()
        self.assertEqual(engine.deps_unmet(p, p["tasks"][0]), [])

    def test_actions_de_contrat_proposees_seulement_si_utiles(self):
        p = proj()
        self.assertTrue(engine.action_applies(p, p["agents"][2], "contract_freeze"))                             # Carl rédige un contrat
        self.assertTrue(engine.action_applies(p, p["agents"][0], "contract_unfreeze"))                           # l'agent principal aussi
        self.assertFalse(engine.action_applies(p, p["agents"][1], "contract_freeze"))
        p["modules"] = [m for m in p["modules"] if m["id"] != "m1"]
        self.assertFalse(engine.action_applies(p, p["agents"][2], "contract_freeze"))

    def test_prompt_et_contexte_montrent_perimetre_et_contrat(self):
        p = proj()
        line = perimeter.module_line(p, p["modules"][0])
        self.assertIn("propriétaire : Bob", line)
        self.assertIn("scripts/core/**", line)
        self.assertIn("contrat : contracts/socle.md (brouillon)", line)
        self.assertEqual(perimeter.module_line(p, p["modules"][1]), "- Libre : ")
        self.assertIn(line, engine.sys_prompt(p, p["agents"][1]))

    # -- fusion automatique
    def test_decision_de_fusion_automatique(self):
        d = perimeter.auto_merge_decision
        ok = [{"name": "t", "ok": True, "blocking": True}]
        p = {"merge_policy": "auto", "modules": [{"contract": "contracts/a.md"}], "protected": "project.godot"}
        self.assertEqual(d({}, ["a.gd"], ok), (False, ""))                                                       # politique par défaut : validation par un agent
        self.assertTrue(d(p, ["a.gd"], ok)[0])
        self.assertIn("aucun contrôle bloquant", d(p, ["a.gd"], [{"name": "t", "ok": True, "blocking": False}])[1])
        self.assertIn("pas verts", d(p, ["a.gd"], [{"name": "t", "ok": False, "blocking": True}])[1])
        self.assertIn("pas verts", d(p, ["a.gd"], ok, note="échec transmis")[1])
        self.assertIn("contracts/a.md", d(p, ["a.gd", "contracts/a.md"], ok)[1])                                  # contrat : toujours relu
        self.assertIn("project.godot", d(p, ["project.godot"], ok)[1])

    def mr(self, **kw):
        st = store.load("u")
        pr = st["projects"][0]
        pr["merge_policy"] = "auto"
        pr["mrs"] = [{**{"id": "r1", "n": 5, "from": "agent/bob", "to": "develop", "by": "Bob", "by_id": "a2", "task": "t1", "status": "ouverte", "git": True,
                         "checks": [{"name": "tests", "ok": True, "blocking": True}]}, **kw}]
        pr["tasks"][0]["status"] = "à vérifier"
        store.wj(store.state_path("u"), st)

    def test_fusion_automatique_sans_validateur(self):
        self.mr()
        merged = []
        with mock.patch.object(engine, "sync_mrs", lambda *a, **k: None), mock.patch.object(engine, "mr_files", lambda *a: ["scripts/core/a.gd"]), mock.patch.object(engine, "merge_mr", lambda u, pid, mid: merged.append(mid) or "Fusionnée."), \
                mock.patch.object(engine, "ask", lambda *a, **k: self.fail("aucun validateur attendu")), mock.patch.object(engine, "call_ai", lambda *a: self.fail("aucun appel IA")):
            engine.review_mr("u", "p1", "r1")
        p = proj()
        self.assertEqual((merged, p["mrs"][0].get("auto")), (["r1"], True))
        self.assertTrue(any("fusion automatique" in x["text"] for x in p["log"]))

    def test_fusion_automatique_refusee_pour_fichier_protege_ou_controle_rouge(self):
        self.mr()
        p = proj()
        with mock.patch.object(engine, "mr_files", lambda *a: ["contracts/socle.md"]):
            self.assertFalse(engine.auto_merge_try("u", "p1", p, p["mrs"][0]))
        self.assertTrue(any("validation par un agent" in x["text"] and "contracts/socle.md" in x["text"] for x in proj()["log"]))
        self.mr(checks=[{"name": "tests", "ok": False, "blocking": True}])
        p = proj()
        with mock.patch.object(engine, "mr_files", lambda *a: ["a.gd"]):
            self.assertFalse(engine.auto_merge_try("u", "p1", p, p["mrs"][0]))

    def test_verification_automatique_de_la_tache_apres_fusion_automatique(self):
        self.mr(status="fusionnée", auto=True)
        st = store.load("u")
        st["projects"][0]["task_check"] = "auto"
        store.wj(store.state_path("u"), st)
        with mock.patch.object(engine, "ask", lambda *a, **k: self.fail("aucun vérificateur attendu")), mock.patch.object(engine, "call_ai", lambda *a: self.fail("aucun appel IA")):
            engine.review_task("u", "p1", "t1")
        t = proj()["tasks"][0]
        self.assertEqual(t["status"], "terminée")
        self.assertEqual(t["reviewed"]["by"], "Application (fusion automatique)")

    # -- contrôles inexécutables
    def test_reconnaissance_des_controles_inexecutables(self):
        r = {"ok": False, "rc": 1, "secs": 0.1, "timed_out": False, "tail": "'godot' n’est pas reconnu en tant que commande interne ou externe"}
        self.assertTrue(engine.UNRUNNABLE.search(r["tail"]))
        self.assertTrue(engine.UNRUNNABLE.search("bash: godot: command not found"))
        self.assertFalse(engine.UNRUNNABLE.search("FAILED test_x: expected 3 got 4"))
        self.assertFalse(engine.UNRUNNABLE.search("Fichier de ressource introuvable dans le test"))


class P11Automatismes(unittest.TestCase):
    """V1.11.0 — affectation et correction automatiques, doublons, JSON tolérant, compteurs de cache."""
    def setUp(self):
        reset()
        st = make_state()
        pr = st["projects"][0]
        pr["auto_assign"] = "on"
        pr["modules"] = [{"id": "m1", "name": "Socle", "desc": "", "owner": "a2"}, {"id": "m2", "name": "Rendu", "desc": ""}]
        pr["tasks"] = []
        store.wj(store.state_path("u"), st)
        self.sp = mock.patch.object(engine, "spawn", lambda *a, **k: None)
        self.sp.start()

    def tearDown(self):
        self.sp.stop()

    def edit(self, fn):
        st = store.load("u")
        fn(st["projects"][0])
        store.wj(store.state_path("u"), st)

    def task(self, tid, title, **kw):
        t = {"id": tid, "parent": "", "title": title, "desc": "", "who": "", "status": "à faire", "modules": [], "by": ""}
        t.update(kw)
        self.edit(lambda p: p["tasks"].append(t))

    def who(self, tid):
        return next(t for t in proj()["tasks"] if t["id"] == tid).get("who")

    # -- affectation automatique
    def test_affectation_par_proprietaire_parent_puis_defaut(self):
        self.edit(lambda p: p.update(default_assignee="a1"))
        self.task("p0", "Parent", who="a2", status="en cours")
        self.task("t1", "Dans le socle", modules=["m1"])
        self.task("t2", "Sous-tâche", parent="p0")
        self.task("t3", "Sans rien")
        self.task("t4", "Parent sans agent")
        self.task("t5", "Enfant d'un parent sans agent", parent="t4")
        engine.auto_work("u", "p1")
        self.assertEqual([self.who(i) for i in ("t1", "t2", "t3", "t4", "t5")], ["a2", "a2", "a1", "a1", "a1"])   # les feuilles sont affectées ; le parent t4 prend l'agent de son unique sous-tâche (1.13.0)
        log = " ".join(x["text"] for x in proj()["log"])
        self.assertIn("propriétaire du module « Socle »", log)
        self.assertIn("responsable de la tâche parente", log)
        self.assertIn("agent par défaut du projet", log)

    def test_sans_proprietaire_ni_defaut_une_seule_alerte(self):
        self.task("t1", "Orpheline")
        engine.auto_work("u", "p1")
        engine.auto_work("u", "p1")
        self.assertEqual(self.who("t1"), "")
        self.assertEqual(sum("sans agent" in x["text"] for x in proj()["log"]), 1)

    def test_inactive_ne_fait_rien_et_agent_manuel_ignore(self):
        self.task("t1", "x y z", modules=["m1"])
        self.edit(lambda p: p.update(auto_assign="off"))
        engine.auto_work("u", "p1")
        self.assertEqual(self.who("t1"), "")
        self.edit(lambda p: (p.update(auto_assign="on"), p["agents"][1].update(mode="manual")))
        engine.auto_work("u", "p1")
        self.assertEqual(self.who("t1"), "")

    def test_bug_sans_tache_recoit_une_correction_affectee(self):
        def f(p):
            p["bugs"] = [{"id": "b1", "t": "Plantage au chargement", "d": "trace…", "sev": "majeur", "status": "ouvert", "by": "Alice", "modules": ["m1"], "ts": time.time() - 600},
                         {"id": "b2", "t": "Bug tout frais", "d": "", "sev": "mineur", "status": "ouvert", "by": "Alice", "modules": [], "ts": time.time()}]
        self.edit(f)
        engine.auto_work("u", "p1")
        p = proj()
        fix = [t for t in p["tasks"] if t.get("bug") == "b1"]
        self.assertEqual((len(fix), fix[0]["title"], fix[0]["who"], p["bugs"][0]["status"]), (1, "Corriger : Plantage au chargement", "a2", "en correction"))
        self.assertIn("Analyse la cause réelle", fix[0]["desc"])
        self.assertFalse([t for t in p["tasks"] if t.get("bug") == "b2"])                       # délai de grâce : l'agent peut créer lui-même sa tâche
        engine.auto_work("u", "p1")
        self.assertEqual(len([t for t in proj()["tasks"] if t.get("bug") == "b1"]), 1)         # une seule fois

    def test_bug_rouvert_apres_correction_recoit_une_nouvelle_tentative(self):
        self.task("c1", "Corriger : X", status="terminée", bug="b1")
        self.edit(lambda p: p.update(bugs=[{"id": "b1", "t": "X", "d": "", "sev": "mineur", "status": "rouvert", "by": "Alice", "modules": [], "ts": 0}]))
        engine.auto_work("u", "p1")
        self.assertIn("Corriger (nouvelle tentative 2) : X", [t["title"] for t in proj()["tasks"]])

    def test_bug_declare_porte_un_horodatage(self):
        b = rights.create_bug({"bugs": [], "tasks": [], "modules": []}, "t", by="x")
        self.assertTrue(time.time() - b["ts"] < 5)

    # -- doublons
    def act(self, aid, **x):
        n, back = engine.do_act("u", "p1", aid, x, 0)
        return n, back or ""

    def test_module_existant_refuse_a_la_proposition(self):
        n, back = self.act("a1", do="module", name="socle", desc="x")
        self.assertIn("existe déjà", back)
        self.assertEqual(len(proj()["modules"]), 2)

    def test_accepter_une_proposition_en_double_ferme_la_decision(self):
        d = engine.propose("u", "p1", proj()["agents"][0], "module", {"name": "Socle", "desc": "double"})
        engine.decide("u", "p1", d["id"], "accept")
        dd = next(x for x in proj()["decisions"] if x["id"] == d["id"])
        self.assertEqual(dd["status"], "acceptée")
        self.assertTrue(any("rien à créer" in x["text"] for x in proj()["log"]))
        self.assertEqual(len(proj()["modules"]), 2)

    def test_tache_semblable_refusee_sauf_si_distincte(self):
        self.task("t1", "Corriger durablement l'erreur de typage de l'adaptateur", who="a2", status="en cours", modules=["m1"])
        n, back = self.act("a1", do="task", title="Corriger l'erreur de typage de l'adaptateur d'environnement", modules=["Socle"], assignee="Bob")
        self.assertIn("Tâche semblable déjà ouverte", back)
        self.assertIn("distinct", back)
        self.assertEqual(len(proj()["tasks"]), 1)
        n, back = self.act("a1", do="task", title="Corriger l'erreur de typage de l'adaptateur d'environnement", modules=["Socle"], assignee="Bob",
                           distinct="cible le cast dans socle_visuel.gd, pas l'adaptateur")
        self.assertNotIn("semblable", n + back)
        self.assertTrue(len(proj()["tasks"]) == 2 or "Proposition enregistrée" in n + back)           # créée, ou proposée à l'utilisateur selon les droits du rôle

    def test_tache_semblable_ignoree_si_terminee_ou_autre_module(self):
        self.task("t1", "Corriger l'erreur de typage de l'adaptateur", status="terminée", modules=["m1"])
        self.task("t2", "Configurer le rendu de l'environnement lumineux", who="a2", modules=["m2"])
        self.assertIsNone(rights.similar_open_task(proj(), "Corriger l'erreur de typage de l'adaptateur", ["m1"]))
        self.assertIsNone(rights.similar_open_task(proj(), "Configurer le rendu de l'environnement lumineux", ["m1"]))
        self.assertIsNotNone(rights.similar_open_task(proj(), "Configurer le rendu de l'environnement lumineux", ["m2"]))
        self.assertIsNone(rights.similar_open_task(proj(), "Autre sujet complètement différent", []))

    # -- JSON tolérant
    def test_json_avec_retour_a_la_ligne_brut_est_accepte(self):
        raw = '```action\n{"do":"write_file","path":"a.gd","content":"ligne 1\nligne 2\tfin"}\n```'
        clean, acts, errs = engine.parse_acts(raw)
        self.assertEqual((errs, acts[0]["content"]), ([], "ligne 1\nligne 2\tfin"))
        clean, acts, errs = engine.parse_acts(ai.tool_block('{"do":"note","text":"a\nb"}'))
        self.assertEqual((errs, acts), ([], [{"do": "note", "text": "a\nb"}]))

    # -- cache
    def test_compteurs_de_cache_deepseek_et_openai(self):
        for field, us in (("DeepSeek", {"prompt_tokens": 1000, "completion_tokens": 10, "prompt_cache_hit_tokens": 800, "prompt_cache_miss_tokens": 200}),
                          ("OpenAI", {"prompt_tokens": 1000, "completion_tokens": 10, "prompt_tokens_details": {"cached_tokens": 800}})):
            h = lambda path, body, us=us: (200, {"choices": [{"message": {"content": "ok"}}], "usage": us})
            r = P0Fiabilite.serveur(self, h) if False else None
        # serveur factice minimal
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                b = json.dumps({"choices": [{"message": {"content": "ok"}}], "usage": H.us}).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        sv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=sv.serve_forever, daemon=True).start()
        self.addCleanup(sv.shutdown)
        s = {"apiKey": "k", "url": "http://127.0.0.1:%d/v1" % sv.server_port, "kind": "openai", "model": "m"}
        for us in ({"prompt_tokens": 1000, "completion_tokens": 10, "prompt_cache_hit_tokens": 800}, {"prompt_tokens": 1000, "completion_tokens": 10, "prompt_tokens_details": {"cached_tokens": 800}}):
            H.us = us
            r = ai.call_ai(s, "sys", [{"role": "user", "content": "x"}])
            self.assertEqual((r.usage["in"], r.usage["cache_read"]), (1000, 800))
        H.us = {"prompt_tokens": 1000, "completion_tokens": 10}
        self.assertNotIn("cache_read", ai.call_ai(s, "sys", [{"role": "user", "content": "x"}]).usage)

    def test_cout_avec_tarif_de_cache(self):
        svc = {"pin": "1", "pout": "2", "pcache": "0.25", "model": "m"}
        engine.record_usage("u", "p1", "a2", svc, {"in": 1000000, "out": 0, "cache_read": 800000})
        self.assertAlmostEqual(proj()["usage"]["cost"], 0.2 * 1 + 0.8 * 0.25, places=6)         # 200 000 au tarif plein + 800 000 au tarif du cache
        engine.record_usage("u", "p1", "a2", {"pin": "1", "pout": "0", "model": "m"}, {"in": 1000000, "out": 0, "cache_read": 800000})
        self.assertAlmostEqual(proj()["usage"]["cost"], 0.4 + 0.2 + 0.08, places=6)              # défaut : 10 % du tarif d'entrée


class P12Repartition(unittest.TestCase):
    """V1.12.0 — répartition des modules proposée par l'agent principal, copie des dossiers de cache dans les nouveaux espaces de travail."""
    def setUp(self):
        reset()
        st = make_state()
        pr = st["projects"][0]
        pr["modules"] = [{"id": "m1", "name": "Socle", "desc": "", "owner": ""}, {"id": "m2", "name": "Rendu", "desc": "", "owner": "a1"}, {"id": "m3", "name": "UI", "desc": ""}]
        store.wj(store.state_path("u"), st)
        self.spawned = []
        self.sp = mock.patch.object(engine, "spawn", lambda fn, *a, **k: self.spawned.append(fn.__name__))
        self.sp.start()

    def tearDown(self):
        self.sp.stop()

    def act(self, aid, **x):
        n, back = engine.do_act("u", "p1", aid, x, 0)
        return n or "", back or ""

    def modset(self):
        return [d for d in proj().get("decisions", []) if d["kind"] == "modset"]

    def test_proposition_en_un_lot_puis_acceptation(self):
        n, back = self.act("a1", do="module_set", why="selon les rôles", items=[{"module": "Socle", "owner": "Bob"}, {"module": "rendu", "owner": "aucun", "paths": "scripts/rendu/**"},
                                                                                {"module": "UI", "owner": "Bob"}])
        self.assertIn("répartition de 3 module(s)", n + back)
        d = self.modset()
        self.assertEqual((len(d), d[0]["status"], d[0]["payload"]["title"]), (1, "attente", "Répartition des modules (3)"))
        self.assertEqual([m.get("owner") for m in proj()["modules"]], ["", "a1", None])          # rien n'est appliqué avant la validation
        engine.decide("u", "p1", d[0]["id"], "accept")
        p = proj()
        self.assertEqual([m.get("owner") for m in p["modules"]], ["a2", "", "a2"])
        self.assertEqual(p["modules"][1]["paths"], "scripts/rendu/**")
        self.assertNotIn("paths", p["modules"][0])                                                   # « paths » absent : inchangé
        self.assertEqual(self.modset()[0]["status"], "acceptée")
        self.assertTrue(any("Répartition des modules acceptée" in x["text"] and "Socle → Bob" in x["text"] for x in p["log"]))
        self.assertIn("tick", self.spawned)

    def test_refus_ne_change_rien(self):
        self.act("a1", do="module_set", items=[{"module": "Socle", "owner": "Bob"}])
        with mock.patch.object(engine, "ask", lambda *a, **k: None):
            engine.decide("u", "p1", self.modset()[0]["id"], "refuse", note="non")
        self.assertEqual(proj()["modules"][0].get("owner"), "")
        self.assertEqual(self.modset()[0]["status"], "refusée")

    def test_reserve_a_l_agent_principal_et_erreurs_factuelles(self):
        self.assertIn("réservée à l'agent principal", self.act("a2", do="module_set", items=[{"module": "Socle", "owner": "Bob"}])[1])
        n, back = self.act("a1", do="module_set", items=[{"module": "Inconnu", "owner": "Bob"}, {"module": "Socle", "owner": "Zoé"}])
        self.assertIn("module inconnu", back)
        self.assertIn("agent inconnu « Zoé »", back)
        self.assertIn("Socle, Rendu, UI", back)
        self.assertIn("Alice, Bob", back)
        self.assertIn("items", self.act("a1", do="module_set")[1])
        self.assertEqual(self.modset(), [])

    def test_rien_a_changer_et_doublon_en_attente(self):
        n, back = self.act("a1", do="module_set", items=[{"module": "Rendu", "owner": "Alice"}])
        self.assertIn("Rien à changer", back)
        self.assertEqual(self.modset(), [])
        self.act("a1", do="module_set", items=[{"module": "Socle", "owner": "Bob"}])
        n, back = self.act("a1", do="module_set", items=[{"module": "Socle", "owner": "Bob"}])
        self.assertIn("déjà en attente", n + back)
        self.assertEqual(len(self.modset()), 1)

    def test_action_proposee_seulement_a_l_agent_principal(self):
        p = proj()
        self.assertTrue(engine.action_applies(p, p["agents"][0], "module_set"))
        self.assertFalse(engine.action_applies(p, p["agents"][1], "module_set"))
        self.assertIn("module_set", [engine._aname(l) for l in engine.ACTION_LINES])

    # -- cache copié dans les nouveaux espaces de travail
    def test_dossiers_de_cache_surs(self):
        import gitlocal
        self.assertEqual(gitlocal.parse_seed_dirs(".godot\n/etc\n../x\n.git\n.myteam/w\nbuild/cache, .godot\n# c"), [".godot", "build/cache"])
        self.assertEqual(gitlocal.parse_seed_dirs(""), [])
        self.assertEqual(len(gitlocal.parse_seed_dirs("\n".join("d%d" % i for i in range(9)))), 5)

    def test_copie_du_cache_depuis_l_integration_puis_la_racine(self):
        import gitlocal
        with tempfile.TemporaryDirectory() as root:
            lg = gitlocal.LocalGit(root)
            lg.seed_dirs = [".godot", "cache2"]
            wt = os.path.join(lg.wt_dir, "_integration")
            os.makedirs(os.path.join(wt, ".godot", "imported"))
            open(os.path.join(wt, ".godot", "imported", "a.scn"), "w").write("A")
            os.makedirs(os.path.join(root, "cache2"))
            open(os.path.join(root, "cache2", "b.bin"), "w").write("B")                               # absent de l'intégration : pris dans la racine
            new = os.path.join(lg.wt_dir, "hugo")
            os.makedirs(new)
            self.assertEqual(lg.seed(new), [".godot", "cache2"])
            self.assertEqual(open(os.path.join(new, ".godot", "imported", "a.scn")).read(), "A")
            self.assertEqual(open(os.path.join(new, "cache2", "b.bin")).read(), "B")
            open(os.path.join(new, ".godot", "imported", "a.scn"), "w").write("modifié")
            self.assertEqual(lg.seed(new), [])                                                         # déjà présent : jamais écrasé
            self.assertEqual(open(os.path.join(new, ".godot", "imported", "a.scn")).read(), "modifié")
            lg.seed_dirs = []
            other = os.path.join(lg.wt_dir, "jade")
            os.makedirs(other)
            self.assertEqual(lg.seed(other), [])                                                       # rien configuré : rien copié
            self.assertFalse(os.path.exists(os.path.join(other, ".godot")))


class P13Parentes(unittest.TestCase):
    """V1.13.0 — tâches parentes : responsable et statut automatiques (sans IA), jamais exécutées, task_split."""
    def setUp(self):
        reset()
        st = make_state()
        pr = st["projects"][0]
        pr["auto_assign"] = "on"
        pr["agents"].append({"id": "a3", "name": "Carl", "service": "s1", "role": "r2", "branch": "agent/carl", "canBug": False, "talk": [], "history": [], "notes": ""})
        pr["modules"] = [{"id": "m1", "name": "Socle", "desc": "", "owner": "a2"}, {"id": "m2", "name": "Rendu", "desc": ""}, {"id": "m3", "name": "UI", "desc": ""}]
        pr["tasks"] = []
        store.wj(store.state_path("u"), st)
        self.spawned = []
        self.sp = mock.patch.object(engine, "spawn", lambda fn, *a, **k: self.spawned.append(fn.__name__))
        self.sp.start()

    def tearDown(self):
        self.sp.stop()

    def edit(self, fn):
        st = store.load("u")
        fn(st["projects"][0])
        store.wj(store.state_path("u"), st)

    def task(self, tid, title, **kw):
        t = {"id": tid, "parent": "", "title": title, "desc": "", "who": "", "status": "à faire", "modules": [], "by": ""}
        t.update(kw)
        self.edit(lambda p: p.append if False else p["tasks"].append(t))

    def get(self, tid):
        return next(t for t in proj()["tasks"] if t["id"] == tid)

    def work(self):
        engine.auto_work("u", "p1")

    def test_regle_1_un_seul_module_avec_proprietaire(self):
        self.task("p", "Parent", modules=["m1"])
        self.task("c1", "Enfant 1", parent="p", who="a3")
        self.task("c2", "Enfant 2", parent="p", who="a1")                 # sous-tâches à des agents distincts : le propriétaire du module l'emporte
        self.work()
        self.assertEqual((self.get("p")["who"], self.get("p").get("agg_who")), ("a2", True))
        self.assertTrue(any("propriétaire du module « Socle »" in x["text"] for x in proj()["log"]))

    def test_regle_2_toutes_les_sous_taches_au_meme_agent(self):
        self.task("p", "Parent", modules=["m2"])                          # module sans propriétaire
        self.task("c1", "Enfant 1", parent="p", who="a3")
        self.task("c2", "Enfant 2", parent="p", who="a3")
        self.work()
        self.assertEqual(self.get("p")["who"], "a3")
        self.assertTrue(any("toutes ses sous-tâches sont affectées à Carl" in x["text"] for x in proj()["log"]))

    def test_regle_3_sous_taches_reparties_chef_de_projet(self):
        self.task("p", "Parent")                                          # aucun module
        self.task("c1", "Enfant 1", parent="p", who="a3")
        self.task("c2", "Enfant 2", parent="p", who="a2")
        self.work()
        self.assertEqual(self.get("p")["who"], "a1")                      # a1 = agent principal
        self.task("q", "Parent 2", modules=["m1", "m2"])                  # plusieurs modules : pas de règle 1
        self.task("d1", "x", parent="q", who="a3")
        self.task("d2", "y", parent="q", who="a2")
        self.work()
        self.assertEqual(self.get("q")["who"], "a1")

    def test_attend_qu_une_sous_tache_ait_un_agent_et_recalcule_si_deduit(self):
        self.task("p", "Parent")
        self.task("c1", "Enfant 1", parent="p", who="a3")
        self.task("c2", "Enfant 2", parent="p", status="terminée")        # pas d'agent : on attend (la feuille terminée n'est pas affectée)
        self.work()
        self.assertEqual(self.get("p")["who"], "")
        self.edit(lambda p: p["tasks"][2].update(who="a3"))
        self.work()
        self.assertEqual(self.get("p")["who"], "a3")
        self.edit(lambda p: p["tasks"][2].update(who="a2"))                # les sous-tâches se répartissent : le responsable déduit suit
        self.work()
        self.assertEqual(self.get("p")["who"], "a1")

    def test_responsable_choisi_a_la_main_est_conserve(self):
        self.task("p", "Parent", who="a2")
        self.task("c1", "Enfant 1", parent="p", who="a3")
        self.work()
        self.assertEqual((self.get("p")["who"], self.get("p").get("agg_who")), ("a2", None))

    def test_statut_deduit_des_sous_taches(self):
        self.task("p", "Parent")
        self.task("c1", "Enfant 1", parent="p", who="a2")
        self.task("c2", "Enfant 2", parent="p", who="a2")

        def st(a, b):
            self.edit(lambda p: (p["tasks"][1].update(status=a), p["tasks"][2].update(status=b)))
            self.work()
            return self.get("p")["status"]
        self.assertEqual(st("à faire", "à faire"), "à faire")
        self.assertEqual(st("en cours", "à faire"), "en cours")
        self.assertEqual(st("terminée", "à faire"), "en cours")           # travail entamé : la tâche parente l'est aussi
        self.assertEqual(st("à vérifier", "en cours"), "en cours")
        self.assertEqual(st("à vérifier", "terminée"), "à vérifier")
        self.assertEqual(st("à vérifier", "à vérifier"), "à vérifier")
        self.assertEqual(st("terminée", "terminée"), "terminée")
        self.assertEqual(st("en attente", "terminée"), "en cours")
        self.assertEqual(st("terminée", "à faire"), "en cours")            # une sous-tâche ajoutée ou rouverte rouvre la tâche parente

    def test_statuts_en_cascade_et_marquage(self):
        self.task("g", "Grand-parent")
        self.task("p", "Parent", parent="g")
        self.task("c", "Enfant", parent="p", who="a2", status="terminée")
        self.work()
        self.assertEqual((self.get("p")["status"], self.get("g")["status"]), ("terminée", "terminée"))   # un seul passage, de bas en haut
        self.assertTrue(self.get("g")["agg"] and self.get("p")["agg"] and not self.get("c").get("agg"))

    def test_marquage_des_parents_existants_meme_sans_affectation_automatique(self):
        self.task("p", "Ancien parent")
        self.task("c", "Enfant", parent="p", who="a2")
        self.edit(lambda p: p.update(auto_assign="off"))
        self.assertTrue(engine.agg_stale(proj()))
        self.work()
        self.assertTrue(self.get("p")["agg"])
        self.assertFalse(engine.agg_stale(proj()))
        self.assertEqual(self.get("p")["status"], "à faire")                # sans le réglage : aucun statut ni responsable automatique
        self.edit(lambda p: p["tasks"].pop(1))
        self.work()
        self.assertNotIn("agg", self.get("p"))

    def test_tache_parente_jamais_lancee_ni_comptee_comme_occupation_ni_verifiee(self):
        self.task("p", "Parent", who="a2", status="en cours", agg=True)
        self.task("c1", "Enfant en cours ailleurs", parent="p", who="a3", status="en cours")
        self.task("f", "Feuille de Bob", who="a2")
        self.edit(lambda p: p.update(autopilot="on"))
        p = proj()
        def run_task(*a, **k):
            pass
        with mock.patch.object(engine, "run_task", run_task):
            n = engine.dispatch("u", "p1", p, time.time())
        self.assertEqual(n, 1)                                             # Bob n'est pas « occupé » par la tâche parente
        self.assertIn("run_task", self.spawned)
        self.edit(lambda p: p["tasks"][0].update(status="à vérifier"))
        with mock.patch.object(engine, "ask", lambda *a, **k: self.fail("aucune vérification IA d'une tâche parente")), mock.patch.object(engine, "call_ai", lambda *a: self.fail("aucun appel IA")):
            engine.review_task("u", "p1", "p")
        self.assertFalse(self.get("p").get("reviewing"))

    def test_une_sous_tache_n_herite_pas_du_responsable_deduit(self):
        self.task("p", "Parent", who="a1", agg=True, agg_who=True)          # chef de projet par déduction
        self.task("c", "Nouvelle sous-tâche", parent="p")
        self.edit(lambda p: p.update(default_assignee="a3"))
        self.work()
        self.assertEqual(self.get("c")["who"], "a3")                       # agent par défaut, pas le chef de projet

    def test_finish_ignore_la_tache_parente_en_cours(self):
        self.task("p", "Parent", who="a2", status="en cours", agg=True)
        self.task("c", "Sa feuille", parent="p", who="a2", status="en cours", started=time.time())
        n, back = engine.do_act("u", "p1", "a2", {"do": "finish", "status": "blocked", "summary": "Quel format ?"}, 0)
        self.assertNotIn("plusieurs", (n or "") + (back or ""))
        self.assertEqual(self.get("c")["status"], "en attente")             # la bonne tâche est visée, sans identifiant

    # -- task_split
    def act(self, aid, **x):
        n, back = engine.do_act("u", "p1", aid, x, 0)
        return n or "", back or ""

    def test_task_split_reporte_le_travail_propre_dans_une_sous_tache(self):
        self.task("p", "Socle temps", desc="Écrire l'horloge et ses tests.", who="a2", modules=["m1"])
        n, back = self.act("a1", do="task_split", task="p")
        self.assertIn("Socle temps — travail propre", n + back)
        c = next(t for t in proj()["tasks"] if t["title"] == "Socle temps — travail propre")
        self.assertEqual((c["parent"], c["desc"], c["who"], c["modules"], c["status"]), ("p", "Écrire l'horloge et ses tests.", "a2", ["m1"], "à faire"))
        self.assertTrue(self.get("p")["agg"])
        self.assertIn("tick", self.spawned)
        self.assertIn("existe déjà", self.act("a1", do="task_split", task="p")[1])

    def test_task_split_droits_et_refus(self):
        self.task("p", "T", who="a2")
        self.task("q", "U", who="a3", status="en cours", running=True)
        self.task("r", "V", status="terminée")
        self.assertIn("seul l'agent principal ou le responsable", self.act("a3", do="task_split", task="p")[1])
        self.assertIn("en cours d'exécution", self.act("a1", do="task_split", task="q")[1])
        self.assertIn("terminée", self.act("a1", do="task_split", task="r")[1])
        self.assertIn("inconnue", self.act("a1", do="task_split", task="zzz")[1])
        n, back = self.act("a2", do="task_split", task="p")                  # le responsable peut découper sa tâche
        self.assertIn("travail propre", n + back)

    def test_task_split_affecte_pas_un_responsable_deduit(self):
        self.task("p", "T", who="a1", agg_who=True, agg=True)
        self.task("c", "Autre enfant", parent="p", who="a2")
        self.act("a1", do="task_split", task="p")
        c = next(t for t in proj()["tasks"] if t["title"].endswith("travail propre"))
        self.assertEqual(c["who"], "")

    def test_creation_d_une_sous_tache_marque_le_parent(self):
        pp = {"tasks": [{"id": "p", "parent": "", "title": "P", "status": "à faire", "who": "", "modules": []}], "modules": []}
        rights.create_task(pp, "Enfant", parent="p", by="x")
        self.assertTrue(pp["tasks"][0]["agg"])

    def test_action_proposee_au_principal_et_aux_responsables(self):
        self.task("p", "T", who="a2")
        p = proj()
        self.assertTrue(engine.action_applies(p, p["agents"][0], "task_split"))                  # proposée au seul agent principal (prompt stable, cache)
        self.assertFalse(engine.action_applies(p, p["agents"][1], "task_split"))
        self.assertFalse(engine.action_applies(p, p["agents"][2], "task_split"))
        self.assertIn("task_split", [engine._aname(l) for l in engine.ACTION_LINES])


class P14Qualite(unittest.TestCase):
    """V1.14.0 — lot P2 : escalades utiles, contrôle des textes de règles, bugs reproductibles."""
    def setUp(self):
        reset()
        st = make_state()
        pr = st["projects"][0]
        pr["tasks"] = [{"id": "t1", "parent": "", "title": "Réaligner le socle", "desc": "", "who": "a2", "status": "à vérifier", "modules": [], "by": "",
                        "result": "J'ai renommé les signaux.", "reviews": engine.MAX_REVIEWS - 1}]
        pr["bugs"] = [{"id": "b1", "t": "Plantage", "d": "trace", "sev": "mineur", "status": "ouvert", "by": "Bob", "modules": [], "ts": 0}]
        store.wj(store.state_path("u"), st)
        self.sp = mock.patch.object(engine, "spawn", lambda *a, **k: None)
        self.sp.start()

    def tearDown(self):
        self.sp.stop()

    def act(self, aid, **x):
        n, back = engine.do_act("u", "p1", aid, x, 0)
        return n or "", back or ""

    def esc(self):
        return [d for d in proj().get("decisions", []) if d.get("escalation") and d["status"] == "attente"]

    def refuse_once(self):
        st = store.load("u")
        st["projects"][0]["tasks"][0].update(status="à vérifier", reviews=engine.MAX_REVIEWS - 1)
        store.wj(store.state_path("u"), st)
        engine.apply_review("u", "p1", "t1", "Alice", "rejected", "il manque le test du signal heure")

    # -- escalade
    def test_escalade_apres_refus_montre_les_deux_avis_et_propose_de_valider(self):
        self.refuse_once()
        d = self.esc()
        self.assertEqual(len(d), 1)
        self.assertEqual(len(d[0]["options"]), 4)
        self.assertEqual(d[0]["options"][3], "Valider la tâche telle quelle")
        self.assertIn("Dernier motif du vérificateur : il manque le test du signal heure", d[0]["question"])
        self.assertIn("Compte rendu de l'agent : J'ai renommé les signaux.", d[0]["question"])
        self.assertEqual(d[0]["recommendation"], "Relancer la tâche")                  # 1re fois : relancer reste raisonnable
        self.refuse_once()
        d = self.esc()
        self.assertEqual(len(d), 1)                                                     # la décision en attente est remplacée, pas dupliquée
        self.assertIn("2-ème fois", d[0]["question"])
        self.assertEqual(d[0]["recommendation"], "Valider la tâche telle quelle")       # 2e fois : relancer ne règle rien

    def test_valider_telle_quelle_cloture_la_tache(self):
        self.refuse_once()
        d = self.esc()[0]
        engine.decide("u", "p1", d["id"], "answer", answer=d["options"][3], note="Ça me va")
        t = proj()["tasks"][0]
        self.assertEqual((t["status"], t["reviewed"]["by"]), ("terminée", "Vous"))
        self.assertIn("Ça me va", t["reviewed"]["note"])
        for k in ("esc_n", "blocked", "reviews"):
            self.assertNotIn(k, t)
        self.assertEqual(self.esc(), [])

    def test_escalade_sur_echec_technique_garde_ses_trois_options(self):
        pp = proj()
        d = engine.add_escalation(pp, pp["tasks"][0], "sa soumission a échoué 3 fois.")
        self.assertEqual(len(d["options"]), 3)
        self.assertEqual(d["recommendation"], "Relancer la tâche")

    # -- lint des textes
    def test_lint_doublons_et_references_inconnues(self):
        p = {"agents": [], "workflows": [], "instructions": [
            {"n": 1, "text": "Aucune tâche de code GDScript n'est livrée sans analyse Godot avant de soumettre une merge request.", "active": True},
            {"n": 2, "text": "Aucune tâche de code GDScript n'est livrée sans une analyse Godot avant de soumettre sa merge request.", "active": True},
            {"n": 3, "text": "Utilise `notify` puis `finish`, jamais `lancer_agent` ni `godot-check`.", "active": True},
            {"n": 4, "text": "Aucune tâche de code GDScript n'est livrée sans analyse Godot avant de soumettre une merge request.", "active": False}]}
        out = prules.lint(p, engine.known_actions())
        texts = [(i["where"], i["text"]) for i in out]
        self.assertTrue(any(w == "Instruction n°1" and "Instruction n°2" in t for w, t in texts))
        self.assertFalse(any("Instruction n°4" in w or "Instruction n°4" in t for w, t in texts))                # une instruction inactive n'est pas comparée
        refs = [t for w, t in texts if w == "Instruction n°3"]
        self.assertEqual(len(refs), 1)
        self.assertIn("lancer_agent", refs[0])                                                                    # notify et finish existent ; godot-check est un outil (kebab-case)
        self.assertFalse([i for i in prules.lint(p) if "n'est pas une action" in i["text"]])                       # sans liste des actions : pas de contrôle de référence

    # -- bugs
    def bug(self, **x):
        n, back = self.act("a1", do="bug", **x)
        p = proj()
        found = [b["d"] for b in p["bugs"] if b["t"] == x.get("title")] or [d["payload"]["desc"] for d in p.get("decisions", []) if d["kind"] == "bug"]
        return n + back, (found or [""])[-1]

    def test_bug_trop_vague_refuse_et_champs_assembles(self):
        msg, _ = self.bug(title="Erreur input_manager.md", desc="ça plante")
        self.assertIn("pas assez précis", msg)
        self.assertEqual([b["t"] for b in proj()["bugs"]], ["Plantage"])
        msg, desc = self.bug(title="Cast invalide", file="scripts/rendu/socle_visuel.gd:206", steps="Lancer SocleVisuel.tscn", expected="La scène se charge", actual="Erreur de typage", version="Godot 4.7.2")
        self.assertNotIn("pas assez précis", msg)
        for frag in ("Fichier / ligne : scripts/rendu/socle_visuel.gd:206", "Pour reproduire : Lancer SocleVisuel.tscn", "Attendu : La scène se charge", "Obtenu : Erreur de typage", "Version / environnement : Godot 4.7.2"):
            self.assertIn(frag, desc)
        msg, desc = self.bug(title="Bug décrit en prose", desc="Au chargement de la scène du personnage, le script du mannequin lève une erreur de typage sur le nœud racine.")
        self.assertNotIn("pas assez précis", msg)                                                                  # description étoffée : acceptée sans champs

    def test_statut_non_reproductible_exige_une_note(self):
        self.assertIn("non reproductible", rights.BUG_STATUS)
        self.assertIn("refusé", self.act("a1", do="bug_status", id="b1", status="non reproductible")[1])
        n, back = self.act("a1", do="bug_status", id="b1", status="non reproductible", note="Lancé 3 fois sur develop avec Godot 4.7.2 : aucune erreur.")
        b = proj()["bugs"][0]
        self.assertEqual(b["status"], "non reproductible")
        self.assertIn("Non reproductible (Alice) : Lancé 3 fois", b["d"])
        engine.auto_work("u", "p1")
        self.assertEqual(len(proj()["tasks"]), 1)                                                                  # un bug non reproductible ne reçoit pas de tâche de correction


class FakeLocal:
    """Faux serveur local : API d'Ollama (/api/*) et compatible OpenAI (/v1/chat/completions) sur 127.0.0.1."""
    def __init__(self, reject_from=False):
        self.models, self.requests, self.replies, self.pull_error = [], [], [], ""
        self.reject_from = reject_from
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

            def do_GET(self):
                if self.path == "/api/version":
                    return self.send(200, {"version": "0.9.9"})
                if self.path == "/api/tags":
                    return self.send(200, {"models": [{"name": n, "size": 2500000000, "details": {"parameter_size": "3.8B", "quantization_level": "Q4_K_M"}} for n in outer.models]})
                self.send(404, {})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
                outer.requests.append((self.path, body, dict(self.headers)))
                if self.path == "/api/pull":
                    lines = [{"status": "pulling manifest"}, {"status": "pulling abc", "total": 100, "completed": 50}]
                    lines.append({"error": outer.pull_error} if outer.pull_error else {"status": "success"})
                    if not outer.pull_error:
                        outer.models.append(body["model"] + ("" if ":" in body["model"] else ":latest"))
                    data = ("\n".join(json.dumps(x) for x in lines) + "\n").encode()
                    self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
                    return
                if self.path == "/api/create":
                    if outer.reject_from and "from" in body:
                        return self.send(400, {"error": "unknown field from"})
                    outer.models.append((body.get("model") or body.get("name")) + ":latest")
                    return self.send(200, {"status": "success"})
                if self.path == "/v1/chat/completions":
                    rep = outer.replies.pop(0) if outer.replies else "{}"
                    if isinstance(rep, tuple):
                        return self.send(rep[0], rep[1])
                    return self.send(200, {"choices": [{"message": {"content": rep}}], "usage": {"prompt_tokens": 120, "completion_tokens": 30}})
                self.send(404, {})
        self.sv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.sv.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % self.sv.server_port

    def close(self):
        self.sv.shutdown()


class P15Local(unittest.TestCase):
    """V1.15.0 — services locaux (Ollama et compatibles), modèle dédié aux analyses, panneau Modèles locaux."""
    def setUp(self):
        reset()
        self.fl = FakeLocal()
        self.addCleanup(self.fl.close)
        ai.JSON_OFF.clear()
        ai.NATIVE_OFF.clear()

    def svc(self, **kw):
        return {**{"id": "sl", "name": "Local test", "kind": "openai", "url": self.fl.url + "/v1", "model": "phi4-mini", "apiKey": ""}, **kw}

    # -- ai.py : service local
    def test_service_local_reconnu_cle_facultative_et_outils_coupes(self):
        self.assertTrue(all(ai.is_local({"kind": "openai", "url": u}) for u in ("http://localhost:11434/v1", "http://127.0.0.1:1234/v1")))
        self.assertTrue(ai.is_local({"url": "http://192.168.1.20:11434/v1", "local": "yes"}))                  # Ollama sur un autre PC : à cocher dans la fiche du service
        self.assertFalse(ai.is_local({"kind": "openai", "url": "http://192.168.1.20:11434/v1"}))              # une adresse privée peut être une passerelle d'entreprise : pas de supposition
        self.assertFalse(ai.is_local({"kind": "anthropic", "url": "http://localhost:8080"}))
        self.assertFalse(ai.is_local({"url": "https://api.deepseek.com"}))
        self.assertFalse(ai.native_ok({"kind": "openai", "url": "http://localhost:11434/v1", "id": "a"}))      # petit modèle : appels d'outils natifs coupés par défaut
        self.assertTrue(ai.native_ok({"kind": "openai", "url": "http://localhost:11434/v1", "id": "a", "tools_native": "on"}))
        self.assertTrue(ai.native_ok({"url": "https://api.x.com/v1", "id": "b"}))
        with self.assertRaises(store.Err):
            ai.call_ai({"url": "https://api.x.com/v1", "kind": "openai", "model": "m"}, "s", [{"role": "user", "content": "x"}])              # distant : clé obligatoire
        self.fl.replies.append("bonjour")
        r = ai.call_ai(self.svc(), "s", [{"role": "user", "content": "x"}])                                      # local : pas de clé
        self.assertEqual(str(r), "bonjour")
        self.assertNotIn("Authorization", self.fl.requests[-1][2])
        self.assertEqual(self.fl.requests[-1][1]["model"], "phi4-mini")

    def test_delai_long_pour_un_service_local(self):
        seen = []

        def post(req, direct=False, timeout=300):
            seen.append((direct, timeout))
            return {"choices": [{"message": {"content": "ok"}}], "usage": {}}
        with mock.patch.object(ai, "_post", post):
            ai.call_ai(self.svc(), "s", [{"role": "user", "content": "x"}])
            ai.call_ai(self.svc(timeout=42), "s", [{"role": "user", "content": "x"}])
            ai.call_ai({"kind": "openai", "url": "https://api.x.com/v1", "apiKey": "k", "model": "m"}, "s", [{"role": "user", "content": "x"}])
        self.assertEqual(seen, [(True, ai.LOCAL_TIMEOUT), (True, 42), (False, 300)])

    def test_mode_json_et_repli_si_le_serveur_le_refuse(self):
        self.fl.replies.append("{}")
        ai.call_ai(self.svc(), "s", [{"role": "user", "content": "x"}], json_mode=True)
        self.assertEqual(self.fl.requests[-1][1]["response_format"], {"type": "json_object"})
        self.fl.replies[:] = [(400, {"error": "response_format json_object is not supported"}), "{}"]
        r = ai.call_ai(self.svc(id="sj"), "s", [{"role": "user", "content": "x"}], json_mode=True)
        self.assertEqual(str(r), "{}")
        self.assertIn("sj", ai.JSON_OFF)
        self.fl.replies.append("{}")
        ai.call_ai(self.svc(id="sj"), "s", [{"role": "user", "content": "x"}], json_mode=True)
        self.assertNotIn("response_format", self.fl.requests[-1][1])                                                # mémorisé : plus jamais demandé à ce service

    # -- utility.py
    def test_extraction_du_json(self):
        x = utility.extract_json
        self.assertEqual(x('{"a": [1]}'), {"a": [1]})
        self.assertEqual(x('```json\n{"a": [1]}\n```'), {"a": [1]})
        self.assertEqual(x('Voici le résultat : {"a": [1]} Bonne journée.'), {"a": [1]})
        self.assertEqual(x('<think>je réfléchis {pas json}</think>{"a": []}'), {"a": []})
        self.assertEqual(x('{"a": "ligne 1\nligne 2"}'), {"a": "ligne 1\nligne 2"})
        self.assertIsNone(x("aucun json ici"))
        self.assertIsNone(x("[1, 2]"))

    def test_run_json_reprend_une_fois_puis_echoue_clairement(self):
        self.fl.replies[:] = ["je ne sais pas", '{"issues": []}']
        d, usage = utility.run_json(self.svc(), "analyse", "issues")
        self.assertEqual(d, {"issues": []})
        self.assertEqual(usage, {"in": 240, "out": 60})
        self.assertIn("[Correction]", self.fl.requests[-1][1]["messages"][-1]["content"])
        self.assertIn("ce n'est pas un objet JSON", self.fl.requests[-1][1]["messages"][-1]["content"])
        self.fl.replies[:] = ['{"autre": 1}', '{"autre": 2}']
        with self.assertRaises(store.Err) as c:
            utility.run_json(self.svc(), "analyse", "issues")
        self.assertIn("« issues » (liste) est absent", c.exception.msg)

    def test_reglages_du_modele_dedie(self):
        st = {"services": [self.svc()], "settings": {"utility": {"rules_check": "sl", "consolidate": "inconnu"}}}
        self.assertEqual(utility.service_for(st, "rules_check")["id"], "sl")
        self.assertIsNone(utility.service_for(st, "consolidate"))                                               # service supprimé : retour au comportement par défaut
        self.assertIsNone(utility.service_for(st, "assistant"))
        self.assertTrue(utility.fallback(st))
        st["settings"]["utility_fallback"] = False
        self.assertFalse(utility.fallback(st))

    # -- ollama.py
    def test_detection_modeles_et_erreur_claire(self):
        self.fl.models[:] = ["phi4-mini:latest"]
        d = ollama.detect(self.fl.url + "/v1")                                                                  # l'adresse du service (/v1) est acceptée
        self.assertEqual((d["ok"], d["version"], d["url"], d["models"]), (True, "0.9.9", self.fl.url, [{"name": "phi4-mini:latest", "size_gb": 2.5, "params": "3.8B", "quant": "Q4_K_M"}]))
        self.assertTrue(ollama.has_model(d["models"], "phi4-mini") and not ollama.has_model(d["models"], "phi4"))
        with self.assertRaises(store.Err) as c:
            ollama.detect("http://127.0.0.1:1")
        self.assertIn("injoignable", c.exception.msg)
        self.assertIn("https://ollama.com/download", c.exception.msg)

    def wait(self, pid):
        for _ in range(100):
            st = ollama.install_status(self.fl.url, pid)
            if st.get("done"):
                return st
            time.sleep(0.05)
        self.fail("installation non terminée")

    def test_installation_telecharge_puis_cree_le_modele_a_contexte_long(self):
        ollama.start_install(self.fl.url, "light")
        st = self.wait("light")
        self.assertEqual((st["error"], st["phase"], st["model"]), ("", "done", "myteam-phi4-mini-16k"))
        paths = [(p, b) for p, b, _ in self.fl.requests]
        self.assertEqual(paths[0][0], "/api/pull")
        self.assertEqual(paths[0][1]["model"], "phi4-mini")
        create = next(b for p, b in paths if p == "/api/create")
        self.assertEqual((create["model"], create["from"], create["parameters"]), ("myteam-phi4-mini-16k", "phi4-mini", {"num_ctx": 16384}))
        self.assertIn("myteam-phi4-mini-16k:latest", [m["name"] for m in ollama.models(self.fl.url)])

    def test_installation_saute_le_telechargement_si_le_modele_est_deja_la(self):
        self.fl.models[:] = ["phi4-mini:latest"]
        ollama.start_install(self.fl.url, "light")
        self.wait("light")
        self.assertNotIn("/api/pull", [p for p, _, _ in self.fl.requests])

    def test_installation_ancienne_api_et_echec_de_telechargement(self):
        self.fl.reject_from = True                                                                              # Ollama ancien : champ « from » refusé
        ollama.start_install(self.fl.url, "standard")
        st = self.wait("standard")
        self.assertEqual(st["error"], "")
        create = [b for p, b, _ in self.fl.requests if p == "/api/create"][-1]
        self.assertIn("PARAMETER num_ctx 16384", create["modelfile"])
        self.fl.pull_error = "espace disque insuffisant"
        ollama.start_install(self.fl.url, "comfort")
        st = self.wait("comfort")
        self.assertIn("espace disque insuffisant", st["error"])

    def test_materiel_et_preset_conseille(self):
        hw = ollama.hardware()
        self.assertEqual(set(hw), {"ram_gb", "gpu", "vram_gb"})
        r = ollama.recommend
        self.assertEqual((r({"vram_gb": 24}), r({"vram_gb": 8}), r({"vram_gb": 4}), r({"ram_gb": 32}), r({"ram_gb": 8}), r({})), ("comfort", "standard", "light", "standard", "light", "light"))

    def test_fiche_de_service_pour_un_preset(self):
        e = ollama.service_entry("http://localhost:11434/v1/", ollama.preset("standard"))
        self.assertEqual((e["url"], e["model"], e["apiKey"], e["tools_native"], e["proxy"], e["pin"], e["local"]), ("http://localhost:11434/v1", "myteam-qwen2.5-7b-16k", "", "off", "direct", "0", True))
        self.assertTrue(ai.is_local(e))
        self.assertEqual(ollama.derived_name("phi4", 16384), "myteam-phi4-16k")
        self.assertIsNone(ollama.preset("inconnu"))

    # -- engine : analyses confiées au modèle dédié
    def setup_projet(self, **p):
        st = make_state()
        pr = st["projects"][0]
        st["services"].append(self.svc())
        st["settings"] = {"utility": p.pop("utility", {})}
        pr.update(p)
        store.wj(store.state_path("u"), st)

    def test_analyse_des_regles_par_le_modele_dedie_sans_appel_d_agent(self):
        self.setup_projet(rules="Toute tâche est vérifiée par l'agent principal.\nAucune tâche n'est vérifiée.", utility={"rules_check": "sl"})
        self.fl.replies.append(json.dumps({"issues": [{"severity": "erreur", "where": "Règles", "text": "Deux règles se contredisent.", "suggestion": "Supprimer la seconde."}]}))
        with mock.patch.object(engine, "ask", lambda *a, **k: self.fail("aucun agent attendu")), mock.patch.object(engine, "spawn", lambda *a, **k: None):
            engine.rules_analysis("u", "p1", force=True)
        rr = proj()["rules_report"]
        self.assertEqual([(i["level"], i["text"]) for i in rr["ai"]], [("erreur", "Deux règles se contredisent.")])
        self.assertIn("modèle « Local test » : à confirmer", rr["ai_note"])
        self.assertEqual(rr["analyzing"], "")
        self.assertTrue(rr.get("ai_hash"))
        self.assertEqual(proj()["ledger"][-1]["agent"], "Assistant (Local test)")
        body = self.fl.requests[-1][1]
        self.assertEqual([m["role"] for m in body["messages"]], ["system", "user"])
        self.assertIn("UNIQUEMENT par un objet JSON", body["messages"][0]["content"])
        self.assertIn("FORMAT DE SORTIE", body["messages"][1]["content"])
        self.assertLess(len(body["messages"][0]["content"]), 600)                                                  # chemin léger : pas le prompt des agents (15 000 tokens et plus)
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertNotIn("tools", body)

    def test_repli_sur_l_agent_si_le_modele_dedie_echoue(self):
        self.setup_projet(rules="Règle une assez longue pour être analysée.", utility={"rules_check": "sl"})
        self.fl.replies[:] = ["pas du json", "toujours pas"]
        asked = []
        with mock.patch.object(engine, "ask", lambda *a, **k: asked.append(a[3][:20]) or ""), mock.patch.object(engine, "spawn", lambda *a, **k: None):
            engine.rules_analysis("u", "p1", force=True)
        self.assertEqual(len(asked), 1)                                                                          # l'agent du projet a pris le relais
        self.assertTrue(any("Modèle dédié « Local test » indisponible" in x["text"] for x in proj()["log"]))

    def test_sans_repli_l_analyse_s_arrete_avec_un_message(self):
        self.setup_projet(rules="Règle une assez longue pour être analysée.", utility={"rules_check": "sl"})
        st = store.load("u")
        st["settings"]["utility_fallback"] = False
        store.wj(store.state_path("u"), st)
        self.fl.replies[:] = ["x", "y"]
        with mock.patch.object(engine, "ask", lambda *a, **k: self.fail("pas de repli attendu")), mock.patch.object(engine, "spawn", lambda *a, **k: None):
            engine.rules_analysis("u", "p1", force=True)
        self.assertIn("Analyse impossible", proj()["rules_report"]["ai_note"])

    def test_aucun_reglage_comportement_par_defaut(self):
        self.setup_projet(rules="Règle une assez longue pour être analysée.", utility={})
        asked = []
        with mock.patch.object(engine, "ask", lambda *a, **k: asked.append(1) or ""), mock.patch.object(engine, "spawn", lambda *a, **k: None):
            engine.rules_analysis("u", "p1", force=True)
        self.assertEqual((len(asked), self.fl.requests), (1, []))

    def test_consolidation_par_le_modele_dedie_proposition_puis_application(self):
        ins = [{"id": "i1", "n": 1, "scope": "global", "text": "Écris les tests avant le code.", "by": "Vous", "d": "x", "active": True},
               {"id": "i2", "n": 2, "scope": "global", "text": "Les tests passent avant le code.", "by": "Vous", "d": "x", "active": True},
               {"id": "i3", "n": 3, "scope": "global", "text": "Ancienne décision ponctuelle.", "by": "Vous", "d": "x", "active": True}]
        self.setup_projet(instructions=ins, utility={"consolidate": "sl"})
        self.fl.replies.append(json.dumps({"items": [{"text": "Écris les tests avant le code.", "scope": "global", "replaces": [1, 2]}], "obsolete": [3]}))
        with mock.patch.object(engine, "ask", lambda *a, **k: self.fail("aucun agent attendu")), mock.patch.object(engine, "spawn", lambda *a, **k: None):
            engine.instr_consolidate("u", "p1")
        p = proj()
        self.assertTrue(all(i["active"] for i in p["instructions"]))                                              # rien n'est touché avant validation
        prop = p["instr_consol"]["proposal"]
        self.assertEqual((len(prop["items"]), prop["obsolete"], prop["by"]), (1, [3], "Local test"))
        self.assertIn("à valider", p["instr_consol"]["note"])
        engine.instr_consol_apply("u", "p1")
        p = proj()
        self.assertEqual([(i["n"], i["active"]) for i in p["instructions"][:3]], [(1, False), (2, False), (3, False)])
        self.assertTrue(any(i["active"] and i["text"] == "Écris les tests avant le code." for i in p["instructions"][3:]))
        self.assertIsNone(p["instr_consol"]["proposal"])

    def test_consolidation_proposition_ignoree(self):
        ins = [{"id": "i1", "n": 1, "scope": "global", "text": "Une instruction.", "by": "Vous", "d": "x", "active": True}]
        self.setup_projet(instructions=ins, utility={"consolidate": "sl"})
        self.fl.replies.append(json.dumps({"items": [{"text": "Autre", "scope": "global", "replaces": [1]}], "obsolete": []}))
        with mock.patch.object(engine, "spawn", lambda *a, **k: None):
            engine.instr_consolidate("u", "p1")
        engine.instr_consol_discard("u", "p1")
        p = proj()
        self.assertEqual((p["instr_consol"]["proposal"], p["instructions"][0]["active"], p["instr_consol"]["note"]), (None, True, "Proposition ignorée."))


class DependanceVersParente(unittest.TestCase):
    def projet(self):
        t = lambda i, parent="", deps=(), status="à faire": {"id": i, "title": i, "parent": parent, "deps": list(deps), "status": status}
        return {"tasks": [t("P", status="en cours"), t("F", "P", ["P"]), t("PF", "F", ["P"]), t("Q", deps=["P"])], "mrs": [], "modules": []}

    def test_dependance_vers_un_ancetre_ignoree(self):
        p = self.projet()
        self.assertEqual(engine.deps_unmet(p, p["tasks"][1]), [])
        self.assertEqual(engine.deps_unmet(p, p["tasks"][2]), [])

    def test_dependance_normale_conservee(self):
        p = self.projet()
        self.assertEqual(engine.deps_unmet(p, p["tasks"][3]), ["P"])


class P16Assistants(unittest.TestCase):
    """V1.16.0 — condensation des sorties d'outils (par pertinence) et assistant de dimensionnement de projet."""
    def setUp(self):
        reset()
        self.fl = FakeLocal()
        self.addCleanup(self.fl.close)
        ai.JSON_OFF.clear()
        self.spawned = []
        self.sp = mock.patch.object(engine, "spawn", lambda fn, *a, **k: self.spawned.append((fn.__name__, a)))
        self.sp.start()
        self.addCleanup(self.sp.stop)

    def svc(self, **kw):
        return {**{"id": "sl", "name": "Local test", "kind": "openai", "url": self.fl.url + "/v1", "model": "phi4-mini", "apiKey": ""}, **kw}

    def setup(self, utility=None, **p):
        st = make_state()
        st["services"].append(self.svc())
        st["services"].append({"id": "s9", "name": "SansClé", "kind": "openai", "url": "https://api.x.com/v1", "model": "m", "apiKey": ""})
        st["settings"] = {"utility": utility or {}}
        st["projects"][0].update(p)
        store.wj(store.state_path("u"), st)

    # -- condensation par pertinence
    def test_la_condensation_garde_l_erreur_perdue_au_milieu_du_bruit(self):
        noise = "\n".join("Importing asset %d of 900: Mannequin_%d.glb" % (i, i) for i in range(400))
        err = "ERROR: Cannot open file 'res://.godot/imported/Mannequin_F.glb-4a5b6c7d8e9f.scn'.\n   at: load (res://scenes/p.tscn:9)\n"
        raw = "Godot Engine v4.7.2\n" + err * 30 + noise + '\nSCRIPT ERROR: Parse Error: Could not find type "EnvironmentSource".\n   at: GDScript::reload (res://scripts/rendu/socle_visuel.gd:206)\n' \
              + "\n".join("step %d ok" % i for i in range(300)) + "\nExit code 1\n"
        import checks
        out = checks.compact(raw, 1200)
        self.assertLessEqual(len(out), 1400)
        self.assertIn("Parse Error: Could not find type", out)                                                   # un simple « fin de sortie » l'aurait perdue derrière les 300 lignes « ok »
        self.assertIn("socle_visuel.gd:206", out)
        self.assertIn("(×30)", out)                                                                              # 30 erreurs identiques (empreintes différentes) regroupées
        self.assertIn("Exit code 1", out)
        self.assertIn("[sortie condensée :", out)
        self.assertIn("ligne(s) omise(s)", out)
        self.assertNotIn("Importing asset 200", out)

    def test_la_condensation_ne_change_rien_sans_ligne_importante_ou_si_court(self):
        import checks
        plain = "".join("ligne %d\n" % i for i in range(5000))
        self.assertTrue(checks.compact(plain, 100).startswith("[…]"))                                           # comportement historique : fin de la sortie
        short = "FAIL test_a\nAssertionError: 1 != 2"
        self.assertEqual(checks.compact(short), short)

    # -- assistant : pur
    def test_normalisation_de_la_proposition(self):
        p = {"modules": [{"name": "socle"}], "agents": [{"name": "Hugo"}]}
        st = {"roles": [{"id": "r1", "name": "Chef de projet", "desc": ""}], "services": [{"id": "s1", "name": "Claude"}, {"id": "s2", "name": "DeepSeek"}]}
        d = {"summary": "x" * 900, "modules": [{"name": "Socle", "desc": "a"}, {"name": "ui", "desc": "b"}, {"name": "UI", "desc": "doublon"}], "roles": [{"name": "Chef de projet"}],
             "team": [{"role": "Chef de projet", "service": "claude", "count": 1}, {"role": "Dev Godot", "service": "DeepSeek V3", "count": 5}, {"role": "QA", "service": "inconnu", "count": "x"}],
             "tools": ["godot-check"], "skills": [{"name": "gdscript", "why": "typage"}]}
        r = assistant.normalize(p, st, d, 4)
        self.assertEqual(len(r["summary"]), 600)
        self.assertEqual([(m["name"], m["exists"]) for m in r["modules"]], [("Socle", True), ("ui", False)])
        self.assertEqual([x["name"] for x in r["roles"]], ["Dev Godot"])                                         # « Chef de projet » existe ; le rôle cité par l'équipe est ajouté
        self.assertEqual([(t["role"], t["role_id"], t["service_id"], t["count"]) for t in r["team"]], [("Chef de projet", "r1", "s1", 1), ("Dev Godot", "", "s2", 2)])   # 4 max − 1 existant = 3 : 1 puis 2
        self.assertEqual(r["tools"], [{"name": "godot-check", "why": ""}])
        self.assertEqual(r["skills"], [{"name": "gdscript", "why": "typage"}])

    def test_prompt_et_prenoms(self):
        st = store.load("u") if False else {"roles": [{"id": "r1", "name": "QA", "desc": "teste"}], "services": [{"id": "s1", "name": "Claude", "pros": "fort", "cons": "cher"}], "tools": [{"name": "godot-check"}]}
        pr = assistant.build_prompt({"modules": [{"name": "socle"}], "agents": [{"name": "Hugo", "role": "r1"}]}, st, "Un jeu 3D", 6)
        for frag in ("Un jeu 3D", "6 agents", "- QA : teste", "- socle", "- Hugo (QA)", "- Claude : fort | limites : cher", "- godot-check", "UNIQUEMENT par ce JSON"):
            self.assertIn(frag, pr)
        self.assertEqual(assistant.free_names({"agents": [{"name": "Camille"}, {"name": "louis"}]}, 2), ["Inès", "Hugo"])
        self.assertEqual(len(set(assistant.free_names({"agents": []}, 20))), 20)                                  # plus de prénoms libres : suffixes numériques

    # -- assistant : moteur
    PROP = {"summary": "Petite équipe", "modules": [{"name": "rendu", "desc": "Scène 3D"}, {"name": "auth", "desc": "existe"}], "roles": [{"name": "Développeur Godot", "desc": "GDScript"}],
            "team": [{"role": "Développeur Godot", "service": "Local test", "why": "code", "count": 2}, {"role": "Testeur QA", "service": "SansClé", "why": "tests", "count": 1}],
            "tools": [{"name": "godot-check", "why": "syntaxe"}], "skills": []}

    def test_proposition_par_le_modele_dedie_sans_creation(self):
        self.setup(utility={"assistant": "sl"})
        self.fl.replies.append(json.dumps(self.PROP))
        with mock.patch.object(engine, "ask", lambda *a, **k: self.fail("aucun agent attendu")):
            engine.assistant_size("u", "p1", "Un jeu de rôle 3D en Godot avec une équipe réduite.", 6)
        a = proj()["assistant"]
        self.assertEqual((a["status"], a["by"]), ("prêt", "Local test"))
        self.assertEqual([m["name"] for m in a["proposal"]["modules"]], ["rendu", "auth"])
        self.assertEqual(a["proposal"]["team"][0]["service_id"], "sl")
        self.assertEqual(len(proj()["agents"]), 2)                                                                # rien n'est créé avant « Appliquer »
        self.assertEqual(proj()["ledger"][-1]["agent"], "Assistant (Local test)")
        self.assertIn("Un jeu de rôle 3D", self.fl.requests[-1][1]["messages"][1]["content"])

    def test_repli_sur_l_agent_principal_sans_modele_dedie(self):
        self.setup(utility={})
        with mock.patch.object(engine, "ask", lambda *a, **k: "Voici : " + json.dumps(self.PROP)):
            engine.assistant_size("u", "p1", "Un jeu de rôle 3D en Godot avec une équipe réduite.", 6)
        a = proj()["assistant"]
        self.assertEqual((a["status"], a["by"]), ("prêt", "Alice"))

    def test_erreurs_de_l_assistant(self):
        self.setup(utility={})
        engine.assistant_size("u", "p1", "trop court", 6)
        self.assertEqual(proj()["assistant"]["status"], "erreur")
        self.assertIn("une ou deux phrases", proj()["assistant"]["note"])
        with mock.patch.object(engine, "ask", lambda *a, **k: "je ne sais pas"):
            engine.assistant_size("u", "p1", "Un jeu de rôle 3D en Godot avec une équipe réduite.", 6)
        self.assertIn("pas produit de proposition exploitable", proj()["assistant"]["note"])
        self.assertEqual(proj()["assistant"]["status"], "erreur")

    def prete(self):
        self.setup(utility={"assistant": "sl"})
        self.fl.replies.append(json.dumps(self.PROP))
        engine.assistant_size("u", "p1", "Un jeu de rôle 3D en Godot avec une équipe réduite.", 6)

    def test_application_de_la_selection(self):
        self.prete()
        pr = proj()["assistant"]["proposal"]
        engine.assistant_apply("u", "p1", {"modules": [0, 1, 99, "x"], "roles": [0], "team": [{"i": 0, "service": "sl"}, {"i": 1, "service": "s9"}, {"i": 7, "service": "sl"}]})
        p, st = proj(), store.load("u")
        self.assertEqual([m["name"] for m in p["modules"]], ["Auth", "rendu"])                                    # « auth » existait : ignoré
        role = next(r for r in st["roles"] if r["name"] == "Développeur Godot")
        self.assertEqual(role["caps"], dict(rights._BASE))
        new = [a for a in p["agents"] if a["id"] not in ("a1", "a2")]
        self.assertEqual(len(new), 2)                                                                              # 2 × Développeur Godot ; le QA sans clé API est ignoré
        self.assertEqual({a["role"] for a in new}, {role["id"]})
        self.assertEqual([(a["service"], a["mode"], a["canBug"], a["state"]) for a in new], [("sl", "api", False, "actif")] * 2)
        self.assertEqual(len({a["name"] for a in new}), 2)
        self.assertTrue(all(a["branch"] == "agent/" + assistant.slug(a["name"]) for a in new))
        self.assertEqual(sorted(x[1][2] for x in self.spawned if x[0] == "onboard"), sorted(a["id"] for a in new))
        self.assertEqual(p["assistant"]["status"], "appliqué")
        self.assertIn("service « SansClé » n'a pas de clé API", p["assistant"]["note"])
        self.assertTrue(any("Assistant de dimensionnement appliqué" in x["text"] for x in p["log"]))
        self.assertEqual(p["mainId"], "a1")                                                                        # le chef de projet existant reste principal

    def test_premier_agent_chef_de_projet_devient_principal(self):
        self.setup(utility={"assistant": "sl"}, agents=[], mainId="")
        self.fl.replies.append(json.dumps({"summary": "", "modules": [], "roles": [], "team": [{"role": "Développeur back-end", "service": "Local test", "count": 1}, {"role": "Chef de projet", "service": "Local test", "count": 1}]}))
        engine.assistant_size("u", "p1", "Un petit outil de gestion de tickets pour une équipe.", 4)
        # pas d'agent API ni de principal : le modèle dédié suffit
        self.assertEqual(proj()["assistant"]["status"], "prêt")
        engine.assistant_apply("u", "p1", {"team": [{"i": 0, "service": "sl"}, {"i": 1, "service": "sl"}]})
        p, st = proj(), store.load("u")
        lead = next(a for a in p["agents"] if a["id"] == p["mainId"])
        self.assertEqual(next(r["name"] for r in st["roles"] if r["id"] == lead["role"]), "Chef de projet")

    def test_application_refusee_sans_proposition_prete_puis_abandon(self):
        self.setup(utility={})
        engine.assistant_apply("u", "p1", {"modules": [0]})
        self.assertEqual(len(proj()["modules"]), 1)
        self.prete()
        engine.assistant_discard("u", "p1")
        self.assertNotIn("assistant", proj())
        engine.assistant_apply("u", "p1", {"modules": [0]})
        self.assertEqual(len(proj()["modules"]), 1)

    # -- résumé indicatif des sorties volumineuses
    def test_resume_indicatif_du_modele_dedie(self):
        self.setup(utility={"logs": "sl"})
        a = {"id": "a2", "name": "Bob"}
        self.assertEqual(engine.logs_summary("u", "p1", a, "godot-check", "court"), "")                          # sortie courte : aucun appel
        self.fl.replies.append(json.dumps({"summary": ["Type EnvironmentSource introuvable", "Même cause 30 fois"]}))
        txt = engine.logs_summary("u", "p1", a, "godot-check", "ERROR: x\n" * 400)
        self.assertIn("Résumé indicatif du modèle « Local test »", txt)
        self.assertIn("- Type EnvironmentSource introuvable", txt)
        self.assertEqual(self.fl.requests[-1][1]["messages"][0]["role"], "system")
        self.fl.replies[:] = ["pas du json"]
        self.assertEqual(engine.logs_summary("u", "p1", a, "godot-check", "ERROR: x\n" * 400), "")               # le moindre problème : la sortie condensée suffit
        self.setup(utility={})
        self.assertEqual(engine.logs_summary("u", "p1", a, "godot-check", "ERROR: x\n" * 400), "")

    def test_taches_du_modele_dedie(self):
        self.assertEqual([t[0] for t in utility.TASKS], ["rules_check", "consolidate", "rules_fix", "assistant", "logs"])


if __name__ == "__main__":
    unittest.main()
