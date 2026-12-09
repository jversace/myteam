"""Proxy réseau (proxy.py) : réglage, contournement, authentification Basic, refus 407 sans nouvelle tentative,
git local, route d'essai, options du front. Un faux proxy HTTP local sert de témoin (aucun accès Internet)."""
import base64
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("APM_DATA", tempfile.mkdtemp())

import ai  # noqa: E402
import engine  # noqa: E402
import github  # noqa: E402
import gitlocal  # noqa: E402
import proxy  # noqa: E402
import store  # noqa: E402
from store import Err  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class FauxProxy:
    """Proxy qui exige `user:mdp` (Basic) : 407 sinon. CONNECT accepté (puis fermé), GET en absolu renvoyé en 200."""

    def __init__(self, user="jean", pwd="p@ss:w#rd%"):
        self.user, self.pwd = user, pwd
        self.seen = []                                   # (méthode, cible, en-tête Proxy-Authorization)
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _check(self):
                auth = self.headers.get("Proxy-Authorization")
                outer.seen.append((self.command, self.path, auth))
                want = "Basic " + base64.b64encode(("%s:%s" % (outer.user, outer.pwd)).encode()).decode()
                if auth != want:
                    self.send_response(407)
                    self.send_header("Proxy-Authenticate", 'Basic realm="test"')
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return False
                return True

            def do_CONNECT(self):
                if self._check():
                    self.send_response(200)
                    self.end_headers()
                    self.close_connection = True

            def do_GET(self):
                if self._check():
                    body = b'{"ok": true}'
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            do_HEAD = do_GET

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class Base(unittest.TestCase):
    def tearDown(self):
        proxy.configure({})


class Reglage(Base):
    def test_defauts_et_mode_inconnu(self):
        self.assertEqual(proxy.normalize({})["mode"], "system")
        self.assertEqual(proxy.normalize({"mode": "n'importe quoi"})["mode"], "system")
        self.assertEqual(proxy.normalize({"mode": "manual", "url": " http://p:1 "})["url"], "http://p:1")

    def test_erreurs_de_saisie(self):
        self.assertTrue(proxy.errors({"mode": "manual"}))                                          # adresse manquante
        self.assertTrue(proxy.errors({"mode": "manual", "url": "ftp://p:1"}))                       # schéma
        self.assertTrue(proxy.errors({"mode": "manual", "url": "http://p:99999"}))                  # port
        self.assertTrue(proxy.errors({"mode": "manual", "url": "http://u:x@p:8080"}))               # identifiants dans l'adresse
        self.assertTrue(proxy.errors({"mode": "system", "password": "x"}))                          # mot de passe sans identifiant
        self.assertEqual(proxy.errors({"mode": "manual", "url": "proxy.entreprise:8080", "user": "a", "password": "b"}), [])
        self.assertEqual(proxy.errors({}), [])

    def test_contournement(self):
        self.assertTrue(proxy.bypass("localhost", ""))
        self.assertTrue(proxy.bypass("127.0.0.1", ""))
        self.assertTrue(proxy.bypass("::1", ""))
        self.assertFalse(proxy.bypass("api.github.com", ""))
        np = ".interne.local, 10.0.0.0/8, srv.exemple.com:8080"
        self.assertTrue(proxy.bypass("wiki.interne.local", np))
        self.assertTrue(proxy.bypass("interne.local", np))
        self.assertTrue(proxy.bypass("10.4.5.6", np))
        self.assertTrue(proxy.bypass("srv.exemple.com", np))
        self.assertFalse(proxy.bypass("11.4.5.6", np))
        self.assertFalse(proxy.bypass("autre.exemple.com", np))
        self.assertTrue(proxy.bypass("n'importe.quoi", "*"))

    def test_identifiants_encodes(self):
        px = proxy.proxies({"mode": "manual", "url": "http://proxy.entreprise:8080", "user": "dom\\jean@x", "password": "p@ss:w#rd%"})
        self.assertEqual(px["http"], px["https"])
        self.assertIn("dom%5Cjean%40x:p%40ss%3Aw%23rd%25@proxy.entreprise:8080", px["https"])

    def test_mode_none_et_manuel_invalide(self):
        self.assertEqual(proxy.proxies({"mode": "none"}), {})
        self.assertEqual(proxy.proxies({"mode": "manual", "url": ""}), {})

    def test_mode_systeme_ajoute_les_identifiants(self):
        old = {k: os.environ.get(k) for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy")}
        try:
            for k in old:
                os.environ.pop(k, None)
            os.environ["HTTPS_PROXY"] = "http://proxy.entreprise:3128"
            self.assertEqual(proxy.proxies({"mode": "system"}), {"https": "http://proxy.entreprise:3128"})
            self.assertEqual(proxy.proxies({"mode": "system", "user": "jean", "password": "x y"}), {"https": "http://jean:x%20y@proxy.entreprise:3128"})
            os.environ["HTTPS_PROXY"] = "http://deja:la@proxy.entreprise:3128"          # identifiants déjà dans la variable : conservés
            self.assertEqual(proxy.proxies({"mode": "system", "user": "jean"}), {"https": "http://deja:la@proxy.entreprise:3128"})
        finally:
            for k, v in old.items():
                os.environ.pop(k, None)
                if v is not None:
                    os.environ[k] = v

    def test_masque_du_mot_de_passe(self):
        c = {"mode": "manual", "url": "http://p:1", "user": "a", "password": "S3cr&t!"}
        self.assertEqual(proxy.mask("erreur http://a:S3cr&t!@p:1 / S3cr%26t%21", c), "erreur http://a:***@p:1 / ***")
        self.assertEqual(proxy.mask("rien", c), "rien")

    def test_store_adopte_le_reglage(self):
        u = "px_" + os.urandom(3).hex()
        store.mutate(u, lambda st: st.update(proxy={"mode": "manual", "url": "http://p:8080", "user": "z"}))
        proxy.configure({})
        st = store.load(u)
        self.assertEqual(proxy.CONFIG["mode"], "manual")
        self.assertEqual(proxy.CONFIG["url"], "http://p:8080")
        self.assertEqual(st["proxy"]["user"], "z")


class ViaProxy(Base):
    def setUp(self):
        self.px = FauxProxy()

    def tearDown(self):
        self.px.close()
        proxy.configure({})

    def cfg(self, **k):
        c = {"mode": "manual", "url": self.px.url, "user": self.px.user, "password": self.px.pwd}
        c.update(k)
        return c

    def test_requete_http_authentifiee(self):
        proxy.configure(self.cfg())
        with proxy.urlopen(urllib.request.Request("http://exemple.invalid/x"), timeout=5) as r:
            self.assertEqual(json.load(r), {"ok": True})
        m, cible, auth = self.px.seen[-1]
        self.assertEqual((m, cible), ("GET", "http://exemple.invalid/x"))
        self.assertEqual(auth, "Basic " + base64.b64encode(("%s:%s" % (self.px.user, self.px.pwd)).encode()).decode())

    def test_hote_exclu_ou_local_sans_proxy(self):
        proxy.configure(self.cfg(no_proxy=".invalid"))
        with self.assertRaises(urllib.error.URLError):                 # connexion directe : le nom n'existe pas
            proxy.urlopen(urllib.request.Request("http://exemple.invalid/x"), timeout=5)
        self.assertEqual(self.px.seen, [])

    def test_mode_none_ignore_le_proxy(self):
        proxy.configure(self.cfg(mode="none"))
        with self.assertRaises(urllib.error.URLError):
            proxy.urlopen(urllib.request.Request("http://exemple.invalid/x"), timeout=5)
        self.assertEqual(self.px.seen, [])

    def test_essai_ok_et_407(self):
        r = proxy.test("http://exemple.invalid/", self.cfg())
        self.assertTrue(r["ok"], r)
        r = proxy.test("http://exemple.invalid/", self.cfg(password="faux"))
        self.assertFalse(r["ok"])
        self.assertIn("407", r["detail"])
        self.assertNotIn("faux", r["detail"])
        r = proxy.test("http://exemple.invalid/", self.cfg(user="", password=""))
        self.assertFalse(r["ok"])
        self.assertIn("Aucun identifiant", r["detail"])

    def test_tunnel_https_407_sans_nouvelle_tentative(self):
        """Le cas signalé : « Tunnel connection failed: 407 Proxy authentication required » → message clair, UNE seule tentative."""
        proxy.configure(self.cfg(password="faux"))
        old = ai.NET_BACKOFF
        ai.NET_BACKOFF = (0, 0)
        try:
            with self.assertRaises(Err) as cm:
                ai.call_ai({"apiKey": "k", "url": "https://api.exemple.invalid/v1", "model": "m", "kind": "openai", "name": "S"}, "sys", [{"role": "user", "content": "x"}])
        finally:
            ai.NET_BACKOFF = old
        self.assertIn("Proxy : authentification refusée (code 407)", cm.exception.msg)
        self.assertNotIn("injoignable", cm.exception.msg)
        self.assertEqual(engine.classify(cm.exception), "other")          # pas une panne passagère : le moteur ne rejoue pas
        self.assertEqual([s[0] for s in self.px.seen], ["CONNECT"])        # une seule tentative, pas trois

    def test_tunnel_https_accepte_avec_identifiants(self):
        """Avec de bons identifiants, le proxy ouvre le tunnel (l'échec TLS qui suit n'est plus un 407)."""
        proxy.configure(self.cfg())
        old = ai.NET_RETRIES
        ai.NET_RETRIES = 0
        try:
            with self.assertRaises(Err) as cm:
                ai.call_ai({"apiKey": "k", "url": "https://api.exemple.invalid/v1", "model": "m", "kind": "openai", "name": "S"}, "sys", [{"role": "user", "content": "x"}])
        finally:
            ai.NET_RETRIES = old
        self.assertNotIn("407", cm.exception.msg)
        m, cible, auth = self.px.seen[0]
        self.assertEqual((m, cible), ("CONNECT", "api.exemple.invalid:443"))
        self.assertTrue(auth.startswith("Basic "))

    def test_service_toujours_sans_proxy(self):
        proxy.configure(self.cfg())
        old = (ai.NET_RETRIES, ai.NET_BACKOFF)
        ai.NET_RETRIES, ai.NET_BACKOFF = 0, (0,)
        try:
            with self.assertRaises(Err) as cm:
                ai.call_ai({"apiKey": "k", "url": "https://api.exemple.invalid/v1", "model": "m", "kind": "openai", "name": "S", "proxy": "direct"}, "sys", [{"role": "user", "content": "x"}])
        finally:
            ai.NET_RETRIES, ai.NET_BACKOFF = old
        self.assertEqual(self.px.seen, [])
        self.assertIn("injoignable", cm.exception.msg)

    def test_github_407_sans_nouvelle_tentative(self):
        proxy.configure(self.cfg(password="faux"))
        old = (github.API, github.SLEEP)
        github.API, github.SLEEP = "https://api.exemple.invalid", lambda s: None
        try:
            with self.assertRaises(Err) as cm:
                github.call_status("tok", "GET", "/repos/a/b")
        finally:
            github.API, github.SLEEP = old
        self.assertIn("Proxy : authentification refusée", cm.exception.msg)
        self.assertEqual(len(self.px.seen), 1)

    def test_git_recoit_le_proxy_sans_fuite_du_mot_de_passe(self):
        proxy.configure(self.cfg())
        e = gitlocal._env("tok", "https://github.com/a/b.git", None, True)
        self.assertEqual(e["HTTPS_PROXY"], proxy.proxies()["https"])
        self.assertNotIn("HTTPS_PROXY", gitlocal._env("tok", "https://github.com/a/b.git", None, False))       # hors réseau : rien
        self.assertNotIn(self.px.pwd, gitlocal._clean("échec via " + proxy.proxies()["https"], "tok"))
        proxy.configure({"mode": "none"})
        self.assertEqual(gitlocal._env("", "https://github.com/a/b.git", None, True)["NO_PROXY"], "*")


class Route(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import server
        cls.sv = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        cls.base = "http://127.0.0.1:%d" % cls.sv.server_address[1]
        threading.Thread(target=cls.sv.serve_forever, daemon=True).start()
        cls.tok = cls.call("POST", "/api/register", {"user": "px" + os.urandom(3).hex(), "password": "mdp-solide-1"}, None)[1]["token"]

    @classmethod
    def tearDownClass(cls):
        cls.sv.shutdown()
        cls.sv.server_close()

    @classmethod
    def call(cls, method, path, body, tok):
        rq = urllib.request.Request(cls.base + path, json.dumps(body).encode() if body is not None else None, method=method,
                                    headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + tok} if tok else {})})
        try:
            with urllib.request.urlopen(rq) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_essai_exige_une_session(self):
        self.assertEqual(self.call("POST", "/api/proxy/test", {}, None)[0], 401)

    def test_essai_refuse_http_et_reglage_invalide(self):
        self.assertEqual(self.call("POST", "/api/proxy/test", {"url": "http://exemple.invalid"}, self.tok)[0], 400)
        c, d = self.call("POST", "/api/proxy/test", {"url": "https://exemple.invalid", "proxy": {"mode": "manual"}}, self.tok)
        self.assertEqual(c, 200)
        self.assertFalse(d["ok"])
        self.assertIn("Adresse du proxy manquante", d["detail"])

    def test_essai_via_faux_proxy(self):
        px = FauxProxy()
        try:
            c, d = self.call("POST", "/api/proxy/test", {"url": "https://exemple.invalid", "proxy": {"mode": "manual", "url": px.url, "user": "jean", "password": "mauvais"}}, self.tok)
            self.assertEqual(c, 200)
            self.assertFalse(d["ok"])
            self.assertIn("407", d["detail"])
            self.assertNotIn("mauvais", json.dumps(d))
        finally:
            px.close()


class Front(unittest.TestCase):
    def test_ecran_proxy_et_option_par_service(self):
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        for s in ('data-a="proxyset"', 'data-a="proxytest"', 'a=="proxyset"', "/api/proxy/test", "Proxy réseau", 'k:"proxy"', "Toujours sans proxy"):
            self.assertIn(s, html, s)


if __name__ == "__main__":
    unittest.main()
