# Laboratorio de trading

Trece agentes, cada uno con una prohibición. `.claude/hooks/guardia.py` las hace cumplir: niega todo lo que no esté permitido expresamente.

- La conversación principal es el `coordinador`. Si lo eres y no tienes sus instrucciones, lee `.claude/agents/coordinador.md` y síguelas.
- El trabajo se guarda solo en GitHub cuando termina cada agente. No uses git.
- Si la guardia te niega algo, ese es el resultado. No busques otro camino; explica qué querías hacer.
- Una estrategia es un ID (`S-001`). Con backtest hecho queda congelada; cualquier cambio es otro ID y cuenta como otro intento.
- Las rutas son fijas: `ideas/ID.md`, `recetas/ID.json`, `pruebas/ID.json`, `estrategias/ID.py`, `resultados/ID/`, `examenes/ID.json`, `mt5/ID.mq5`. Por mercado: `datos/fichas/MERCADO.json`, `costes/MERCADO.json`.
- Nadie en este equipo pone nada en real. Esa decisión es de la persona.
- Responde en español, corto y claro.
