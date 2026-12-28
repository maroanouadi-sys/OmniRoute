"""Ejemplo de formato, no una recomendación: cruce de dos medias.

decidir() se llama al cierre de cada vela y devuelve la posición deseada, de -1 (todo en
corto) a 1 (todo en largo). La orden se ejecuta en la apertura de la vela siguiente.

h  historia hasta ahora: h.tiempo, h.apertura, h.maximo, h.minimo, h.cierre, h.volumen (listas)
p  parámetros de la receta. Ningún número de la estrategia se escribe en el código
m  diccionario vacío al empezar, para recordar cosas de una vela a otra
"""


def media(valores, n):
    return sum(valores[-n:]) / n


def decidir(h, p, m):
    if len(h.cierre) < p["lenta"]:
        return 0
    return 1 if media(h.cierre, p["rapida"]) > media(h.cierre, p["lenta"]) else 0
