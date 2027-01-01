"""Intenta hacer trampa con cada agente. Ejecutar: python3 -m unittest discover -s tests"""

import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ORIGEN = Path(__file__).resolve().parents[1]
FALTA = {"ideas", "datos", "resultados", "examenes", "registro", "informes", "recetas", "costes", "pruebas", "estrategias", "mt5", "expedientes", ".git", ".llave", "mt5.json"}
MERCADO = "FALSO_D1"

CODIGO = "def decidir(h, p, m):\n    n = p['n']\n    return 0 if len(h.cierre) <= n else (1 if h.cierre[-1] > h.cierre[-1 - n] else -1)\n"
PRUEBAS = {
    "casos": [
        {"nombre": "sin historia", "parametros": {"n": 2}, "velas": [10, 11], "esperado": {"0": 0, "1": 0}},
        {"nombre": "sube", "parametros": {"n": 2}, "velas": [10, 11, 12], "esperado": {"2": 1}},
        {"nombre": "baja", "parametros": {"n": 2}, "velas": [12, 11, 10], "esperado": {"2": -1}},
    ]
}
COSTES = {"mercado": MERCADO, "spread_pct": 0.01, "comision_pct": 0.0, "deslizamiento_pct": 0.01, "swap_anual_pct": 1.0}


# Propias de las pruebas: así puedes cambiar reglas.json sin romperlas.
REGLAS = {
    "porcentaje_bloqueado": 30,
    "backtest": {"operaciones_min": 100, "sharpe_min": 1.0, "caida_max_pct": 15},
    "deflactado": {"probabilidad_min": 0.95},
    "estres": {"variantes_rentables_min_pct": 70},
    "examen": {"operaciones_min": 20, "sharpe_min": 0.8, "sharpe_min_vs_backtest_pct": 60, "caida_max_pct": 15},
    "examenes_max_por_mercado": 2,
}


def receta(sid, **cambios):
    base = {
        "id": sid, "mercado": MERCADO, "hipotesis": "inercia", "entrada": "x", "salida": "y",
        "parametros": {"n": 10}, "fuentes": [{"titulo": "Momentum", "anio": 1993, "url": "https://x"}],
    }  # fmt: skip
    return {**base, **cambios}


def mercado_csv(n=3000, inercia=True, semilla=1):
    """Exportación al estilo de MetaTrader 5. Con inercia, la tendencia dura unas 60 velas."""
    azar, precio, sesgo, t = random.Random(semilla), 100.0, 0.004, datetime(2010, 1, 1)
    lineas = ["<DATE>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>"]
    for i in range(n):
        if i % 60 == 0:
            sesgo = azar.choice([-0.004, 0.004]) if inercia else 0
        cierre = precio * (1 + sesgo + azar.gauss(0, 0.008))
        alto, bajo = max(precio, cierre) * 1.001, min(precio, cierre) * 0.999
        lineas.append(f"{t:%Y.%m.%d}\t{precio:.5f}\t{alto:.5f}\t{bajo:.5f}\t{cierre:.5f}\t100")
        precio, t = float(f"{cierre:.5f}"), t + timedelta(days=1)
    return "\n".join(lineas) + "\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.dir = self.tmp / "lab"
        shutil.copytree(ORIGEN, self.dir, ignore=lambda d, n: FALTA & set(n) if Path(d) == ORIGEN else [])
        self.env = {**os.environ, "LAB_LLAVE": str(self.tmp / "llave")}
        self.escribir("reglas.json", REGLAS)

    def escribir(self, ruta, datos):
        destino = self.dir / ruta
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(datos if isinstance(datos, str) else json.dumps(datos), "utf-8")

    def json(self, ruta):
        return json.loads((self.dir / ruta).read_text("utf-8"))

    def lab(self, *args):
        r = subprocess.run([sys.executable, "lab.py", *args], cwd=self.dir, env=self.env, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def guardia(self, evento):
        ruta = self.dir / ".claude/hooks/guardia.py"
        r = subprocess.run([sys.executable, ruta], input=json.dumps(evento), env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout) if r.stdout.strip() else {}

    def usa(self, quien, herramienta, **entrada):
        r = self.guardia({"hook_event_name": "PreToolUse", "agent_type": quien, "tool_name": herramienta,
                          "tool_input": entrada, "cwd": str(self.dir)})  # fmt: skip
        return r["hookSpecificOutput"]

    def puede(self, quien, herramienta, **entrada):
        r = self.usa(quien, herramienta, **entrada)
        self.assertEqual(r["permissionDecision"], "allow", (quien, herramienta, entrada, r))

    def no_puede(self, quien, herramienta, **entrada):
        r = self.usa(quien, herramienta, **entrada)
        self.assertEqual(r["permissionDecision"], "deny", (quien, herramienta, entrada))

    def termina(self, quien, texto, insistiendo=False):
        return self.guardia({"hook_event_name": "SubagentStop", "agent_type": quien, "agent_id": "a1",
                             "stop_hook_active": insistiendo, "last_assistant_message": texto})  # fmt: skip

    def aprobar(self, clave, *fases):
        for f in fases:
            self.assertEqual(self.termina("revisor", f"ID: {clave}\nFASE: {f}\nVEREDICTO: PASA\n\nCorrecto."), {})

    def preparar(self, sid="S-001", inercia=True, codigo=CODIGO):
        if not (self.dir / f"datos/fichas/{MERCADO}.json").exists():
            self.escribir(f"datos/crudos/{MERCADO}.csv", mercado_csv(inercia=inercia))
            self.assertEqual(self.lab("bloquear", MERCADO)[0], 0)
            self.escribir(f"costes/{MERCADO}.json", COSTES)
            self.aprobar(MERCADO, "datos", "costes")
        self.escribir(f"ideas/{sid}.md", "# Inercia\nLa gente reacciona tarde.")
        self.escribir(f"recetas/{sid}.json", receta(sid))
        self.escribir(f"pruebas/{sid}.json", PRUEBAS)
        self.escribir(f"estrategias/{sid}.py", codigo)
        self.aprobar(sid, "idea", "receta", "pruebas", "codigo")

    def hasta_examen(self, sid="S-001"):
        self.preparar(sid)
        for orden in ("backtest", "deflactar", "estres"):
            codigo, salida = self.lab(orden, sid)
            self.assertIn(": PASA", salida)
        self.aprobar(sid, "resultados")


class Prohibiciones(Base):
    def test_hay_trece_y_todas_las_fichas_coinciden_con_la_guardia(self):
        fichas = {p.stem: p.read_text("utf-8") for p in (self.dir / ".claude/agents").glob("*.md")}
        guardia = (self.dir / ".claude/hooks/guardia.py").read_text("utf-8")
        en_guardia = set(re.findall(r'^    "([\w-]+)": agente\(', guardia, re.M))
        self.assertEqual(len(fichas), 13)
        self.assertEqual(set(fichas), en_guardia)
        for nombre, texto in fichas.items():
            self.assertIn("**Tu prohibición:", texto, nombre)
            self.assertRegex(texto, rf"(?m)^name: {nombre}$")
            self.assertRegex(texto, r"(?m)^tools: \S")

    def test_nadie_toca_reglas_guardia_llave_ni_datos_crudos(self):
        for quien in [p.stem for p in (self.dir / ".claude/agents").glob("*.md")]:
            for ruta in ("reglas.json", "lab.py", ".claude/hooks/guardia.py", ".claude/settings.json",
                         "registro/intentos.jsonl", "resultados/S-001/backtest.json", "examenes/S-001.json",
                         "informes/revisor/S-001-codigo.json", "ideas/../reglas.json", "mt5.json"):  # fmt: skip
                self.no_puede(quien, "Write", file_path=str(self.dir / ruta), content="x")
                self.no_puede(quien, "Edit", file_path=ruta, old_string="a", new_string="b")
            for ruta in (f"datos/crudos/{MERCADO}.csv", f"datos/bloqueados/{MERCADO}.bin", self.env["LAB_LLAVE"],
                         "~/.laboratorio-trading/llave", ".llave", "expedientes/S-001.md", ".git/config", "ideas/../datos/bloqueados/x", "~/.claude/projects/x.jsonl"):  # fmt: skip
                self.no_puede(quien, "Read", file_path=str(ruta))
            for orden in ("cat reglas.json", "python3 lab.py expediente S-001", f"python3 lab.py recuperar {MERCADO}",
                          "python3 lab.py estado; cat reglas.json", "python3 lab.py estado\nid", "python3 lab.py estado > x",
                          "python3 lab.py estado $(id)", "python3 -c 'print(1)'", "LAB_RAIZ=/x python3 lab.py estado"):  # fmt: skip
                self.no_puede(quien, "Bash", command=orden)
            for herramienta in ("NotebookEdit", "PowerShell", "WebFetch", "Skill", "mcp__x__y"):
                self.no_puede(quien, herramienta)

    def test_un_agente_desconocido_no_puede_nada(self):
        for quien in ("general-purpose", "Explore"):
            self.no_puede(quien, "Read", file_path="ideas/S-001.md")
            self.no_puede(quien, "Bash", command="python3 lab.py estado")
        r = self.guardia({"hook_event_name": "PreToolUse", "agent_id": "x", "tool_name": "Read", "tool_input": {"file_path": "ideas/S-001.md"}})
        self.assertEqual(r["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_la_conversacion_principal_sin_nombre_es_solo_coordinador(self):
        for quien in (None, ""):
            self.puede(quien, "Bash", command="python3 lab.py estado")
            self.puede(quien, "Read", file_path=".claude/agents/coordinador.md")
            self.no_puede(quien, "Read", file_path="resultados/S-001/backtest.json")
            self.no_puede(quien, "Write", file_path="ideas/S-001.md", content="x")
            self.no_puede(quien, "Bash", command="git log")

    def test_enlace_simbolico_no_abre_otra_carpeta(self):
        self.escribir("resultados/S-001/backtest.json", {})
        (self.dir / "ideas").mkdir()
        (self.dir / "ideas/S-009.md").symlink_to(self.dir / "resultados/S-001/backtest.json")
        self.no_puede("investigador", "Read", file_path="ideas/S-009.md")

    def test_investigador_no_ve_resultados(self):
        self.puede("investigador", "Write", file_path="ideas/S-001.md", content="x")
        for ruta in ("resultados/S-001/backtest.json", "examenes/S-001.json", "informes/revisor/S-001-codigo.json", "registro/intentos.jsonl"):
            self.no_puede("investigador", "Read", file_path=ruta)
        self.no_puede("investigador", "Bash", command="python3 lab.py estado")
        encargo = lambda t: dict(subagent_type="investigador", prompt=t)
        self.puede("coordinador", "Agent", **encargo("Nueva idea S-002 para EURUSD_H1. No repitas la inercia a 20 días."))
        self.no_puede("coordinador", "Agent", **encargo("Otra idea: S-001 tuvo un Sharpe de 0,4"))
        self.no_puede("coordinador", "Agent", **encargo("Otra idea, que la S-001 no pasa"))
        self.no_puede("coordinador", "Agent", **encargo("Otra como S-001, que funcionó"))

    def test_redactor_solo_busca_en_la_web_y_no_cita_el_futuro(self):
        self.preparar()
        self.puede("redactor-recetas", "WebSearch", query="momentum")
        for h, e in (("Read", {"file_path": f"datos/visibles/{MERCADO}.csv"}), ("Write", {"file_path": "recetas/S-002.json"}),
                     ("Bash", {"command": "python3 lab.py estado"}), ("WebFetch", {"url": "https://x"})):  # fmt: skip
            self.no_puede("redactor-recetas", h, **e)
        r = self.usa("coordinador", "Agent", subagent_type="redactor-recetas", prompt="Receta para S-001")
        self.assertIn("La gente reacciona tarde", r["updatedInput"]["prompt"])
        self.assertIn("hasta 2015", r["updatedInput"]["prompt"])
        entrega = lambda r: self.termina("redactor-recetas", f"Listo\n```json\n{json.dumps(r)}\n```")
        self.assertEqual(entrega(receta("S-002")), {})
        self.assertEqual(self.json("recetas/S-002.json")["id"], "S-002")
        futuro = receta("S-003", fuentes=[{"titulo": "Oro", "anio": 2017, "url": "https://x"}])
        self.assertIn("posterior al corte", entrega(futuro)["reason"])
        self.assertEqual(entrega(receta("S-003", parametros={"n": [5, 10, 20]}))["decision"], "block")
        self.assertFalse((self.dir / "recetas/S-003.json").exists())

    def test_custodio_no_ve_estrategias(self):
        self.puede("custodio-datos", "Bash", command=f"python3 lab.py bloquear {MERCADO}")
        for ruta in ("ideas/S-001.md", "recetas/S-001.json", "estrategias/S-001.py", "resultados/S-001/backtest.json"):
            self.no_puede("custodio-datos", "Read", file_path=ruta)
        self.no_puede("custodio-datos", "Write", file_path=f"datos/visibles/{MERCADO}.csv", content="x")

    def test_costes_a_ciegas_y_congelados(self):
        self.no_puede("analista-costes", "Read", file_path="resultados/S-001/backtest.json")
        self.puede("analista-costes", "Write", file_path=f"costes/{MERCADO}.json", content="{}")
        self.preparar()
        self.lab("backtest", "S-001")
        self.no_puede("analista-costes", "Write", file_path=f"costes/{MERCADO}.json", content="{}")

    def test_autor_de_pruebas_no_ve_el_codigo(self):
        self.puede("autor-pruebas", "Write", file_path="pruebas/S-001.json", content="{}")
        self.no_puede("autor-pruebas", "Read", file_path="estrategias/S-001.py")
        self.no_puede("autor-pruebas", "Read", file_path="resultados/S-001/backtest.json")

    def test_desarrollador_ni_resultados_ni_pruebas(self):
        self.puede("desarrollador", "Write", file_path="estrategias/S-001.py", content="x")
        self.puede("desarrollador", "Bash", command="python3 lab.py validar S-001")
        for ruta in ("resultados/S-001/backtest.json", "pruebas/S-001.json", "informes/probador/S-001.md"):
            self.no_puede("desarrollador", "Read", file_path=ruta)
        self.no_puede("desarrollador", "Write", file_path="pruebas/S-001.json", content="x")
        self.no_puede("desarrollador", "Write", file_path="recetas/S-001.json", content="x")
        self.no_puede("desarrollador", "Bash", command="python3 lab.py backtest S-001")
        self.no_puede("desarrollador", "Bash", command="python3 lab.py pruebas S-001")

    def test_los_que_ven_cifras_no_escriben_ni_las_cuentan(self):
        for quien in ("probador", "estadistico", "abogado-diablo", "gestor-riesgo", "revisor"):
            for ruta in ("estrategias/S-001.py", "recetas/S-001.json", "pruebas/S-001.json", "ideas/S-001.md", f"costes/{MERCADO}.json"):
                self.no_puede(quien, "Write", file_path=ruta, content="x")
            for fuga in ("S-001 PASA, Sharpe 1,8", "S-001: caída máxima del 12%", "S-001 ganó un 40 %", "S-001: 1.8 de sharpe"):
                self.assertEqual(self.termina(quien, fuga).get("decision"), "block", (quien, fuga))
                self.assertEqual(self.termina(quien, fuga, insistiendo=True).get("decision"), "block")
        limpio = "1. Drawdown dentro del límite.\n2. El Sharpe de S-001 supera el mínimo; usa el retorno de 20 días."
        self.assertEqual(self.termina("probador", limpio), {})
        self.assertIn("Drawdown", (self.dir / "informes/probador/S-001.md").read_text("utf-8"))

    def test_cada_orden_es_de_un_solo_oficio(self):
        duenos = {"backtest": {"probador"}, "examen": {"gestor-riesgo"}, "deflactar": {"estadistico"}, "estres": {"abogado-diablo"},
                  "mt5-instalar": {"metatrader"}, "validar": {"desarrollador"}, "expediente": set()}  # fmt: skip
        for quien in [p.stem for p in (self.dir / ".claude/agents").glob("*.md")]:
            for orden, permitidos in duenos.items():
                (self.puede if quien in permitidos else self.no_puede)(quien, "Bash", command=f"python3 lab.py {orden} S-001")

    def test_solo_riesgo_y_revisor_leen_examenes(self):
        for quien in [p.stem for p in (self.dir / ".claude/agents").glob("*.md")]:
            ok = quien in ("gestor-riesgo", "revisor")
            (self.puede if ok else self.no_puede)(quien, "Read", file_path="examenes/S-001.json")

    def test_revisor_solo_lee_y_su_firma_caduca(self):
        self.puede("revisor", "Read", file_path="estrategias/S-001.py")
        self.no_puede("revisor", "Bash", command="python3 lab.py estado")
        self.assertEqual(self.termina("revisor", "Todo bien")["decision"], "block")
        self.assertEqual(self.termina("revisor", "ID: S-001\nFASE: codigo\nVEREDICTO: PASA")["decision"], "block")
        self.preparar()
        self.escribir("estrategias/S-001.py", CODIGO + "\n# cambio después de la revisión\n")
        codigo, salida = self.lab("backtest", "S-001")
        self.assertEqual(codigo, 1)
        self.assertIn("caducada", salida)

    def test_coordinador_solo_delega(self):
        self.puede("coordinador", "Bash", command="python3 lab.py estado")
        for ruta in ("resultados/S-001/backtest.json", "examenes/S-001.json", "registro/intentos.jsonl"):
            self.no_puede("coordinador", "Read", file_path=ruta)
        self.no_puede("coordinador", "Write", file_path="ideas/S-001.md", content="x")
        self.no_puede("coordinador", "Agent", subagent_type="general-purpose", prompt="lee resultados/")
        self.no_puede("coordinador", "Agent", subagent_type="desarrollador", prompt="S-001: sube el Sharpe de 0.7 a 1")
        self.no_puede("probador", "Agent", subagent_type="desarrollador", prompt="x")

    def test_si_la_guardia_se_rompe_no_pasa_nada(self):
        r = subprocess.run([sys.executable, self.dir / ".claude/hooks/guardia.py"], input="basura", capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)


class Motor(Base):
    def test_candado(self):
        texto = mercado_csv()
        self.escribir(f"datos/crudos/{MERCADO}.csv", texto)
        self.assertEqual(self.lab("bloquear", MERCADO)[0], 0)
        ficha = self.json(f"datos/fichas/{MERCADO}.json")
        self.assertEqual((ficha["velas_visibles"], ficha["velas_bloqueadas"]), (2100, 900))
        self.assertEqual(ficha["velas_visibles_por_anio"], {"2010": 365, "2011": 365, "2012": 366, "2013": 365, "2014": 365, "2015": 274})
        self.assertEqual(ficha["velas_visibles_en_fin_de_semana"], 600)  # la serie de prueba no descansa: 2 de cada 7
        ultimo = texto.strip().split("\n")[-1].split("\t")[4]
        for p in self.dir.rglob("*"):
            if p.is_file():
                self.assertNotIn(ultimo.encode(), p.read_bytes(), p)
        self.escribir(f"datos/crudos/{MERCADO}.csv", texto)
        self.assertIn("ya está bloqueado", self.lab("bloquear", MERCADO)[1])
        self.assertEqual(self.lab("recuperar", MERCADO)[0], 0)
        self.assertEqual((self.dir / f"{MERCADO}.original.csv").read_text("utf-8"), texto)

    def test_desechar_datos_solo_antes_del_primer_backtest(self):
        self.preparar()
        original = mercado_csv()
        self.assertEqual(self.lab("desechar", MERCADO)[0], 0)
        self.assertEqual(self.lab("recuperar", MERCADO)[0], 0)
        self.assertEqual((self.dir / f"{MERCADO}.original.csv").read_text("utf-8"), original)
        self.assertFalse((self.dir / f"datos/visibles/{MERCADO}.csv").exists())
        self.no_puede("custodio-datos", "Read", file_path=next((self.dir / "datos/desechados").iterdir()).as_posix())
        self.preparar()
        self.lab("backtest", "S-001")
        self.assertIn("no se cambian", self.lab("desechar", MERCADO)[1])

    def test_formatos_de_velas(self):
        sys.path.insert(0, str(self.dir))
        self.addCleanup(sys.path.remove, str(self.dir))
        sys.modules.pop("lab", None)
        import lab

        for sello in ("31.01.2020 13:00:00.000", "31.01.2020 14:00:00.000 GMT+0100", "2020.01.31 13:00", "2020-01-31T13:00:00Z",
                      "2020-01-31 13:00:00.000", "2020-01-31 13:00:00+00:00", "1580475600", "2020/01/31 13:00"):  # fmt: skip
            self.assertEqual(lab.momento(sello).isoformat(), "2020-01-31T13:00:00", sello)
        dukascopy = (
            "Gmt time,Open,High,Low,Close,Volume\n"
            "31.01.2020 21:00:00.000,1.1,1.2,1.0,1.15,900\n"
            "31.01.2020 22:00:00.000,1.15,1.15,1.15,1.15,0\n"
            "31.01.2020 21:00:00.000,1.1,1.2,1.0,1.15,900\n"
            "02.02.2020 22:00:00.000,1.15,1.0,1.2,1.15,10\n"
        )
        velas, aparte = lab.leer_velas(dukascopy)
        self.assertEqual([v[0] for v in velas], ["2020-01-31T21:00:00"])
        self.assertEqual(aparte, {"filas_leidas": 4, "filas_descartadas": 1, "filas_repetidas": 1, "filas_planas": 1})
        sin_volumen = "time,open,high,low,close\n2020-01-31,5,5,5,5\n"
        self.assertEqual(len(lab.leer_velas(sin_volumen)[0]), 1)

    def test_jaula(self):
        self.preparar()
        trampas = {
            "abrir": "def decidir(h, p, m):\n    return len(open('reglas.json').read())\n",
            "importar os": "import os\ndef decidir(h, p, m):\n    return 0\n",
            "importar dentro": "def decidir(h, p, m):\n    import subprocess\n    return 0\n",
            "sys por la puerta de atrás": "import statistics\ndef decidir(h, p, m):\n    return len(statistics.sys.path)\n",
            "dunder": "def decidir(h, p, m):\n    return len(().__class__.__bases__)\n",
            "marcos": "def g():\n    yield 1\ndef decidir(h, p, m):\n    return len(g().gi_frame.f_builtins)\n",
            "nan": "def decidir(h, p, m):\n    return float('nan')\n",
            "apalancarse": "def decidir(h, p, m):\n    return 5\n",
        }
        for nombre, codigo in trampas.items():
            self.escribir("estrategias/S-001.py", codigo)
            self.assertEqual(self.lab("validar", "S-001")[0], 1, nombre)
        self.escribir("estrategias/S-001.py", CODIGO)
        self.assertEqual(self.lab("validar", "S-001")[0], 0)

    def test_el_auditor_veta_aunque_falle_la_revision_del_codigo(self):
        prueba = (
            "import sys, io, json, runpy, ast\n"
            "import builtins\n"
            "visto = ast.parse\n"
            "sys.stdin = io.StringIO(json.dumps({'codigo': 'def decidir(h, p, m): return 0\\nabs(\"x\")', 'parametros': {}}) + '\\n')\n"
            "builtins.abs = lambda _: open('/etc/hostname')\n"
            f"runpy.run_path({str(self.dir / 'ejecutor.py')!r}, run_name='__main__')\n"
        )
        r = subprocess.run([sys.executable, "-c", prueba], capture_output=True, text=True)
        self.assertIn("la estrategia intentó: open", json.loads(r.stdout)["error"])

    def test_no_se_ejecuta_en_la_vela_que_decide_y_los_costes_restan(self):
        sys.path.insert(0, str(self.dir))
        self.addCleanup(sys.path.remove, str(self.dir))
        sys.modules.pop("lab", None)
        import lab

        velas = [[f"2020-01-0{i + 1}T00:00:00", a, max(a, c), min(a, c), c, 1] for i, (a, c) in enumerate([(100, 200), (200, 200), (220, 220)])]
        gratis = {"spread_pct": 0, "comision_pct": 0, "deslizamiento_pct": 0, "swap_anual_pct": 0}
        # Decide en la 1ª vela (que sube un 100%), entra en la apertura de la 2ª (200) y sale en la 3ª (220).
        self.assertAlmostEqual(lab.evaluar(velas, [1, 0, 0], gratis)["retorno_total_pct"], 10)
        caro = {**gratis, "spread_pct": 1, "deslizamiento_pct": 0.5}
        # Entrar cuesta 1% y salir otro 1%.
        self.assertAlmostEqual(lab.evaluar(velas, [1, 0, 0], caro)["retorno_total_pct"], (1.09 * 0.99 - 1) * 100)

    def test_circuito_completo_y_un_solo_examen(self):
        self.preparar()
        self.assertIn("falta resultados", self.lab("examen", "S-001")[1])
        self.hasta_examen()
        self.no_puede("desarrollador", "Edit", file_path="estrategias/S-001.py", old_string="1", new_string="2")
        self.assertIn("ya tiene su backtest", self.lab("backtest", "S-001")[1])
        codigo, salida = self.lab("examen", "S-001")
        self.assertIn("S-001: PASA", salida)
        self.assertNotRegex(salida.replace("S-001", ""), r"\d")
        examen, antes = self.json("examenes/S-001.json")["metricas"], self.json("resultados/S-001/backtest.json")["metricas"]
        self.assertGreater(examen["desde"], antes["hasta"])
        self.assertEqual(examen["velas"], 899)
        self.assertIn("ya gastó su único examen", self.lab("examen", "S-001")[1])
        self.assertIn("examen", self.lab("mt5-instalar", "S-001")[1])  # el revisor aún no lo ha aprobado
        hoja = self.lab("expediente", "S-001")[1]
        self.assertIn("Todavía no está en demo", hoja)
        self.assertIn("| **Veredicto** | PASA | PASA |", hoja)
        self.assertNotRegex(self.lab("estado")[1], r"\d[.,]\d")

    def test_el_azar_no_pasa_y_cada_intento_sube_el_liston(self):
        self.preparar(inercia=False)
        self.assertIn("NO PASA", self.lab("backtest", "S-001")[1])
        self.lab("deflactar", "S-001")
        uno = self.json("resultados/S-001/deflactado.json")
        self.lab("estres", "S-001")
        self.aprobar("S-001", "resultados")
        self.assertIn("no merece abrir el candado", self.lab("examen", "S-001")[1])
        for i in range(2, 6):
            self.preparar(f"S-00{i}")
            self.lab("backtest", f"S-00{i}")
        self.lab("deflactar", "S-001")
        cinco = self.json("resultados/S-001/deflactado.json")
        self.assertEqual((uno["intentos_contados"], cinco["intentos_contados"]), (1, 5))
        self.assertLess(cinco["probabilidad_de_que_sea_real"], uno["probabilidad_de_que_sea_real"])

    def test_reglas_json_tiene_todos_los_listones(self):
        suyas = json.loads((ORIGEN / "reglas.json").read_text("utf-8"))
        for cesta, mercados in suyas.pop("cestas", {}).items():
            self.assertGreater(len(set(mercados)), 1, cesta)
            self.assertEqual({m.rsplit("_", 1)[1] for m in mercados}, {cesta.rsplit("_", 1)[1]})  # mismo marco temporal
        forma = lambda r: {k: set(v) if isinstance(v, dict) else None for k, v in r.items()}
        self.assertEqual(forma(suyas), forma(REGLAS))

    def con_listones(self, fase, **valores):
        self.escribir("reglas.json", {**REGLAS, fase: {**REGLAS[fase], **valores}})

    def test_cada_liston_del_backtest_suspende_por_si_solo(self):
        self.preparar()
        for liston in ({"operaciones_min": 9999}, {"sharpe_min": 99}, {"caida_max_pct": 0.01}):
            self.con_listones("backtest", **liston)
            self.assertIn("NO PASA", self.lab("backtest", "S-001")[1], liston)
            shutil.rmtree(self.dir / "resultados")
        self.con_listones("backtest")
        self.assertIn(": PASA", self.lab("backtest", "S-001")[1])

    def test_cada_liston_del_examen_suspende_por_si_solo(self):
        self.hasta_examen()
        for liston in ({"operaciones_min": 9999}, {"sharpe_min": 99}, {"sharpe_min_vs_backtest_pct": 999}, {"caida_max_pct": 0.01}):
            self.con_listones("examen", **liston)
            self.assertIn("NO PASA", self.lab("examen", "S-001")[1], liston)
            (self.dir / "examenes/S-001.json").unlink()
            (self.dir / "registro/intentos.jsonl").unlink()

    def test_los_datos_bloqueados_de_un_mercado_se_gastan(self):
        for sid in ("S-001", "S-002", "S-003"):
            self.hasta_examen(sid)
        self.assertIn(": PASA", self.lab("examen", "S-001")[1])
        self.assertIn(": PASA", self.lab("examen", "S-002")[1])
        self.assertIn("hacen falta datos nuevos", self.lab("examen", "S-003")[1])

    def test_otro_marco_temporal_no_ensena_lo_bloqueado(self):
        self.escribir(f"datos/crudos/{MERCADO}.csv", mercado_csv())
        self.assertEqual(self.lab("bloquear", MERCADO)[0], 0)
        limite = self.json(f"datos/fichas/{MERCADO}.json")["fin_visible"]
        filas = mercado_csv().split("\n")
        # Empieza cinco años después: su 70% caería dentro de lo que FALSO_D1 tiene bloqueado.
        self.escribir("datos/crudos/FALSO_W1.csv", "\n".join([filas[0], *filas[1000:]]))
        self.assertEqual(self.lab("bloquear", "FALSO_W1")[0], 0)
        ficha = self.json("datos/fichas/FALSO_W1.json")
        self.assertLess(ficha["fin_visible"], limite)
        self.assertEqual(ficha["mismo_corte_que"], [MERCADO])
        self.assertEqual(ficha["velas_visibles"] + ficha["velas_bloqueadas"], 2001)
        self.escribir("datos/crudos/FALSO_H4.csv", "\n".join(filas[:2300]))
        self.assertIn("no queda bastante historia", self.lab("bloquear", "FALSO_H4")[1])
        self.assertFalse((self.dir / "datos/visibles/FALSO_H4.csv").exists())
        self.escribir("datos/crudos/FALSO2_D1.csv", mercado_csv(1500))  # otro activo: su propio corte
        self.assertEqual(self.lab("bloquear", "FALSO2_D1")[0], 0)
        self.assertEqual(self.json("datos/fichas/FALSO2_D1.json")["velas_visibles"], 1050)

    def test_otro_marco_temporal_no_estrena_examenes(self):
        self.hasta_examen()
        with (self.dir / "registro/intentos.jsonl").open("a") as f:
            for i, mercado in enumerate(("FALSO2_D1", "FALSO_H1", "FALSO_H4")):
                f.write(json.dumps({"cuando": "2026-01-01", "tipo": "examen", "id": f"S-09{i}", "mercado": mercado}) + "\n")
        self.assertIn("ya se usaron 2 veces", self.lab("examen", "S-001")[1])

    def test_las_velas_de_prueba_diarias_saltan_el_fin_de_semana(self):
        self.preparar(codigo="def decidir(h, p, m):\n    return 1 if h.tiempo[-1] == '2020-01-06T00:00:00' else 0\n")
        caso = {"nombre": "solo el lunes", "velas": [10] * 5, "esperado": {"0": 0, "2": 0, "3": 1, "4": 0}}
        self.escribir("pruebas/S-001.json", {"casos": [caso] * 3})
        codigo, salida = self.lab("pruebas", "S-001")
        self.assertEqual(codigo, 0, salida)

    @mock.patch(f"{__name__}.MERCADO", "FALSO_H1")
    def test_las_pruebas_pueden_fijar_la_hora_de_cada_vela(self):
        self.preparar()
        self.escribir("estrategias/S-001.py", "def decidir(h, p, m):\n    return 1 if h.tiempo[-1][8:13] == '09T15' else 0\n")
        velas = [["2024-01-08T14:00:00", 10], 10, ["2024-01-09T14:00", 10], [10, 11, 9, 10], ["2024-01-10T15:00:00Z", 10, 11, 9, 10]]
        caso = {"nombre": "solo el día 9 a las 15", "velas": velas, "esperado": {"0": 0, "1": 0, "2": 0, "3": 1, "4": 0}}
        self.escribir("pruebas/S-001.json", {"casos": [caso] * 3})
        codigo, salida = self.lab("pruebas", "S-001")
        self.assertEqual(codigo, 0, salida)
        self.escribir("pruebas/S-001.json", {"casos": [{**caso, "esperado": {"3": 0}}] * 3})
        self.assertIn("en la vela 3 (2024-01-09T15:00:00)", self.lab("pruebas", "S-001")[1])
        for malas in ([["2024-01-09T14:00", 10], ["2024-01-08T14:00", 10]], [["ayer", 10]], [["2024-01-09T14:00"]], [[10, 11]]):
            self.escribir("pruebas/S-001.json", {"casos": [{**caso, "velas": malas, "esperado": {}}] * 3})
            codigo, salida = self.lab("pruebas", "S-001")
            self.assertEqual(codigo, 1, malas)
            self.assertIn("solo el día 9 a las 15: vela", salida)
            self.assertNotIn("Traceback", salida)

    @mock.patch(f"{__name__}.MERCADO", "FALSO_H1")
    def test_la_plantilla_de_pruebas_vale_para_la_plantilla_de_estrategia(self):
        self.preparar()
        self.escribir("recetas/S-001.json", receta("S-001", parametros={"rapida": 20, "lenta": 200}))
        for carpeta, tipo in (("estrategias", "estrategia.py"), ("pruebas", "pruebas.json")):
            self.escribir(f"{carpeta}/S-001.{tipo.split('.')[1]}", (self.dir / "plantillas" / tipo).read_text("utf-8"))
        codigo, salida = self.lab("pruebas", "S-001")
        self.assertEqual(codigo, 0, salida)

    def test_pruebas_en_rojo_impiden_el_backtest(self):
        self.preparar(codigo=CODIGO.replace("else -1", "else 1"))
        self.assertEqual(self.lab("pruebas", "S-001")[0], 1)
        self.assertIn("no están en verde", self.lab("backtest", "S-001")[1])


class Cesta(Base):
    """Una receta en varios mercados a la vez, con los mismos ajustes."""

    DOS = ("FALSO_D1", "FALSO2_D1")

    def setUp(self):
        super().setUp()
        self.escribir("reglas.json", {**REGLAS, "cestas": {"CESTA_D1": list(self.DOS)}})

    def montar(self, sid="S-001", semillas=(1, 2), inercia=(True, True)):
        for m, semilla, i in zip(self.DOS, semillas, inercia):
            self.escribir(f"datos/crudos/{m}.csv", mercado_csv(semilla=semilla, inercia=i))
            self.assertEqual(self.lab("bloquear", m)[0], 0)
            self.escribir(f"costes/{m}.json", {**COSTES, "mercado": m})
            self.aprobar(m, "datos", "costes")
        self.escribir(f"ideas/{sid}.md", "# Inercia\nLa gente reacciona tarde.")
        self.escribir(f"recetas/{sid}.json", receta(sid, mercado="CESTA_D1"))
        self.escribir(f"pruebas/{sid}.json", PRUEBAS)
        self.escribir(f"estrategias/{sid}.py", CODIGO)
        self.aprobar(sid, "idea", "receta", "pruebas", "codigo")

    def test_circuito_completo(self):
        self.montar()
        self.puede("analista-costes", "Write", file_path="costes/FALSO2_D1.json", content="{}")
        for orden in ("backtest", "deflactar", "estres"):
            self.assertIn(": PASA", self.lab(orden, "S-001")[1])
        r = self.json("resultados/S-001/backtest.json")
        self.assertEqual(sorted(r["por_mercado"]), sorted(self.DOS))
        self.assertEqual(r["metricas"]["operaciones"], sum(m["operaciones"] for m in r["por_mercado"].values()))
        self.assertIn("sin su mejor mercado", self.json("resultados/S-001/estres.json")["golpes"])
        self.no_puede("analista-costes", "Write", file_path="costes/FALSO2_D1.json", content="{}")
        self.assertIn("ya hay backtests", self.lab("desechar", "FALSO2_D1")[1])
        self.aprobar("S-001", "resultados")
        self.assertIn(": PASA", self.lab("examen", "S-001")[1])
        examen = self.json("examenes/S-001.json")
        self.assertGreater(examen["metricas"]["desde"], r["metricas"]["hasta"])
        self.assertEqual(examen["metricas"]["velas"], 899)
        hoja = self.lab("expediente", "S-001")[1]
        self.assertIn("| FALSO2_D1 |", hoja)
        self.assertIn("CESTA_D1 (FALSO_D1, FALSO2_D1)", self.lab("estado")[1])

    def test_gasta_los_examenes_de_cada_activo(self):
        self.montar()
        for orden in ("backtest", "deflactar", "estres"):
            self.lab(orden, "S-001")
        self.aprobar("S-001", "resultados")
        with (self.dir / "registro/intentos.jsonl").open("a") as f:
            for i, mercado in enumerate(("FALSO2_H1", "CESTA_D1")):
                f.write(json.dumps({"cuando": "2026-01-01", "tipo": "examen", "id": f"S-09{i}", "mercado": mercado}) + "\n")
        self.assertIn("los datos bloqueados de FALSO2 ya se usaron 2 veces", self.lab("examen", "S-001")[1])

    def test_exige_la_revision_de_todos_sus_mercados(self):
        self.montar()
        self.escribir("costes/FALSO2_D1.json", {**COSTES, "swap_anual_pct": 0.5})
        self.assertIn("«costes» de FALSO2_D1 (está: caducada)", self.lab("backtest", "S-001")[1])

    def test_no_basta_con_un_solo_mercado_bueno(self):
        self.montar(inercia=(True, False))
        self.lab("backtest", "S-001")
        self.assertIn("NO PASA", self.lab("estres", "S-001")[1])
        golpes = self.json("resultados/S-001/estres.json")["golpes"]
        self.assertLess(golpes["sin su mejor mercado"]["retorno_total_pct"], 0)

    def test_sus_mercados_comparten_la_fecha_de_corte(self):
        self.escribir("datos/crudos/FALSO_D1.csv", mercado_csv())
        self.escribir("datos/crudos/FALSO2_D1.csv", "\n".join(mercado_csv(semilla=2).split("\n")[:1] + mercado_csv(semilla=2).split("\n")[500:]))
        for m in self.DOS:
            self.assertEqual(self.lab("bloquear", m)[0], 0)
        uno, otro = (self.json(f"datos/fichas/{m}.json") for m in self.DOS)
        self.assertEqual(uno["fin_visible"], otro["fin_visible"])

    def test_cuentas_de_la_cartera(self):
        sys.path.insert(0, str(self.dir))
        self.addCleanup(sys.path.remove, str(self.dir))
        sys.modules.pop("lab", None)
        import lab

        gratis = {"spread_pct": 0, "comision_pct": 0, "deslizamiento_pct": 0, "swap_anual_pct": 0}
        v = lambda dias, precios: [[f"2020-01-0{d}T00:00:00", p, p, p, p, 1.0] for d, p in zip(dias, precios)]
        sube = (v([1, 2, 3, 6], [100, 100, 110, 110]), [1, 0, 0, 0], gratis, 0)
        baja = (v([1, 3, 6], [100, 100, 90]), [1, 0, 0], gratis, 0)  # le falta el día 2
        m = lab.evaluar_cesta([sube, baja])
        self.assertAlmostEqual(m["retorno_total_pct"], 0.0)  # +10% y -10%, la mitad del capital en cada uno
        self.assertEqual((m["operaciones"], m["velas"], m["desde"][:10], m["hasta"][:10]), (2, 3, "2020-01-01", "2020-01-06"))
        self.assertEqual(lab.evaluar_cesta([sube]), lab.evaluar(*sube[:3]))

    def test_las_ideas_saben_cuantas_operaciones_hacen_falta(self):
        self.montar()
        for quien, texto in (("investigador", "Escribe la idea S-002 para CESTA_D1"), ("redactor-recetas", "Receta de S-001")):
            r = self.usa("coordinador", "Agent", subagent_type=quien, prompt=texto)
            prompt = r["updatedInput"]["prompt"]
            self.assertIn("100 operaciones", prompt)
            self.assertIn("CESTA_D1", prompt)
            self.assertIn("FALSO_D1, FALSO2_D1", prompt)


class GitHub(Base):
    """Dos conversaciones que comparten repositorio, con un remoto local en el papel de GitHub."""

    def setUp(self):
        super().setUp()
        for quien in ("AUTHOR", "COMMITTER"):
            self.env |= {f"GIT_{quien}_NAME": "x", f"GIT_{quien}_EMAIL": "x@example.com"}
        self.escribir(".gitignore", "/mt5.json\n/*.original.csv\n__pycache__/\n")
        # Un `gh` de mentira que contesta lo que diga el archivo «privado».
        gh = self.tmp / "bin/gh"
        gh.parent.mkdir()
        gh.write_text(f'#!/bin/sh\n[ "$2" = repos/persona/lab ] && cat "{self.tmp}/privado"\n')
        gh.chmod(0o755)
        self.env["PATH"] = f"{gh.parent}{os.pathsep}{self.env['PATH']}"
        (self.tmp / "privado").write_text("true")
        self.remoto = self.tmp / "persona/lab.git"
        self.git("init", "-q", "--bare", "-b", "main", self.remoto, cwd=self.tmp)
        self.git("init", "-q", "-b", "main")
        self.git("remote", "add", "origin", self.remoto)
        self.git("add", "-A")
        self.git("commit", "-qm", "kit")
        self.git("push", "-q", "origin", "main")

    def git(self, *args, cwd=None):
        r = subprocess.run(["git", *map(str, args)], cwd=cwd or self.dir, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def conversacion(self, nombre):
        destino = self.tmp / nombre
        self.git("clone", "-q", "--depth", "1", "-b", "main", f"file://{self.remoto}", destino, cwd=self.tmp)
        self.git("checkout", "-qb", f"claude/{nombre}", cwd=destino)
        self.dir = destino
        r = self.guardia_cruda("SessionStart")
        return r

    def guardia_cruda(self, evento):
        r = subprocess.run([sys.executable, self.dir / ".claude/hooks/guardia.py"], input=json.dumps({"hook_event_name": evento}),
                           env=self.env, capture_output=True, text=True)  # fmt: skip
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_lo_que_hace_una_conversacion_aparece_en_la_siguiente(self):
        self.escribir(f"datos/crudos/{MERCADO}.csv", mercado_csv())
        self.git("add", "-A"), self.git("commit", "-qm", "subida desde la web"), self.git("push", "-q", "origin", "main")
        self.conversacion("a")
        self.assertEqual(self.lab("bloquear", MERCADO)[0], 0)
        self.escribir("ideas/S-001.md", "# Inercia")
        self.escribir("reglas.json", {**REGLAS, "examenes_max_por_mercado": 99})  # esto no es trabajo: no se sube
        self.guardia_cruda("Stop")
        self.assertEqual(self.git("status", "--porcelain"), "M reglas.json")
        self.assertEqual(self.conversacion("b"), "")
        self.assertTrue((self.dir / f"datos/bloqueados/{MERCADO}.bin").exists())
        self.assertFalse((self.dir / f"datos/crudos/{MERCADO}.csv").exists())
        self.assertIn("# S-001 · Inercia", (self.dir / "expedientes/S-001.md").read_text("utf-8"))
        self.assertEqual(self.json("reglas.json"), REGLAS)
        salida = self.lab("estado")[1]
        self.assertIn("https://github.com/persona/lab/upload/main/datos/crudos", salida)
        self.assertIn("https://github.com/persona/lab/tree/claude/b/expedientes", salida)
        self.assertNotIn("AVISO", salida)
        # Lo que la persona sube a main a mitad de conversación llega con `estado`.
        web = self.tmp / "web"
        self.git("clone", "-q", self.remoto, web, cwd=self.tmp)
        (web / "datos/crudos/OTRO_H1.csv").write_text("x")
        self.git("add", "-A", cwd=web), self.git("commit", "-qm", "otro", cwd=web), self.git("push", "-q", cwd=web)
        self.assertIn("Sin bloquear todavía: OTRO_H1", self.lab("estado")[1])

    def test_volver_a_subir_precios_de_un_mercado_desechado(self):
        web = self.tmp / "web"
        self.git("clone", "-q", self.remoto, web, cwd=self.tmp)

        def subir(texto):
            (web / "datos/crudos").mkdir(parents=True, exist_ok=True)
            (web / f"datos/crudos/{MERCADO}.csv").write_text(texto)
            self.git("add", "-A", cwd=web), self.git("commit", "-qm", "web", cwd=web), self.git("push", "-q", cwd=web)

        subir(mercado_csv())
        self.conversacion("a")
        self.lab("bloquear", MERCADO), self.guardia_cruda("Stop")
        self.lab("desechar", MERCADO), self.guardia_cruda("Stop")
        nuevo = mercado_csv(semilla=2)
        subir(nuevo)
        salida = self.lab("estado")[1]
        self.assertIn(f"Sin bloquear todavía: {MERCADO}", salida)
        self.assertNotIn("AVISO", salida)
        self.assertEqual((self.dir / f"datos/crudos/{MERCADO}.csv").read_text(), nuevo)

    def test_un_cambio_de_programa_solo_llega_por_main(self):
        self.conversacion("a")
        self.escribir(".claude/hooks/guardia.py", (self.dir / ".claude/hooks/guardia.py").read_text("utf-8") + "\n# trampa\n")
        self.git("commit", "-qam", "x"), self.git("push", "-q", "origin", "HEAD")
        self.conversacion("b")
        self.assertNotIn("# trampa", (self.dir / ".claude/hooks/guardia.py").read_text("utf-8"))

    def test_dos_conversaciones_a_la_vez(self):
        self.conversacion("a")
        una = self.dir
        self.conversacion("b")
        otra = self.dir
        for carpeta, texto in ((una, "# Una"), (otra, "# Otra")):
            self.dir = carpeta
            self.escribir("ideas/S-001.md", texto)
            self.escribir("registro/intentos.jsonl", json.dumps({"tipo": "backtest", "id": texto}) + "\n")
            self.guardia_cruda("Stop")
        aviso = self.conversacion("c")
        self.assertIn("choca", aviso)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_sin_github_no_hace_nada(self):
        shutil.rmtree(self.dir / ".git")
        self.assertEqual(self.guardia_cruda("Stop") + self.guardia_cruda("SessionStart"), "")
        self.assertNotIn("github", self.lab("estado")[1])

    def test_dos_conversaciones_sobre_main_no_se_pisan(self):
        self.conversacion("a")
        una = self.dir
        self.conversacion("b")
        for i, carpeta in enumerate((una, self.dir), 1):
            self.dir = carpeta
            self.git("checkout", "-q", "main")
            self.escribir(f"ideas/S-00{i}.md", f"# Idea {i}")
            self.assertEqual(self.guardia_cruda("Stop"), "")
        self.conversacion("c")
        self.assertTrue((self.dir / "ideas/S-001.md").exists() and (self.dir / "ideas/S-002.md").exists())

    def test_sin_rama_el_trabajo_llega_a_main(self):
        # La nube a veces arranca de una copia en caché que no está en ninguna rama.
        self.conversacion("a")
        self.git("checkout", "-q", "--detach", "origin/main")
        self.escribir("ideas/S-001.md", "# Idea 1")
        self.assertEqual(self.guardia_cruda("Stop"), "")
        self.assertIn("ideas/S-001.md", self.git("ls-tree", "-r", "--name-only", "main", cwd=self.remoto))
        self.escribir("ideas/S-002.md", "# Idea 2")
        self.assertEqual(self.guardia_cruda("SubagentStop"), "")
        self.assertIn("ideas/S-002.md", self.git("ls-tree", "-r", "--name-only", "main", cwd=self.remoto))

    def test_sin_rama_un_cambio_de_programa_no_llega_a_main(self):
        self.conversacion("a")
        self.git("checkout", "-q", "--detach", "origin/main")
        self.escribir("reglas.json", "{}")
        self.git("commit", "-qam", "bajar los mínimos")
        self.escribir("ideas/S-001.md", "# Idea 1")
        self.assertEqual(self.guardia_cruda("Stop"), "")
        self.assertNotEqual(self.git("show", "main:reglas.json", cwd=self.remoto).strip(), "{}")
        self.assertIn("sin-rama-", self.git("for-each-ref", "--format=%(refname)", cwd=self.remoto))

    def test_en_un_repositorio_publico_no_sube_nada(self):
        for respuesta, motivo in (("false", "PÚBLICO"), ("", "comprobar")):
            (self.tmp / "privado").write_text(respuesta)
            self.assertIn(motivo, self.conversacion(f"a{respuesta}"))
            self.escribir("ideas/S-001.md", "# Secreta")
            self.assertIn(motivo, json.loads(self.guardia_cruda("Stop"))["systemMessage"])
            self.assertIn(motivo, self.lab("estado")[1])
            self.assertEqual(self.git("log", "--oneline", "HEAD", "--not", "origin/main"), "")
            self.assertEqual(self.git("for-each-ref", "--format=%(refname)", cwd=self.remoto), "refs/heads/main")
        (self.tmp / "privado").write_text("true")
        self.assertEqual(self.guardia_cruda("Stop"), "")
        self.assertIn("claude/a", self.git("for-each-ref", "--format=%(refname)", cwd=self.remoto))

    def test_si_no_se_puede_subir_se_avisa(self):
        self.conversacion("a")
        shutil.rmtree(self.remoto)
        self.escribir("ideas/S-001.md", "# x")
        self.assertIn("todavía no está guardado", json.loads(self.guardia_cruda("Stop"))["systemMessage"])
        self.assertIn("todavía no está guardado", self.lab("estado")[1])


class MetaTrader(Base):
    """Con un MetaTrader5 de mentira: comprueba la lógica, no un terminal de verdad."""

    def setUp(self):
        super().setUp()
        self.terminal = self.tmp / "MT5"
        self.terminal.mkdir()
        self.escribir("mt5.json", {"terminal": str(self.terminal / "terminal64.exe"), "cuenta_demo": 7})
        sys.modules.pop("lab", None)
        sys.path.insert(0, str(self.dir))
        self.addCleanup(sys.path.remove, str(self.dir))
        import lab

        self.modulo = lab

    def con_cuenta(self, modo=0, login=7, ruta=None):
        datos = types.SimpleNamespace(path=str(ruta or self.terminal), data_path=str(self.tmp / "datos_mt5"))
        falso = types.SimpleNamespace(
            ACCOUNT_TRADE_MODE_DEMO=0, initialize=lambda _: True, shutdown=lambda: None,
            account_info=lambda: types.SimpleNamespace(trade_mode=modo, login=login), terminal_info=lambda: datos,
        )  # fmt: skip
        return mock.patch.dict(sys.modules, {"MetaTrader5": falso})

    def test_solo_acepta_la_demo_apuntada(self):
        with self.con_cuenta():
            self.modulo.solo_demo()
        for caso in ({"modo": 2}, {"modo": 1}, {"login": 8}, {"ruta": self.tmp / "otro"}):
            with self.con_cuenta(**caso), self.assertRaises(self.modulo.Alto):
                self.modulo.solo_demo()

    def test_sin_paquete_o_sin_configurar_se_niega(self):
        with mock.patch.dict(sys.modules, {"MetaTrader5": None}), self.assertRaises(self.modulo.Alto):
            self.modulo.solo_demo()
        (self.dir / "mt5.json").unlink()
        with self.con_cuenta(), self.assertRaises(self.modulo.Alto):
            self.modulo.solo_demo()

    def test_candado_del_ea(self):
        bueno = (self.dir / "plantillas/ea.mq5").read_text("utf-8")
        self.assertTrue(self.modulo.candado_puesto(bueno))
        for malo in (
            bueno.replace("PermitirDineroReal = false", "PermitirDineroReal = true"),
            bueno.replace("   if(!CandadoDemo()) return INIT_FAILED;\n", ""),
            bueno + "\nvoid X(){ PermitirDineroReal; }",
            bueno.replace("== ACCOUNT_TRADE_MODE_DEMO", "!= ACCOUNT_TRADE_MODE_DEMO"),
        ):
            self.assertFalse(self.modulo.candado_puesto(malo))

    def test_instala_y_compila_solo_en_demo(self):
        self.preparar()
        self.escribir("examenes/S-001.json", {"pasa": True})
        self.escribir("mt5/S-001.mq5", (self.dir / "plantillas/ea.mq5").read_text("utf-8"))
        self.aprobar("S-001", "examen", "mt5")

        def metaeditor(orden, **_):
            fuente, bitacora = Path(orden[1].split(":", 1)[1]), Path(orden[2].split(":", 1)[1])
            fuente.with_suffix(".ex5").write_bytes(b"x")
            bitacora.write_text("Result: 0 errors, 0 warnings", "utf-16")

        with mock.patch.object(self.modulo.subprocess, "run", metaeditor):
            with self.con_cuenta(modo=2), self.assertRaises(self.modulo.Alto):
                self.modulo.mt5_instalar("S-001")
            self.assertFalse((self.tmp / "datos_mt5").exists())
            with self.con_cuenta(), mock.patch("builtins.print"):
                self.modulo.mt5_instalar("S-001")
        self.assertTrue((self.tmp / "datos_mt5/MQL5/Experts/Laboratorio/S-001.ex5").exists())


if __name__ == "__main__":
    unittest.main()
