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
    cabeceras = []
    respuesta_extra = {}
    estado = 200

    def log_message(self, *args):
        pass

    def _json(self, dato):
        cuerpo = json.dumps(dato).encode()
        self.send_response(self.estado)
        for nombre, valor in self.respuesta_extra.items():
            self.send_header(nombre, valor)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        self._json({"models": self.modelos})

    def do_POST(self):
        cuerpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.peticiones.append((self.path, cuerpo))
        self.cabeceras.append(self.headers)
        if self.path == "/v1/chat/completions":
            texto = self.contenido or 'Claro:\n```json\n{"categoria": "banco_o_factura"}\n```'
            return self._json({"choices": [{"message": {"content": texto}}]})
        if self.path != "/api/chat":
            return self._json({"done": True})
        oferta = "OFERTA" in cuerpo["messages"][1]["content"]
        contenido = self.contenido or json.dumps(
            {"categoria": "publicidad"}
            if oferta
            else {"categoria": "banco_o_factura"}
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
        OllamaFalso.cabeceras.clear()
        OllamaFalso.respuesta_extra = {}
        OllamaFalso.estado = 200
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
        for contenido in ("hola", "[]", '{"categoria":"borrar"}',
                          '{"categoria":"\\u001b[2J"}', '{"categoria":["otro"]}'):
            OllamaFalso.contenido = contenido
            with self.subTest(contenido):
                self.assertEqual(cc.clasificar(correo, cc.MODELO), ("revisar", "otro"))
        OllamaFalso.contenido = '{"categoria":"sospechoso"}'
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

    def test_omniroute_exige_destino_concreto_y_seguro(self):
        for modelo in (None, "", "auto", "auto/best", "combo/x", "mi-combo", "x/"):
            with self.subTest(modelo), self.assertRaises(cc.ErrorClaro):
                cc.OmniRoute(cc.OMNIROUTE, modelo, None)
        for url in ("http://192.168.1.5:20128", "http://localhost.evil.example", "ftp://localhost", "x"):
            with self.subTest(url), self.assertRaises(cc.ErrorClaro):
                cc.OmniRoute(url, "p/m", None)
        cc.OmniRoute("https://omni.example.com", "p/m", None)

    def test_omniroute_oculta_datos_y_desactiva_registros(self):
        omni = cc.OmniRoute(cc.OLLAMA, "prov/modelo", "clave1")
        correo = {
            "de": "Banco <aviso@banco.example>",
            "asunto": "Código 482913",
            "texto": "IBAN ES91 2100 0418 4502 0005 1332 tarjeta 4111-1111-1111-1111 "
                     "https://banco.example/r?token=abc " + "x" * 2000,
        }
        self.assertEqual(omni.clasificar(correo), ("importante", "banco_o_factura"))
        enviado = json.dumps(OllamaFalso.peticiones[-1][1], ensure_ascii=False)
        for secreto in ("aviso@", "482913", "2100", "1332", "4111", "token", "x" * 601):
            self.assertNotIn(secreto, enviado)
        self.assertIn("***@banco.example", enviado)
        cabeceras = OllamaFalso.cabeceras[-1]
        for nombre in ("log", "memory", "cache"):
            self.assertEqual(cabeceras[f"x-omniroute-no-{nombre}"], "true")
        self.assertEqual(cabeceras["Authorization"], "Bearer clave1")

    def test_omniroute_se_detiene_si_cambia_el_proveedor(self):
        correo = {"de": "a", "asunto": "b", "texto": "c"}
        omni = cc.OmniRoute(cc.OLLAMA, "prov/modelo", None)
        OllamaFalso.respuesta_extra = {"X-OmniRoute-Provider": "prov"}
        omni.comprobar()
        for extra in ({"X-OmniRoute-Provider": "otro"},
                      {"X-OmniRoute-Emergency-Fallback": "from=a/b; to=nvidia/c"}):
            for estado in (200, 500):
                OllamaFalso.respuesta_extra, OllamaFalso.estado = extra, estado
                with self.subTest(extra, estado=estado), self.assertRaises(cc.ErrorClaro):
                    omni.clasificar(correo)

    def test_omniroute_errores(self):
        omni = cc.OmniRoute(cc.OLLAMA, "prov/modelo", None)
        OllamaFalso.contenido = "no sé"
        self.assertEqual(omni.clasificar({"de": "a", "asunto": "b", "texto": "c"}), ("revisar", "otro"))
        with self.assertRaises(cc.ErrorClaro):
            omni.comprobar()
        OllamaFalso.estado = 401
        with self.assertRaisesRegex(cc.ErrorClaro, "401"):
            omni.comprobar()

    def ejecutar(self, clave, casa, opciones=(), previos=()):
        import pty

        lanzador = (
            "import sys; sys.dont_write_bytecode=True; sys.path.insert(0, sys.argv[1]);"
            "import clasificar_correo as cc; cc.OLLAMA=sys.argv[2];"
            "cc.imaplib.IMAP4_SSL.__init__.__defaults__=('', int(sys.argv[3]));"
            "sys.argv=['x','--servidor','localhost']+sys.argv[4:]; sys.exit(cc.main())"
        )
        maestro, esclavo = pty.openpty()
        entorno = {**os.environ, "SSL_CERT_FILE": self.cert, "HOME": casa, "TMPDIR": casa,
                   "http_proxy": "http://127.0.0.1:1", "PYTHONIOENCODING": "utf-8"}
        proceso = subprocess.Popen(
            [sys.executable, "-c", lanzador, str(CARPETA), cc.OLLAMA, str(self.imap.puerto), *opciones],
            stdin=esclavo, stdout=esclavo, stderr=esclavo, cwd=casa, env=entorno,
            start_new_session=True,
        )
        os.close(esclavo)
        salida = ""
        pasos = [*previos, ("Tu correo: ", "u@example.com\n"), ("guarda): ", clave + "\n"), ("borrar: ", "s\n")]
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
    def test_sesion_omniroute(self):
        opciones = ("--omniroute", "--url-omniroute", cc.OLLAMA, "--modelo", "prov/modelo")
        previos = (("aceptar: ", "si\n"), ("no usas): ", "clave-omni\n"))
        with tempfile.TemporaryDirectory() as casa:
            codigo, salida = self.ejecutar("buena-clave", casa, opciones, previos)
            self.assertEqual(os.listdir(casa), [])
        self.assertEqual(codigo, 0, salida)
        self.assertIn("se envían a 'prov'", salida)
        self.assertIn("=== IMPORTANTE (2) ===", salida)
        self.assertNotIn("clave-omni", salida)
        rutas = [ruta for ruta, _ in OllamaFalso.peticiones]
        self.assertEqual(rutas, ["/v1/chat/completions"] * 3)
        self.assertNotIn("SECRETO", json.dumps(OllamaFalso.peticiones[0][1]))

    @unittest.skipIf(os.name == "nt", "necesita un pseudoterminal")
    def test_omniroute_sin_aceptar_no_envia_nada(self):
        opciones = ("--omniroute", "--url-omniroute", cc.OLLAMA, "--modelo", "prov/modelo")
        with tempfile.TemporaryDirectory() as casa:
            codigo, salida = self.ejecutar("buena-clave", casa, opciones, (("aceptar: ", "no\n"),))
        self.assertEqual((codigo, OllamaFalso.peticiones, self.imap.ordenes), (0, [], []), salida)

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
