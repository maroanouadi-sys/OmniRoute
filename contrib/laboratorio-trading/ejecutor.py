"""Jaula donde corre el código del desarrollador. La lanza lab.py; no se usa a mano.

Recibe las velas de una en una por stdin y responde una posición por vela. El futuro nunca
llega a este proceso, así que la estrategia no puede mirarlo. Una vez cargado el código, un
gancho de auditoría de Python veta abrir archivos, la red y lanzar procesos.
"""

import ast
import builtins
import collections
import itertools
import json
import math
import statistics
import sys
import types

MODULOS = {m.__name__: m for m in (math, statistics, collections, itertools)}
FUNCIONES = (
    "abs all any bool dict enumerate filter float int isinstance len list map max min pow "
    "range reversed round set sorted str sum tuple zip Exception ValueError ZeroDivisionError "
    "IndexError KeyError"
).split()
INTROSPECCION = ("_", "f_", "gi_", "tb_", "co_", "cr_", "ag_")


def escaparate(modulo):
    """Copia de un módulo sin sus módulos internos (statistics.sys, por ejemplo)."""
    return types.SimpleNamespace(
        **{
            k: v
            for k, v in vars(modulo).items()
            if not k.startswith("_") and not isinstance(v, types.ModuleType)
        }
    )


ESCAPARATES = {nombre: escaparate(m) for nombre, m in MODULOS.items()}


def importar(nombre, *_):
    if nombre not in ESCAPARATES:
        raise ImportError(f"módulo no permitido: {nombre}")
    return ESCAPARATES[nombre]


def revisar(codigo):
    arbol = ast.parse(codigo)
    for n in ast.walk(arbol):
        linea = getattr(n, "lineno", 0)
        if isinstance(n, ast.Import):
            malos = [a.name for a in n.names if a.name not in MODULOS]
        elif isinstance(n, ast.ImportFrom):
            malos = [] if n.module in MODULOS else [n.module or "."]
        elif isinstance(n, ast.Attribute) and n.attr.startswith(INTROSPECCION):
            malos = [n.attr]
        elif isinstance(n, ast.Name) and n.id.startswith("__"):
            malos = [n.id]
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and "__" in n.value:
            malos = ["texto con __"]
        elif isinstance(n, ast.ClassDef):
            malos = ["class"]
        else:
            continue
        if malos:
            raise ValueError(f"línea {linea}: no permitido: {', '.join(malos)}")
    if not any(isinstance(n, ast.FunctionDef) and n.name == "decidir" for n in arbol.body):
        raise ValueError("falta la función decidir(h, p, m)")
    return compile(arbol, "estrategia", "exec")


def main():
    pedido = json.loads(sys.stdin.readline())
    armado = False

    def responder(x):
        sys.stdout.write(json.dumps(x) + "\n")
        sys.stdout.flush()

    def auditor(evento, _args):
        if armado:
            raise PermissionError(f"la estrategia intentó: {evento}")

    sys.addaudithook(auditor)
    try:
        listo = revisar(pedido["codigo"])
        seguras = {k: getattr(builtins, k) for k in FUNCIONES}
        espacio = {"__builtins__": {**seguras, "__import__": importar}}
        # Como función y no con exec(), que dispararía el propio auditor.
        cargar = types.FunctionType(listo, espacio)
        armado = True
        cargar()
        decidir = espacio["decidir"]
    except Exception as e:
        return responder({"error": f"{type(e).__name__}: {e}"})
    responder({"ok": True})

    campos = ("tiempo", "apertura", "maximo", "minimo", "cierre", "volumen")
    h = types.SimpleNamespace(**{c: [] for c in campos})
    listas = [getattr(h, c) for c in campos]
    parametros, memoria = pedido["parametros"], {}
    for linea in sys.stdin:
        for lista, valor in zip(listas, json.loads(linea)):
            lista.append(valor)
        try:
            pos = float(decidir(h, parametros, memoria))
            if not -1 <= pos <= 1:  # también descarta NaN
                raise ValueError("la posición debe estar entre -1 y 1")
        except Exception as e:
            return responder({"error": f"{type(e).__name__}: {e}"})
        responder(pos)


main()
