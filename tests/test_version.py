"""Versionnement : format du numéro, concordance avec CHANGELOG.md, route publique, titre et menu « À propos »."""
import json
import os
import re
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

os.environ.setdefault("APM_DATA", tempfile.mkdtemp())

import version  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class Numero(unittest.TestCase):
    def test_format(self):
        self.assertRegex(version.VERSION, r"^\d+\.\d+\.\d+$")

    def test_changelog_concorde_avec_version(self):
        """Rappel de la règle : toute modification met à jour version.py ET l'entrée de tête du CHANGELOG."""
        txt = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        m = re.search(r"^## \[(\d+\.\d+\.\d+)\]", txt, re.M)
        self.assertIsNotNone(m, "CHANGELOG.md sans entrée de version")
        self.assertEqual(m.group(1), version.VERSION, "version.py et CHANGELOG.md ne concordent pas")

    def test_release_notes_pour_chaque_version(self):
        """Règle : chaque version du CHANGELOG a ses release notes `release-notes/vX.Y.Z.md` (rédigées pour l'utilisateur)."""
        txt = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        versions = re.findall(r"^## \[(\d+\.\d+\.\d+)\]", txt, re.M)
        self.assertIn(version.VERSION, versions)
        for v in versions:
            f = ROOT / "release-notes" / ("v%s.md" % v)
            self.assertTrue(f.exists(), "release notes manquantes : %s" % f.name)
            body = f.read_text(encoding="utf-8")
            self.assertTrue(body.startswith("# myTeam v%s" % v), f.name)
            for h in ("## En bref", "## Nouveautés", "## À savoir avant de mettre à jour", "## Mise à jour", "## Limites connues"):
                self.assertIn(h, body, "%s : section « %s » manquante" % (f.name, h))

    def test_manuel_utilisateur(self):
        """Le manuel `docs/MANUEL.md` existe, a la structure attendue, ses liens internes sont valides et il déclare une version connue du CHANGELOG."""
        f = ROOT / "docs" / "MANUEL.md"
        self.assertTrue(f.exists(), "docs/MANUEL.md manquant")
        body = f.read_text(encoding="utf-8")
        self.assertTrue(body.startswith("# Manuel utilisateur de myTeam"))
        for h in ("## 1. Introduction", "## 2. Démarrage rapide", "## 3. L'interface et ses contrôles", "## 4. Comment ça marche : les mécanismes", "## 5. Cas d'usage pas à pas",
                  "## 6. Conseils : faire ceci plutôt que cela", "## 7. Dépannage", "## 8. Glossaire"):
            self.assertIn(h, body, "section manquante : " + h)
        m = re.search(r"\*\*Version du manuel : (\d+\.\d+\.\d+)\*\*", body)
        self.assertIsNotNone(m, "« Version du manuel : X.Y.Z » manquante")
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("## [%s]" % m.group(1), changelog, "la version du manuel n'existe pas dans le CHANGELOG")
        slug = lambda h: re.sub(r"[^\w\- ]", "", h.strip().lower()).replace(" ", "-")
        anchors = {slug(re.sub(r"^#+\s*", "", l)) for l in body.splitlines() if re.match(r"^#{1,6} ", l)}
        for a in re.findall(r"\]\(#([^)]+)\)", body):
            self.assertIn(a, anchors, "lien interne cassé : #" + a)
        for p in re.findall(r"\]\((\.\./[^)#]+)", body):
            self.assertTrue((ROOT / "docs" / p).resolve().exists(), "fichier lié introuvable : " + p)

    def test_lien_du_manuel_dans_a_propos(self):
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn("Manuel utilisateur", html)
        self.assertIn("MAN=v.manual", html)
        self.assertTrue(version.MANUAL_URL.endswith("/docs/MANUEL.md"))

    def test_depot(self):
        self.assertEqual(version.REPO_URL, "https://github.com/jversace/myteam")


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

    def test_route_version_publique(self):
        with urllib.request.urlopen(self.base + "/api/version") as r:      # sans jeton : visible à la connexion
            d = json.loads(r.read())
        self.assertEqual(d, {"version": version.VERSION, "repo": version.REPO_URL, "manual": version.MANUAL_URL})

    def test_titre_de_page_versionne(self):
        with urllib.request.urlopen(self.base + "/") as r:
            html = r.read().decode("utf-8")
        self.assertIn("<title>myTeam v%s</title>" % version.VERSION, html)


class Front(unittest.TestCase):
    def test_a_propos_et_titre(self):
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-v="about"', html)
        self.assertIn("function aboutView()", html)
        self.assertIn("verTag()", html)


if __name__ == "__main__":
    unittest.main()
