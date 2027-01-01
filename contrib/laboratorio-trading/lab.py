#!/usr/bin/env python3
"""Laboratorio de trading. Solo biblioteca estándar.

Ninguna orden que use un agente imprime métricas: quedan en resultados/ y examenes/, y
.claude/hooks/guardia.py decide quién puede leer esas carpetas. Las únicas órdenes que
enseñan cifras o datos originales, `expediente` y `recuperar`, son para la persona.
"""

import collections
import csv
import hashlib
import hmac
import io
import json
import math
import os
import re
import secrets
import shutil
import statistics
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

RAIZ = Path(os.environ.get("LAB_RAIZ") or Path(__file__).resolve().parent)
CODIGO = Path(__file__).resolve().parent
ID = re.compile(r"S-\d{3}")
MERCADO = re.compile(r"[A-Z0-9][A-Za-z0-9._-]{1,30}")

# Lo que mira el revisor en cada fase. Su visto bueno queda atado a la huella de estos
# archivos: si alguien los cambia después, deja de valer.
FASES = {
    "datos": ["datos/visibles/{}.csv", "datos/fichas/{}.json"],
    "costes": ["costes/{}.json"],
    "idea": ["ideas/{}.md"],
    "receta": ["recetas/{}.json"],
    "pruebas": ["pruebas/{}.json"],
    "codigo": ["estrategias/{}.py"],
    "resultados": [f"resultados/{{}}/{n}.json" for n in ("backtest", "deflactado", "estres")],
    "examen": ["examenes/{}.json"],
    "mt5": ["mt5/{}.mq5"],
}
POR_MERCADO = ("datos", "costes")
# Lo único que se guarda solo en GitHub, y lo único que se trae solo de otras conversaciones.
TRABAJO = (
    "datos", "ideas", "recetas", "costes", "pruebas", "estrategias", "resultados",
    "examenes", "registro", "informes", "expedientes", "mt5", ".llave",
)  # fmt: skip


class Alto(Exception):
    """Una regla del laboratorio impide seguir."""


# ---------------------------------------------------------------- archivos


def leer(ruta):
    try:
        return json.loads((RAIZ / ruta).read_text("utf-8"))
    except FileNotFoundError:
        raise Alto(f"falta {ruta}") from None
    except json.JSONDecodeError as e:
        raise Alto(f"{ruta} no es JSON válido: {e}") from None


def guardar(ruta, datos):
    destino = RAIZ / ruta
    destino.parent.mkdir(parents=True, exist_ok=True)
    texto = datos if isinstance(datos, str) else json.dumps(datos, ensure_ascii=False, indent=2)
    destino.write_text(texto + "\n", "utf-8")


def ahora():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def registro(tipo=None):
    ruta = RAIZ / "registro/intentos.jsonl"
    lineas = ruta.read_text("utf-8").splitlines() if ruta.exists() else []
    return [r for r in map(json.loads, lineas) if tipo in (None, r["tipo"])]


def anotar(tipo, **datos):
    ruta = RAIZ / "registro/intentos.jsonl"
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"cuando": ahora(), "tipo": tipo, **datos}, ensure_ascii=False) + "\n")


def huella(fase, clave):
    h = hashlib.sha256()
    for plantilla in FASES[fase]:
        ruta = RAIZ / plantilla.format(clave)
        if not ruta.exists():
            return None
        h.update(hashlib.sha256(ruta.read_bytes()).digest())
    return h.hexdigest()


def congelada(sid):
    return (RAIZ / f"resultados/{sid}/backtest.json").exists()


def cestas():
    """Mercados que se prueban juntos, con la misma receta. Los define la persona en reglas.json."""
    return leer("reglas.json").get("cestas", {})


def componentes(mercado):
    return cestas().get(mercado, [mercado])


def mercado_usado(mercado):
    return any(mercado in componentes(r["mercado"]) for r in registro("backtest"))


def activo(mercado):
    """EURUSD_H1 y EURUSD_D1 son los mismos precios: comparten fecha de corte y exámenes."""
    return mercado.rsplit("_", 1)[0]


def activos(mercado):
    return {activo(m) for m in componentes(mercado)}


def comparten_corte(uno, otro):
    """Mismo activo o misma cesta: lo que uno enseña, el otro no puede tenerlo bloqueado."""
    return any({activo(uno), activo(otro)} <= activos(c) for c in cestas()) or activo(uno) == activo(otro)


def fin_visible(mercado):
    return min(leer(f"datos/fichas/{m}.json")["fin_visible"] for m in componentes(mercado))


def disponibles():
    """Lo que puede saber quien piensa ideas y recetas: dónde, hasta cuándo y cuántas operaciones hacen falta."""
    minimo, lineas = leer("reglas.json")["backtest"]["operaciones_min"], []
    fichas = {f.stem for f in (RAIZ / "datos/fichas").glob("*.json")}
    for m in sorted(fichas | set(cestas())):
        if not set(componentes(m)) <= fichas:
            continue
        inicio = min(leer(f"datos/fichas/{c}.json")["inicio"] for c in componentes(m))
        cesta = f" = {', '.join(componentes(m))}, todos con la misma receta y los mismos ajustes" if m in cestas() else ""
        lineas.append(
            f"- {m}{cesta}: solo fuentes publicadas hasta {fin_visible(m)[:4]}; hacen falta al menos {minimo} operaciones"
            f"{' sumando todos' if cesta else ''} entre {inicio[:4]} y {fin_visible(m)[:4]}"
        )
    return lineas


def siguiente(t, mercado):
    """Apertura de la vela siguiente. Las diarias van de lunes a viernes."""
    marco = re.search(r"_([MHD])(\d+)$", mercado)
    t += timedelta(**{{"M": "minutes", "H": "hours", "D": "days"}[marco[1]]: int(marco[2])}) if marco else timedelta(hours=1)
    while marco and marco[1] == "D" and t.weekday() > 4:
        t += timedelta(days=1)
    return t


def revisada(fase, clave):
    ruta = RAIZ / f"informes/revisor/{clave}-{fase}.json"
    if not ruta.exists():
        return "pendiente"
    informe = leer(ruta)
    if informe["huella"] != huella(fase, clave):
        return "caducada"
    return informe["veredicto"]


def exigir_revision(sid, mercado, *fases):
    for fase in fases:
        for clave in componentes(mercado) if fase in POR_MERCADO else [sid]:
            estado = revisada(fase, clave)
            if estado != "PASA":
                raise Alto(f"el revisor no ha aprobado «{fase}» de {clave} (está: {estado})")


def validar_receta(r):
    if not isinstance(r, dict):
        raise Alto("la receta debe ser un objeto JSON")
    if not ID.fullmatch(str(r.get("id", ""))):
        raise Alto("receta: «id» debe ser como S-001")
    if not MERCADO.fullmatch(str(r.get("mercado", ""))):
        raise Alto("receta: «mercado» debe ser como EURUSD_H1")
    for campo in ("hipotesis", "entrada", "salida"):
        if not isinstance(r.get(campo), str) or not r[campo].strip():
            raise Alto(f"receta: falta «{campo}»")
    p = r.get("parametros")
    if not isinstance(p, dict) or not all(isinstance(v, (int, float, str)) for v in p.values()):
        raise Alto("receta: «parametros» debe tener un único valor fijo por parámetro, sin rangos")
    fuentes = r.get("fuentes")
    if not isinstance(fuentes, list) or not fuentes:
        raise Alto("receta: hace falta al menos una fuente")
    corte = fin_visible(r["mercado"])
    for f in fuentes:
        if not isinstance(f, dict) or not f.get("titulo") or not isinstance(f.get("anio"), int):
            raise Alto("receta: cada fuente necesita «titulo», «anio» (número) y «url»")
        if f["anio"] > int(corte[:4]):
            raise Alto(f"receta: «{f['titulo']}» es posterior al corte ({corte[:10]}): ya conoce el 30% bloqueado")
    return r


# ---------------------------------------------------------------- candado


def llave():
    ruta = Path(os.environ.get("LAB_LLAVE") or Path.home() / ".laboratorio-trading/llave")
    if not ruta.exists():
        ruta.parent.mkdir(parents=True, exist_ok=True)
        with os.fdopen(os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(secrets.token_bytes(32))
    return ruta.read_bytes()


def _flujo(clave, nonce, datos):
    n = len(datos)
    flujo = hashlib.shake_256(b"cifrar" + clave + nonce).digest(n)
    return (int.from_bytes(datos, "big") ^ int.from_bytes(flujo, "big")).to_bytes(n, "big")


def cifrar(datos):
    clave, nonce = llave(), secrets.token_bytes(16)
    cuerpo = nonce + _flujo(clave, nonce, datos)
    return hmac.digest(clave, cuerpo, "sha256") + cuerpo


def descifrar(blob):
    clave, sello, cuerpo = llave(), blob[:32], blob[32:]
    if not hmac.compare_digest(sello, hmac.digest(clave, cuerpo, "sha256")):
        raise Alto("los datos bloqueados están alterados o la llave no es la suya")
    return _flujo(clave, cuerpo[:16], cuerpo[16:])


# ---------------------------------------------------------------- datos


def momento(sello):
    """Hora UTC sin zona, a partir de los formatos de MetaTrader, Dukascopy, TradingView e ISO."""
    if re.fullmatch(r"\d{9,10}", sello):
        return datetime.fromtimestamp(int(sello), timezone.utc).replace(tzinfo=None)
    sello = re.sub(r"^(\d{2})\.(\d{2})\.(\d{4})", r"\3-\2-\1", sello)
    sello = re.sub(r"^(\d{4})[./](\d{2})[./](\d{2})", r"\1-\2-\3", sello)
    t = datetime.fromisoformat(re.sub(r" (?:GMT|UTC)(?=[+-]|$)", "", sello))
    return t.astimezone(timezone.utc).replace(tzinfo=None) if t.tzinfo else t


def leer_velas(texto):
    """CSV corriente (time,open,high,low,close,volume) o exportado por MetaTrader 5 o Dukascopy.

    Devuelve las velas y cuántas filas se han apartado por ilegibles, repetidas o planas
    (sin volumen ni movimiento: horas con el mercado cerrado).
    """
    texto = texto.lstrip("\ufeff")
    primera = texto.split("\n", 1)[0]
    separador = max("\t;,", key=primera.count)
    filas = csv.reader(io.StringIO(texto), delimiter=separador)
    cab = [c.strip().strip("<>").lower() for c in next(filas, [])]

    def columna(*nombres):
        return next((cab.index(n) for n in nombres if n in cab), None)

    fecha = columna("date", "datetime", "timestamp", "gmt time", "utc", "local time")
    hora = columna("time")
    if fecha is None:
        fecha, hora = hora, None
    precios = [columna(n) for n in ("open", "high", "low", "close")]
    vol = columna("tickvol", "tick_volume", "volume", "vol")
    if fecha is None or None in precios:
        raise Alto(f"no reconozco las columnas: {', '.join(cab)}")
    velas, aparte = {}, {"filas_leidas": 0, "filas_descartadas": 0, "filas_repetidas": 0, "filas_planas": 0}
    for fila in filas:
        if not fila:
            continue
        aparte["filas_leidas"] += 1
        try:
            sello = fila[fecha].strip() + (" " + fila[hora].strip() if hora is not None else "")
            t = momento(sello).isoformat()
            a, x, n, c = (float(fila[i]) for i in precios)
            v = float(fila[vol]) if vol is not None else 1.0
            if not (0 < n <= min(a, c) <= max(a, c) <= x < math.inf):
                raise ValueError
        except (ValueError, IndexError):
            aparte["filas_descartadas"] += 1
            continue
        if v == 0 and x == n:
            aparte["filas_planas"] += 1
        elif t in velas:
            aparte["filas_repetidas"] += 1
        else:
            velas[t] = [t, a, x, n, c, v]
    return [velas[t] for t in sorted(velas)], aparte


def a_csv(velas):
    return "time,open,high,low,close,volume\n" + "".join(",".join(map(str, v)) + "\n" for v in velas)


def fin_de_semana(t):
    """De viernes 22:00 a domingo 21:00 UTC: divisas y metales están cerrados en cualquier horario, verano o invierno."""
    return t.weekday() == 5 or (t.weekday() == 4 and t.hour >= 22) or (t.weekday() == 6 and t.hour < 21)


def bloquear(mercado):
    crudo = RAIZ / f"datos/crudos/{mercado}.csv"
    if (RAIZ / f"datos/bloqueados/{mercado}.bin").exists():
        raise Alto(f"{mercado} ya está bloqueado: volver a partirlo enseñaría datos del examen")
    if not crudo.exists():
        raise Alto(f"falta datos/crudos/{mercado}.csv")
    original = crudo.read_bytes()
    codificacion = "utf-16" if original[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8"
    velas, aparte = leer_velas(original.decode(codificacion))
    if len(velas) < 1000:
        raise Alto(f"solo hay {len(velas)} velas válidas; hacen falta 1000")
    bloqueado = leer("reglas.json")["porcentaje_bloqueado"]
    corte = len(velas) * (100 - bloqueado) // 100
    hermanos = [f for f in map(leer, sorted((RAIZ / "datos/fichas").glob("*.json"))) if comparten_corte(f["mercado"], mercado)]
    if hermanos:
        marco = lambda m: m.rsplit("_", 1)[-1]
        # Con otro marco temporal solo entran las velas que ya habían terminado cuando empieza lo bloqueado.
        corte = min(sum(v[0] <= f["fin_visible"] for v in velas[marco(f["mercado"]) != marco(mercado) :]) for f in hermanos)
        if corte < 700 or len(velas) - corte < len(velas) * (bloqueado - 5) // 100:
            raise Alto(f"con el corte de {hermanos[0]['mercado']} no queda bastante historia a un lado o al otro")
    carpeta = RAIZ / "datos/bloqueados"
    carpeta.mkdir(parents=True, exist_ok=True)
    for nombre, contenido in (("original", original), ("bin", a_csv(velas[corte:]).encode())):
        ruta = carpeta / f"{mercado}.{nombre}"
        ruta.write_bytes(cifrar(contenido))
        if descifrar(ruta.read_bytes()) != contenido:
            raise Alto("la copia cifrada no coincide; el original sigue en su sitio")
    visibles = velas[:corte]
    momentos = [datetime.fromisoformat(v[0]) for v in visibles]
    hueco = max(range(1, corte), key=lambda i: momentos[i] - momentos[i - 1])
    guardar(f"datos/visibles/{mercado}.csv", a_csv(visibles).rstrip("\n"))
    guardar(
        f"datos/fichas/{mercado}.json",
        {
            "mercado": mercado,
            "inicio": visibles[0][0],
            "fin_visible": visibles[-1][0],
            "velas_visibles": corte,
            "velas_visibles_por_anio": dict(collections.Counter(v[0][:4] for v in visibles)),
            "velas_visibles_en_fin_de_semana": sum(map(fin_de_semana, momentos)),
            "velas_bloqueadas": len(velas) - corte,
            **({"mismo_corte_que": [f["mercado"] for f in hermanos]} if hermanos else {}),
            **aparte,
            "mayor_hueco_visible": {
                "ultima_vela_antes": visibles[hueco - 1][0],
                "primera_vela_despues": visibles[hueco][0],
                "horas": (momentos[hueco] - momentos[hueco - 1]).total_seconds() / 3600,
            },
            "como_se_hizo": "Se leen todas las filas. Se apartan las ilegibles o con precios imposibles (descartadas), "
            "las de hora repetida y las planas (sin volumen ni movimiento, mercado cerrado). Las demás se ordenan por "
            "hora y se cortan por número de velas o, si ya hay datos del mismo activo o de su cesta, en su misma fecha; las "
            "reglas son iguales para la parte visible y la bloqueada.",
        },
    )
    crudo.unlink()  # sigue entero, cifrado, en datos/bloqueados/: `lab.py recuperar`
    print(f"{mercado}: {corte} velas visibles, {len(velas) - corte} bloqueadas. Ficha en datos/fichas/{mercado}.json")


def desechar(mercado):
    """Deshace el bloqueo de unos datos malos. Solo si nadie ha probado nada con ellos."""
    if mercado_usado(mercado):
        raise Alto(f"ya hay backtests con {mercado}: sus datos no se cambian")
    original = RAIZ / f"datos/bloqueados/{mercado}.original"
    if not original.exists():
        raise Alto(f"{mercado} no está bloqueado")
    # Sigue cifrado: ni lo ve nadie ni git lo confunde con el archivo que lo sustituya.
    aparte = RAIZ / f"datos/desechados/{mercado}-{time.time_ns()}.original"
    aparte.parent.mkdir(parents=True, exist_ok=True)
    original.rename(aparte)
    for ruta in (RAIZ / f"datos/bloqueados/{mercado}.bin", *(RAIZ / f.format(mercado) for f in FASES["datos"])):
        ruta.unlink(missing_ok=True)
    print(f"{mercado}: datos desechados. La persona puede subir otro {mercado}.csv")


# ---------------------------------------------------------------- motor


def posiciones(codigo, parametros, velas, plazo=900):
    entorno = {k: os.environ[k] for k in ("SYSTEMROOT", "PATH") if k in os.environ}
    proceso = subprocess.Popen(
        [sys.executable, "-I", "-X", "utf8", str(CODIGO / "ejecutor.py")],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, encoding="utf-8", env=entorno,
    )  # fmt: skip
    reloj = threading.Timer(plazo, proceso.kill)
    reloj.start()

    def preguntar(x):
        try:
            proceso.stdin.write(json.dumps(x) + "\n")
            proceso.stdin.flush()
            linea = proceso.stdout.readline()
        except BrokenPipeError:
            linea = ""
        if not linea:
            raise Alto("la estrategia se cortó (tiempo agotado o cierre inesperado)")
        respuesta = json.loads(linea)
        if isinstance(respuesta, dict) and "error" in respuesta:
            raise Alto(f"error en la estrategia: {respuesta['error']}")
        return respuesta

    try:
        preguntar({"codigo": codigo, "parametros": parametros})
        return [preguntar(v) for v in velas]
    finally:
        reloj.cancel()
        proceso.kill()
        proceso.communicate()


def leer_costes(mercado):
    c = leer(f"costes/{mercado}.json")
    for campo in ("spread_pct", "comision_pct", "deslizamiento_pct", "swap_anual_pct"):
        v = c.get(campo)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v < math.inf:
            raise Alto(f"costes: «{campo}» debe ser un número ≥ 0")
    if c["spread_pct"] == 0 or c["deslizamiento_pct"] == 0:
        raise Alto("costes: ni el spread ni el deslizamiento pueden ser cero")
    return c


def por_anio(velas):
    dias = (datetime.fromisoformat(velas[-1][0]) - datetime.fromisoformat(velas[0][0])).total_seconds() / 86400
    return (len(velas) - 1) / (dias / 365.25)


def evaluar(velas, pos, costes, desde=0, multiplicador=1, retraso=0):
    return evaluar_cesta([(velas, pos, costes, desde)], multiplicador, retraso)


def evaluar_cesta(partes, multiplicador=1, retraso=0):
    """La decisión al cierre de una vela se ejecuta en la apertura de la siguiente.

    Cada mercado recibe la misma parte del capital. Los retornos se suman por la fecha de la vela que decide.
    """
    suma, operaciones, dentro, total, tenerlo = {}, 0, 0, 0, []
    for velas, pos, costes, desde in partes:
        pos = [0.0] * retraso + pos[: len(pos) - retraso]
        por_cambio = multiplicador * (costes["spread_pct"] / 2 + costes["comision_pct"] + costes["deslizamiento_pct"]) / 100
        por_vela = multiplicador * costes["swap_anual_pct"] / 100 / por_anio(velas)
        previa = 0.0
        for i in range(desde, len(velas) - 1):
            entrada = velas[i + 1][1]
            salida = velas[i + 2][1] if i + 2 < len(velas) else velas[i + 1][4]
            p = pos[i]
            r = p * (salida / entrada - 1) - abs(p - previa) * por_cambio - abs(p) * por_vela
            suma[velas[i][0]] = suma.get(velas[i][0], 0.0) + r
            operaciones += p != 0 and (previa == 0 or (p > 0) != (previa > 0))
            dentro += p != 0
            total += 1
            previa = p
        tenerlo.append((velas[-1][4] / velas[min(desde + 1, len(velas) - 1)][1] - 1) * 100)
    retornos = [suma[t] / len(partes) for t in sorted(suma)]
    ppa = por_anio([[t] for t in sorted({v[0] for velas, *_ in partes for v in velas})])
    capital = maximo = 1.0
    caida = 0.0
    for r in retornos:
        capital *= max(0.0, 1 + r)
        maximo = max(maximo, capital)
        caida = max(caida, 1 - capital / maximo)
    media, desv = statistics.fmean(retornos), statistics.pstdev(retornos)
    momento = lambda k: statistics.fmean(((r - media) / desv) ** k for r in retornos) if desv else 0.0
    return {
        "desde": min(velas[desde][0] for velas, _, _, desde in partes),
        "hasta": max(velas[-1][0] for velas, *_ in partes),
        "velas": len(retornos),
        "operaciones": operaciones,
        "sharpe": media / desv * math.sqrt(ppa) if desv else 0.0,
        "retorno_total_pct": (capital - 1) * 100,
        "comprar_y_mantener_pct": sum(tenerlo) / len(tenerlo),
        "caida_max_pct": caida * 100,
        "tiempo_en_mercado_pct": dentro / total * 100,
        "asimetria": momento(3),
        "curtosis": momento(4),
        "velas_por_anio": ppa,
    }


def cargar(sid):
    receta = validar_receta(leer(f"recetas/{sid}.json"))
    ruta = RAIZ / f"estrategias/{sid}.py"
    if not ruta.exists():
        raise Alto(f"falta estrategias/{sid}.py")
    return receta, ruta.read_text("utf-8")


def visibles(mercado):
    ruta = RAIZ / f"datos/visibles/{mercado}.csv"
    if not ruta.exists():
        raise Alto(f"no hay datos de {mercado}; falta bloquearlos")
    return leer_velas(ruta.read_text("utf-8"))[0]


def partes_visibles(receta, codigo, parametros=None):
    partes = []
    for m in componentes(receta["mercado"]):
        velas = visibles(m)
        partes.append((velas, posiciones(codigo, parametros or receta["parametros"], velas), leer_costes(m), 0))
    return partes


def desglose(mercado, partes):
    """Lo que hizo cada mercado de la cesta por separado."""
    if mercado not in cestas():
        return {}
    claves = ("operaciones", "sharpe", "retorno_total_pct")
    sueltos = {m: evaluar_cesta([p]) for m, p in zip(componentes(mercado), partes)}
    return {"por_mercado": {m: {k: r[k] for k in claves} for m, r in sueltos.items()}}


def veredicto(pasa, sid, ruta):
    print(f"{sid}: {'PASA' if pasa else 'NO PASA'}. Cifras en {ruta}")


# ---------------------------------------------------------------- órdenes de los agentes


def validar(sid):
    """Carga el código y lo pasa por 600 velas inventadas. No dice nada sobre si gana dinero."""
    receta, codigo = cargar(sid)
    velas, precio, hora = [], 100.0, datetime(2020, 1, 1)
    for i in range(600):
        cierre = precio * (1 + 0.01 * math.sin(i * 0.7) * math.cos(i * 0.13))
        velas.append([hora.isoformat(), precio, max(precio, cierre) * 1.001, min(precio, cierre) * 0.999, cierre, 1.0])
        precio, hora = cierre, siguiente(hora, receta["mercado"])
    posiciones(codigo, receta["parametros"], velas, plazo=60)
    print(f"{sid}: el código carga y responde a todas las velas")


def velas_de_prueba(caso, mercado):
    """Cada vela es un precio o [apertura, máximo, mínimo, cierre], con su hora UTC de apertura delante si hace falta."""
    velas, hora = [], datetime(2020, 1, 1)
    for i, v in enumerate(caso["velas"]):
        try:
            v = list(v) if isinstance(v, list) else [v]
            if isinstance(v[0], str):
                hora = datetime.fromisoformat(v.pop(0))
                if hora.tzinfo:
                    hora = hora.astimezone(timezone.utc).replace(tzinfo=None)
                if velas and hora.isoformat() <= velas[-1][0]:
                    raise ValueError("su hora no es posterior a la de la vela anterior")
            if len(v) not in (1, 4):
                raise ValueError("lleva un precio o cuatro: apertura, máximo, mínimo y cierre")
            velas.append([hora.isoformat(), *map(float, v if len(v) == 4 else v * 4), 1.0])
        except (ValueError, TypeError, IndexError) as e:
            raise Alto(f"{caso['nombre']}: vela {i}: {e}") from None
        hora = siguiente(hora, mercado)
    return velas


def fallos_de_pruebas(sid):
    receta, codigo = cargar(sid)
    casos = leer(f"pruebas/{sid}.json").get("casos") or []
    if len(casos) < 3:
        raise Alto("hacen falta al menos 3 casos de prueba")
    fallos = []
    for caso in casos:
        velas = velas_de_prueba(caso, receta["mercado"])
        try:
            salida = posiciones(codigo, {**receta["parametros"], **caso.get("parametros", {})}, velas, plazo=60)
        except Alto as e:
            fallos.append(f"{caso['nombre']}: {e}")
            continue
        for i, esperada in caso["esperado"].items():
            if not i.isdigit() or int(i) >= len(salida):
                raise Alto(f"{caso['nombre']}: vela {i}: no existe en este caso")
            if abs(salida[int(i)] - esperada) > 1e-9:
                fallos.append(
                    f"{caso['nombre']}: en la vela {i} ({velas[int(i)][0]}) se esperaba {esperada} y salió {salida[int(i)]}"
                )
    return fallos


def pruebas(sid):
    fallos = fallos_de_pruebas(sid)
    print("\n".join([f"{sid}: {'FALLA' if fallos else 'todas las pruebas en verde'}", *fallos]))
    return 1 if fallos else 0


def backtest(sid):
    if congelada(sid):
        raise Alto(f"{sid} ya tiene su backtest. Cualquier cambio es una estrategia nueva, con otro ID")
    receta, codigo = cargar(sid)
    mercado = receta["mercado"]
    exigir_revision(sid, mercado, "datos", "costes", "idea", "receta", "pruebas", "codigo")
    if fallos_de_pruebas(sid):
        raise Alto("las pruebas no están en verde")
    reglas, partes = leer("reglas.json")["backtest"], partes_visibles(receta, codigo)
    m = evaluar_cesta(partes)
    pasa = (
        m["operaciones"] >= reglas["operaciones_min"]
        and m["sharpe"] >= reglas["sharpe_min"]
        and m["caida_max_pct"] <= reglas["caida_max_pct"]
    )
    anotar("backtest", id=sid, mercado=mercado, sharpe=m["sharpe"], pasa=pasa)
    resultado = {"id": sid, "pasa": pasa, "reglas": reglas, "metricas": m, **desglose(mercado, partes)}
    guardar(f"resultados/{sid}/backtest.json", resultado)
    veredicto(pasa, sid, f"resultados/{sid}/backtest.json")


def deflactar(sid):
    """Deflated Sharpe Ratio (Bailey y López de Prado, 2014): descuenta la suerte de probar mucho."""
    m = leer(f"resultados/{sid}/backtest.json")["metricas"]
    sharpes = [r["sharpe"] for r in registro("backtest")]
    n, t, ppa = len(sharpes), m["velas"], m["velas_por_anio"]
    normal, sr = statistics.NormalDist(), m["sharpe"] / math.sqrt(ppa)
    varianza = max(statistics.variance(sharpes) / ppa if n > 1 else 0.0, 1 / (t - 1))
    suerte = 0.0
    if n > 1:
        g = 0.5772156649015329
        suerte = math.sqrt(varianza) * ((1 - g) * normal.inv_cdf(1 - 1 / n) + g * normal.inv_cdf(1 - 1 / (n * math.e)))
    ajuste = max(1e-12, 1 - m["asimetria"] * sr + (m["curtosis"] - 1) / 4 * sr**2)
    prob = normal.cdf((sr - suerte) * math.sqrt(t - 1) / math.sqrt(ajuste))
    minimo = leer("reglas.json")["deflactado"]["probabilidad_min"]
    guardar(
        f"resultados/{sid}/deflactado.json",
        {
            "id": sid,
            "pasa": prob >= minimo,
            "intentos_contados": n,
            "sharpe_esperable_por_suerte": suerte * math.sqrt(ppa),
            "probabilidad_de_que_sea_real": prob,
            "minimo": minimo,
        },
    )
    veredicto(prob >= minimo, sid, f"resultados/{sid}/deflactado.json")


def estres(sid):
    leer(f"resultados/{sid}/backtest.json")
    receta, codigo = cargar(sid)
    p, base = receta["parametros"], partes_visibles(receta, codigo)
    golpes = {
        "costes al doble": evaluar_cesta(base, multiplicador=2),
        "una vela tarde": evaluar_cesta(base, retraso=1),
    }
    if len(base) > 1:
        mejor = max(base, key=lambda parte: evaluar_cesta([parte])["retorno_total_pct"])
        golpes["sin su mejor mercado"] = evaluar_cesta([parte for parte in base if parte is not mejor])
    imprescindibles = all(g["retorno_total_pct"] > 0 for g in golpes.values())
    variantes = 0
    ganadoras = 0
    for nombre, valor in p.items():
        if isinstance(valor, (bool, str)):
            continue
        for factor in (0.8, 1.2):
            nuevo = round(valor * factor) if isinstance(valor, int) else valor * factor
            if nuevo == valor:
                continue
            variantes += 1
            try:
                m = evaluar_cesta(partes_visibles(receta, codigo, {**p, nombre: nuevo}))
            except Alto:
                continue
            ganadoras += m["retorno_total_pct"] > 0
    pct = 100 * ganadoras / variantes if variantes else 100.0
    minimo = leer("reglas.json")["estres"]["variantes_rentables_min_pct"]
    pasa = imprescindibles and pct >= minimo
    guardar(
        f"resultados/{sid}/estres.json",
        {
            "id": sid,
            "pasa": pasa,
            "golpes": golpes,
            # A propósito no se dice cuál fue mejor: sería una optimización encubierta.
            "vecinos_probados": variantes,
            "vecinos_rentables_pct": pct,
            "minimo_pct": minimo,
        },
    )
    veredicto(pasa, sid, f"resultados/{sid}/estres.json")


def examen(sid):
    if (RAIZ / f"examenes/{sid}.json").exists() or any(r["id"] == sid for r in registro("examen")):
        raise Alto(f"{sid} ya gastó su único examen")
    receta, codigo = cargar(sid)
    mercado, reglas = receta["mercado"], leer("reglas.json")
    previos = [leer(f"resultados/{sid}/{n}.json") for n in ("backtest", "deflactado", "estres")]
    if not all(r["pasa"] for r in previos):
        raise Alto(f"{sid} no ha superado backtest, deflactado y estrés: no merece abrir el candado")
    exigir_revision(sid, mercado, "datos", "costes", "idea", "receta", "pruebas", "codigo", "resultados")
    abiertos, gastado = max((sum(a in activos(r["mercado"]) for r in registro("examen")), a) for a in activos(mercado))
    if abiertos >= reglas["examenes_max_por_mercado"]:
        raise Alto(f"los datos bloqueados de {gastado} ya se usaron {abiertos} veces: hacen falta datos nuevos")
    anotar("examen", id=sid, mercado=mercado)  # se anota antes: si algo falla, el examen cuenta igual
    partes = []
    for c in componentes(mercado):
        antes = visibles(c)
        velas = antes + leer_velas(descifrar((RAIZ / f"datos/bloqueados/{c}.bin").read_bytes()).decode())[0]
        try:
            pos = posiciones(codigo, receta["parametros"], velas)
        except Alto:
            raise Alto("la estrategia falló con los datos bloqueados (sin detalles, para no filtrarlos)") from None
        partes.append((velas, pos, leer_costes(c), len(antes)))
    m = evaluar_cesta(partes)
    r, previo = reglas["examen"], previos[0]["metricas"]["sharpe"]
    pasa = (
        m["sharpe"] >= max(r["sharpe_min"], previo * r["sharpe_min_vs_backtest_pct"] / 100)
        and m["caida_max_pct"] <= r["caida_max_pct"]
        and m["operaciones"] >= r["operaciones_min"]
    )
    guardar(
        f"examenes/{sid}.json",
        {"id": sid, "pasa": pasa, "examen_numero": abiertos + 1, "reglas": r, "metricas": m, **desglose(mercado, partes)},
    )
    veredicto(pasa, sid, f"examenes/{sid}.json")


def etapa(sid):
    try:
        mercado = leer(f"recetas/{sid}.json")["mercado"]
    except Alto:
        mercado = None
    partes = []
    for fase in FASES:
        claves = (componentes(mercado) if mercado else []) if fase in POR_MERCADO else [sid]
        if claves and all(huella(fase, c) for c in claves):
            # De una cesta se enseña lo peor que le quede a alguno de sus mercados.
            partes.append(f"{fase}={next((e for e in (revisada(fase, c) for c in claves) if e != 'PASA'), 'PASA')}")
    for nombre, ruta in (
        *((n, f"resultados/{sid}/{n}.json") for n in ("backtest", "deflactado", "estres")),
        ("examen", f"examenes/{sid}.json"),
    ):
        if (RAIZ / ruta).exists():
            partes.append(f"[{nombre}: {'PASA' if leer(ruta)['pasa'] else 'NO PASA'}]")
    if any(r["id"] == sid for r in registro("demo")):
        partes.append("[EN DEMO]")
    return " ".join(partes)


def titulo(sid):
    ruta = RAIZ / f"ideas/{sid}.md"
    return ruta.read_text("utf-8").strip().split("\n", 1)[0].lstrip("# ") if ruta.exists() else "sin idea"


def estado():
    avisos = traer_de_github()
    for ficha in sorted((RAIZ / "datos/fichas").glob("*.json")):
        m = ficha.stem
        costes = revisada("costes", m) if huella("costes", m) else "faltan"
        print(f"{m}: datos={revisada('datos', m)} costes={costes}")
    for cesta, mercados in cestas().items():
        print(f"{cesta} ({', '.join(mercados)}): una sola receta en todos a la vez")
    crudos = sorted(p.stem for p in (RAIZ / "datos/crudos").glob("*.csv") if not huella("datos", p.stem))
    if crudos:
        print("Sin bloquear todavía:", ", ".join(crudos))
    for idea in sorted((RAIZ / "ideas").glob("S-*.md")):
        print(f"{idea.stem} «{titulo(idea.stem)}»\n    {etapa(idea.stem)}")
    web = direccion_github()
    if web:
        print(f"Para la persona: añadir un mercado, {web}/upload/main/datos/crudos")
        if any((RAIZ / "expedientes").glob("S-*.md")):
            print(f"Para la persona: cifras de cada estrategia, {web}/tree/{rama()}/expedientes")
        problema = guardar_en_github() or problema_de_privacidad()
        if problema:
            avisos.append(problema)
    for aviso in avisos:
        print("AVISO:", aviso)


# ---------------------------------------------------------------- copia en GitHub
# Solo actúa si esta carpeta es la raíz de un repositorio con remoto. En la nube la máquina
# se borra al acabar: lo que no se sube, se pierde.


def git(*args):
    return subprocess.run(["git", "-C", str(RAIZ), *args], capture_output=True, text=True, timeout=90)


def direccion_github():
    try:
        raiz = git("rev-parse", "--show-toplevel").stdout.strip()
        if not raiz or Path(raiz).resolve() != RAIZ.resolve():
            return None
        m = re.search(r"([^/:]+)/([^/]+?)(?:\.git)?/?$", git("remote", "get-url", "origin").stdout.strip())
    except (OSError, subprocess.TimeoutExpired):
        return None
    return f"https://github.com/{m[1]}/{m[2]}" if m else None


def es_trabajo(ruta):
    return ruta.split("/", 1)[0] in TRABAJO


def rama():
    """Dónde se guarda. La nube a veces arranca sin ninguna rama: entonces el trabajo va a main."""
    actual = git("branch", "--show-current").stdout.strip()
    if actual:
        return actual
    cambios = git("diff", "--name-only", "origin/main...HEAD")
    if cambios.returncode == 0 and all(map(es_trabajo, cambios.stdout.splitlines())):
        return "main"
    # Los cambios de programa o de reglas no entran en main sin que la persona los apruebe.
    return f"sin-rama-{git('rev-parse', '--short', 'HEAD').stdout.strip()}"


def traer_de_github():
    """Reúne lo que dejaron otras conversaciones. Los cambios de programa solo llegan por main."""
    if not direccion_github() or git("status", "--porcelain").stdout.strip():
        return []
    if (RAIZ / ".git/shallow").exists():
        git("fetch", "--unshallow", "origin")
    if git("fetch", "origin", "+refs/heads/*:refs/remotes/origin/*").returncode:
        return ["no se ha podido consultar GitHub"]
    avisos = []
    ramas = git("for-each-ref", "--sort=-committerdate", "--format=%(refname:short)", "refs/remotes/origin").stdout.split()
    for otra in ramas:
        if "/" not in otra or otra == "origin/HEAD" or git("merge-base", "--is-ancestor", otra, "HEAD").returncode == 0:
            continue
        cambios = git("diff", "--name-only", f"HEAD...{otra}").stdout.splitlines()
        if otra != "origin/main" and not all(map(es_trabajo, cambios)):
            continue
        if git("-c", "merge.renames=false", "merge", "--no-edit", otra).returncode:
            # Volver a subir los precios de un mercado desechado no es un choque: vale el archivo nuevo.
            choques = git("diff", "--name-only", "--diff-filter=U").stdout.splitlines()
            if choques and all(c.startswith("datos/crudos/") for c in choques):
                git("add", "--", *choques)
                if git("commit", "--no-edit").returncode == 0:
                    continue
            git("merge", "--abort")
            avisos.append(f"el trabajo de {otra} choca con el de esta conversación y no se ha incorporado")
    return avisos


def problema_de_privacidad():
    """Vacío si el repositorio es privado. Si es público o no se puede saber, el motivo para no guardar."""
    web = direccion_github()
    if not web:
        return ""
    ruta = web.removeprefix("https://github.com/")
    try:
        r = subprocess.run(["gh", "api", f"repos/{ruta}", "--jq", ".private"], capture_output=True, text=True, timeout=30)
        privado = r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        privado = ""
    if privado == "true":
        return ""
    if privado == "false":
        return (
            "este repositorio es PÚBLICO, así que no se guarda nada en él y el trabajo se perderá al cerrar. "
            f"Hazlo privado en {web}/settings (abajo del todo, «Change repository visibility»)"
        )
    return "no se ha podido comprobar que el repositorio sea privado, así que no se guarda nada en GitHub"


def guardar_en_github():
    """Sube el trabajo. Devuelve vacío si todo está subido, o el motivo por el que no."""
    if not direccion_github():
        return ""
    for idea in (RAIZ / "ideas").glob("S-*.md"):
        guardar(f"expedientes/{idea.stem}.md", texto_expediente(idea.stem))
    presentes = [t for t in TRABAJO if (RAIZ / t).exists() or git("ls-files", "--", t).stdout]
    sin_subir = lambda: git("log", "--oneline", "HEAD", "--not", "--remotes").stdout.strip()
    if not (presentes and git("status", "--porcelain", "--", *presentes).stdout.strip()) and not sin_subir():
        return ""
    problema = problema_de_privacidad()
    if problema:
        return problema
    if presentes:
        git("add", "-A", "--", *presentes)
    if git("diff", "--cached", "--quiet").returncode:
        git("commit", "-m", "laboratorio: guardar trabajo")
    if not sin_subir():
        return ""
    for espera in (0, 2, 5):
        time.sleep(espera)
        if git("push", "-u", "origin", f"HEAD:refs/heads/{rama()}").returncode == 0:
            return ""
        traer_de_github()  # quizá otra conversación ha subido algo antes
    return "hay trabajo que todavía no está guardado en GitHub"


# ---------------------------------------------------------------- MetaTrader 5


def solo_demo():
    """Devuelve (carpeta del programa, carpeta de datos) o se niega. Solo lee la cuenta."""
    cfg = leer("mt5.json")
    try:
        import MetaTrader5 as mt5
    except ImportError:
        raise Alto("falta el paquete MetaTrader5 de Python (solo existe para Windows)") from None
    try:
        if not mt5.initialize(cfg["terminal"]):
            raise Alto("no se pudo conectar con el terminal de demo")
        cuenta, terminal = mt5.account_info(), mt5.terminal_info()
        if cuenta is None or terminal is None:
            raise Alto("el terminal no tiene ninguna cuenta conectada")
        if cuenta.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO:
            raise Alto("ESA CUENTA NO ES DEMO. No se toca")
        if cuenta.login != cfg["cuenta_demo"]:
            raise Alto("la cuenta conectada no es la demo que apuntaste en mt5.json")
        if Path(terminal.path).resolve() != Path(cfg["terminal"]).resolve().parent:
            raise Alto("ha respondido otro terminal distinto del de mt5.json")
        return Path(terminal.path), Path(terminal.data_path)
    finally:
        mt5.shutdown()


def mt5_comprobar():
    solo_demo()
    print("El terminal de mt5.json está en una cuenta demo")


def candado_puesto(ea):
    plantilla = (CODIGO / "plantillas/ea.mq5").read_text("utf-8")
    bloque = plantilla[plantilla.index("//--- CANDADO") : plantilla.index("//--- FIN CANDADO")]
    limpio = lambda s: re.sub(r"\s+", " ", s)
    resto = limpio(ea).replace(limpio(bloque), "", 1)
    return (
        limpio(bloque) in limpio(ea)
        and "PermitirDineroReal" not in resto
        and len(re.findall(r"\bint OnInit\(\) ?\{ ?if ?\(!CandadoDemo\(\)\) return ?\(?INIT_FAILED\)?;", resto)) == 1
    )


def mt5_instalar(sid):
    if not leer(f"examenes/{sid}.json")["pasa"]:
        raise Alto(f"{sid} suspendió el examen")
    exigir_revision(sid, leer(f"recetas/{sid}.json")["mercado"], "examen", "mt5")
    fuente = RAIZ / f"mt5/{sid}.mq5"
    if not candado_puesto(fuente.read_text("utf-8")):
        raise Alto("al EA le falta el candado de plantillas/ea.mq5, o está modificado")
    programa, datos = solo_demo()
    destino = datos / "MQL5/Experts/Laboratorio" / fuente.name
    destino.parent.mkdir(parents=True, exist_ok=True)
    compilado, bitacora = destino.with_suffix(".ex5"), destino.with_suffix(".log")
    for viejo in (compilado, bitacora):
        viejo.unlink(missing_ok=True)
    shutil.copyfile(fuente, destino)
    # El código de salida de MetaEditor no es fiable: mandan la bitácora (UTF-16) y el .ex5.
    subprocess.run([programa / "MetaEditor64.exe", f"/compile:{destino}", f"/log:{bitacora}"], timeout=300)
    texto = bitacora.read_bytes().decode("utf-16", "replace") if bitacora.exists() else ""
    if not re.search(r"Result:? *0 error", texto) or not compilado.exists():
        raise Alto("no compila:\n" + (texto[-3000:] or "MetaEditor no dejó bitácora"))
    anotar("demo", id=sid)
    print(f"{sid}: compilado en el terminal demo (Experts/Laboratorio). Falta que la persona lo ponga en un gráfico")


# ---------------------------------------------------------------- órdenes de la persona


def texto_expediente(sid):
    lineas = [f"# {sid} · {titulo(sid)}", "", f"`{etapa(sid)}`", ""]
    numero = lambda x: f"{x:,.2f}".replace(",", " ").replace(".", ",")
    filas = [("Backtest", f"resultados/{sid}/backtest.json"), ("Examen con el 30% bloqueado", f"examenes/{sid}.json")]
    filas = [(n, leer(r)) for n, r in filas if (RAIZ / r).exists()]
    if filas:
        lineas += ["| | " + " | ".join(n for n, _ in filas) + " |", "| --- " * (len(filas) + 1) + "|"]
        lineas.append("| **Veredicto** | " + " | ".join("PASA" if r["pasa"] else "**NO PASA**" for _, r in filas) + " |")
        for nombre, clave in (
            ("Operaciones", "operaciones"), ("Sharpe", "sharpe"), ("Rentabilidad total, %", "retorno_total_pct"),
            ("Comprar y mantener, %", "comprar_y_mantener_pct"), ("Caída máxima, %", "caida_max_pct"),
            ("Tiempo en mercado, %", "tiempo_en_mercado_pct"),
        ):  # fmt: skip
            valores = [r["metricas"][clave] for _, r in filas]
            lineas.append(f"| {nombre} | " + " | ".join(str(v) if isinstance(v, int) else numero(v) for v in valores) + " |")
        for nombre, clave in (("Desde", "desde"), ("Hasta", "hasta")):
            lineas.append(f"| {nombre} | " + " | ".join(r["metricas"][clave][:10] for _, r in filas) + " |")
        lineas.append("")
        if "por_mercado" in filas[0][1]:
            lineas += ["| Por separado | " + " | ".join(f"{n}: operaciones y rentabilidad, %" for n, _ in filas) + " |"]
            lineas.append("| --- " * (len(filas) + 1) + "|")
            for m in filas[0][1]["por_mercado"]:
                celdas = [f"{d['operaciones']} · {numero(d['retorno_total_pct'])}" for d in (r["por_mercado"][m] for _, r in filas)]
                lineas.append(f"| {m} | " + " | ".join(celdas) + " |")
            lineas.append("")
    if (RAIZ / f"resultados/{sid}/deflactado.json").exists():
        d = leer(f"resultados/{sid}/deflactado.json")
        lineas.append(
            f"- **¿Suerte?** {numero(100 * d['probabilidad_de_que_sea_real'])}% de que no lo sea, "
            f"contando {d['intentos_contados']} intentos (mínimo {numero(100 * d['minimo'])}%)."
        )
    if (RAIZ / f"resultados/{sid}/estres.json").exists():
        e = leer(f"resultados/{sid}/estres.json")
        golpes = "; ".join(f"{n}: {numero(m['retorno_total_pct'])}%" for n, m in e["golpes"].items())
        lineas.append(f"- **Estrés.** {golpes}. Ganan {numero(e['vecinos_rentables_pct'])}% de los parámetros vecinos.")
    if (RAIZ / f"recetas/{sid}.json").exists():
        r = leer(f"recetas/{sid}.json")
        lineas += ["", "## La estrategia", "", f"- **Mercado:** {r['mercado']}" + (f" ({', '.join(componentes(r['mercado']))})" if r["mercado"] in cestas() else ""), f"- **Por qué:** {r['hipotesis']}"]
        lineas += [f"- **Entrada:** {r['entrada']}", f"- **Salida:** {r['salida']}"]
        lineas.append("- **Parámetros:** " + ", ".join(f"{k} = {v}" for k, v in r["parametros"].items()))
        lineas += [f"- **Fuente:** {f['titulo']} ({f['anio']}) {f.get('url', '')}" for f in r["fuentes"]]
    probadas, abiertos = len(registro("backtest")), len(registro("examen"))
    lineas += ["", "## Para decidir", "", f"Estrategias probadas en total: {probadas}. Exámenes abiertos: {abiertos}."]
    demo = [r for r in registro("demo") if r["id"] == sid]
    if demo:
        dias = (datetime.now(timezone.utc) - datetime.fromisoformat(demo[0]["cuando"])).days
        lineas.append(f"Instalada en demo hace {dias} días.")
    else:
        lineas.append("Todavía no está en demo.")
    lineas.append("Pasarla a dinero real es decisión tuya y se hace a mano.")
    return "\n".join(lineas)


def expediente(sid):
    print(texto_expediente(sid))


def recuperar(mercado):
    destino = RAIZ / f"{mercado}.original.csv"
    copias = [*sorted((RAIZ / "datos/desechados").glob(f"{mercado}-*.original")), RAIZ / f"datos/bloqueados/{mercado}.original"]
    copias = [c for c in copias if c.exists()]
    if not copias:
        raise Alto(f"no hay ninguna copia de {mercado}")
    destino.write_bytes(descifrar(copias[-1].read_bytes()))
    print(f"Archivo original completo en {destino}. Sácalo de aquí: contiene los datos del examen")


CON_ID = {
    "validar": validar, "pruebas": pruebas, "backtest": backtest, "deflactar": deflactar,
    "estres": estres, "examen": examen, "mt5-instalar": mt5_instalar, "expediente": expediente,
}  # fmt: skip
CON_MERCADO = {"bloquear": bloquear, "desechar": desechar, "recuperar": recuperar}
SIN_NADA = {"estado": estado, "mt5-comprobar": mt5_comprobar}


def main(args):
    for flujo in (sys.stdout, sys.stderr):
        flujo.reconfigure(encoding="utf-8")
    orden, resto = (args[0] if args else ""), args[1:]
    try:
        if orden in SIN_NADA and not resto:
            return SIN_NADA[orden]() or 0
        if orden in CON_ID and len(resto) == 1 and ID.fullmatch(resto[0]):
            return CON_ID[orden](resto[0]) or 0
        if orden in CON_MERCADO and len(resto) == 1 and MERCADO.fullmatch(resto[0]):
            return CON_MERCADO[orden](resto[0]) or 0
    except Alto as e:
        print(f"ALTO: {e}", file=sys.stderr)
        return 1
    print("Uso: lab.py", " | ".join([*SIN_NADA, *(f"{o} S-001" for o in CON_ID), *(f"{o} EURUSD_H1" for o in CON_MERCADO)]))
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
