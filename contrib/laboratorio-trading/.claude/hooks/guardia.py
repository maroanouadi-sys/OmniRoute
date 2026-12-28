#!/usr/bin/env python3
"""Guardia del laboratorio: aquí se cumplen las prohibiciones.

Claude Code la ejecuta antes de cada herramienta de cada agente y cuando un agente termina.
Todo lo que no figure en AGENTES está prohibido, también para un agente desconocido.
"""

import json
import os
import re
import sys
import tempfile
from pathlib import Path

PROYECTO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROYECTO))
sys.dont_write_bytecode = True
import lab  # noqa: E402

SID = r"S-\d{3}"


def agente(lee=(), escribe=None, ordenes=(), extra=()):
    return {"lee": lee, "escribe": escribe, "ordenes": ordenes, "extra": extra}


AGENTES = {
    "coordinador": agente(
        ["ideas", "recetas", "informes", ".claude/agents/coordinador.md"],
        ordenes=["estado"], extra=["Agent", "AskUserQuestion", "WrapUp"],
    ),
    "investigador": agente(["ideas"], rf"ideas/({SID})\.md"),
    "redactor-recetas": agente(extra=["WebSearch"]),
    "custodio-datos": agente(["datos/visibles", "datos/fichas"], ordenes=["bloquear", "desechar"]),
    "analista-costes": agente(["costes", "plantillas"], r"costes/([\w.-]+)\.json", extra=["WebSearch"]),
    "autor-pruebas": agente(["recetas", "plantillas", "pruebas"], rf"pruebas/({SID})\.json"),
    "desarrollador": agente(["recetas", "plantillas", "estrategias"], rf"estrategias/({SID})\.py", ["validar"]),
    "probador": agente(
        ["recetas", "estrategias", "pruebas", "costes", "resultados", "reglas.json"],
        ordenes=["pruebas", "backtest", "estado"],
    ),
    "estadistico": agente(["recetas", "resultados", "registro", "reglas.json"], ordenes=["deflactar"]),
    "abogado-diablo": agente(
        ["recetas", "estrategias", "costes", "resultados", "reglas.json"], ordenes=["estres"]
    ),
    "gestor-riesgo": agente(
        ["recetas", "estrategias", "costes", "resultados", "examenes", "informes", "reglas.json"],
        ordenes=["examen", "estado"],
    ),
    "revisor": agente(
        ["ideas", "recetas", "costes", "pruebas", "estrategias", "mt5", "resultados", "examenes",
         "registro", "informes", "plantillas", "datos/visibles", "datos/fichas", "reglas.json"]
    ),
    "metatrader": agente(
        ["recetas", "estrategias", "plantillas", "mt5"], rf"mt5/({SID})\.mq5", ["mt5-comprobar", "mt5-instalar"]
    ),
}  # fmt: skip

# Quien puede ver cifras no puede contarlas; a quien no puede verlas no se le pueden contar.
VEN_CIFRAS = {"probador", "estadistico", "abogado-diablo", "gestor-riesgo", "revisor"}
CIEGOS = set(AGENTES) - VEN_CIFRAS - {"coordinador"}

NUM = r"[-+]?\d[\d.,]{0,12}"
FUERTE = (
    r"(?:sharpe|sortino|calmar|cagr|drawdown|ca[ií]da m[aá]x\w*|profit ?factor|factor de (?:beneficio|ganancia)"
    r"|win ?rate|tasa de aciertos?|pnl|p&l)"
)
DEBIL = r"(?:retornos?|rentabilidad|beneficios?|ganancias?|p[eé]rdidas?|returns?|profits?|gan[oó]|perdi[oó])"
CIFRAS = re.compile(
    rf"{FUERTE}[^\d\n]{{0,40}}{NUM}|{NUM} ?%?[^\d\n]{{0,15}}{FUERTE}"
    rf"|{DEBIL}[^\d\n]{{0,40}}{NUM} ?%|{NUM} ?%[^\d\n]{{0,15}}{DEBIL}",
    re.I,
)
DESENLACE = re.compile(
    r"backtest|no pasa|suspend|suspens|aprobad|rechazad|descartad|fracas|fall[oó]\b|funcion[oó]\b|examen|resultado", re.I
)


class No(Exception):
    pass


def tiene_cifras(texto):
    sin_ids = re.sub(SID, "ID", texto)
    sin_listas = re.sub(r"(?m)^\s*\d{1,2}[.)]\s", "", sin_ids)
    return bool(CIFRAS.search(sin_listas))


def relativa(ruta):
    if not ruta:
        raise No("falta la ruta")
    completa = Path(os.path.realpath(PROYECTO / os.path.expanduser(ruta)))
    try:
        return completa.relative_to(PROYECTO).as_posix()
    except ValueError:
        raise No("eso está fuera del laboratorio") from None


def comprobar_lectura(quien, ruta):
    rel = relativa(ruta)
    if not any(rel == d or rel.startswith(d + "/") for d in AGENTES[quien]["lee"]):
        raise No(f"{quien} no puede leer {rel}")


def comprobar_escritura(quien, ruta):
    rel, patron = relativa(ruta), AGENTES[quien]["escribe"]
    coincide = re.fullmatch(patron, rel) if patron else None
    if not coincide:
        raise No(f"{quien} no puede escribir en {rel}")
    clave = coincide[1]
    if rel.startswith("costes/"):
        if lab.mercado_usado(clave):
            raise No(f"los costes de {clave} están congelados: ya hay un backtest que los usa")
    elif not rel.startswith("mt5/") and lab.congelada(clave):
        raise No(f"{clave} está congelada: ya tiene resultado. Un cambio es una estrategia nueva, con otro ID")


def comprobar_orden(quien, orden):
    m = re.fullmatch(r"(?:python3|python|py) lab\.py ([a-z0-9-]+)(?: [A-Za-z0-9._-]{1,31})?", orden.strip())
    permitidas = AGENTES[quien]["ordenes"]
    if not m or m[1] not in permitidas:
        lista = ", ".join(f"python3 lab.py {o}" for o in permitidas) or "ninguna"
        raise No(f"{quien} solo puede ejecutar: {lista}. Una orden por llamada, sin nada más")


def comprobar_encargo(entrada):
    destino, texto = entrada.get("subagent_type"), entrada.get("prompt", "")
    if destino not in AGENTES or destino == "coordinador":
        raise No(f"«{destino}» no es un agente del laboratorio")
    if entrada.get("isolation") or entrada.get("cwd"):
        raise No("los agentes trabajan siempre en la carpeta del laboratorio")
    if destino in CIEGOS and tiene_cifras(texto):
        raise No(f"el encargo lleva cifras de resultados y {destino} no puede conocerlas")
    if destino == "investigador" and DESENLACE.search(texto):
        raise No("al investigador no se le cuenta cómo acabó ninguna idea: pídele otra y ya está")
    if destino != "redactor-recetas":
        return None
    # No puede leer archivos: la idea se la adjunta la guardia, literal y sin intermediarios.
    m = re.search(SID, texto)
    if not m or not (PROYECTO / f"ideas/{m[0]}.md").exists():
        raise No("indica el ID de una idea que exista, por ejemplo S-001")
    idea = (PROYECTO / f"ideas/{m[0]}.md").read_text("utf-8")
    cortes = [
        f"- {f.stem}: solo fuentes publicadas hasta {json.loads(f.read_text('utf-8'))['fin_visible'][:4]}"
        for f in sorted((PROYECTO / "datos/fichas").glob("*.json"))
    ]
    if not cortes:
        raise No("todavía no hay ningún mercado con los datos bloqueados")
    anexo = f"\n\n--- IDEA {m[0]} ---\n{idea}\n--- MERCADOS DISPONIBLES ---\n" + "\n".join(cortes)
    return {**entrada, "prompt": texto + anexo}


def antes(d):
    # La conversación principal sin nombre tiene los permisos del coordinador, nunca más.
    quien = d.get("agent_type") or (None if d.get("agent_id") else "coordinador")
    herramienta, entrada = d.get("tool_name"), d.get("tool_input") or {}
    if quien not in AGENTES:
        raise No(f"«{quien}» no es un agente del laboratorio y aquí no puede hacer nada")
    if herramienta == "ToolSearch":  # solo carga definiciones; cada uso vuelve a pasar por aquí
        return None
    if herramienta == "SubagentHandback":
        textos = [v for v in entrada.values() if isinstance(v, str)]
        entregar(quien, max(textos, key=len, default=""))
        marca(d).touch()
        return None
    if herramienta == "Read":
        return comprobar_lectura(quien, entrada.get("file_path"))
    if herramienta in ("Write", "Edit"):
        return comprobar_escritura(quien, entrada.get("file_path"))
    if herramienta == "Bash" and AGENTES[quien]["ordenes"]:
        if Path(d.get("cwd") or PROYECTO).resolve() != PROYECTO:
            raise No("las órdenes se lanzan desde la carpeta del laboratorio")
        return comprobar_orden(quien, entrada.get("command", ""))
    if herramienta in AGENTES[quien]["extra"]:
        return comprobar_encargo(entrada) if herramienta == "Agent" else None
    raise No(f"{quien} no tiene permitido usar {herramienta}")


# ---------------------------------------------------------------- al terminar


def marca(d):
    return Path(tempfile.gettempdir()) / f"lab-entregado-{re.sub(r'[^A-Za-z0-9-]', '', str(d.get('agent_id')))}"


def campo(texto, nombre, patron):
    m = re.search(rf"(?mi)^[*\s]*{nombre}[*\s]*:[*\s]*({patron})[*\s]*$", texto)
    return m[1] if m else None


def entregar(quien, texto):
    """Guarda lo que entregan los agentes que no pueden escribir, si cumple las reglas."""
    if quien in VEN_CIFRAS and tiene_cifras(texto):
        raise No("tu informe lleva cifras de resultados. Repítelo sin ellas: ya están en los archivos")
    if quien == "redactor-recetas":
        if texto.lstrip().startswith("SIN RECETA"):
            return
        bloque = re.search(r"```json\s*(\{.*?\})\s*```", texto, re.S)
        try:
            receta = lab.validar_receta(json.loads(bloque[1]) if bloque else None)
        except (lab.Alto, json.JSONDecodeError) as e:
            raise No(f"receta no guardada: {e}. Entrégala en un bloque ```json, o empieza con «SIN RECETA:»") from None
        if lab.congelada(receta["id"]):
            raise No(f"{receta['id']} ya tiene resultado y no se puede cambiar. Empieza con «SIN RECETA:» y dilo")
        lab.guardar(f"recetas/{receta['id']}.json", receta)
    elif quien == "revisor":
        clave, fase = campo(texto, "ID", r"[\w.-]+"), campo(texto, "FASE", r"\w+")
        veredicto = campo(texto, "VEREDICTO", "NO PASA|PASA")
        if not clave or fase not in lab.FASES or not veredicto:
            raise No(f"empieza con tres líneas: ID, FASE ({', '.join(lab.FASES)}) y VEREDICTO (PASA o NO PASA)")
        patron = lab.MERCADO if fase in lab.POR_MERCADO else lab.ID
        huella = lab.huella(fase, clave) if patron.fullmatch(clave) else None
        if not huella:
            if veredicto == "PASA":
                raise No(f"no puedes aprobar «{fase}» de {clave}: faltan sus archivos")
            return
        lab.guardar(
            f"informes/revisor/{clave}-{fase}.json",
            {"id": clave, "fase": fase, "veredicto": veredicto.upper(), "huella": huella,
             "cuando": lab.ahora(), "informe": texto},
        )  # fmt: skip
    elif quien in VEN_CIFRAS | {"custodio-datos"}:
        m = re.search(SID, texto)
        nombre = m[0] if m else "general"
        lab.guardar(f"informes/{quien}/{nombre}.md", f"<!-- {lab.ahora()} -->\n{texto}")


def despues(d):
    quien = d.get("agent_type")
    if marca(d).exists():
        marca(d).unlink()
        if quien in VEN_CIFRAS and tiene_cifras(d.get("last_assistant_message") or ""):
            raise No("tu cierre lleva cifras de resultados. Repítelo sin ellas")
        return
    try:
        entregar(quien, d.get("last_assistant_message") or "")
    except No as e:
        # Un fallo de formato se avisa una vez; una fuga de cifras se corta siempre.
        if d.get("stop_hook_active") and "cifras" not in str(e):
            return
        raise


def main():
    d = json.load(sys.stdin)
    evento = d["hook_event_name"]
    if evento == "SessionStart":
        avisos = [a for a in (*lab.traer_de_github(), lab.problema_de_privacidad()) if a]
        if avisos:
            print("AVISO del laboratorio, díselo a la persona: " + "; ".join(avisos))
        return
    if evento in ("SubagentStop", "Stop"):
        try:
            if evento == "SubagentStop":
                despues(d)
        except No as e:
            print(json.dumps({"decision": "block", "reason": str(e)}))
            return
        problema = lab.guardar_en_github()
        if problema:
            print(json.dumps({"systemMessage": f"Laboratorio: {problema}."}))
        return
    salida = {"hookEventName": "PreToolUse", "permissionDecision": "allow"}
    try:
        nueva = antes(d)
        if nueva:
            salida["updatedInput"] = nueva
    except No as e:
        salida.update(permissionDecision="deny", permissionDecisionReason=f"PROHIBIDO: {e}")
    print(json.dumps({"hookSpecificOutput": salida}))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # ante cualquier avería se bloquea: 2 es el código que Claude Code respeta
        print(f"la guardia ha fallado y no deja pasar nada: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(2)
