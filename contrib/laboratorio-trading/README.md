# Laboratorio de trading: 13 agentes, 13 prohibiciones

Un equipo de agentes de Claude Code que busca estrategias de trading. Cada uno tiene prohibida una cosa, y cada prohibición cierra una forma de hacer trampa. Ninguno puede poner una estrategia en real: eso lo haces tú.

| Agente | No puede | Trampa que cierra |
| --- | --- | --- |
| `coordinador` | trabajar ni ver una cifra de resultados | llevar resultados de un agente a otro |
| `investigador` | conocer ningún resultado | inventar ideas que describen el pasado |
| `redactor-recetas` | ver el 30% final; solo tiene búsqueda web | escribir reglas a la medida del examen |
| `custodio-datos` | ver ideas ni estrategias | «limpiar» las velas que molestan |
| `analista-costes` | ver resultados | poner costes optimistas |
| `autor-pruebas` | ver el código | pruebas que aprueban lo que haya |
| `desarrollador` | ver resultados ni tocar pruebas | ajustar los números hasta que gane |
| `probador` | escribir un solo archivo | arreglar algo entre prueba y prueba |
| `estadistico` | lanzar backtests | probar hasta tener suerte |
| `abogado-diablo` | proponer mejoras | optimizar con la excusa de probar la resistencia |
| `gestor-riesgo` | cambiar código; es el único que abre el 30% final | retocar después de ver el examen |
| `revisor` | hacer otra cosa que leer | aprobar su propio arreglo |
| `metatrader` | tocar un terminal que no sea demo | que algo opere con dinero real sin ti |

## Cómo se cumplen

No dependen de que el agente obedezca. `.claude/hooks/guardia.py` revisa cada acción y niega todo lo que no esté permitido; si se avería, bloquea.

- **El 30% final está cifrado**, con la llave fuera de la carpeta (`~/.laboratorio-trading/llave`). Cada estrategia tiene un solo examen, y cada mercado cinco. El revisor lee las cifras del examen después, pero no los datos.
- **El código recibe las velas de una en una.** No puede mirar al futuro, abrir archivos ni usar la red.
- **Los parámetros vienen de la receta**, con un valor fijo. No existe ninguna orden para optimizar.
- **Con el primer resultado, la estrategia queda congelada.** Cualquier cambio es otro ID y cuenta como otro intento.
- **La firma del revisor caduca** si alguien cambia el archivo después.

## Empezar

Necesitas Claude Code y Python 3.11 o posterior. En Windows, también Git para Windows.

1. Copia esta carpeta fuera del repositorio y abre Claude Code dentro de ella. Se abre como `coordinador`.
2. Revisa `reglas.json`. Son los mínimos para aprobar, y ningún agente puede cambiarlos.
3. Exporta las velas desde MetaTrader 5 y guárdalas como `datos/crudos/EURUSD_H1.csv` (mercado y marco temporal). Al bloquearlas, el archivo original también se cifra; `python3 lab.py recuperar EURUSD_H1` lo devuelve.
4. Pide: «Prepara EURUSD_H1 y busca una primera estrategia».

Para la demo, en Windows, ejecuta `pip install MetaTrader5` y crea `mt5.json` con un terminal que solo uses para demo:

```json
{ "terminal": "C:\\MT5-Demo\\terminal64.exe", "cuenta_demo": 12345678 }
```

Si unos datos salen malos antes del primer backtest, borra `datos/*/EURUSD_H1.*` y vuelve a exportarlos.

## Tu clic

1. Mira todas las cifras en tu terminal: `python3 lab.py expediente S-001`. Ningún agente puede usar esa orden.
2. Pon el EA en un gráfico de la cuenta demo y dale tiempo.
3. Si te convence, copia tú el `.ex5` al terminal real y cambia `PermitirDineroReal` a `true`. Sin ese cambio, el EA no arranca en una cuenta real.

## Lo que no puede garantizar

- **El modelo ya conoce la historia.** Aunque nadie abra el 30% final, la IA se entrenó con textos de esos años. La única prueba limpia es la demo de hoy en adelante.
- **El filtro de cifras en los mensajes es aproximado.** Lee texto y puede escapársele una frase rara. El bloqueo de archivos y órdenes sí es exacto.
- **Al abogado del diablo se le puede escapar un consejo.** No puede escribir archivos ni ver qué variante fue mejor, pero nada le impide opinar en su informe.
- **El backtest es sencillo**: un mercado, decisiones al cierre de la vela y stops sin precisión dentro de ella.
- **La guardia solo actúa en sesiones abiertas en esta carpeta.** Otra sesión de Claude, o tú, podéis abrirlo todo.

## Comprobar que las prohibiciones aguantan

```bash
python3 -m unittest discover -s tests
```
