"""Pruebas con un buzón IMAP (TLS) y un Ollama simulados. No usan red externa."""

import http.server
import json
import os
import pathlib
import select
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest

CARPETA = pathlib.Path(__file__).resolve().parents[3] / "scripts/ad-hoc/correo-privado"
sys.dont_write_bytecode = True
sys.path.insert(0, str(CARPETA))
import clasificar_correo as cc  # noqa: E402

CORREOS = [
    b"From: Tienda <promo@example.com>\r\nSubject: OFERTA\r\n\r\nRebajas SECRETO1\r\n",
    b"From: Banco <banco@example.com>\r\nSubject: =?utf-8?q?Factura_=1B[2Jpendiente?=\r\n"
    b"Content-Type: text/html; charset=utf-8\r\n\r\n<style>x{}</style><p>Pague SECRETO2</p>\r\n",
]


class OllamaFalso(http.server.BaseHTTPRequestHandler):
    modelos = [{"name": cc.MODELO}]
    contenido = None
    peticiones = []

    def log_message(self, *args):
        pass

    def _json(self, dato):
        cuerpo = json.dumps(dato).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        self._json({"models": self.modelos})

    def do_POST(self):
        cuerpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.peticiones.append((self.path, cuerpo))
        if self.path != "/api/chat":
            return self._json({"done": True})
        oferta = "OFERTA" in cuerpo["messages"][1]["content"]
        contenido = self.contenido or json.dumps(
            {"clase": "no_importante", "categoria": "publicidad"}
            if oferta
            else {"clase": "importante", "categoria": "banco_o_factura"}
        )
        self._json({"message": {"content": contenido}})


class ImapFalso(threading.Thread):
    def __init__(self, cert, clave):
        super().__init__(daemon=True)
        self.ordenes = []
        self.contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.contexto.load_cert_chain(cert, clave)
        self.escucha = socket.create_server(("127.0.0.1", 0))
        self.puerto = self.escucha.getsockname()[1]

    def run(self):
        while True:
            try:
                cliente, _ = self.escucha.accept()
            except OSError:
                return
            try:
                with self.contexto.wrap_socket(cliente, server_side=True) as s:
                    self.atender(s)
            except OSError:
                pass  # el cliente ha rechazado el certificado

    def atender(self, s):
        s.sendall(b"* OK listo\r\n")
        for linea in s.makefile("rb"):
            etiqueta, orden = linea.decode().strip().split(" ", 1)
            self.ordenes.append(orden)
            fin = "OK hecho"
            if orden.startswith("CAPABILITY"):
                s.sendall(b"* CAPABILITY IMAP4rev1\r\n")
            elif orden.startswith("LOGIN") and "buena" not in orden:
                fin = "NO mal"
            elif orden.startswith("EXAMINE"):
                s.sendall(b"* 2 EXISTS\r\n")
            elif orden.startswith("UID SEARCH"):
                s.sendall(b"* SEARCH 1 2\r\n")
            elif orden.startswith("UID FETCH"):
                n = int(orden.split()[2])
                m = CORREOS[n - 1]
                s.sendall(b"* %d FETCH (UID %d BODY[]<0> {%d}\r\n%s)\r\n" % (n, n, len(m), m))
            s.sendall(f"{etiqueta} {fin}\r\n".encode())
            if orden == "LOGOUT":
                return


@unittest.skipUnless(shutil.which("openssl"), "hace falta openssl para el certificado de prueba")
class Pruebas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.cert, clave = (os.path.join(cls.tmp.name, n) for n in ("cert.pem", "clave.pem"))
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
             "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
             "-keyout", clave, "-out", cls.cert],
            check=True, capture_output=True,
        )
        cls.imap = ImapFalso(cls.cert, clave)
        cls.imap.start()
        cls.ollama = http.server.ThreadingHTTPServer(("127.0.0.1", 0), OllamaFalso)
        threading.Thread(target=cls.ollama.serve_forever, daemon=True).start()
        cls.originales = (cc.OLLAMA, cc.imaplib.IMAP4_SSL.__init__.__defaults__)
        cc.OLLAMA = f"http://127.0.0.1:{cls.ollama.server_port}"
        cc.imaplib.IMAP4_SSL.__init__.__defaults__ = ("", cls.imap.puerto)

    @classmethod
    def tearDownClass(cls):
        cc.OLLAMA, cc.imaplib.IMAP4_SSL.__init__.__defaults__ = cls.originales
        cls.ollama.shutdown()
        cls.ollama.server_close()
        cls.imap.escucha.close()
        cls.tmp.cleanup()

    def setUp(self):
        OllamaFalso.modelos = [{"name": cc.MODELO}]
        OllamaFalso.contenido = None
        OllamaFalso.peticiones.clear()
        self.imap.ordenes.clear()

    def test_rechaza_certificado_no_fiable(self):
        with self.assertRaises(cc.ErrorClaro):
            cc.leer_buzon("localhost", "u", "buena", 5)
        self.assertEqual(self.imap.ordenes, [])

    def test_modelo_en_la_nube_o_ausente_rechazado(self):
        cc.comprobar_modelo(cc.MODELO)
        for ficha in (
            {"name": "mio:latest", "remote_host": "https://ollama.com"},
            {"name": "mio:latest", "remote_model": "x"},
            {"name": "mio:cloud"},
            {"name": "mio:120b-cloud"},
            {"name": "otro"},
        ):
            OllamaFalso.modelos = [ficha]
            pedido = ficha["name"] if ficha["name"] != "otro" else "mio"
            with self.subTest(ficha), self.assertRaises(cc.ErrorClaro):
                cc.comprobar_modelo(pedido)

    def test_respuesta_fuera_de_la_lista_es_revisar(self):
        correo = {"de": "a", "asunto": "b", "texto": "c"}
        for contenido in ("hola", "[]", '{"clase":"borrar","categoria":"otro"}',
                          '{"clase":"importante","categoria":"\\u001b[2J"}',
                          '{"clase":"importante","categoria":["otro"]}'):
            OllamaFalso.contenido = contenido
            with self.subTest(contenido):
                self.assertEqual(cc.clasificar(correo, cc.MODELO), ("revisar", "otro"))
        OllamaFalso.contenido = '{"clase":"importante","categoria":"sospechoso"}'
        self.assertEqual(cc.clasificar(correo, cc.MODELO), ("revisar", "sospechoso"))

    def test_lectura_de_mensajes(self):
        correo = cc.leer_mensaje(CORREOS[1])
        self.assertEqual(correo["texto"], "Pague SECRETO2")
        self.assertNotIn("\x1b", correo["asunto"])
        self.assertEqual(cc.limpiar("a\u202eb\x1b[31m\nc", 99), "a b [31m c")
        cc.leer_mensaje(b"")
        cc.leer_mensaje(b"Content-Type: text/plain; charset=nada\r\n\r\n\xff\xfe")

    def test_servidor(self):
        self.assertEqual(cc.elegir_servidor("a@GMAIL.com"), "imap.gmail.com")
        for direccion in ("a@hotmail.com", "a@desconocido.example"):
            with self.assertRaises(cc.ErrorClaro):
                cc.elegir_servidor(direccion)

    def ejecutar(self, clave, casa):
        import pty

        lanzador = (
            "import sys; sys.dont_write_bytecode=True; sys.path.insert(0, sys.argv[1]);"
            "import clasificar_correo as cc; cc.OLLAMA=sys.argv[2];"
            "cc.imaplib.IMAP4_SSL.__init__.__defaults__=('', int(sys.argv[3]));"
            "sys.argv=['x','--servidor','localhost']; sys.exit(cc.main())"
        )
        maestro, esclavo = pty.openpty()
        entorno = {**os.environ, "SSL_CERT_FILE": self.cert, "HOME": casa, "TMPDIR": casa,
                   "http_proxy": "http://127.0.0.1:1", "PYTHONIOENCODING": "utf-8"}
        proceso = subprocess.Popen(
            [sys.executable, "-c", lanzador, str(CARPETA), cc.OLLAMA, str(self.imap.puerto)],
            stdin=esclavo, stdout=esclavo, stderr=esclavo, cwd=casa, env=entorno,
            start_new_session=True,
        )
        os.close(esclavo)
        salida = ""
        pasos = [("Tu correo: ", "u@example.com\n"), ("guarda): ", clave + "\n"), ("borrar: ", "s\n")]
        limite = time.monotonic() + 30
        try:
            while time.monotonic() < limite:
                if select.select([maestro], [], [], 0.2)[0]:
                    try:
                        trozo = os.read(maestro, 65536)
                    except OSError:
                        break
                    if not trozo:
                        break
                    salida += trozo.decode("utf-8", "replace")
                if pasos and pasos[0][0] in salida:
                    os.write(maestro, pasos.pop(0)[1].encode())
            return proceso.wait(timeout=5), salida
        finally:
            proceso.kill()
            proceso.wait()
            os.close(maestro)

    @unittest.skipIf(os.name == "nt", "necesita un pseudoterminal")
    def test_sesion_completa(self):
        with tempfile.TemporaryDirectory() as casa:
            codigo, salida = self.ejecutar("buena-clave", casa)
            self.assertEqual(os.listdir(casa), [], "no debe escribir ningún archivo")
        self.assertEqual(codigo, 0, salida)
        self.assertRegex(salida, r"=== IMPORTANTE \(1\) ===\s+\[banco o factura\] Banco")
        self.assertRegex(salida, r"=== NO IMPORTANTE \(1\) ===\s+\[publicidad\] Tienda")
        self.assertNotIn("buena-clave", salida)
        self.assertNotIn("SECRETO", salida)
        self.assertIn("\x1b[3J", salida)
        ordenes = [o.split()[0:2] for o in self.imap.ordenes]
        for orden in ordenes:
            self.assertIn(orden[0], ("CAPABILITY", "LOGIN", "EXAMINE", "UID", "LOGOUT"))
            if orden[0] == "UID":
                self.assertIn(orden[1], ("SEARCH", "FETCH"))
        lecturas = [o for o in self.imap.ordenes if o.startswith("UID FETCH")]
        self.assertEqual(len(lecturas), 2)
        self.assertTrue(all("BODY.PEEK[]" in o for o in lecturas))
        self.assertEqual(OllamaFalso.peticiones[-1],
                         ("/api/generate", {"model": cc.MODELO, "keep_alive": 0}))

    @unittest.skipIf(os.name == "nt", "necesita un pseudoterminal")
    def test_contrasena_incorrecta(self):
        with tempfile.TemporaryDirectory() as casa:
            codigo, salida = self.ejecutar("mala-clave", casa)
        self.assertEqual(codigo, 1)
        self.assertIn("rechazado el acceso", salida)
        self.assertNotIn("mala-clave", salida)
        self.assertNotIn("Traceback", salida)

    def test_no_permite_redirigir_a_un_archivo(self):
        r = subprocess.run([sys.executable, "-B", str(CARPETA / "clasificar_correo.py")],
                           stdin=subprocess.DEVNULL, capture_output=True)
        self.assertEqual((r.returncode, r.stdout), (1, b""))


if __name__ == "__main__":
    unittest.main()
