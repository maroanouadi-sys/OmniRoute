# Clasificador privado de correo

Lee tus correos sin abrir y los separa en **IMPORTANTE**, **NO IMPORTANTE** y **REVISAR TÚ**
(dudas o posibles estafas). La IA funciona en tu ordenador.

## Preparación (una sola vez)

1. Instala [Python](https://www.python.org/downloads/) 3.9 o posterior y [Ollama](https://ollama.com/download).
2. Descarga el modelo (varios GB):

   ```bash
   ollama pull gemma3:4b
   ```

3. Crea una **contraseña de aplicación**. En Gmail: activa la verificación en dos pasos y entra en
   <https://myaccount.google.com/apppasswords>. No uses tu contraseña normal.

## Encender

```bash
python3 clasificar_correo.py
```

En Windows usa `python` en lugar de `python3`. Pulsa **Intro** para volver a revisar.

Opciones: `--cantidad 50`, `--todos` (incluye los leídos), `--modelo`, `--servidor`.

## Apagar

Pulsa **S**. Se borran la pantalla y su historial, y Ollama descarga el modelo de la memoria.
No queda ningún proceso de este programa en marcha.

## Qué protege y qué no

- Abre el buzón en solo lectura: no envía, borra ni marca correos como leídos. No abre adjuntos.
- No guarda correos, contraseña ni resultados en disco, y rechaza los modelos en la nube de Ollama.
- Un correo malicioso puede, como mucho, quedar mal clasificado: la IA no puede ejecutar acciones.
- **La contraseña de aplicación da acceso completo a tu correo.** El programa solo lee, pero quien
  la robe podría hacer más. No la apuntes, y revócala en la misma página si dejas de usarlo.
- No protege de un virus en tu ordenador ni de alguien con acceso a él. Tampoco puede asegurar que
  el sistema operativo no copie memoria al disco (swap o hibernación): usa cifrado de disco.
- No actives `OLLAMA_DEBUG`: podría hacer que Ollama registre contenido.
- La IA se equivoca. Echa un vistazo también a NO IMPORTANTE.
- **No detecta todas las estafas**: en las pruebas marcó una como IMPORTANTE. Si un correo pide claves
  o pagos, entra en la web oficial por tu cuenta, no por sus enlaces.

Compatible con Gmail, Yahoo, iCloud y otros servidores IMAP con contraseña. Outlook y Hotmail
no, porque ya no aceptan ese tipo de acceso.

## Pruebas

Desde la raíz del repositorio:

```bash
python3 -m unittest discover -s tests/unit/correo-privado -p "*_test.py"
```
