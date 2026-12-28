# Clasificador privado de correo

Lee tus correos sin abrir y los separa en **IMPORTANTE**, **NO IMPORTANTE** y **REVISAR TÚ**
(dudas o posibles estafas). La IA puede ser:

- **Ollama** (por defecto): funciona en tu ordenador y los correos no salen de él.
- **OmniRoute**: no instalas Ollama, pero los correos llegan al proveedor de IA que elijas.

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

## Usar OmniRoute en vez de Ollama

Con OmniRoute encendido, sáltate los pasos de Ollama y elige un modelo de tu panel:

```bash
python3 clasificar_correo.py --omniroute --modelo proveedor/modelo
```

Si OmniRoute está en otro equipo, añade `--url-omniroute https://tu-direccion`.

- Antes de empezar te dice a qué proveedor van los correos y pide que escribas SI.
- Envía remitente, asunto y hasta 600 caracteres, y enmascara direcciones, enlaces, IBAN y números
  largos. Nombres y demás texto sí se envían.
- Pide a OmniRoute que no guarde el contenido en registros, memoria ni caché. OmniRoute conserva
  datos técnicos: fecha, modelo, duración y tokens.
- **No puede borrar lo que guarde el proveedor.** Evita los gratuitos que usan los datos para
  entrenar y revisa sus condiciones.
- No admite combos ni `auto`, que podrían repartir los correos entre varias empresas.
- **Desactiva `OMNIROUTE_EMERGENCY_FALLBACK`** en los ajustes de OmniRoute: si tu proveedor se queda sin
  saldo, reenvía la petición a otro. El programa lo detecta y se detiene, pero ese correo ya habrá salido.
- Si el modelo elegido es de un servidor local conectado a OmniRoute, los correos no salen a internet.

## Apagar

Pulsa **S**. Se borran la pantalla y su historial y, si usas Ollama, este descarga el modelo de la memoria.
No queda ningún proceso de este programa en marcha.

## Qué protege y qué no

- Abre el buzón en solo lectura: no envía, borra ni marca correos como leídos. No abre adjuntos.
- No guarda correos, contraseñas ni resultados en disco, y rechaza los modelos en la nube de Ollama.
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
