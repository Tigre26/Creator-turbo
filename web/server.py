#!/usr/bin/env python3
# Creator Turbo - pagina "Abbina colori": serve web/index.html e inoltra a
# Moonraker le richieste /printer/ e /server/ (stessa origine: niente CORS).
# Solo libreria standard (gira con il Python della stampante, anche 3.8).
import os
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn

QUI = os.path.dirname(os.path.abspath(__file__))
PORTA = int(os.environ.get('RC_MAPPA_PORTA', '8090'))
MOONRAKER = os.environ.get('OC_MOONRAKER_URL', 'http://127.0.0.1:7125').rstrip('/')
# Solo le chiamate che servono alla pagina (niente cancellazioni ecc.)
CONSENTITE = {
    'GET': ('/printer/objects/query', '/server/files/list',
            '/server/files/metadata', '/server/files/gcodes/'),
    'HEAD': ('/server/files/gcodes/',),
    'POST': ('/printer/gcode/script', '/printer/print/start'),
}
PAGINE = {'/': 'index.html', '/index.html': 'index.html'}


class Gestore(BaseHTTPRequestHandler):
    server_version = 'RcMappa/1'

    def log_message(self, fmt, *args):
        pass

    def _rispondi(self, codice, corpo, tipo='text/plain; charset=utf-8',
                  extra=None):
        self.send_response(codice)
        self.send_header('Content-Type', tipo)
        self.send_header('Content-Length', str(len(corpo)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(corpo)

    def _inoltra(self):
        lung = int(self.headers.get('Content-Length') or 0)
        corpo = self.rfile.read(lung) if lung else None
        req = urllib.request.Request(MOONRAKER + self.path, data=corpo,
                                     method=self.command)
        for h in ('Content-Type', 'Range', 'Accept'):
            if self.headers.get(h):
                req.add_header(h, self.headers[h])
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                dati = r.read()
                extra = {}
                if r.headers.get('Content-Range'):
                    extra['Content-Range'] = r.headers['Content-Range']
                self._rispondi(r.status, dati, r.headers.get(
                    'Content-Type', 'application/octet-stream'), extra)
        except urllib.error.HTTPError as e:
            self._rispondi(e.code, e.read() or b'', e.headers.get(
                'Content-Type', 'text/plain; charset=utf-8'))
        except Exception as e:
            self._rispondi(502, ('Moonraker non risponde: %s' % e).encode())

    def _gestisci(self):
        percorso = self.path.split('?', 1)[0]
        if percorso.startswith(CONSENTITE.get(self.command, ())):
            return self._inoltra()
        nome = PAGINE.get(percorso)
        if nome and self.command in ('GET', 'HEAD'):
            with open(os.path.join(QUI, nome), 'rb') as f:
                return self._rispondi(200, f.read(), 'text/html; charset=utf-8')
        self._rispondi(404, b'non trovato')

    do_GET = do_POST = do_HEAD = _gestisci


class Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == '__main__':
    print('Abbina colori su porta %d, Moonraker %s' % (PORTA, MOONRAKER))
    sys.stdout.flush()
    Server(('', PORTA), Gestore).serve_forever()
