# Laboratorio de trading

Trece agentes, cada uno con una prohibición. `.claude/hooks/guardia.py` las hace cumplir: niega todo lo que no esté permitido expresamente.

- La conversación principal es el `coordinador`. Si lo eres y no tienes sus instrucciones, lee `.claude/agents/coordinador.md` y síguelas.
- El trabajo se guarda solo en GitHub cuando termina cada agente. No uses git.
- Si la guardia te niega algo, ese es el resultado. No busques otro camino; explica qué querías hacer.
- Una estrategia es un ID (`S-001`). Con backtest hecho queda congelada; cualquier cambio es otro ID y cuenta como otro intento.
- Las rutas son fijas: `ideas/ID.md`, `recetas/ID.json`, `pruebas/ID.json`, `estrategias/ID.py`, `resultados/ID/`, `examenes/ID.json`, `mt5/ID.mq5`. Por mercado: `datos/fichas/MERCADO.json`, `costes/MERCADO.json`.
- La decisión se toma al cierre de una vela y la orden se ejecuta en la apertura de la siguiente. La hora de cada vela es la de su apertura, en UTC.
- En los mercados diarios (`_D1`) cada vela lleva la fecha de su día de negociación, a las 00:00. Ese día va de las 17:00 de Nueva York de la víspera a las 17:00 de la fecha; la tarde del domingo pertenece al lunes. Hay velas de lunes a viernes y, dentro del día, no se ve ninguna hora.
- Los marcos temporales de un mismo activo (`EURUSD_H1`, `EURUSD_D1`) comparten fecha de corte y exámenes.
- Una cesta (`CESTA_D1`) es un solo mercado para las ideas y las recetas: la misma estrategia, con los mismos ajustes, en varios activos a la vez y con el capital a partes iguales. La receta pone `"mercado": "CESTA_D1"`. El código recibe cada activo por separado y no sabe cuál es, así que nada puede depender del activo ni medirse en pips o precios. Datos y costes son de cada activo, nunca de la cesta.
- Nadie en este equipo pone nada en real. Esa decisión es de la persona.
- Responde en español, corto y claro.
