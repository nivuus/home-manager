#!/usr/bin/env python3
"""A stand-in for the Stellantis login pages, served inside the worker container.

The worker's job is to play the real web login and catch the OAuth code on a
redirect to a `mymX://` URL that only the mobile app can open. This server
reproduces the three steps the worker's selectors expect, nothing more:

  GET /login    -> `#gigya-login-form` with username, password and submit;
  GET /confirm  -> `#cvs_from` with a submit, ONLY if the typed credentials
                   match (a wrong page has no confirm form, so the worker fails);
  GET /authorize -> 302 to mymap://oauth2redirect/fr?code=<CODE>.

Usage: fixture_server.py PORT EMAIL PASSWORD CODE
"""
import http.server
import sys
import urllib.parse

PORT, EMAIL, PASSWORD, CODE = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]

LOGIN = """<!doctype html><html><body>
<form id="gigya-login-form" action="/confirm" method="get">
  <input name="username" type="text">
  <input name="password" type="password">
  <input type="submit" value="Log in">
</form></body></html>"""

CONFIRM = """<!doctype html><html><body>
<form id="cvs_from" action="/authorize" method="get">
  <input type="submit" value="Authorize">
</form></body></html>"""

REFUSED = "<!doctype html><html><body>Wrong credentials</body></html>"


class Handler(http.server.BaseHTTPRequestHandler):
    def send_page(self, body):
        data = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(url.query)
        if url.path == "/login":
            self.send_page(LOGIN)
        elif url.path == "/confirm":
            typed = (query.get("username", [""])[0],
                     query.get("password", [""])[0])
            self.send_page(CONFIRM if typed == (EMAIL, PASSWORD) else REFUSED)
        elif url.path == "/authorize":
            self.send_response(302)
            self.send_header("Location",
                             f"mymap://oauth2redirect/fr?code={CODE}")
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self.send_error(404)


http.server.HTTPServer(("127.0.0.1", int(PORT)), Handler).serve_forever()
