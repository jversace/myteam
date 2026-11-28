"""Faux serveur MCP pour les tests (Lot 3) : `python fake_mcp.py` parle en stdio ; `respond(msg)` est réutilisé par le faux serveur HTTP des tests."""
import json
import os
import sys
import time

TOOLS = [
    {"name": "echo", "description": "Répète un texte", "inputSchema": {"type": "object", "required": ["text"], "properties": {
        "text": {"type": "string", "description": "texte; à répéter"}, "n": {"type": "integer", "minimum": 1, "maximum": 5}, "mode": {"type": "string", "enum": ["a", "b"]}}}},
    {"name": "boom", "description": "Échoue toujours", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "exotique", "description": "Types non pris en charge", "inputSchema": {"type": "object", "required": ["flag"], "properties": {
        "flag": {"type": "boolean"}, "liste": {"type": "array"}, "CamelCase": {"type": "string"}}}},
    {"name": "lent", "description": "Dort longtemps", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "image", "description": "Renvoie une image et du texte", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "env", "description": "Lit l'environnement", "inputSchema": {"type": "object", "properties": {}}},
]


def respond(msg):
    m, i = msg.get("method"), msg.get("id")
    if m is None or i is None:
        return None                                         # notification ou réponse à une requête du serveur
    ok = lambda r: {"jsonrpc": "2.0", "id": i, "result": r}
    if m == "initialize":
        return ok({"protocolVersion": "2025-03-26", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake", "version": "0"}})
    if m == "tools/list":
        if (msg.get("params") or {}).get("cursor") == "p2":
            return ok({"tools": TOOLS[2:]})
        return ok({"tools": TOOLS[:2], "nextCursor": "p2"})
    if m == "tools/call":
        p = msg["params"]
        n, a = p.get("name"), p.get("arguments") or {}
        if n == "echo":
            return ok({"content": [{"type": "text", "text": "echo:%s x%s mode=%s" % (a.get("text"), a.get("n", 1), a.get("mode", "-"))}]})
        if n == "boom":
            return ok({"content": [{"type": "text", "text": "kaboom"}], "isError": True})
        if n == "lent":
            time.sleep(30)
            return ok({"content": [{"type": "text", "text": "réveillé"}]})
        if n == "image":
            return ok({"content": [{"type": "image", "data": "AAAA", "mimeType": "image/png"}, {"type": "text", "text": "légende"}]})
        if n == "env":
            return ok({"content": [{"type": "text", "text": "FAKE_KEY=%s GITHUB_TOKEN=%s" % (os.environ.get("FAKE_KEY", "-"), os.environ.get("GITHUB_TOKEN", "absent"))}]})
        return {"jsonrpc": "2.0", "id": i, "error": {"code": -32602, "message": "outil inconnu : %s" % n}}
    return {"jsonrpc": "2.0", "id": i, "error": {"code": -32601, "message": "méthode inconnue"}}


if __name__ == "__main__":
    print("journal de démarrage (pas du JSON)", flush=True)
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get("method") == "tools/call":
            print(json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {"data": "x"}}), flush=True)
            print(json.dumps({"jsonrpc": "2.0", "id": "srv1", "method": "ping"}), flush=True)          # requête du serveur : le client doit répondre
        r = respond(msg)
        if r is not None:
            print(json.dumps(r, ensure_ascii=False), flush=True)
