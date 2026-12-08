"""Export / import d'un projet entre deux instances (transfer.py) : modes complet et « projet seul », services et rôles
réutilisés ou créés (nom suivi d'un chiffre), validation, atomicité et routes HTTP (aucun réseau réel, aucune clé)."""
import copy
import json
import os
import tempfile
import threading
import unittest

os.environ.setdefault("APM_DATA", tempfile.mkdtemp())

import store  # noqa: E402
import transfer  # noqa: E402

CAPS = {"subtask": "free", "task_top": "approve", "module": "approve", "bug": "free", "bug_update": "free", "bug_verify": "no", "mr_review": "no", "link": "free"}


def source_state():
    """Instance « source » : 2 services IA, 3 rôles, un projet avec 3 agents, des tâches dans tous les états, des bugs, des MR, des décisions."""
    ag = lambda i, n, sv, ro, **k: {**dict(id=i, name=n, service=sv, role=ro, branch="agent/" + n.lower(), canBug=False, talk=[], history=[{"role": "user", "content": "salut"}],
                                         notes="mes notes", state="actif", work=0, source="github", mode="api", session="s-1"), **k}
    return {
        "services": [
            {"id": "sv1", "name": "Claude", "kind": "anthropic", "url": "https://api.anthropic.com/v1", "model": "claude-sonnet-4-6", "apiKey": "KEY-A", "pros": "fort", "cons": "cher"},
            {"id": "sv2", "name": "Mistral", "kind": "openai", "url": "https://api.mistral.ai/v1", "model": "mistral-small-latest", "apiKey": "KEY-M"},
            {"id": "sv3", "name": "Inutilisé", "kind": "openai", "url": "https://x", "model": "m", "apiKey": "KEY-X"},
        ],
        "roles": [
            {"id": "r1", "name": "Chef de projet", "desc": "Coordonne", "caps": dict(CAPS, mr_review="free"), "tools": {"t1": True}},
            {"id": "r2", "name": "Architecte", "desc": "Définit l'architecture", "caps": dict(CAPS)},
            {"id": "r3", "name": "Testeur QA", "desc": "Teste", "caps": dict(CAPS)},
            {"id": "r4", "name": "Rôle non utilisé", "desc": "x", "caps": dict(CAPS)},
        ],
        "tools": [{"id": "t1", "name": "outil"}],
        "projects": [
            {"id": "other", "name": "Autre projet", "agents": [], "tasks": []},
            {"id": "p1", "name": "Demo", "open": True, "desc": "Un projet", "rules": "- [langue] Réponds en français", "spec": "# Spéc", "mainId": "a1",
             "localdir": "C:\\travail\\demo", "repo": {"url": "https://github.com/x/y", "branch": "main", "token": "ghp_SECRET"}, "autonomy": "balanced",
             "agents": [ag("a1", "Alice", "sv1", "r1"), ag("a2", "Bob", "sv2", "r2", source="local"), ag("a3", "Carl", "sv1", "r3", state="suspendu")],
             "tasks": [
                 {"id": "t1", "title": "Faite", "status": "terminée", "who": "a1", "modules": ["m1"]},
                 {"id": "t2", "title": "En cours", "status": "en cours", "who": "a2", "running": True, "started": 5, "touched": 6, "reviews": 1, "result": "ok"},
                 {"id": "t3", "title": "À vérifier", "status": "à vérifier", "who": "a3", "result": "fini"},
                 {"id": "t4", "title": "À faire", "status": "à faire", "who": "a2", "retry_at": 123},
                 {"id": "t5", "title": "Bloquée", "status": "en attente", "who": "a1", "blocked": "d1", "parent": "t1"},
             ],
             "bugs": [{"id": "b1", "t": "Bug A", "status": "en correction", "by": "Carl", "modules": ["m1"]}, {"id": "b2", "t": "Bug B", "status": "corrigé"},
                      {"id": "b3", "t": "Bug C", "status": "vérifié"}, {"id": "b4", "t": "Bug D", "status": "ouvert"}],
             "modules": [{"id": "m1", "name": "Noyau"}],
             "mrs": [{"id": "mr1", "n": 3, "from": "agent/bob", "to": "release/1", "by": "Bob", "by_id": "a2", "status": "ouverte"},
                     {"id": "mr2", "n": 2, "from": "agent/carl", "to": "release/1", "by": "Carl", "by_id": "a3", "status": "fusionnée"}],
             "conflicts": [{"id": "c1", "status": "ouvert"}, {"id": "c2", "status": "résolu"}],
             "decisions": [{"id": "d1", "kind": "question", "status": "attente"}, {"id": "d2", "kind": "task", "status": "acceptée"}],
             "instructions": [{"id": "i1", "n": 1, "scope": "role:Architecte", "text": "Dessine d'abord", "active": True}, {"id": "i2", "n": 2, "scope": "global", "text": "Sois bref", "active": True}],
             "workflows": [{"id": "w1", "name": "Revue", "steps": [{"id": "s1", "kind": "ask", "who": "agent:a2", "text": "relis"}, {"id": "s2", "kind": "ask", "who": "role:r3", "text": "teste"},
                                                                     {"id": "s3", "kind": "ask", "who": "principal", "text": "valide"}, {"id": "s4", "kind": "ask", "who": "agent:a1", "text": "x"}]}],
             "log": [{"d": "x", "from": "Vous", "to": "Alice", "text": "bonjour"}], "commits": [], "releases": [{"id": "rl1", "version": "1.0.0"}],
             "pending": [{"id": "pp"}], "locks": [{"path": "a"}], "lock_wait": [{"x": 1}], "wf_runs": [{"id": "run"}], "wf_state": {"w1": 1}, "usage": {"calls": 3, "cost": 1.5},
             "ledger": [{"x": 1}], "cycle": {"version": "1.1.0", "branch": "release/1.1.0"}, "releasing": True, "autopilot": "on"},
        ],
    }


def target_state():
    """Instance « cible » vide (compte tout neuf)."""
    return {"services": [], "roles": [], "tools": [], "projects": []}


def exp(st, mode="full", **k):
    return transfer.export_bundle(st, "p1", mode, **k)


def proj_by_name(st, name):
    return next(p for p in st["projects"] if p["name"] == name)


class Export(unittest.TestCase):
    def test_complet(self):
        b = exp(source_state())
        self.assertEqual((b["format"], b["schema"], b["mode"]), (transfer.FORMAT, transfer.SCHEMA, "full"))
        p = b["project"]
        self.assertEqual([a["name"] for a in p["agents"]], ["Alice", "Bob", "Carl"])
        self.assertEqual(p["agents"][0]["history"], [{"role": "user", "content": "salut"}])
        self.assertEqual(sorted(s["id"] for s in b["services"]), ["sv1", "sv2"])          # le service non utilisé n'est pas exporté
        self.assertEqual(sorted(r["id"] for r in b["roles"]), ["r1", "r2", "r3"])        # ni le rôle non utilisé
        self.assertNotIn("tools", next(r for r in b["roles"] if r["id"] == "r1"))        # les droits d'outils sont propres à l'instance
        self.assertEqual(p["localdir"], "")
        self.assertEqual(b["services"][0]["apiKey"], "KEY-A")
        self.assertEqual(p["repo"]["token"], "ghp_SECRET")
        self.assertEqual(p["tasks"][1]["status"], "en cours")                             # export fidèle : l'adaptation se fait à l'import
        json.dumps(b)

    def test_sans_secrets(self):
        b = exp(source_state(), with_secrets=False)
        self.assertEqual({s["apiKey"] for s in b["services"]}, {""})
        self.assertEqual(b["project"]["repo"]["token"], "")
        self.assertNotIn("KEY-A", json.dumps(b))
        self.assertNotIn("ghp_SECRET", json.dumps(b))

    def test_n_exporte_pas_les_references_internes_ni_ne_modifie_la_source(self):
        st = source_state()
        st["projects"][1]["_roles"], st["projects"][1]["_tools"] = st["roles"], st["tools"]
        before = copy.deepcopy(st)
        b = exp(st, "project")
        self.assertNotIn("_roles", b["project"])
        self.assertEqual(st, before)

    def test_projet_seul(self):
        b = exp(source_state(), "project")
        p = b["project"]
        self.assertEqual((p["agents"], p["mainId"], b["services"]), ([], "", []))
        t = {x["id"]: x for x in p["tasks"]}
        self.assertEqual([t[i]["status"] for i in ("t1", "t2", "t3", "t4", "t5")], ["terminée", "en attente", "en attente", "à faire", "en attente"])
        self.assertTrue(all(x["who"] == "" for x in p["tasks"]))
        for k in ("running", "started", "touched", "reviews", "retry_at", "blocked"):
            self.assertTrue(all(k not in x for x in p["tasks"]), k)
        self.assertEqual(t["t2"]["result"], "ok")                                          # le compte rendu est conservé
        self.assertEqual([x["status"] for x in p["bugs"]], ["ouvert", "corrigé", "vérifié", "ouvert"])
        self.assertEqual([m["status"] for m in p["mrs"]], ["annulée", "fusionnée"])
        self.assertEqual([c["status"] for c in p["conflicts"]], ["abandonné", "résolu"])
        self.assertEqual([d["id"] for d in p["decisions"]], ["d2"])
        self.assertEqual((p["pending"], p["locks"], p["wf_runs"], p["ledger"], p["releasing"]), ([], [], [], [], False))
        for k in ("usage", "wf_state"):
            self.assertNotIn(k, p)
        self.assertEqual(p["cycle"]["version"], "1.1.0")                                   # la release en cours reste
        self.assertEqual(len(p["log"]), 1)
        self.assertEqual([s["who"] for s in p["workflows"][0]["steps"]], ["role:r2", "role:r3", "principal", "role:r1"])
        self.assertEqual(sorted(r["id"] for r in b["roles"]), ["r1", "r2", "r3"])          # les rôles cités par les workflows suivent
        ch = b["stats"]["changed"]
        self.assertEqual((ch["tasks"], ch["bugs"], ch["mrs"], ch["conflicts"], ch["decisions"]), (2, 1, 1, 1, 1))
        self.assertEqual((b["stats"]["counts"]["tasks"], b["stats"]["counts"]["agents"], b["stats"]["agents_left_out"]), (5, 0, 3))

    def test_erreurs(self):
        with self.assertRaises(ValueError):
            transfer.export_bundle(source_state(), "nope", "full")
        with self.assertRaises(ValueError):
            transfer.export_bundle(source_state(), "p1", "autre")


class ImportComplet(unittest.TestCase):
    def test_vers_instance_vide(self):
        b, tgt = exp(source_state()), target_state()
        rep = transfer.import_bundle(tgt, b)
        self.assertEqual([x["name"] for x in tgt["services"]], ["Claude", "Mistral"])
        self.assertEqual([x["name"] for x in tgt["roles"]], ["Chef de projet", "Architecte", "Testeur QA"])
        self.assertTrue(all(x["action"] == "created" for x in rep["services"] + rep["roles"]))
        p = tgt["projects"][0]
        self.assertEqual((p["name"], rep["project"]["renamed"]), ("Demo", False))
        self.assertNotEqual(p["id"], "p1")
        svc, rol = {s["id"] for s in tgt["services"]}, {r["id"] for r in tgt["roles"]}
        self.assertTrue(all(a["service"] in svc and a["role"] in rol for a in p["agents"]))
        self.assertEqual([next(s["name"] for s in tgt["services"] if s["id"] == a["service"]) for a in p["agents"]], ["Claude", "Mistral", "Claude"])
        self.assertEqual([next(r["name"] for r in tgt["roles"] if r["id"] == a["role"]) for a in p["agents"]], ["Chef de projet", "Architecte", "Testeur QA"])
        self.assertEqual(p["mainId"], "a1")                                                # les ids internes du projet sont conservés
        self.assertEqual(p["agents"][0]["history"][0]["content"], "salut")
        self.assertEqual(p["agents"][0]["notes"], "mes notes")
        self.assertEqual(tgt["services"][0]["apiKey"], "KEY-A")
        self.assertEqual(p["repo"]["token"], "ghp_SECRET")
        wf = p["workflows"][0]["steps"]
        self.assertEqual([s["who"] for s in wf[:2]], ["agent:a2", "role:" + next(r["id"] for r in tgt["roles"] if r["name"] == "Testeur QA")])
        self.assertTrue(set(wf[1]["who"][5:]) <= set("".join(rol)))

    def test_execution_en_cours_neutralisee(self):
        tgt = target_state()
        rep = transfer.import_bundle(tgt, exp(source_state()))
        p = tgt["projects"][0]
        t = {x["id"]: x for x in p["tasks"]}
        self.assertEqual((t["t2"]["status"], t["t2"].get("resume"), "running" in t["t2"]), ("à faire", True, False))
        self.assertNotIn("retry_at", t["t4"])
        self.assertEqual(t["t3"]["status"], "à vérifier")                                  # en mode complet, rien d'autre ne change de statut
        self.assertEqual(p["autopilot"], "off")
        self.assertEqual((p["pending"], p["locks"], p["lock_wait"], p["releasing"]), ([], [], [], False))
        self.assertEqual(p["localdir"], "")
        self.assertEqual(p["conflicts"][0]["status"], "pause")
        self.assertEqual([(a["state"], a["work"], "session" in a) for a in p["agents"]], [("actif", 0, False)] * 3)
        self.assertEqual(p["agents"][1]["source"], "local")                                 # conservé, mais signalé
        self.assertTrue(any("Répertoire local" in n for n in rep["notes"]))
        self.assertTrue(any("Lancement automatique" in n for n in rep["notes"]))
        self.assertEqual(p["usage"]["calls"], 3)                                            # les coûts du projet suivent le projet
        self.assertEqual(p["cycle"]["branch"], "release/1.1.0")

    def test_service_identique_reutilise(self):
        tgt = target_state()
        tgt["services"].append({"id": "x1", "name": "Mon Claude", "kind": "anthropic", "url": "https://api.anthropic.com/v1/", "model": "claude-sonnet-4-6", "apiKey": "KEY-A"})
        rep = transfer.import_bundle(tgt, exp(source_state()))
        self.assertEqual([s["name"] for s in tgt["services"]], ["Mon Claude", "Mistral"])
        self.assertEqual([(x["action"], x["as"]) for x in rep["services"]], [("reused", "Mon Claude"), ("created", "Mistral")])
        p = tgt["projects"][0]
        self.assertEqual([a["service"] for a in p["agents"]], ["x1", tgt["services"][1]["id"], "x1"])

    def test_service_de_meme_nom_mais_different_est_suffixe(self):
        tgt = target_state()
        tgt["services"] += [{"id": "x1", "name": "Claude", "kind": "anthropic", "url": "https://api.anthropic.com/v1", "model": "claude-sonnet-4-6", "apiKey": "AUTRE-CLE"},
                            {"id": "x2", "name": "Claude 2", "kind": "openai", "url": "u", "model": "m", "apiKey": "k"}]
        rep = transfer.import_bundle(tgt, exp(source_state()))
        names = [s["name"] for s in tgt["services"]]
        self.assertEqual(names, ["Claude", "Claude 2", "Claude 3", "Mistral"])
        self.assertEqual(tgt["services"][2]["apiKey"], "KEY-A")
        self.assertEqual(tgt["services"][0]["apiKey"], "AUTRE-CLE")                          # l'existant n'est jamais modifié
        self.assertEqual(rep["services"][0], {"name": "Claude", "action": "created", "as": "Claude 3"})

    def test_modele_different_meme_nom_est_suffixe(self):
        tgt = target_state()
        tgt["services"].append({"id": "x1", "name": "Claude", "kind": "anthropic", "url": "https://api.anthropic.com/v1", "model": "autre-modele", "apiKey": "KEY-A"})
        transfer.import_bundle(tgt, exp(source_state()))
        self.assertEqual([s["name"] for s in tgt["services"]], ["Claude", "Claude 2", "Mistral"])

    def test_export_sans_secrets_apparie_sur_type_url_modele(self):
        tgt = target_state()
        tgt["services"].append({"id": "x1", "name": "Claude", "kind": "anthropic", "url": "https://api.anthropic.com/v1", "model": "claude-sonnet-4-6", "apiKey": "MA-CLE"})
        rep = transfer.import_bundle(tgt, exp(source_state(), with_secrets=False))
        self.assertEqual([x["action"] for x in rep["services"]], ["reused", "created"])
        self.assertEqual(tgt["projects"][0]["agents"][0]["service"], "x1")
        self.assertTrue(any("Mistral" in n and "clé API" in n for n in rep["notes"]))
        self.assertTrue(any("jeton" in n for n in rep["notes"]))

    def test_role_identique_reutilise_role_different_suffixe(self):
        tgt = target_state()
        tgt["roles"] += [{"id": "x1", "name": "Chef de projet", "desc": "Coordonne", "caps": dict(CAPS, mr_review="free"), "tools": {"autre": True}},    # identique (les outils ne comptent pas)
                         {"id": "x2", "name": "Architecte", "desc": "Définit l'architecture", "caps": dict(CAPS, subtask="no")},                         # même nom, droits différents
                         {"id": "x3", "name": "Architecte 2", "desc": "?", "caps": {}}]
        rep = transfer.import_bundle(tgt, exp(source_state()))
        self.assertEqual([r["name"] for r in tgt["roles"]], ["Chef de projet", "Architecte", "Architecte 2", "Architecte 3", "Testeur QA"])
        self.assertEqual(tgt["roles"][0]["tools"], {"autre": True})                           # l'existant n'est pas touché
        self.assertEqual([(x["name"], x["action"], x["as"]) for x in rep["roles"]],
                         [("Chef de projet", "reused", "Chef de projet"), ("Architecte", "created", "Architecte 3"), ("Testeur QA", "created", "Testeur QA")])
        p = tgt["projects"][0]
        self.assertEqual([a["role"] for a in p["agents"]][0], "x1")
        self.assertEqual(p["agents"][1]["role"], tgt["roles"][3]["id"])
        self.assertEqual(next(i["scope"] for i in p["instructions"] if i["id"] == "i1"), "role:Architecte 3")   # les instructions suivent le renommage
        self.assertEqual(next(i["scope"] for i in p["instructions"] if i["id"] == "i2"), "global")

    def test_import_deux_fois_ne_melange_rien(self):
        tgt, b = target_state(), exp(source_state())
        transfer.import_bundle(tgt, b)
        rep = transfer.import_bundle(tgt, b)
        self.assertEqual([p["name"] for p in tgt["projects"]], ["Demo", "Demo 2"])
        self.assertTrue(rep["project"]["renamed"])
        self.assertEqual(len({p["id"] for p in tgt["projects"]}), 2)
        self.assertEqual(len(tgt["services"]), 2)                                            # services et rôles identiques : réutilisés
        self.assertEqual(len(tgt["roles"]), 3)
        self.assertTrue(all(x["action"] == "reused" for x in rep["services"] + rep["roles"]))
        self.assertEqual(tgt["projects"][0]["agents"][0]["service"], tgt["projects"][1]["agents"][0]["service"])

    def test_dans_la_meme_instance(self):
        st = source_state()
        n = len(st["projects"])
        rep = transfer.import_bundle(st, exp(st))
        self.assertEqual(len(st["projects"]), n + 1)
        self.assertEqual((len(st["services"]), len(st["roles"])), (3, 4))
        self.assertEqual(rep["project"]["name"], "Demo 2")

    def test_ne_transporte_pas_les_cles_internes(self):
        b = exp(source_state())
        b["project"]["_roles"] = [{"x": 1}]
        b["project"]["agents"][0]["_x"] = 1
        tgt = target_state()
        transfer.import_bundle(tgt, b)
        self.assertNotIn("_roles", tgt["projects"][0])
        self.assertNotIn("_x", tgt["projects"][0]["agents"][0])

    def test_agent_avec_service_ou_role_absent_du_fichier(self):
        b = exp(source_state())
        b["services"] = [s for s in b["services"] if s["id"] != "sv2"]
        b["roles"] = [r for r in b["roles"] if r["id"] != "r3"]
        tgt = target_state()
        rep = transfer.import_bundle(tgt, b)
        p = tgt["projects"][0]
        self.assertEqual((p["agents"][1]["service"], p["agents"][2]["role"]), ("", ""))
        self.assertTrue(any("Bob" in n and "service" in n for n in rep["notes"]))
        self.assertTrue(any("Carl" in n and "rôle" in n for n in rep["notes"]))
        self.assertTrue(any("Workflow" in n for n in rep["notes"]))                           # l'étape role:r3 retombe sur l'agent principal
        self.assertEqual(p["workflows"][0]["steps"][1]["who"], "principal")


class ImportProjetSeul(unittest.TestCase):
    def test_sans_agents_ni_services(self):
        tgt = target_state()
        rep = transfer.import_bundle(tgt, exp(source_state(), "project"))
        p = tgt["projects"][0]
        self.assertEqual((p["agents"], p["mainId"], tgt["services"]), ([], "", []))
        self.assertEqual(sorted(r["name"] for r in tgt["roles"]), ["Architecte", "Chef de projet", "Testeur QA"])   # seulement ceux des workflows
        self.assertEqual([s["who"] for s in p["workflows"][0]["steps"]][:2], ["role:" + next(r["id"] for r in tgt["roles"] if r["name"] == "Architecte"), "role:" + next(r["id"] for r in tgt["roles"] if r["name"] == "Testeur QA")])
        self.assertEqual([t["status"] for t in p["tasks"]], ["terminée", "en attente", "en attente", "à faire", "en attente"])
        self.assertTrue(any("Aucun agent" in n for n in rep["notes"]))
        self.assertTrue(any("2 tâche(s)" in n for n in rep["notes"]))
        self.assertEqual(rep["counts"]["agents"], 0)
        self.assertNotIn("autopilot_forced", p)

    def test_fichier_retouche_a_la_main_est_nettoye(self):
        b = exp(source_state(), "project")
        b["project"]["agents"] = [{"id": "z", "name": "Zed", "service": "sv1", "role": "r1"}]
        b["project"]["tasks"][0].update(status="en cours", who="z", running=True)
        tgt = target_state()
        transfer.import_bundle(tgt, b)
        p = tgt["projects"][0]
        self.assertEqual((p["agents"], p["tasks"][0]["status"], p["tasks"][0]["who"], "running" in p["tasks"][0]), ([], "en attente", "", False))

    def test_roles_des_workflows_reutilises_si_identiques(self):
        tgt = target_state()
        tgt["roles"].append({"id": "x9", "name": "Testeur QA", "desc": "Teste", "caps": dict(CAPS)})
        transfer.import_bundle(tgt, exp(source_state(), "project"))
        self.assertEqual(len([r for r in tgt["roles"] if r["name"].startswith("Testeur")]), 1)
        self.assertIn("role:x9", [s["who"] for s in tgt["projects"][0]["workflows"][0]["steps"]])


class Validation(unittest.TestCase):
    def bad(self, mutate, frag):
        b = exp(source_state())
        mutate(b)
        tgt = target_state()
        before = copy.deepcopy(tgt)
        with self.assertRaises(ValueError) as c:
            transfer.import_bundle(tgt, b)
        self.assertIn(frag, str(c.exception))
        self.assertEqual(tgt, before)                                                       # rien n'est modifié en cas de refus

    def test_refus(self):
        self.bad(lambda b: b.update(format="autre"), "pas un export")
        self.bad(lambda b: b.update(schema=transfer.SCHEMA + 1), "plus récente")
        self.bad(lambda b: b.update(schema="x"), "illisible")
        self.bad(lambda b: b.update(mode="zzz"), "Mode")
        self.bad(lambda b: b.update(project=[]), "Projet absent")
        self.bad(lambda b: b["project"].update(name="  "), "sans nom")
        self.bad(lambda b: b["project"].update(tasks="x"), "« tasks »")
        self.bad(lambda b: b["project"]["tasks"].append({"title": "sans id"}), "sans identifiant")
        self.bad(lambda b: b["project"]["tasks"].append({"id": "t1"}), "double")
        self.bad(lambda b: b.update(services=["x"]), "services")
        with self.assertRaises(ValueError):
            transfer.import_bundle(target_state(), "pas un dict")

    def test_projet_minimal(self):
        tgt = target_state()
        rep = transfer.import_bundle(tgt, {"format": transfer.FORMAT, "schema": 1, "mode": "project", "project": {"name": "Min"}})
        p = tgt["projects"][0]
        self.assertEqual((p["name"], p["agents"], p["tasks"], rep["counts"]["tasks"]), ("Min", [], [], 0))

    def test_etat_sans_listes(self):
        tgt = {}
        transfer.import_bundle(tgt, exp(source_state()))
        self.assertEqual((len(tgt["projects"]), len(tgt["services"]), len(tgt["roles"])), (1, 2, 3))


class Http(unittest.TestCase):
    """Routes réelles : export puis import dans le même compte, avec l'état stocké par le serveur."""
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
        import urllib.error
        import urllib.request
        r = urllib.request.Request(self.url + path, json.dumps(body).encode() if body is not None else None, {"Authorization": "Bearer " + tok} if tok else {}, method=m)
        try:
            return json.load(urllib.request.urlopen(r))
        except urllib.error.HTTPError as e:
            return dict(json.load(e), _code=e.code)

    def login(self, name):
        tok = self.call("POST", "/api/register", {"user": name, "password": "x"})["token"]
        store.wj(store.state_path(name), source_state())
        return tok

    def test_aller_retour(self):
        t = self.login("tr1")
        b = self.call("GET", "/api/project/export?project=p1&mode=full", tok=t)
        self.assertEqual((b["mode"], len(b["project"]["agents"])), ("full", 3))
        rep = self.call("POST", "/api/project/import", {"bundle": b}, t)
        self.assertEqual((rep["project"]["name"], rep["project"]["renamed"]), ("Demo 2", True))
        st = self.call("GET", "/api/state", tok=t)["state"]
        self.assertEqual([p["name"] for p in st["projects"]], ["Autre projet", "Demo", "Demo 2"])
        self.assertTrue(all("_roles" not in p for p in st["projects"]))
        r2 = self.call("PUT", "/api/state", {"rev": self.call("GET", "/api/state", tok=t)["rev"], "state": st}, t)             # le navigateur ré-enregistre : rien ne se perd
        self.assertEqual(len(r2["state"]["projects"]), 3)

    def test_projet_seul_et_sans_secrets(self):
        t = self.login("tr2")
        b = self.call("GET", "/api/project/export?project=p1&mode=project&secrets=0", tok=t)
        self.assertEqual((b["mode"], b["project"]["agents"], b["project"]["repo"]["token"], b["secrets"]), ("project", [], "", False))
        self.assertEqual(self.call("POST", "/api/project/import", {"bundle": b}, t)["project"]["name"], "Demo 2")

    def test_erreurs(self):
        t = self.login("tr3")
        self.assertEqual(self.call("GET", "/api/project/export?project=zzz", tok=t)["_code"], 404)
        self.assertEqual(self.call("GET", "/api/project/export?project=p1&mode=zzz", tok=t)["_code"], 400)
        self.assertEqual(self.call("GET", "/api/project/export?project=p1")["_code"], 401)
        self.assertEqual(self.call("POST", "/api/project/import", {"bundle": {"format": "x"}}, t)["_code"], 400)
        self.assertEqual(self.call("POST", "/api/project/import", {"bundle": {}})["_code"], 401)
        self.assertEqual(len(self.call("GET", "/api/state", tok=t)["state"]["projects"]), 2)      # un import refusé ne crée rien


class Front(unittest.TestCase):
    def test_boutons_et_routes(self):
        html = open(os.path.join(os.path.dirname(__file__), "..", "static", "index.html"), encoding="utf-8").read()
        for frag in ('data-a="impp"', 'data-a="expp"', "/api/project/export", "/api/project/import", "async function exportProject", "async function importProject", "function showImport"):
            self.assertIn(frag, html)


if __name__ == "__main__":
    unittest.main()
