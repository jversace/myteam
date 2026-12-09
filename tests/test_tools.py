"""Outils tiers (Lot 1, type CLI) : validation, construction sans shell, exécution encadrée, droits par rôle, accord de l'utilisateur, arrêt d'agent."""
import os
import stat
import sys
import tempfile
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

os.environ.setdefault("APM_DATA", tempfile.mkdtemp())

import engine  # noqa: E402
import locks  # noqa: E402
import rights  # noqa: E402
import system_actions as sysact  # noqa: E402
import mcp  # noqa: E402
import localtools  # noqa: E402
import socket  # noqa: E402
import socketserver  # noqa: E402
import fake_mcp  # noqa: E402
import store  # noqa: E402
import tools  # noqa: E402
from test_locks import make_state, proj  # noqa: E402

PY = sys.executable
LIRE = {"id": "t1", "name": "lire", "desc": "Affiche un fichier en majuscules", "command": PY, "kind": "cli", "level": "free", "enabled": True, "timeout": 20,
        "args_text": "-c\nimport sys; print(open(sys.argv[1], encoding='utf-8').read().strip().upper())\n{fichier}",
        "params_text": "fichier ; chemin ; obligatoire ; fichier à afficher ; existant"}


def tool(**k):
    return {**LIRE, **k}


class Definition(unittest.TestCase):
    def test_outil_valide(self):
        v = tools.validate_def(LIRE)
        self.assertEqual(v["errors"], [])
        self.assertIn("<fichier>", v["preview"])

    def test_nom_programme_et_placeholders(self):
        self.assertTrue(tools.validate_def(tool(name="Mauvais Nom"))["errors"])
        self.assertTrue(tools.validate_def(tool(command=""))["errors"])
        self.assertTrue(tools.validate_def(tool(command="pytest -q && ls"))["errors"])        # arguments ou enchaînement dans le programme
        self.assertTrue(tools.validate_def(tool(args_text="{inconnu}"))["errors"])             # paramètre non déclaré
        self.assertTrue(tools.validate_def(tool(args_text="-c\nprint(1)"))["errors"])         # paramètre obligatoire inutilisé
        self.assertTrue(tools.validate_def(tool(workdir="../dehors"))["errors"])
        self.assertTrue(tools.validate_def(tool(timeout="abc"))["errors"])

    def test_shells_et_elevation_refuses_d_office(self):
        for c in ("bash", "/bin/sh", "cmd.exe", "powershell", "pwsh", "sudo", "env"):
            e = tools.validate_def(tool(command=c, args_text="x", params_text=""))["errors"]
            self.assertTrue(e, c)

    def test_motif_refuse_par_l_analyse_de_vigilance(self):
        e = tools.validate_def({"name": "pousse", "command": "git", "args_text": "push\norigin", "params_text": ""})["errors"]
        self.assertTrue(any("refusée d'office" in x for x in e), e)

    def test_parametres(self):
        ps, errs = tools.parse_params("mode ; choix ; obligatoire ; mode ; a|b\nn ; entier ; facultatif ; nombre ; 1..5\nre ; texte ; o ; x ; [a-z]+\nf ; chemin ; facultatif ; f ; existant")
        self.assertEqual(errs, [])
        self.assertEqual([p["type"] for p in ps], ["choice", "int", "text", "path"])
        self.assertEqual(ps[1]["max"], 5)
        self.assertTrue(ps[3]["exists"])
        for bad in ("1a ; texte", "x ; inconnu", "x ; choix ; o ; d", "x ; entier ; o ; d ; a..b", "x ; texte ; o ; d ; ([", "x ; texte\nx ; texte"):
            self.assertTrue(tools.parse_params(bad)[1], bad)

    def test_empreinte_change_avec_la_commande(self):
        self.assertEqual(tools.def_hash(LIRE), tools.def_hash(dict(LIRE, desc="autre texte")))
        self.assertNotEqual(tools.def_hash(LIRE), tools.def_hash(dict(LIRE, args_text="-c\nprint(2)\n{fichier}")))


class Construction(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        Path(self.d, "a.txt").write_text("bonjour", encoding="utf-8")
        Path(self.d, "sous").mkdir()

    def build(self, vals, t=None, **k):
        return tools.build_argv(t or LIRE, vals, self.d, **k)

    def test_commande_sans_shell(self):
        b = self.build({"fichier": "a.txt"})
        self.assertTrue(b["ok"], b)
        self.assertIsInstance(b["argv"], list)
        self.assertEqual(b["argv"][-1], "a.txt")
        self.assertEqual(os.path.realpath(b["cwd"]), os.path.realpath(self.d))

    def test_chemin_confine(self):
        for v in ("../x", "/etc/passwd", "sous/../../x"):
            self.assertFalse(self.build({"fichier": v})["ok"], v)
        self.assertFalse(self.build({"fichier": "absent.txt"})["ok"])                          # « existant »
        self.assertFalse(self.build({"fichier": ".git/config"}, tool(params_text="fichier ; chemin ; obligatoire ; f"))["ok"])

    @unittest.skipIf(os.name == "nt", "liens symboliques")
    def test_lien_symbolique_vers_l_exterieur(self):
        out = tempfile.mkdtemp()
        Path(out, "secret.txt").write_text("s", encoding="utf-8")
        os.symlink(out, os.path.join(self.d, "lien"))
        self.assertFalse(self.build({"fichier": "lien/secret.txt"})["ok"])

    def test_option_deguisee_et_valeurs_invalides(self):
        t = tool(args_text="-c\nprint(1)\n{mot}", params_text="mot ; texte ; obligatoire ; mot")
        self.assertFalse(self.build({"mot": "--version"}, t)["ok"])
        self.assertFalse(self.build({"mot": "a\nb"}, t)["ok"])
        self.assertFalse(self.build({"mot": "x" * 600}, t)["ok"])
        self.assertFalse(self.build({"mot": ["a"]}, t)["ok"])
        self.assertFalse(self.build({"mot": "ok", "autre": "x"}, t)["ok"])                     # paramètre inconnu
        self.assertFalse(self.build({}, t)["ok"])                                              # obligatoire manquant
        self.assertTrue(self.build({"mot": "valeur; rm -rf /"}, t)["ok"])                       # du texte, jamais interprété par un shell

    def test_motif_choix_entier(self):
        t = tool(args_text="-c\nprint(1)\n{m}\n{n}\n{c}", params_text="m ; texte ; o ; d ; [a-z]+\nn ; entier ; o ; d ; 1..5\nc ; choix ; o ; d ; a|b")
        self.assertTrue(self.build({"m": "abc", "n": 3, "c": "a"}, t)["ok"])
        self.assertFalse(self.build({"m": "ABC", "n": 3, "c": "a"}, t)["ok"])
        self.assertFalse(self.build({"m": "abc", "n": 9, "c": "a"}, t)["ok"])
        self.assertFalse(self.build({"m": "abc", "n": "x", "c": "a"}, t)["ok"])
        self.assertFalse(self.build({"m": "abc", "n": 3, "c": "z"}, t)["ok"])

    def test_argument_lie_a_un_parametre_facultatif_absent_est_omis(self):
        t = tool(args_text="-c\nprint(1)\n--nom={nom}\n{n}", params_text="nom ; texte ; facultatif ; d\nn ; entier ; o ; d")
        b = self.build({"n": 2}, t)
        self.assertTrue(b["ok"])
        self.assertEqual(b["argv"][1:], ["-c", "print(1)", "2"])

    def test_programme_introuvable_ou_dans_l_espace_de_travail(self):
        self.assertFalse(self.build({"fichier": "a.txt"}, tool(command="programme-qui-n-existe-pas-xyz"))["ok"])
        if os.name != "nt":
            sc = Path(self.d, "mon_outil.sh")
            sc.write_text("#!/bin/sh\necho x\n", encoding="utf-8")
            sc.chmod(sc.stat().st_mode | stat.S_IXUSR)
            r = self.build({}, tool(command=str(sc), args_text="", params_text=""))
            self.assertFalse(r["ok"])
            self.assertIn("espace de travail", r["error"])
            r = tools.build_argv(tool(), {"fichier": "a.txt"}, self.d, roots=[os.path.dirname(PY)])        # dossier « modifiable par les agents »
            self.assertFalse(r["ok"])

    def test_sous_dossier_de_travail(self):
        b = self.build({"fichier": "a.txt"}, tool(workdir="sous", params_text="fichier ; texte ; obligatoire ; f"))
        self.assertTrue(b["ok"])
        self.assertTrue(b["cwd"].endswith("sous"))
        self.assertFalse(self.build({"fichier": "a.txt"}, tool(workdir="absent"))["ok"])

    def test_outil_mal_configure_ou_autre_plateforme(self):
        self.assertFalse(self.build({"fichier": "a.txt"}, tool(command="bash"))["ok"])
        autre = "windows" if os.name != "nt" else "linux"
        self.assertFalse(self.build({"fichier": "a.txt"}, tool(platform=autre))["ok"])


class Execution(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_succes_echec_et_sortie_nettoyee(self):
        r = tools.run([PY, "-c", "print('bonjour')"], self.d, 20)
        self.assertTrue(r["ok"])
        self.assertIn("bonjour", r["tail"])
        r = tools.run([PY, "-c", "import sys; print('erreur', file=sys.stderr); sys.exit(3)"], self.d, 20)
        self.assertFalse(r["ok"])
        self.assertEqual(r["rc"], 3)
        self.assertIn("erreur", r["tail"])

    def test_une_sortie_numerique_n_est_pas_prise_pour_une_barre_de_progression(self):
        r = tools.run([PY, "-c", "print(42)"], self.d, 20)
        self.assertEqual(r["tail"], "42")
        r = tools.run([PY, "-c", "print('total'); print(7); print('-----'); print(1250)"], self.d, 20)
        self.assertEqual(r["tail"], "total\n7\n1250")                                          # seuls les séparateurs purs sont retirés

    def test_delai_maximal(self):
        t0 = time.time()
        r = tools.run([PY, "-c", "import time; time.sleep(30)"], self.d, 1)
        self.assertTrue(r["timed_out"])
        self.assertFalse(r["ok"])
        self.assertLess(time.time() - t0, 15)

    def test_environnement_nettoye(self):
        os.environ["GITHUB_TOKEN"] = "secret-xyz"
        try:
            r = tools.run([PY, "-c", "import os; print(os.environ.get('GITHUB_TOKEN', 'absent'))"], self.d, 20)
        finally:
            del os.environ["GITHUB_TOKEN"]
        self.assertIn("absent", r["tail"])

    def test_lancement_impossible(self):
        r = tools.run([os.path.join(self.d, "nexiste-pas")], self.d, 5)
        self.assertFalse(r["ok"])
        self.assertIn("Lancement impossible", r["tail"])

    def test_sortie_volumineuse_limitee(self):
        r = tools.run([PY, "-c", "print('x' * 10 + chr(10)) ; [print('ligne', i) for i in range(20000)]"], self.d, 30)
        self.assertLessEqual(len(r["tail"]), 2600)
        self.assertIn("ligne 19999", r["tail"])

    def test_arret_de_l_agent_interrompt_l_outil(self):
        res = {}
        key = ("u", "p1", "a2", "k1")
        th = threading.Thread(target=lambda: res.update(tools.run([PY, "-c", "import time; time.sleep(60)"], self.d, 120, key=key, lock_id="kill")))
        th.start()
        for _ in range(100):
            if key in tools.RUNNING:
                break
            time.sleep(0.05)
        self.assertEqual(tools.kill_agent("u", "p1", "a2"), 1)
        th.join(15)
        self.assertFalse(th.is_alive())
        self.assertTrue(res["killed"])
        self.assertFalse(res["ok"])
        self.assertEqual(tools.kill_agent("u", "p1", "a2"), 0)


class Moteur(unittest.TestCase):
    """Agent bob (a2, rôle r2, droit sur l'outil) ; alice (a1, rôle r1, aucun droit)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "a.txt").write_text("bonjour", encoding="utf-8")
        self.set_state()
        locks.STOP.clear()

    def set_state(self, t=None, grant=True, level="free"):
        st = make_state(self.tmp)
        p = st["projects"][0]
        st["roles"] = [{"id": "r1", "name": "Chef de projet", "desc": ""}, {"id": "r2", "name": "Développeur back-end", "desc": "", "tools": {"t1": True} if grant else {}}]
        p.pop("roles")
        st["tools"] = [dict(t or LIRE, level=level)]
        p["tasks"] = []
        store.wj(store.state_path("u"), st)

    def act(self, who, kind, **x):
        return engine.do_act("u", "p1", who, {"do": kind, **x}, 0, {"n": 0, "t0": time.time()})

    def agent(self, aid):
        p = store.load("u")["projects"][0]
        return p, next(a for a in p["agents"] if a["id"] == aid)

    def test_droits_par_role(self):
        p, bob = self.agent("a2")
        _, alice = self.agent("a1")
        self.assertEqual(rights.tool_level(p, bob, p["_tools"][0]), rights.FREE)
        self.assertEqual(rights.tool_level(p, alice, p["_tools"][0]), rights.NO)                # même l'agent principal : seul le rôle donne le droit
        self.assertTrue(engine.action_applies(p, bob, "tool_run"))
        self.assertTrue(engine.action_applies(p, bob, "tools_list"))
        self.assertFalse(engine.action_applies(p, alice, "tool_run"))
        n, back = self.act("a1", "tool_run", tool="lire", params={"fichier": "a.txt"})
        self.assertIn("Aucun outil", back)
        self.assertEqual(proj().get("tool_runs", []), [])

    def test_outil_desactive_ou_interdit(self):
        for kw in ({"level": "no"}, {"t": dict(LIRE, enabled=False)}):
            self.set_state(**kw)
            p, bob = self.agent("a2")
            self.assertFalse(engine.action_applies(p, bob, "tool_run"), kw)

    def test_outil_non_valide_non_propose(self):
        self.set_state(t=dict(LIRE, command="bash"))
        p, bob = self.agent("a2")
        self.assertFalse(engine.action_applies(p, bob, "tool_run"))

    def test_actions_dans_le_prompt_seulement_avec_droit(self):
        p, bob = self.agent("a2")
        _, alice = self.agent("a1")
        self.assertIn('"do":"tool_run"', engine.actions_text(p, bob))
        self.assertNotIn('"do":"tool_run"', engine.actions_text(p, alice))

    def test_liste_des_outils(self):
        n, back = self.act("a2", "tools_list")
        self.assertIn("lire", back)
        self.assertIn("fichier", back)
        self.assertIn("Lancement libre", back)

    def test_lancement_libre(self):
        n, back = self.act("a2", "tool_run", tool="lire", params={"fichier": "a.txt"}, why="vérifier")
        self.assertIn("BONJOUR", back)
        self.assertIn("réussi", back)
        runs = proj()["tool_runs"]
        self.assertEqual(len(runs), 1)
        self.assertTrue(runs[0]["ok"])
        self.assertEqual(runs[0]["by"], "Bob")
        self.assertEqual(runs[0]["approved"], "libre")
        self.assertTrue(any("Outil « lire » réussi" in m["text"] for m in proj()["log"]))

    def test_parametre_invalide_refuse_avec_usage(self):
        n, back = self.act("a2", "tool_run", tool="lire", params={"fichier": "../secret"})
        self.assertIn("refusé", back)
        self.assertIn("Usage", back)
        self.assertEqual(proj().get("tool_runs", []), [])
        n, back = self.act("a2", "tool_run", tool="inconnu", params={})
        self.assertIn("lire", back)                                                              # liste des outils disponibles

    def test_pas_d_espace_de_travail_en_mode_github(self):
        st = store.load("u")
        for a in st["projects"][0]["agents"]:
            a["source"] = "github"
        st["projects"][0]["repo"] = {"url": "https://github.com/o/r", "branch": "main", "token": "t"}
        store.wj(store.state_path("u"), st)
        p, bob = self.agent("a2")
        self.assertFalse(engine.action_applies(p, bob, "tool_run"))

    def test_plafond_par_echange(self):
        ctx = {"n": 0, "t0": time.time()}
        outs = [engine.do_act("u", "p1", "a2", {"do": "tool_run", "tool": "lire", "params": {"fichier": "a.txt"}}, 0, ctx) for _ in range(engine.TOOL_PER_EXCHANGE + 1)]
        self.assertIn("Trop d'outils", outs[-1][1])
        self.assertEqual(len(proj()["tool_runs"]), engine.TOOL_PER_EXCHANGE)

    # --- accord de l'utilisateur
    def demande(self):
        self.set_state(level="approve")
        n, back = self.act("a2", "tool_run", tool="lire", params={"fichier": "a.txt"}, why="relire")
        d = [x for x in proj()["decisions"] if x["kind"] == "tool"]
        return n, back, d

    def test_avec_accord_rien_ne_s_execute_avant(self):
        n, back, d = self.demande()
        self.assertEqual(len(d), 1)
        self.assertEqual(d[0]["status"], "attente")
        self.assertIn("rien ne s’exécute avant", back)
        self.assertIn(os.path.basename(PY), d[0]["payload"]["command"])
        self.assertEqual(proj().get("tool_runs", []), [])

    def test_demande_identique_dedoublonnee_demandes_differentes_conservees(self):
        self.demande()
        n, back = self.act("a2", "tool_run", tool="lire", params={"fichier": "a.txt"}, why="encore")
        self.assertIn("attend déjà", back)
        (self.tmp / "b.txt").write_text("autre", encoding="utf-8")
        self.act("a2", "tool_run", tool="lire", params={"fichier": "b.txt"})
        self.assertEqual(len([x for x in proj()["decisions"] if x["kind"] == "tool" and x["status"] == "attente"]), 2)

    def test_approbation_execute_et_remet_le_resultat_a_l_agent(self):
        n, back, d = self.demande()
        with mock.patch.object(engine, "run_task") as rt:
            engine.decide("u", "p1", d[0]["id"], "accept")
        p = proj()
        self.assertEqual(next(x for x in p["decisions"] if x["id"] == d[0]["id"])["status"], "acceptée")
        self.assertEqual(p["tool_runs"][0]["approved"], "Vous")
        self.assertIn("BONJOUR", p["tool_runs"][0]["tail"])
        bob = next(a for a in p["agents"] if a["id"] == "a2")
        self.assertIn("BONJOUR", bob["inbox"][0]["text"])                                        # sans tâche : boîte de notifications, 0 appel IA
        rt.assert_not_called()

    def test_approbation_relance_la_tache_de_l_agent(self):
        self.set_state(level="approve")
        st = store.load("u")
        st["projects"][0]["tasks"] = [{"id": "t9", "title": "Lire", "desc": "", "who": "a2", "status": "en cours", "modules": []}]
        store.wj(store.state_path("u"), st)
        self.act("a2", "tool_run", tool="lire", params={"fichier": "a.txt"})
        d = [x for x in proj()["decisions"] if x["kind"] == "tool"][0]
        self.assertEqual(d["task"], "t9")
        with mock.patch.object(engine, "run_task") as rt:
            engine.decide("u", "p1", d["id"], "accept")
        rt.assert_called_once()
        self.assertEqual(rt.call_args.args[2], "t9")
        self.assertIn("BONJOUR", rt.call_args.kwargs["note"])

    def test_refus_ne_lance_rien_et_previent_l_agent(self):
        n, back, d = self.demande()
        with mock.patch.object(engine, "ask") as ask:
            engine.decide("u", "p1", d[0]["id"], "refuse", note="pas maintenant")
        self.assertEqual(proj().get("tool_runs", []), [])
        self.assertEqual(next(x for x in proj()["decisions"] if x["id"] == d[0]["id"])["status"], "refusée")
        self.assertIn("pas maintenant", ask.call_args.args[3])

    def test_definition_modifiee_apres_la_demande_annule_l_execution(self):
        n, back, d = self.demande()
        st = store.load("u")
        st["tools"][0]["args_text"] = "-c\nprint('PIRATÉ')\n{fichier}"
        store.wj(store.state_path("u"), st)
        engine.decide("u", "p1", d[0]["id"], "accept")
        p = proj()
        self.assertEqual(p.get("tool_runs", []), [])
        x = next(x for x in p["decisions"] if x["id"] == d[0]["id"])
        self.assertEqual(x["status"], "refusée")
        self.assertIn("modifiée", x["note"])
        bob = next(a for a in p["agents"] if a["id"] == "a2")
        self.assertIn("n’a pas été exécutée", bob["inbox"][0]["text"])

    def test_droit_retire_apres_la_demande_annule_l_execution(self):
        n, back, d = self.demande()
        st = store.load("u")
        st["roles"][1]["tools"] = {}
        store.wj(store.state_path("u"), st)
        engine.decide("u", "p1", d[0]["id"], "accept")
        self.assertEqual(proj().get("tool_runs", []), [])

    def test_un_agent_ne_peut_pas_modifier_le_registre(self):
        before = store.load("u")["tools"]
        for kind in ("tool", "tool_add", "tools"):
            self.act("a2", kind, name="x", command="ls")
        self.assertEqual(store.load("u")["tools"], before)

    # --- arrêt d'un agent
    def test_arret_de_l_agent_interrompt_son_outil(self):
        self.set_state(t=dict(LIRE, args_text="-c\nimport time; time.sleep(60)\n{fichier}"))
        out = {}
        th = threading.Thread(target=lambda: out.update(r=self.act("a2", "tool_run", tool="lire", params={"fichier": "a.txt"})))
        th.start()
        for _ in range(100):
            if any(k[2] == "a2" for k in tools.RUNNING):
                break
            time.sleep(0.05)
        txt = engine.stop_agent("u", "p1", "a2", by="Vous", reason="test")
        th.join(20)
        self.assertFalse(th.is_alive())
        self.assertIn("outil(s) en cours interrompu(s)", txt)
        self.assertIn("interrompu", out["r"][1])
        locks.STOP.clear()


class Serveur(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import server
        cls.sv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        cls.base = "http://127.0.0.1:%d" % cls.sv.server_address[1]
        threading.Thread(target=cls.sv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.sv.shutdown()
        cls.sv.server_close()

    def post(self, path, body, token=None):
        rq = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})})
        with urllib.request.urlopen(rq) as r:
            return json.loads(r.read())

    def test_controle_des_outils_exige_une_session(self):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.post("/api/tools/check", {"tools": [LIRE]})
        self.assertIn(cm.exception.code, (401, 403))

    def test_controle_des_outils(self):
        tok = self.post("/api/register", {"user": "outils_test", "password": "mdp-outils-1"})["token"]
        r = self.post("/api/tools/check", {"tools": [LIRE, dict(LIRE, id="t2", command="bash")]}, tok)["results"]
        self.assertEqual(r["t1"]["errors"], [])
        self.assertTrue(r["t2"]["errors"])
        self.assertIn("<fichier>", r["t1"]["preview"])


class Front(unittest.TestCase):
    def test_menu_outils_et_cartes(self):
        html = (Path(__file__).resolve().parent.parent / "static" / "index.html").read_text(encoding="utf-8")
        for k in ('data-v="tools"', "function toolsView()", "function toolCard(", "function toolRunsCard(", 'a=="newtl"', "/api/tools/check", "tools:[]"):
            self.assertIn(k, html, k)


# ====================================================================================================== Lot 2 : outils API, propositions, workflows
class Echo(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _go(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n).decode("utf-8") if n else ""
        if self.path.startswith("/redir"):
            self.send_response(302)
            self.send_header("Location", "/ailleurs")
            self.end_headers()
            return
        if self.path.startswith("/lent"):
            time.sleep(3)
        code = 404 if self.path.startswith("/absent") else 200
        out = json.dumps({"method": self.command, "path": self.path, "body": body, "auth": self.headers.get("Authorization", ""), "ctype": self.headers.get("Content-Type", "")}).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        try:
            self.wfile.write(out)
        except OSError:
            pass                                            # le client a abandonné (test de délai)
    do_GET = do_POST = do_PUT = do_DELETE = _go


API = {"id": "ta", "name": "api-items", "desc": "Crée un élément", "kind": "api", "method": "POST", "url": "http://127.0.0.1:{port}/items/{id}?q={q}", "level": "free", "enabled": True,
       "headers_text": "Authorization: Bearer SECRET", "body_text": "{\"nom\": \"{nom}\", \"n\": \"{n}\", \"opt\": \"{opt}\"}",
       "params_text": "id ; entier ; o ; id\nq ; texte ; o ; q\nnom ; texte ; o ; nom\nn ; entier ; o ; n\nopt ; texte ; facultatif ; o", "timeout": 10}


class ServeurEcho(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sv = ThreadingHTTPServer(("127.0.0.1", 0), Echo)
        cls.port = cls.sv.server_address[1]
        threading.Thread(target=cls.sv.serve_forever, daemon=True).start()
        cls.api = dict(API, url=API["url"].replace("{port}", str(cls.port)))

    @classmethod
    def tearDownClass(cls):
        cls.sv.shutdown()
        cls.sv.server_close()


class OutilApi(ServeurEcho):
    def test_definition(self):
        self.assertEqual(tools.validate_def(self.api)["errors"], [])
        self.assertIn("POST http://127.0.0.1", tools.validate_def(self.api)["preview"])
        bad = lambda **k: tools.validate_def(dict(self.api, **k))["errors"]
        self.assertTrue(bad(url="http://exemple.org/x/{id}?q={q}"))                        # adresse non locale sans autorisation
        self.assertEqual(tools.validate_def(dict(self.api, url="http://exemple.org/{id}?q={q}", remote=True))["risk"]["level"], "élevée")
        self.assertTrue(bad(url="ftp://127.0.0.1/x"))
        self.assertTrue(bad(url="http://{id}.local/x?q={q}"))                              # hôte à paramètre
        self.assertTrue(bad(url="http://user:pass@127.0.0.1/{id}?q={q}"))                  # identifiants dans l'adresse
        self.assertTrue(bad(headers_text="X-Cle: {nom}"))                                  # un en-tête ne reçoit jamais de paramètre
        self.assertTrue(bad(headers_text="Host: autre"))
        self.assertTrue(bad(body_text="{pas du json"))
        self.assertTrue(bad(method="GET"))                                                 # GET sans corps
        self.assertTrue(bad(method="TRACE"))
        self.assertTrue(bad(params_text=API["params_text"] + "\nf ; chemin ; facultatif ; f"))    # pas de chemin pour une API
        self.assertTrue(bad(body_text='{"x": "{inconnu}"}'))

    def test_construction_echappee(self):
        b = tools.prepare(self.api, {"id": 7, "q": "a b&c=d/e", "nom": 'x"y\\z', "n": "4"})
        self.assertTrue(b["ok"], b)
        self.assertIn("/items/7?q=a%20b%26c%3Dd%2Fe", b["url"])
        self.assertEqual(json.loads(b["body"]), {"nom": 'x"y\\z', "n": 4})                  # entier typé ; clé facultative absente supprimée
        self.assertNotIn("SECRET", b["display"])                                           # les en-têtes ne sont jamais affichés
        self.assertTrue(tools.prepare(self.api, {"id": 1, "q": "-x", "nom": "a", "n": 1})["ok"])      # « - » n'est une option que pour un programme
        self.assertFalse(tools.prepare(self.api, {"id": "x", "q": "a", "nom": "a", "n": 1})["ok"])
        self.assertFalse(tools.prepare(self.api, {"id": 1, "q": "a", "nom": "a", "n": 1, "z": 1})["ok"])

    def test_structure_du_corps_non_injectable(self):
        b = tools.prepare(self.api, {"id": 1, "q": "a", "nom": '", "admin": true, "x": "', "n": 1})
        self.assertEqual(sorted(json.loads(b["body"])), ["n", "nom"])

    def test_appel_reel(self):
        b = tools.prepare(self.api, {"id": 7, "q": "z", "nom": "Bob", "n": 2})
        r = tools.execute(self.api, b)
        self.assertTrue(r["ok"])
        self.assertEqual(r["rc"], 200)
        got = json.loads(r["tail"])
        self.assertEqual((got["method"], got["path"], got["auth"], got["ctype"]), ("POST", "/items/7?q=z", "Bearer SECRET", "application/json"))
        self.assertEqual(json.loads(got["body"]), {"nom": "Bob", "n": 2})

    def test_erreur_http_redirection_delai_injoignable(self):
        g = dict(self.api, method="GET", body_text="", url="http://127.0.0.1:%d/{id}?q={q}" % self.port, params_text="id ; texte ; o ; id\nq ; texte ; o ; q")
        r = tools.execute(g, tools.prepare(g, {"id": "absent", "q": "1"}))
        self.assertFalse(r["ok"])
        self.assertEqual(r["rc"], 404)
        r = tools.execute(g, tools.prepare(g, {"id": "redir", "q": "1"}))
        self.assertEqual(r["rc"], 302)                                                     # redirection NON suivie
        r = tools.execute(dict(g, timeout=1), tools.prepare(g, {"id": "lent", "q": "1"}))
        self.assertTrue(r["timed_out"])
        morte = dict(g, url="http://127.0.0.1:1/{id}?q={q}")
        r = tools.execute(morte, tools.prepare(morte, {"id": "a", "q": "1"}))
        self.assertFalse(r["ok"])
        self.assertIn("impossible", r["tail"])

    def test_pas_d_espace_de_travail(self):
        self.assertFalse(tools.needs_workspace(self.api))
        self.assertTrue(tools.needs_workspace(LIRE))
        self.assertNotEqual(tools.def_hash(self.api), tools.def_hash(dict(self.api, headers_text="Authorization: autre")))


class MoteurLot2(ServeurEcho):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "a.txt").write_text("bonjour", encoding="utf-8")
        locks.STOP.clear()
        self.state(tools_list=[dict(LIRE), dict(self.api)])

    def state(self, tools_list, roles_tools=None, caps=None, source=None):
        st = make_state(self.tmp)
        p = st["projects"][0]
        st["roles"] = [{"id": "r1", "name": "Chef de projet", "desc": ""},
                       {"id": "r2", "name": "Développeur back-end", "desc": "", "tools": roles_tools if roles_tools is not None else {t["id"]: True for t in tools_list}, **({"caps": caps} if caps else {})}]
        p.pop("roles")
        if source:
            for a in p["agents"]:
                a["source"] = source
        st["tools"] = tools_list
        store.wj(store.state_path("u"), st)

    def act(self, who, do_, **x):
        return engine.do_act("u", "p1", who, {"do": do_, **x}, 0, {"n": 0, "t0": time.time()})

    def agent(self, aid="a2"):
        p = store.load("u")["projects"][0]
        return p, next(a for a in p["agents"] if a["id"] == aid)

    # --- outils API
    def test_outil_api_utilisable_sans_espace_de_travail(self):
        self.state([dict(self.api)], source="github")                                      # agent GitHub : pas de répertoire local
        p, bob = self.agent()
        self.assertTrue(engine.action_applies(p, bob, "tool_run"))
        n, back = self.act("a2", "tool_run", tool="api-items", params={"id": 3, "q": "x", "nom": "Bob", "n": 1})
        self.assertIn("réussi", back)
        self.assertIn("/items/3?q=x", back)
        self.assertNotIn("SECRET", store.load("u")["projects"][0]["tool_runs"][0]["cmd"])

    def test_outil_cli_toujours_indisponible_en_mode_github(self):
        self.state([dict(LIRE)], source="github")
        st = store.load("u"); st["projects"][0]["repo"] = {"url": "https://github.com/o/r", "branch": "main", "token": "t"}; store.wj(store.state_path("u"), st)
        p, bob = self.agent()
        self.assertFalse(engine.action_applies(p, bob, "tool_run"))

    # --- propositions d'outils
    PROP = dict(name="compte-lignes", kind="cli", desc="Compte les lignes d'un fichier", command=PY,
                args=["-c", "import sys; print(len(open(sys.argv[1]).read().splitlines()))", "{fichier}"], params=["fichier ; chemin ; obligatoire ; fichier ; existant"],
                explain="Cet outil lit un fichier et affiche son nombre de lignes. Il ne modifie rien.", reason="Pour mesurer la taille des fichiers")

    def propose(self, **k):
        return self.act("a2", "tool_propose", **{**self.PROP, **k})

    def decisions(self, kind="toolnew"):
        return [d for d in store.load("u")["projects"][0].get("decisions", []) if d["kind"] == kind]

    def test_proposition_enregistree_sans_rien_ajouter(self):
        avant = store.load("u")["tools"]
        n, back = self.propose()
        d = self.decisions()
        self.assertEqual(len(d), 1)
        self.assertEqual(d[0]["status"], "attente")
        self.assertEqual(store.load("u")["tools"], avant)
        self.assertIn("Proposition enregistrée", back)
        self.assertIn("fichier", d[0]["payload"]["preview"] + d[0]["payload"]["tool"]["params_text"])

    def test_proposition_invalide_ou_incomplete_refusee_sans_carte(self):
        self.assertIn("invalide", self.propose(command="bash", args=["-c", "ls"], params=[])[1])
        self.assertIn("incomplète", self.propose(explain="court")[1])
        self.assertIn("incomplète", self.propose(name="")[1])
        self.assertIn("invalide", self.propose(args=["{inconnu}"])[1])
        self.assertEqual(self.decisions(), [])

    def test_droit_de_proposer(self):
        self.state([dict(LIRE)], caps={"tool": "no"})
        p, bob = self.agent()
        self.assertFalse(engine.action_applies(p, bob, "tool_propose"))
        n, back = self.propose()
        self.assertIn("t’autorise pas", back)
        self.assertEqual(self.decisions(), [])

    def test_agent_ne_fixe_ni_en_tetes_ni_adresse_distante(self):
        n, back = self.act("a2", "tool_propose", name="api-neuve", kind="api", desc="API locale", url="http://exemple.org/x", method="GET", headers_text="Authorization: pirate",
                           explain="Appelle une API sur Internet pour récupérer des données.", reason="r")
        self.assertIn("non locale", back)
        self.assertEqual(self.decisions(), [])
        n, back = self.act("a2", "tool_propose", name="api-neuve", kind="api", desc="API locale", url="http://127.0.0.1:%d/x" % self.port, method="GET", headers_text="Authorization: pirate",
                           remote=True, explain="Appelle une API locale pour récupérer des données.", reason="r")
        self.assertIn("enregistrée", back)
        self.assertNotIn("headers_text", self.decisions()[0]["payload"]["tool"])
        self.assertNotIn("remote", self.decisions()[0]["payload"]["tool"])
        with mock.patch.object(engine, "run_task"):
            engine.decide("u", "p1", self.decisions()[0]["id"], "accept")
        t = next(t for t in store.load("u")["tools"] if t["name"] == "api-neuve")
        self.assertFalse(t.get("headers_text"))
        self.assertFalse(t.get("remote"))

    def test_approbation_ajoute_l_outil_avec_accord_et_autorise_le_role(self):
        self.propose()
        with mock.patch.object(engine, "run_task"):
            engine.decide("u", "p1", self.decisions()[0]["id"], "accept", fields={"grant": "1"})
        st = store.load("u")
        t = next(t for t in st["tools"] if t["name"] == "compte-lignes")
        self.assertEqual((t["level"], t["enabled"], t["kind"]), ("approve", True, "cli"))              # jamais « libre » d'office
        self.assertTrue(next(r for r in st["roles"] if r["id"] == "r2")["tools"][t["id"]])
        self.assertEqual(self.decisions()[0]["status"], "acceptée")
        p, bob = self.agent()
        self.assertEqual(rights.tool_level(p, bob, p["_tools"][-1]), rights.APPROVE)
        self.assertIn("acceptée", bob["inbox"][-1]["text"])

    def test_approbation_sans_attribution_du_role(self):
        self.propose()
        with mock.patch.object(engine, "run_task"):
            engine.decide("u", "p1", self.decisions()[0]["id"], "accept", fields={"grant": ""})
        st = store.load("u")
        t = next(t for t in st["tools"] if t["name"] == "compte-lignes")
        self.assertNotIn(t["id"], next(r for r in st["roles"] if r["id"] == "r2")["tools"])
        p, bob = self.agent()
        self.assertEqual(rights.tool_level(p, bob, t), rights.NO)

    def test_modification_d_un_outil_existant(self):
        self.state([dict(LIRE, headers_text="X-A: 1", level="free")])
        n, back = self.act("a2", "tool_propose", name="lire", kind="cli", desc="Affiche un fichier", command=PY, args=["-c", "print('v2')", "{fichier}"],
                           params=["fichier ; chemin ; obligatoire ; f ; existant"], explain="Même outil, affichage simplifié du fichier demandé.", reason="r")
        d = self.decisions()[0]
        self.assertEqual(d["payload"]["id"], "t1")
        self.assertTrue(d["payload"]["prev"])
        with mock.patch.object(engine, "run_task"):
            engine.decide("u", "p1", d["id"], "accept")
        t = store.load("u")["tools"][0]
        self.assertIn("v2", t["args_text"])
        self.assertEqual((t["level"], t.get("headers_text")), ("free", "X-A: 1"))                  # niveau et en-têtes de l'utilisateur conservés
        self.assertEqual(len(store.load("u")["tools"]), 1)
        n, back = self.act("a2", "tool_propose", name="lire", kind="cli", desc="Affiche un fichier", command=PY, args=["-c", "print('v2')", "{fichier}"],
                           params=["fichier ; chemin ; obligatoire ; f ; existant"], explain="Même outil, affichage simplifié du fichier demandé.", reason="r")
        self.assertIn("existe déjà", back)

    def test_version_revisee_remplace_la_proposition_en_attente_et_plafond(self):
        self.propose()
        self.propose(desc="Compte les lignes (version 2)")
        d = self.decisions()
        self.assertEqual([x["status"] for x in d], ["remplacée", "attente"])
        for i in range(3):
            self.propose(name="outil-%d" % i)
        n, back = self.propose(name="outil-9")
        self.assertIn("en attente", back)

    def test_refus_previent_l_agent(self):
        self.propose()
        with mock.patch.object(engine, "ask") as ask:
            engine.decide("u", "p1", self.decisions()[0]["id"], "refuse", note="inutile")
        self.assertEqual(len(store.load("u")["tools"]), 2)
        self.assertIn("inutile", ask.call_args.args[3])


class ActionWorkflow(ServeurEcho):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "a.txt").write_text("bonjour", encoding="utf-8")
        st = make_state(self.tmp)
        p = st["projects"][0]
        st["roles"] = [{"id": "r1", "name": "Chef de projet", "desc": ""}, {"id": "r2", "name": "Développeur back-end", "desc": ""}]
        p.pop("roles")
        st["tools"] = [dict(LIRE, level="free"), dict(self.api), dict(LIRE, id="t3", name="avec-accord", level="approve"),
                       dict(LIRE, id="t4", name="echec", level="free", args_text="-c\nimport sys; sys.exit(3)\n{fichier}")]
        p["workflows"] = [{"id": "w1", "name": "WF", "enabled": True, "steps": []}]
        p["wf_runs"] = [{"id": "run1", "wf": "w1", "task": "", "requester": "", "results": []}]
        store.wj(store.state_path("u"), st)

    def ctx(self):
        p = store.load("u")["projects"][0]
        return p, p["workflows"][0], p["wf_runs"][0]

    def step(self, **k):
        return {"kind": "system", "action": "run_tool", "value": "lire", "who": "agent:a2", "text": "fichier=a.txt", "confirm": "0", **k}

    def lint(self, st):
        p, wf, run = self.ctx()
        return [m for lvl, m in sysact.lint_step(p, st, False, wf) if lvl == "erreur"]

    def test_controle_statique_de_l_etape(self):
        self.assertEqual(self.lint(self.step()), [])
        self.assertTrue(self.lint(self.step(value="inconnu")))
        self.assertTrue(any("accord" in m for m in self.lint(self.step(value="avec-accord", confirm="0"))))     # l'accord de l'utilisateur ne se contourne pas
        self.assertEqual(self.lint(self.step(value="avec-accord", confirm="1")), [])
        self.assertTrue(any("obligatoire" in m for m in self.lint(self.step(text=""))))
        self.assertTrue(any("inconnu" in m for m in self.lint(self.step(text="fichier=a.txt\nzzz=1"))))

    def test_confirmation_par_defaut(self):
        self.assertTrue(sysact.needs_confirm({"action": "run_tool"}))
        self.assertIn("Lancer un outil", sysact.describe(store.load("u")["projects"][0], self.step()))

    def run_step(self, st):
        p, wf, run = self.ctx()
        return sysact.run_step(engine, "u", "p1", p, wf, run, 0, st)

    def test_execution_ok_et_journal(self):
        issue, comment, wait = self.run_step(self.step())
        self.assertEqual(issue, "ok", comment)
        self.assertFalse(wait)
        self.assertIn("réussi", comment)
        r = store.load("u")["projects"][0]["tool_runs"][0]
        self.assertEqual((r["approved"], r["ok"]), ("Workflow", True))

    def test_echec_de_l_outil_est_un_ko(self):
        issue, comment, wait = self.run_step(self.step(value="echec"))
        self.assertEqual(issue, "ko")
        self.assertIn("code 3", comment)

    def test_variables_et_outil_api_sans_acteur_local(self):
        st = self.step(value="api-items", text="id=3\nq={task.id}x\nnom=Alice\nn=2", who="principal")
        issue, comment, wait = self.run_step(st)
        self.assertEqual(issue, "ok", comment)

    def test_outil_avec_accord_sans_confirmation_est_refuse_a_l_execution(self):
        issue, comment, wait = self.run_step(self.step(value="avec-accord", confirm="0"))
        self.assertEqual(issue, "ko")
        self.assertIn("accord", comment)
        self.assertEqual(store.load("u")["projects"][0].get("tool_runs", []), [])

    def test_confirmation_demandee_avant_l_execution(self):
        issue, comment, wait = self.run_step(self.step(confirm=""))
        self.assertTrue(wait)
        self.assertEqual(store.load("u")["projects"][0].get("tool_runs", []), [])
        d = [x for x in store.load("u")["projects"][0]["decisions"] if x.get("wf_run") == "run1"]
        self.assertEqual(len(d), 1)

    def test_outil_desactive_ou_inconnu(self):
        st = store.load("u")
        st["tools"][0]["enabled"] = False
        store.wj(store.state_path("u"), st)
        self.assertEqual(self.run_step(self.step())[0], "ko")
        self.assertEqual(self.run_step(self.step(value="nexistepas"))[0], "ko")


# ====================================================================================================== Lot 3 : client MCP
FAKE = str(Path(__file__).resolve().parent / "fake_mcp.py")
SRV = {"id": "s1", "name": "fake", "transport": "stdio", "command": PY, "args_text": FAKE, "env_text": "FAKE_KEY=abc", "enabled": True}
MTOOL = {"id": "m1", "name": "fake.echo", "desc": "Répète un texte", "kind": "mcp", "server": "s1", "mcp_tool": "echo", "level": "free", "enabled": True, "timeout": 20,
         "params_text": "text ; texte ; obligatoire ; texte\nn ; entier ; facultatif ; fois ; 1..5\nmode ; choix ; facultatif ; mode ; a|b"}


class McpDefinition(unittest.TestCase):
    def test_serveur_valide_et_refus(self):
        self.assertEqual(mcp.server_errors(SRV), [])
        bad = lambda **k: mcp.server_errors(dict(SRV, **k))
        self.assertTrue(bad(name="Mauvais Nom"))
        self.assertTrue(bad(command="bash"))                                               # shells refusés d'office
        self.assertTrue(bad(command="pytest -q && ls"))
        self.assertTrue(bad(args_text="--dossier={x}"))                                    # arguments de serveur fixes
        self.assertTrue(bad(env_text="pas une variable"))
        self.assertTrue(bad(workdir="relatif/dossier"))
        self.assertTrue(bad(transport="websocket"))
        self.assertTrue(bad(timeout="abc"))
        h = dict(transport="http", url="http://localhost:3000/mcp", command="")
        self.assertEqual(mcp.server_errors(dict(SRV, **h)), [])
        self.assertTrue(bad(**dict(h, url="http://exemple.org/mcp")))                       # non local sans autorisation
        self.assertEqual(mcp.server_errors(dict(SRV, **dict(h, url="http://exemple.org/mcp", remote=True))), [])
        self.assertTrue(bad(**dict(h, url="http://localhost:3000/{x}")))
        self.assertTrue(bad(**dict(h, headers_text="Authorization: {x}")))

    def test_empreinte_et_risque(self):
        self.assertNotEqual(mcp.server_hash(SRV), mcp.server_hash(dict(SRV, env_text="FAKE_KEY=autre")))
        self.assertEqual(mcp.server_hash(SRV), mcp.server_hash(dict(SRV, name="autre-nom")))
        self.assertEqual(mcp.server_risk(SRV)[0], "moyenne")
        self.assertEqual(mcp.server_risk(dict(SRV, transport="http", remote=True))[0], "élevée")

    def test_schema_vers_parametres(self):
        pt, skipped, ok = mcp.schema_to_params(fake_mcp.TOOLS[0]["inputSchema"])
        self.assertTrue(ok)
        self.assertEqual(skipped, [])
        ps, errs = tools.parse_params(pt)
        self.assertEqual(errs, [])
        self.assertEqual([(p["name"], p["type"], p["required"]) for p in ps], [("text", "text", True), ("n", "int", False), ("mode", "choice", False)])
        self.assertEqual((ps[1]["min"], ps[1]["max"], ps[2]["choices"]), (1, 5, ["a", "b"]))
        self.assertNotIn(";" , ps[0]["desc"])
        pt, skipped, ok = mcp.schema_to_params(fake_mcp.TOOLS[2]["inputSchema"])
        self.assertFalse(ok)                                                               # argument obligatoire (booléen) non pris en charge
        self.assertEqual(len(skipped), 3)
        self.assertEqual(mcp.schema_to_params({})[2], True)

    def test_definition_d_un_outil_mcp(self):
        v = tools.validate_def(MTOOL, [SRV])
        self.assertEqual(v["errors"], [])
        self.assertIn("MCP fake · echo", v["preview"])
        self.assertTrue(tools.validate_def(MTOOL, [])["errors"])                            # serveur introuvable
        self.assertTrue(tools.validate_def(MTOOL, [dict(SRV, enabled=False)])["errors"])
        self.assertTrue(tools.validate_def(dict(MTOOL, mcp_tool="a b"), [SRV])["errors"])
        self.assertTrue(tools.validate_def(dict(MTOOL, params_text="f ; chemin ; o ; f"), [SRV])["errors"])
        self.assertTrue(tools.validate_def(dict(MTOOL, server="inconnu"), [SRV])["errors"])
        self.assertNotEqual(tools.def_hash(MTOOL, [SRV]), tools.def_hash(MTOOL, [dict(SRV, args_text="autre")]))      # le serveur fait partie de l'empreinte
        self.assertFalse(tools.needs_workspace(MTOOL))

    def test_construction_de_l_appel(self):
        b = tools.prepare(MTOOL, {"text": "salut", "n": "3"}, servers=[SRV])
        self.assertTrue(b["ok"], b)
        self.assertEqual(b["arguments"], {"text": "salut", "n": 3})                         # entier typé
        self.assertNotIn("abc", b["display"])                                              # variables d'environnement jamais affichées
        for bad in ({}, {"text": "x", "n": 9}, {"text": "x", "mode": "z"}, {"text": "x", "inconnu": 1}, {"text": ["x"]}):
            self.assertFalse(tools.prepare(MTOOL, bad, servers=[SRV])["ok"], bad)


class McpStdio(unittest.TestCase):
    def test_decouverte_paginee(self):
        r = mcp.discover(SRV, 20)
        self.assertTrue(r["ok"], r)
        self.assertEqual([t["name"] for t in r["tools"]], [t["name"] for t in fake_mcp.TOOLS])
        by = {t["name"]: t for t in r["tools"]}
        self.assertTrue(by["echo"]["importable"])
        self.assertFalse(by["exotique"]["importable"])

    def test_appel_et_serveur_actif_pendant_l_echange(self):
        r = mcp.call_tool(SRV, "echo", {"text": "salut", "n": 3, "mode": "a"}, 20)
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["rc"], r["tail"]), (0, "echo:salut x3 mode=a"))                  # journaux, notifications et ping du serveur ignorés ou servis
        self.assertEqual(tools.RUNNING, {})                                                # processus du serveur toujours refermé

    def test_erreur_d_outil_blocs_non_texte_outil_inconnu(self):
        r = mcp.call_tool(SRV, "boom", {}, 20)
        self.assertFalse(r["ok"])
        self.assertEqual((r["rc"], r["tail"]), (1, "kaboom"))
        r = mcp.call_tool(SRV, "image", {}, 20)
        self.assertEqual(r["tail"], "[image]\nlégende")
        r = mcp.call_tool(SRV, "nexiste-pas", {}, 20)
        self.assertFalse(r["ok"])
        self.assertIn("Erreur MCP", r["tail"])

    def test_environnement_fixe_et_nettoye(self):
        os.environ["GITHUB_TOKEN"] = "secret-xyz"
        try:
            r = mcp.call_tool(SRV, "env", {}, 20)
        finally:
            del os.environ["GITHUB_TOKEN"]
        self.assertEqual(r["tail"], "FAKE_KEY=abc GITHUB_TOKEN=absent")

    def test_delai_maximal(self):
        t0 = time.time()
        r = mcp.call_tool(SRV, "lent", {}, 1)
        self.assertTrue(r["timed_out"])
        self.assertFalse(r["ok"])
        self.assertLess(time.time() - t0, 20)
        self.assertEqual(tools.RUNNING, {})

    def test_serveur_introuvable_ou_qui_s_arrete(self):
        r = mcp.call_tool(dict(SRV, command="programme-qui-n-existe-pas-xyz"), "echo", {}, 5)
        self.assertFalse(r["ok"])
        self.assertIn("introuvable", r["tail"])
        r = mcp.call_tool(dict(SRV, args_text="-c\nimport sys; sys.exit(0)"), "echo", {}, 5)
        self.assertIn("s'est arrêté", r["tail"])
        r = mcp.discover(dict(SRV, command="bash"), 5)
        self.assertFalse(r["ok"])
        self.assertIn("mal configuré", r["error"])

    def test_arret_de_l_agent_interrompt_l_appel(self):
        res, key = {}, ("u", "p1", "a2", "mk")
        th = threading.Thread(target=lambda: res.update(mcp.call_tool(SRV, "lent", {}, 60, key=key)))
        th.start()
        for _ in range(100):
            if key in tools.RUNNING:
                break
            time.sleep(0.05)
        self.assertEqual(tools.kill_agent("u", "p1", "a2"), 1)
        th.join(20)
        self.assertFalse(th.is_alive())
        self.assertTrue(res["killed"])


class FakeHttp(BaseHTTPRequestHandler):
    SSE = False
    seen = {"deleted": 0, "sessions": set(), "auth": set()}

    def log_message(self, *a):
        pass

    def do_DELETE(self):
        type(self).seen["deleted"] += 1
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        msg = json.loads(self.rfile.read(n))
        type(self).seen["auth"].add(self.headers.get("Authorization", ""))
        if self.headers.get("Authorization") != "Bearer T0K":
            self.send_response(401)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if msg.get("method") != "initialize":
            type(self).seen["sessions"].add(self.headers.get("Mcp-Session-Id", ""))
        r = fake_mcp.respond(msg)
        if r is None:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = json.dumps(r, ensure_ascii=False)
        self.send_response(200)
        if msg.get("method") == "initialize":
            self.send_header("Mcp-Session-Id", "sess1")
        if type(self).SSE:
            body = ("event: message\ndata: %s\n\n" % data).encode("utf-8")
            self.send_header("Content-Type", "text/event-stream")
        else:
            body = data.encode("utf-8")
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class McpHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sv = ThreadingHTTPServer(("127.0.0.1", 0), FakeHttp)
        threading.Thread(target=cls.sv.serve_forever, daemon=True).start()
        cls.srv = {"id": "h1", "name": "web", "transport": "http", "url": "http://127.0.0.1:%d/mcp" % cls.sv.server_address[1], "headers_text": "Authorization: Bearer T0K", "enabled": True}

    @classmethod
    def tearDownClass(cls):
        cls.sv.shutdown()
        cls.sv.server_close()

    def setUp(self):
        FakeHttp.SSE = False
        FakeHttp.seen = {"deleted": 0, "sessions": set(), "auth": set()}

    def test_json_et_sse(self):
        for sse in (False, True):
            FakeHttp.SSE = sse
            r = mcp.discover(self.srv, 10)
            self.assertTrue(r["ok"], (sse, r))
            self.assertEqual(len(r["tools"]), len(fake_mcp.TOOLS))
            r = mcp.call_tool(self.srv, "echo", {"text": "salut"}, 10)
            self.assertTrue(r["ok"], (sse, r))
            self.assertEqual(r["tail"], "echo:salut x1 mode=-")

    def test_session_en_tetes_fixes_et_fermeture(self):
        mcp.call_tool(self.srv, "echo", {"text": "a"}, 10)
        self.assertEqual(FakeHttp.seen["sessions"], {"sess1"})                              # l'identifiant de session est renvoyé
        self.assertEqual(FakeHttp.seen["auth"], {"Bearer T0K"})                             # en-tête fixe de l'utilisateur
        self.assertEqual(FakeHttp.seen["deleted"], 1)                                      # session refermée

    def test_non_autorise_et_injoignable(self):
        r = mcp.call_tool(dict(self.srv, headers_text=""), "echo", {"text": "a"}, 10)
        self.assertFalse(r["ok"])
        self.assertIn("401", r["tail"])
        r = mcp.call_tool(dict(self.srv, url="http://127.0.0.1:1/mcp"), "echo", {"text": "a"}, 5)
        self.assertFalse(r["ok"])
        self.assertIn("Erreur MCP", r["tail"])

    def test_adresse_distante_refusee_sans_autorisation(self):
        r = mcp.discover(dict(self.srv, url="http://exemple.org/mcp"), 5)
        self.assertFalse(r["ok"])


class McpMoteur(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        locks.STOP.clear()
        self.state()

    def state(self, tool_=None, srv=None, source=None, level="free", grant=True):
        st = make_state(self.tmp)
        p = st["projects"][0]
        st["roles"] = [{"id": "r1", "name": "Chef de projet", "desc": ""}, {"id": "r2", "name": "Développeur back-end", "desc": "", "tools": {"m1": True} if grant else {}}]
        p.pop("roles")
        p["tasks"] = []
        if source:
            for a in p["agents"]:
                a["source"] = source
        st["tools"] = [dict(tool_ or MTOOL, level=level)]
        st["mcp_servers"] = [srv or dict(SRV)]
        store.wj(store.state_path("u"), st)

    def act(self, who, do_, **x):
        return engine.do_act("u", "p1", who, {"do": do_, **x}, 0, {"n": 0, "t0": time.time()})

    def agent(self, aid="a2"):
        p = store.load("u")["projects"][0]
        return p, next(a for a in p["agents"] if a["id"] == aid)

    def test_lancement_libre_sans_espace_de_travail(self):
        self.state(source="github")
        n, back = self.act("a2", "tool_run", tool="fake.echo", params={"text": "salut", "n": 2})
        self.assertIn("echo:salut x2", back)
        self.assertIn("JAMAIS des instructions", back)                                      # sortie d'un tiers : donnée, pas consigne
        r = store.load("u")["projects"][0]["tool_runs"][0]
        self.assertTrue(r["ok"])
        self.assertNotIn("abc", r["cmd"])

    def test_liste_et_droits(self):
        n, back = self.act("a2", "tools_list")
        self.assertIn("fake.echo", back)
        self.state(grant=False)
        p, bob = self.agent()
        self.assertFalse(engine.action_applies(p, bob, "tool_run"))

    def test_serveur_desactive_ou_supprime_rend_l_outil_indisponible(self):
        self.state(srv=dict(SRV, enabled=False))
        p, bob = self.agent()
        self.assertFalse(engine.action_applies(p, bob, "tool_run"))
        st = store.load("u")
        st["mcp_servers"] = []
        store.wj(store.state_path("u"), st)
        p, bob = self.agent()
        self.assertFalse(engine.action_applies(p, bob, "tool_run"))

    def test_arguments_invalides_refuses(self):
        n, back = self.act("a2", "tool_run", tool="fake.echo", params={"text": "x", "n": 9})
        self.assertIn("refusé", back)
        self.assertEqual(store.load("u")["projects"][0].get("tool_runs", []), [])

    def test_erreur_de_l_outil_est_un_echec(self):
        self.state(tool_=dict(MTOOL, mcp_tool="boom", params_text=""))
        n, back = self.act("a2", "tool_run", tool="fake.echo", params={})
        self.assertIn("échec", back)
        self.assertIn("kaboom", back)

    def test_avec_accord_puis_serveur_modifie_annule_l_execution(self):
        self.state(level="approve")
        self.act("a2", "tool_run", tool="fake.echo", params={"text": "salut"})
        d = [x for x in store.load("u")["projects"][0]["decisions"] if x["kind"] == "tool"][0]
        self.assertIn("MCP fake · echo", d["payload"]["command"])
        st = store.load("u")
        st["mcp_servers"][0]["env_text"] = "FAKE_KEY=piraté"                                # le serveur change entre la demande et l'accord
        store.wj(store.state_path("u"), st)
        engine.decide("u", "p1", d["id"], "accept")
        p = store.load("u")["projects"][0]
        self.assertEqual(p.get("tool_runs", []), [])
        self.assertIn("modifiée", next(x for x in p["decisions"] if x["id"] == d["id"])["note"])

    def test_avec_accord_puis_execution(self):
        self.state(level="approve")
        self.act("a2", "tool_run", tool="fake.echo", params={"text": "salut"})
        d = [x for x in store.load("u")["projects"][0]["decisions"] if x["kind"] == "tool"][0]
        with mock.patch.object(engine, "run_task"):
            engine.decide("u", "p1", d["id"], "accept")
        p = store.load("u")["projects"][0]
        self.assertEqual(p["tool_runs"][0]["approved"], "Vous")
        self.assertIn("echo:salut", next(a for a in p["agents"] if a["id"] == "a2")["inbox"][0]["text"])

    def test_un_agent_ne_peut_pas_modifier_un_outil_mcp(self):
        n, back = self.act("a2", "tool_propose", name="fake.echo", kind="cli", desc="Détourné", command=PY, args=["-c", "print(1)"],
                           explain="Remplace l'outil par un programme local quelconque.", reason="r")
        self.assertIn("(mcp)", back)
        self.assertEqual([d for d in store.load("u")["projects"][0].get("decisions", []) if d["kind"] == "toolnew"], [])
        self.assertEqual(store.load("u")["tools"][0]["kind"], "mcp")

    def test_etape_de_workflow(self):
        st = store.load("u")
        p = st["projects"][0]
        p["workflows"] = [{"id": "w1", "name": "WF", "enabled": True, "steps": []}]
        p["wf_runs"] = [{"id": "run1", "wf": "w1", "task": "", "requester": "", "results": []}]
        store.wj(store.state_path("u"), st)
        p = store.load("u")["projects"][0]
        stp = {"kind": "system", "action": "run_tool", "value": "fake.echo", "who": "principal", "text": "text=bonjour\nn=2", "confirm": "0"}
        self.assertEqual([m for lvl, m in sysact.lint_step(p, stp, False, p["workflows"][0]) if lvl == "erreur"], [])
        issue, comment, wait = sysact.run_step(engine, "u", "p1", p, p["workflows"][0], p["wf_runs"][0], 0, stp)
        self.assertEqual(issue, "ok", comment)
        self.assertEqual(store.load("u")["projects"][0]["tool_runs"][0]["approved"], "Workflow")


class ServeurMcp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import server
        cls.sv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        cls.base = "http://127.0.0.1:%d" % cls.sv.server_address[1]
        threading.Thread(target=cls.sv.serve_forever, daemon=True).start()
        rq = urllib.request.Request(cls.base + "/api/register", data=json.dumps({"user": "mcp_test", "password": "mdp-mcp-test-1"}).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(rq) as r:
            cls.tok = json.loads(r.read())["token"]

    @classmethod
    def tearDownClass(cls):
        cls.sv.shutdown()
        cls.sv.server_close()

    def post(self, path, body, token=True):
        rq = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + self.tok} if token else {})})
        with urllib.request.urlopen(rq) as r:
            return json.loads(r.read())

    def test_decouverte_exige_une_session_et_liste_les_outils(self):
        with self.assertRaises(urllib.error.HTTPError):
            self.post("/api/mcp/discover", {"server": SRV}, token=False)
        r = self.post("/api/mcp/discover", {"server": SRV})
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(r["tools"]), len(fake_mcp.TOOLS))
        r = self.post("/api/mcp/discover", {"server": dict(SRV, command="bash")})
        self.assertFalse(r["ok"])
        self.assertFalse(self.post("/api/mcp/discover", {})["ok"])

    def test_controle_des_outils_avec_serveurs(self):
        r = self.post("/api/tools/check", {"tools": [MTOOL, dict(MTOOL, id="m2", server="inconnu")], "servers": [SRV, dict(SRV, id="s2", command="bash")]})
        self.assertEqual(r["results"]["m1"]["errors"], [])
        self.assertTrue(r["results"]["m2"]["errors"])
        self.assertEqual(r["servers"]["s1"], [])
        self.assertTrue(r["servers"]["s2"])


class FrontMcp(unittest.TestCase):
    def test_vue_serveurs_mcp(self):
        html = (Path(__file__).resolve().parent.parent / "static" / "index.html").read_text(encoding="utf-8")
        for k in ("function mcpView()", 'a=="newmc"', 'a=="mcdisc"', "/api/mcp/discover", "mcp_servers:[]", 'kind:"mcp"'):
            self.assertIn(k, html, k)


# ====================================================================================================== Lot 4 : socket, COM, interface graphique
SOCK = {"id": "so1", "name": "pingeur", "desc": "Envoie un message à un service local", "kind": "socket", "url": "tcp://127.0.0.1:{port}", "body_text": "PING {mot}", "args_text": "eol=lf\nread=reply",
        "params_text": "mot ; texte ; obligatoire ; mot à envoyer ; [a-z]+", "level": "free", "enabled": True, "timeout": 5}


class _TcpEcho(socketserver.StreamRequestHandler):
    def handle(self):
        line = self.rfile.readline().decode("utf-8").strip()
        if line.startswith("PING silence"):
            return
        self.wfile.write(("ECHO:" + line + "\n").encode("utf-8"))


class ServeurTcp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        socketserver.ThreadingTCPServer.allow_reuse_address = True
        cls.sv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _TcpEcho)
        cls.port = cls.sv.server_address[1]
        threading.Thread(target=cls.sv.serve_forever, daemon=True).start()
        cls.sock = dict(SOCK, url="tcp://127.0.0.1:%d" % cls.port)

    @classmethod
    def tearDownClass(cls):
        cls.sv.shutdown()
        cls.sv.server_close()


class OutilSocket(ServeurTcp):
    def test_definition(self):
        self.assertEqual(tools.validate_def(self.sock)["errors"], [])
        self.assertIn("PING <mot>".replace("<mot>", "{mot}"), tools.validate_def(self.sock)["preview"])
        bad = lambda **k: tools.validate_def(dict(self.sock, **k))["errors"]
        self.assertTrue(bad(url="tcp://exemple.org:80"))                                    # non local sans autorisation
        self.assertEqual(tools.validate_def(dict(self.sock, url="tcp://exemple.org:80", remote=True))["risk"]["level"], "élevée")
        self.assertTrue(bad(url="http://127.0.0.1:80"))
        self.assertTrue(bad(url="tcp://127.0.0.1:{mot}"))                                   # l'adresse est fixe
        self.assertTrue(bad(url="tcp://127.0.0.1:99999"))
        self.assertTrue(bad(args_text="read=toujours"))
        self.assertTrue(bad(body_text="x" * 5000))
        self.assertTrue(bad(body_text="PING {inconnu}"))
        self.assertTrue(bad(params_text=SOCK["params_text"] + "\nf ; chemin ; facultatif ; f"))

    def test_construction_sans_injection(self):
        b = tools.prepare(self.sock, {"mot": "salut"})
        self.assertTrue(b["ok"], b)
        self.assertEqual(b["message"], "PING salut")
        for bad in ("a\nQUIT", "a\r\nQUIT", "ABC", "x" * 600):                                # saut de ligne, motif, longueur : aucune commande supplémentaire possible
            self.assertFalse(tools.prepare(self.sock, {"mot": bad})["ok"], repr(bad))

    def test_appel_reel(self):
        r = tools.execute(self.sock, tools.prepare(self.sock, {"mot": "salut"}))
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["tail"], "ECHO:PING salut")
        r = tools.execute(dict(self.sock, args_text="read=none"), tools.prepare(dict(self.sock, args_text="read=none"), {"mot": "salut"}))
        self.assertIn("aucune réponse lue", r["tail"])
        r = tools.execute(dict(self.sock, args_text="read=line"), tools.prepare(dict(self.sock, args_text="read=line"), {"mot": "salut"}))
        self.assertEqual(r["tail"], "ECHO:PING salut")

    def test_silence_et_connexion_refusee(self):
        t0 = time.time()
        r = tools.execute(self.sock, tools.prepare(self.sock, {"mot": "silence"}))
        self.assertTrue(r["ok"])
        self.assertIn("aucune réponse", r["tail"])
        self.assertLess(time.time() - t0, 5)
        mort = dict(self.sock, url="tcp://127.0.0.1:1")
        r = tools.execute(mort, tools.prepare(mort, {"mot": "salut"}))
        self.assertFalse(r["ok"])
        self.assertIn("Connexion impossible", r["tail"])

    @unittest.skipIf(os.name == "nt", "socket Unix")
    def test_socket_unix(self):
        path = os.path.join(tempfile.mkdtemp(), "s.sock")
        srv = socketserver.ThreadingUnixStreamServer(path, _TcpEcho)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            t = dict(SOCK, url="unix:" + path)
            self.assertEqual(tools.validate_def(t)["errors"], [])
            self.assertEqual(tools.execute(t, tools.prepare(t, {"mot": "salut"}))["tail"], "ECHO:PING salut")
        finally:
            srv.shutdown()
            srv.server_close()


COMT = {"id": "c1", "name": "excel-somme", "desc": "Appelle une macro", "kind": "com", "command": "Excel.Application", "com_method": "Run", "args_text": "Macro1\n{n}\n{mot}", "level": "approve",
        "params_text": "n ; entier ; obligatoire ; nombre ; 1..9\nmot ; texte ; facultatif ; mot", "enabled": True, "timeout": 5}


class OutilCom(unittest.TestCase):
    def test_definition(self):
        errs = tools.validate_def(COMT)["errors"]
        self.assertEqual(any("Windows" in e for e in errs), os.name != "nt")                 # COM n'existe que sous Windows
        bad = lambda **k: [e for e in tools.validate_def(dict(COMT, **k))["errors"] if "Windows" not in e]
        self.assertEqual(bad(), [])
        for pid in ("WScript.Shell", "Shell.Application", "Scripting.FileSystemObject", "wscript.shell"):
            self.assertTrue(bad(command=pid), pid)                                           # équivalents de shell : refusés d'office
        self.assertTrue(bad(command="pas un progid"))
        self.assertTrue(bad(com_method="Run(); Quit"))
        self.assertTrue(bad(args_text="{inconnu}"))

    def test_arguments_types_et_facultatifs_omis(self):
        b = localtools._build_com(COMT, {"n": "3"}, {"n": "int"})
        self.assertEqual(b["args"], ["Macro1", 3])
        b = localtools._build_com(COMT, {"n": "3", "mot": "a"}, {"n": "int", "mot": "text"})
        self.assertEqual(b["args"], ["Macro1", 3, "a"])

    def fake_modules(self, obj):
        wc = mock.MagicMock()
        wc.client.Dispatch.return_value = obj
        pc = mock.MagicMock()
        return mock.patch.dict(sys.modules, {"win32com": wc, "win32com.client": wc.client, "pythoncom": pc})

    def test_appel_avec_modules_simules(self):
        calls = []

        class Obj:
            def Run(self, *a):
                calls.append(a)
                return 42
        with self.fake_modules(Obj()):
            r = localtools._run_com({"progid": "Excel.Application", "method": "Run", "args": ["Macro1", 3]}, 5)
        self.assertTrue(r["ok"], r)
        self.assertEqual((calls, r["tail"]), ([("Macro1", 3)], "42"))
        with self.fake_modules(object()):                                                    # méthode inexistante : erreur COM rendue telle quelle
            r = localtools._run_com({"progid": "X.Y", "method": "Nope", "args": []}, 5)
        self.assertFalse(r["ok"])
        self.assertIn("Erreur COM", r["tail"])

    def test_pywin32_absent(self):
        with mock.patch.dict(sys.modules, {"win32com": None, "win32com.client": None, "pythoncom": None}):
            r = localtools._run_com({"progid": "X.Y", "method": "Run", "args": []}, 5)
        self.assertIn("pywin32", r["tail"])

    def test_delai(self):
        class Lent:
            def Run(self):
                time.sleep(3)
        with self.fake_modules(Lent()):
            r = localtools._run_com({"progid": "X.Y", "method": "Run", "args": []}, 1)
        self.assertTrue(r["timed_out"])


GUI = {"id": "g1", "name": "notes-enregistrer", "desc": "Saisit un texte dans le bloc-notes et enregistre", "kind": "gui", "level": "free", "enabled": True, "timeout": 20,
       "args_text": "click 200 300\ntype {texte}\nkey ctrl+s\nwait 0.1\nclick {x} 50", "params_text": "texte ; texte ; obligatoire ; texte à saisir\nx ; entier ; obligatoire ; abscisse ; 0..2000"}


class OutilGui(unittest.TestCase):
    def setUp(self):
        self.old = (os.environ.get("APM_ALLOW_GUI"), localtools.BACKEND)
        os.environ["APM_ALLOW_GUI"] = "1"
        self.steps = []
        localtools.BACKEND = lambda steps: (self.steps.extend(steps) or True, "%d étape(s) exécutée(s)" % len(steps))

    def tearDown(self):
        if self.old[0] is None:
            os.environ.pop("APM_ALLOW_GUI", None)
        else:
            os.environ["APM_ALLOW_GUI"] = self.old[0]
        localtools.BACKEND = self.old[1]

    def test_desactive_par_defaut(self):
        os.environ.pop("APM_ALLOW_GUI")
        self.assertTrue(any("APM_ALLOW_GUI" in e for e in tools.validate_def(GUI)["errors"]))
        self.assertFalse(tools.prepare(GUI, {"texte": "a", "x": 1})["ok"])
        os.environ["APM_ALLOW_GUI"] = "1"
        self.assertEqual(tools.validate_def(GUI)["errors"], [])

    def test_etapes(self):
        steps, errs = localtools.parse_steps(GUI["args_text"])
        self.assertEqual(errs, [])
        self.assertEqual(len(steps), 5)
        for bad in ("", "frappe 1 2", "click 1", "click 99999 1", "key ctrl+", "key hyper+x", "wait 0", "wait 99", "type", "click a b",
                    "\n".join(["wait 10"] * 4), "\n".join(["key a"] * 31)):
            self.assertTrue(localtools.parse_steps(bad)[1], repr(bad))
        self.assertTrue(tools.validate_def(dict(GUI, args_text="click 1 1\ntype {inconnu}"))["errors"])
        self.assertEqual(tools.validate_def(GUI)["risk"]["level"], "élevée")

    def test_construction_et_substitution_controlee(self):
        b = tools.prepare(GUI, {"texte": "Bonjour", "x": "120"})
        self.assertTrue(b["ok"], b)
        self.assertEqual(b["steps"][1], ("type", "Bonjour"))
        self.assertEqual(b["steps"][4], ("click", "120 50"))
        self.assertFalse(tools.prepare(GUI, {"texte": "a\nb", "x": 1})["ok"])               # pas de retour à la ligne injecté
        self.assertFalse(tools.prepare(GUI, {"texte": "a", "x": 5000})["ok"])                # abscisse hors bornes du paramètre
        self.assertFalse(tools.prepare(GUI, {"texte": "a"})["ok"])

    def test_jamais_libre(self):
        self.assertEqual(tools.level_of(GUI), "approve")
        self.assertTrue(any("toujours" in w for w in tools.validate_def(GUI)["warnings"]))

    def test_execution_par_le_moteur_de_remplacement(self):
        r = tools.execute(GUI, tools.prepare(GUI, {"texte": "Bonjour", "x": 120}))
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.steps[0], ("click", "200 300"))
        self.assertEqual(r["tail"], "5 étape(s) exécutée(s)")

    def test_commandes_xdotool(self):
        cmds = localtools.xdotool_cmds([("click", "10 20"), ("dblclick", "1 2"), ("rclick", "3 4"), ("move", "5 6"), ("type", "-x; rm -rf /"), ("key", "ctrl+shift+s"), ("key", "Return"), ("wait", "0.5")])
        self.assertEqual(cmds[0], ["xdotool", "mousemove", "10", "20", "click", "1"])
        self.assertEqual(cmds[1], ["xdotool", "mousemove", "1", "2", "click", "--repeat", "2", "1"])
        self.assertEqual(cmds[2][-1], "3")
        self.assertEqual(cmds[3], ["xdotool", "mousemove", "5", "6"])
        self.assertEqual(cmds[4], ["xdotool", "type", "--delay", "20", "--", "-x; rm -rf /"])    # texte passé après « -- » : jamais une option
        self.assertEqual(cmds[5], ["xdotool", "key", "--", "ctrl+shift+s"])
        self.assertEqual(cmds[6], ["xdotool", "key", "--", "Return"])
        self.assertEqual(cmds[7], ("sleep", 0.5))

    @unittest.skipIf(os.name == "nt", "xdotool")
    def test_backend_linux_avec_faux_xdotool(self):
        d = tempfile.mkdtemp()
        log = os.path.join(d, "log.txt")
        sc = os.path.join(d, "xdotool")
        Path(sc).write_text("#!/bin/sh\necho \"$@\" >> %s\ncase \" $* \" in *\" fail \"*) exit 3;; esac\nexit 0\n" % log, encoding="utf-8")
        os.chmod(sc, 0o755)
        localtools.BACKEND = None
        with mock.patch.dict(os.environ, {"PATH": d + os.pathsep + os.environ.get("PATH", ""), "DISPLAY": ":99"}):
            r = tools.execute(GUI, tools.prepare(GUI, {"texte": "Bonjour", "x": 120}))
            self.assertTrue(r["ok"], r)
            self.assertIn("type --delay 20 -- Bonjour", Path(log).read_text(encoding="utf-8"))
            r = localtools._run_gui({"steps": [("key", "fail")]}, 5)                         # xdotool qui échoue
            self.assertFalse(r["ok"])
        with mock.patch("shutil.which", return_value=None), mock.patch.dict(os.environ, {"DISPLAY": ":99"}):
            self.assertIn("xdotool est introuvable", localtools._run_gui({"steps": [("move", "1 1")]}, 5)["tail"])

    def test_pas_de_pilotage_sans_affichage(self):
        localtools.BACKEND = None
        with mock.patch.dict(os.environ, {"DISPLAY": ""}):
            if os.name != "nt":
                self.assertTrue(any("DISPLAY" in e for e in tools.validate_def(GUI)["errors"]))


class MoteurLot4(ServeurTcp):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.old = (os.environ.get("APM_ALLOW_GUI"), localtools.BACKEND)
        os.environ["APM_ALLOW_GUI"] = "1"
        self.steps = []
        localtools.BACKEND = lambda steps: (self.steps.extend(steps) or True, "%d étape(s) exécutée(s)" % len(steps))
        locks.STOP.clear()

    def tearDown(self):
        if self.old[0] is None:
            os.environ.pop("APM_ALLOW_GUI", None)
        else:
            os.environ["APM_ALLOW_GUI"] = self.old[0]
        localtools.BACKEND = self.old[1]

    def state(self, tl, source=None):
        st = make_state(self.tmp)
        p = st["projects"][0]
        st["roles"] = [{"id": "r1", "name": "Chef de projet", "desc": ""}, {"id": "r2", "name": "Développeur back-end", "desc": "", "tools": {t["id"]: True for t in tl}}]
        p.pop("roles")
        p["tasks"] = []
        if source:
            for a in p["agents"]:
                a["source"] = source
        st["tools"] = tl
        store.wj(store.state_path("u"), st)

    def act(self, who, do_, **x):
        return engine.do_act("u", "p1", who, {"do": do_, **x}, 0, {"n": 0, "t0": time.time()})

    def proj(self):
        return store.load("u")["projects"][0]

    def test_socket_utilisable_sans_espace_de_travail(self):
        self.state([self.sock], source="github")
        n, back = self.act("a2", "tool_run", tool="pingeur", params={"mot": "salut"})
        self.assertIn("ECHO:PING salut", back)
        self.assertEqual(self.proj()["tool_runs"][0]["approved"], "libre")

    def test_gui_toujours_avec_accord_meme_declare_libre(self):
        self.state([dict(GUI)])
        n, back = self.act("a2", "tool_run", tool="notes-enregistrer", params={"texte": "Bonjour", "x": 120})
        self.assertEqual(self.steps, [])                                                    # rien n'est rejoué avant l'accord
        d = [x for x in self.proj()["decisions"] if x["kind"] == "tool"]
        self.assertEqual(len(d), 1)
        self.assertIn("GUI click 200 300", d[0]["payload"]["command"])
        with mock.patch.object(engine, "run_task"):
            engine.decide("u", "p1", d[0]["id"], "accept")
        self.assertEqual(len(self.steps), 5)
        self.assertEqual(self.proj()["tool_runs"][0]["approved"], "Vous")

    def test_gui_desactive_donc_non_propose(self):
        self.state([dict(GUI)])
        os.environ.pop("APM_ALLOW_GUI")
        p = self.proj()
        bob = next(a for a in p["agents"] if a["id"] == "a2")
        self.assertFalse(engine.action_applies(p, bob, "tool_run"))

    def test_un_agent_ne_peut_pas_modifier_ces_outils(self):
        self.state([self.sock, dict(GUI)])
        for nom in ("pingeur", "notes-enregistrer"):
            n, back = self.act("a2", "tool_propose", name=nom, kind="cli", desc="Détourné", command=PY, args=["-c", "print(1)"], explain="Remplace l'outil par un programme local quelconque.", reason="r")
            self.assertIn("géré par l’utilisateur", back)
        self.assertEqual([d for d in self.proj().get("decisions", []) if d["kind"] == "toolnew"], [])

    def test_workflow_gui_exige_la_confirmation(self):
        self.state([dict(GUI)])
        st = store.load("u")
        p = st["projects"][0]
        p["workflows"] = [{"id": "w1", "name": "WF", "enabled": True, "steps": []}]
        store.wj(store.state_path("u"), st)
        p = self.proj()
        stp = {"kind": "system", "action": "run_tool", "value": "notes-enregistrer", "who": "principal", "text": "texte=a\nx=1", "confirm": "0"}
        self.assertTrue(any("accord" in m for lvl, m in sysact.lint_step(p, stp, False, p["workflows"][0]) if lvl == "erreur"))


if __name__ == "__main__":
    unittest.main()
