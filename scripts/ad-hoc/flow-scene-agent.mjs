#!/usr/bin/env node
// Scene-by-scene Google Flow video agent.
//
// Reads a script document, asks Google Flow for one video per scene, in order, and stops when
// the account runs out of Flow credits. Progress is saved after every step, so running the same
// command again continues where it stopped.
//
// It runs on the machine where the user signed in to Google: Flow has no public API and only
// accepts a real browser session (see open-sse/handlers/videoGeneration/googleFlowHandler.ts,
// #10285). That session is driven by the third-party `gflow` command (PyPI: gflow-cli), which
// is not a dependency of this repository. Run with --ayuda for setup and usage.
//
// Spending rule: a scene is only sent again when gflow states that the failed attempt was not
// charged. Anything else is parked as "revisar" and left for a person.

import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { createInterface } from "node:readline/promises";
import { pathToFileURL } from "node:url";
import { parseArgs } from "node:util";

const HELP = `Agente de Google Flow: un vídeo por escena mientras queden créditos.

Preparación (una sola vez, en tu ordenador):
  uv tool install gflow-cli
  uv tool run --from gflow-cli playwright install chromium
  gflow auth login --browser chrome
  gflow credits user

Uso:
  node flow-scene-agent.mjs guion.md --plan     enseña las escenas, no gasta nada
  node flow-scene-agent.mjs guion.md            genera (pide confirmación una vez)

Opciones:
  --plan            solo muestra el plan
  --si              no pide confirmación
  --salida DIR      carpeta de los vídeos (por defecto: <documento>-videos)
  --modelo M        veo-lite (por defecto) u omni-1.2
  --duracion S      segundos por escena (por defecto 8)
  --aspecto A       16:9 (por defecto) o 9:16
  --tope N          máximo de créditos por escena (por defecto 10; 0 = sin tope)
  --pausa S         segundos entre escenas (por defecto 120)
  --repetir 3,5     vuelve a generar esas escenas (gasta créditos otra vez)
  --ver             muestra la ventana de Chrome mientras trabaja

Formato del documento (.md o .txt; en Google Docs: Archivo > Descargar > Markdown):

  ## Estilo
  Cine realista, luz cálida. Marta: 30 años, pelo corto rojo, abrigo verde.

  ## Escena 1: El faro
  Plano aéreo de un faro al amanecer. Marta sube la escalera exterior.

  ## Escena 2: La carta
  Primer plano de Marta leyendo una carta, el viento mueve el papel.

El bloque "Estilo" (opcional) se añade a todas las escenas para que se parezcan entre sí.
`;

const DONE = "hecha";
const SENT = "enviando";
const REVIEW = "revisar";
const REJECTED = "rechazada";

const HEADING = /^\s{0,3}(#{1,6})\s+(.*)$/;
const SCENE_ID = "(?:escena|scene)\\s+(\\d+[a-z]?)";
const SCENE_IN_HEADING = new RegExp(`^${SCENE_ID}(?![\\p{L}\\d])[\\s:.\\-–—]*(.*)$`, "iu");
// Outside a heading, "Escena 2 empieza..." is prose; only "Escena 2", "Escena 2: ..." count.
const SCENE_IN_TEXT = new RegExp(`^${SCENE_ID}(?:\\s*[:.\\-–—]\\s*(.*)|\\s*(\\(.*)|\\s*)$`, "i");
const STYLE_IN_HEADING = /^(?:estilo|style|personajes|characters)\b[^:]*(?::\s*(.*))?$/i;
const STYLE_IN_TEXT = /^(?:estilo|style|personajes|characters)\s*(?::\s*(.*))?$/i;
const RULE = /^\s*([-*_=])(?:\s*\1){2,}\s*$/;

const oneLine = (text) => text.replace(/\s+/g, " ").trim();
const sentence = (text) => (!text || /[.!?:;,…]$/.test(text) ? text : `${text}.`);
const stripMarks = (line) =>
  line
    .replace(/\*\*|__/g, "")
    .replace(/^\s*(?:[-*+]|#{1,6})\s+/, "")
    .trim();

/**
 * Split a script into scenes. `ignored` lists text that belongs to no scene, so the plan can
 * show it instead of dropping it silently.
 */
export function parseScenes(markdown) {
  const text = markdown
    .replace(/^\uFEFF/, "")
    .replace(/\r\n?/g, "\n")
    .replace(/\\([\\`*_{}[\]()#+\-.!>~|])/g, "$1");

  const scenes = [];
  const style = [];
  const ignored = [];
  let sink = ignored;
  let level = 0; // heading level that opened the current block; 0 when plain text did

  for (const raw of text.split("\n")) {
    const heading = raw.match(HEADING);
    const line = RULE.test(raw) ? "" : stripMarks(raw);
    if (!line) continue;

    const scene = line.match(heading ? SCENE_IN_HEADING : SCENE_IN_TEXT);
    // Once the scenes start, "Estilo: ..." is part of the scene it appears in.
    const styleStart =
      !scene && scenes.length === 0 && line.match(heading ? STYLE_IN_HEADING : STYLE_IN_TEXT);
    if (scene) {
      const title = scene[2] || scene[3] || "";
      sink = [heading ? sentence(title) : title];
      scenes.push({ id: scene[1].toLowerCase(), parts: sink });
      level = heading ? heading[1].length : 0;
    } else if (styleStart) {
      sink = style;
      if (styleStart[1]) style.push(sentence(styleStart[1]));
      level = heading ? heading[1].length : 0;
    } else {
      // A heading at the block's level or above opens another section; deeper ones belong to it.
      if (heading && (level === 0 || heading[1].length <= level)) {
        sink = ignored;
        level = 0;
      }
      sink.push(heading ? sentence(line) : line);
    }
  }

  const shared = sentence(oneLine(style.join(" ")));
  const seen = new Map();
  const result = scenes.map(({ id, parts }) => {
    const own = oneLine(parts.join(" "));
    const prompt = oneLine(`${shared} ${own}`);
    // Keyed by content: inserting a scene does not redo the others, editing one does.
    const hash = createHash("sha256").update(prompt).digest("hex").slice(0, 8);
    const repeat = (seen.get(hash) ?? 0) + 1;
    seen.set(hash, repeat);
    return { id, own, prompt, key: repeat === 1 ? hash : `${hash}-${repeat}` };
  });

  return { scenes: result, style: shared, ignored };
}

export function readCredits(data) {
  const value = data?.credits ?? data?.profiles?.[0]?.credits;
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

const errorOf = (reply) => reply.data?.error ?? reply.data ?? {};

/** Decide what a failed attempt means. Unknown charges count as charged. */
export function classifyFailure(reply) {
  const error = errorOf(reply);
  // Exit 2 is a usage error, raised before gflow contacts Flow.
  const charged = error.charged ?? (reply.code === 2 ? "no" : "maybe");
  const detail = oneLine(
    [error.title, error.detail, error.error_message, error.remediation]
      .filter(Boolean)
      .join(" — ") ||
      reply.stderr ||
      `gflow terminó con código ${reply.code}`
  );
  const mediaId = error.operation_id ?? error.completed_media_ids?.at(-1) ?? error.media_id ?? null;
  const base = { charged, detail, mediaId };

  if (reply.code === 5 || reply.code === 41) return { ...base, kind: "rejected" };
  if (charged !== "no") return { ...base, kind: "review" };
  if (reply.code === 37 || reply.code === 47) return { ...base, kind: "no-credits" };
  if (error.retryable === true) {
    return { ...base, kind: "retry", waitSeconds: Math.max(60, Number(error.retry_after) || 0) };
  }
  return { ...base, kind: "stop" };
}

const hasBytes = (file) =>
  Boolean(file) && fs.existsSync(file) && fs.statSync(file).isFile() && fs.statSync(file).size > 0;

/**
 * Generate every pending scene in order. Returns why it stopped: "completo", "sin-creditos",
 * "revisar" or "error".
 */
export async function runAgent({ scenes, state, save, outDir, options, gflow, sleep, log }) {
  const update = (scene, patch) => {
    state.scenes[scene.key] = { ...state.scenes[scene.key], escena: scene.id, ...patch };
    save(state);
  };

  // Free: the clip was already paid for, this only fetches it.
  const recover = async (scene, mediaId) => {
    if (!mediaId) return false;
    const reply = await gflow(["data", "download", mediaId, "--out", outDir, "--json"]);
    const candidates = [
      reply.data?.path,
      reply.data?.local_path,
      path.join(outDir, `${mediaId}.mp4`),
    ];
    const file = reply.code === 0 ? candidates.find(hasBytes) : undefined;
    if (!file) return false;
    update(scene, { estado: DONE, archivo: file, mediaId, detalle: undefined });
    log(`  Recuperado sin gastar créditos: ${file}`);
    return true;
  };

  const credits = async () => {
    const reply = await gflow(["credits", "user", "--refresh", "--json"]);
    const value = reply.code === 0 ? readCredits(reply.data) : null;
    if (value === null) log(`No puedo leer los créditos: ${classifyFailure(reply).detail}`);
    return value;
  };

  let sentBefore = false;
  let pendingReview = false;

  for (const scene of scenes) {
    const saved = state.scenes[scene.key];
    if (saved?.estado === DONE) continue;
    if (saved?.estado === REJECTED) {
      log(
        `Escena ${scene.id}: Flow rechazó este texto. Cámbialo en el documento para reintentarla.`
      );
      pendingReview = true;
      continue;
    }
    // "enviando" here means an earlier run died mid-request, so it may have been charged.
    if (saved?.estado === REVIEW || saved?.estado === SENT) {
      if (await recover(scene, saved.mediaId)) continue;
      update(scene, { estado: REVIEW });
      log(
        `Escena ${scene.id}: quizá ya se cobró. Míralo en Flow; si no está, usa --repetir ${scene.id}.`
      );
      pendingReview = true;
      continue;
    }

    if (sentBefore && options.pausa > 0) {
      log(`Pausa de ${options.pausa} s...`);
      await sleep(options.pausa);
    }

    const balance = await credits();
    if (balance === null) return "error";
    if (balance <= 0) {
      log("No quedan créditos de Flow.");
      return "sin-creditos";
    }

    if (!state.project) {
      const name = `Escenas ${path.basename(outDir)}`.slice(0, 200);
      const reply = await gflow(["project", "create", "--name", name, "--json"]);
      if (reply.code !== 0 || !reply.data?.project_id) {
        log(`No puedo crear el proyecto en Flow: ${classifyFailure(reply).detail}`);
        return "error";
      }
      state.project = reply.data.project_id;
      save(state);
    }

    // Never reuse a name: --repetir must keep the earlier clip.
    const stem = path.join(outDir, `escena-${scene.id.padStart(2, "0")}-${scene.key}`);
    let file = `${stem}.mp4`;
    for (let take = 2; fs.existsSync(file); take++) file = `${stem}-v${take}.mp4`;
    const args = ["video", "t2v", "--json", "--project", state.project, "--out-file", file];
    args.push("--model", options.modelo, "--duration", String(options.duracion));
    args.push("--aspect", options.aspecto, "--count", "1");
    args.push(
      ...(options.tope > 0 ? ["--max-credits", String(options.tope)] : ["--no-max-credits"])
    );
    if (options.ver) args.push("--browser-visibility", "headed");
    // "--" keeps a prompt that starts with a dash from being read as an option.
    args.push("--", scene.prompt);

    for (let attempt = 1; ; attempt++) {
      log(`Escena ${scene.id}: pidiendo vídeo a Flow (créditos: ${balance})...`);
      update(scene, { estado: SENT, detalle: undefined });
      const reply = await gflow(args);
      sentBefore = true;

      if (reply.code === 0 && reply.data?.succeeded !== false) {
        const made = [file, reply.data?.local_path].find(hasBytes);
        const mediaId = reply.data?.media_id ?? null;
        if (made) {
          update(scene, { estado: DONE, archivo: made, mediaId });
          log(`  Listo: ${made}`);
          break;
        }
        if (await recover(scene, mediaId)) break;
        update(scene, { estado: REVIEW, mediaId, detalle: "Flow terminó, pero falta el archivo" });
        log("  Flow dice que terminó, pero no encuentro el archivo. Paro aquí.");
        return "revisar";
      }

      const failure = classifyFailure(reply);
      if (failure.kind === "rejected") {
        update(scene, { estado: REJECTED, detalle: failure.detail });
        log(`  Flow rechazó el contenido: ${failure.detail}`);
        pendingReview = true;
        break;
      }
      if (failure.kind === "review") {
        if (await recover(scene, failure.mediaId)) break;
        update(scene, { estado: REVIEW, mediaId: failure.mediaId, detalle: failure.detail });
        log(`  Falló y puede haberse cobrado, así que no la repito: ${failure.detail}`);
        return "revisar";
      }

      // Not charged from here on: the scene goes back to pending.
      delete state.scenes[scene.key];
      save(state);
      if (failure.kind === "no-credits") {
        log(`  Sin créditos suficientes: ${failure.detail}`);
        return "sin-creditos";
      }
      if (failure.kind === "retry" && attempt < 3) {
        log(`  Falló sin cobrar. Reintento en ${failure.waitSeconds} s: ${failure.detail}`);
        await sleep(failure.waitSeconds);
        continue;
      }
      log(`  Falló sin cobrar: ${failure.detail}`);
      if (reply.code === 45) log("  Sube el límite con --tope N, o quítalo con --tope 0.");
      return "error";
    }
  }
  return pendingReview ? "revisar" : "completo";
}

/** Run gflow without a shell; stdout is its single JSON object, stderr its log. */
export function callGflow(args) {
  return new Promise((resolve, reject) => {
    const child = spawn("gflow", args, { stdio: ["ignore", "pipe", "pipe"] });
    let stdout = "";
    let stderr = "";
    child.stdout.setEncoding("utf8").on("data", (chunk) => (stdout += chunk));
    child.stderr.setEncoding("utf8").on("data", (chunk) => (stderr += chunk));
    child.on("error", reject);
    child.on("close", (code) => {
      let data = null;
      try {
        data = JSON.parse(stdout);
      } catch {
        // Not JSON (for example a usage error); classifyFailure falls back to code and stderr.
      }
      resolve({ code: code ?? 130, data, stderr: stderr.trim().slice(-600) });
    });
  });
}

function loadState(file) {
  if (!fs.existsSync(file)) return { project: null, scenes: {} };
  return JSON.parse(fs.readFileSync(file, "utf8"));
}

function saveState(file, state) {
  fs.writeFileSync(`${file}.tmp`, `${JSON.stringify(state, null, 2)}\n`);
  fs.renameSync(`${file}.tmp`, file);
}

function wholeNumber(value, name, min) {
  const number = Number(value);
  if (!Number.isInteger(number) || number < min) {
    throw new Error(`--${name} tiene que ser un número entero desde ${min}`);
  }
  return number;
}

async function main() {
  const { values, positionals } = parseArgs({
    allowPositionals: true,
    options: {
      ayuda: { type: "boolean", short: "h" },
      plan: { type: "boolean" },
      si: { type: "boolean" },
      ver: { type: "boolean" },
      salida: { type: "string" },
      modelo: { type: "string", default: "veo-lite" },
      duracion: { type: "string", default: "8" },
      aspecto: { type: "string", default: "16:9" },
      tope: { type: "string", default: "10" },
      pausa: { type: "string", default: "120" },
      repetir: { type: "string" },
    },
  });
  if (values.ayuda || positionals.length !== 1) {
    console.log(HELP);
    return values.ayuda ? 0 : 2;
  }

  const doc = path.resolve(positionals[0]);
  if (!/\.(md|markdown|txt)$/i.test(doc)) {
    throw new Error("El documento tiene que ser .md o .txt (Google Docs: Archivo > Descargar)");
  }
  const options = {
    modelo: values.modelo,
    aspecto: values.aspecto,
    ver: Boolean(values.ver),
    duracion: wholeNumber(values.duracion, "duracion", 1),
    tope: wholeNumber(values.tope, "tope", 0),
    pausa: wholeNumber(values.pausa, "pausa", 0),
  };

  const { scenes, style, ignored } = parseScenes(fs.readFileSync(doc, "utf8"));
  if (scenes.length === 0) {
    throw new Error('No encuentro escenas. Cada una empieza con una línea como "## Escena 1: ..."');
  }
  const empty = scenes.filter((scene) => !scene.own);
  if (empty.length > 0) {
    throw new Error(`Escenas sin texto: ${empty.map((scene) => scene.id).join(", ")}`);
  }

  const outDir = path.resolve(values.salida ?? doc.replace(/\.[^.]+$/, "-videos"));
  const stateFile = path.join(outDir, "estado.json");
  const state = loadState(stateFile);

  const redo = (values.repetir ?? "").split(",").map((id) => id.trim().toLowerCase());
  for (const id of redo.filter(Boolean)) {
    const matches = scenes.filter((scene) => scene.id === id);
    if (matches.length === 0) throw new Error(`--repetir: no existe la escena ${id}`);
    for (const scene of matches) delete state.scenes[scene.key];
  }

  const pending = scenes.filter((scene) => !state.scenes[scene.key]);
  console.log(style ? `Estilo común: ${style}\n` : "Sin bloque de estilo común.\n");
  for (const scene of scenes) {
    console.log(
      `[${state.scenes[scene.key]?.estado ?? "pendiente"}] Escena ${scene.id}: ${scene.own}`
    );
  }
  if (ignored.length > 0)
    console.log(`\nTexto fuera de las escenas (no se usa): ${ignored.join(" / ")}`);
  const cap = options.tope > 0 ? `${options.tope} créditos como máximo cada una` : "SIN tope";
  console.log(
    `\nPendientes: ${pending.length} de ${scenes.length}. ${options.modelo}, ${options.duracion} s, ` +
      `${options.aspecto}, ${cap}.\nCarpeta: ${outDir}`
  );
  if (values.plan) return 0;

  if (!values.si && pending.length > 0) {
    if (!process.stdin.isTTY) throw new Error("Sin terminal para confirmar: añade --si");
    const prompt = createInterface({ input: process.stdin, output: process.stdout });
    const answer = await prompt.question("\n¿Gastar créditos de Flow en estas escenas? (si/no) ");
    prompt.close();
    if (!/^s[ií]?$/i.test(answer.trim())) return 0;
  }

  fs.mkdirSync(outDir, { recursive: true });
  saveState(stateFile, state);
  const reason = await runAgent({
    scenes,
    state,
    outDir,
    options,
    save: (next) => saveState(stateFile, next),
    gflow: callGflow,
    sleep: (seconds) => new Promise((resolve) => setTimeout(resolve, seconds * 1000)),
    log: (line) => console.log(line),
  });

  const done = scenes.filter((scene) => state.scenes[scene.key]?.estado === DONE).length;
  const endings = {
    completo: "Todas las escenas están hechas.",
    "sin-creditos": "Paro por créditos. Repite el mismo comando cuando se renueven.",
    revisar: "Hay escenas que necesitan que las mires (arriba está el motivo).",
    error: "Paro por un error (arriba está el motivo). No se repite nada ya cobrado.",
  };
  console.log(`\n${done} de ${scenes.length} escenas hechas. ${endings[reason]}`);
  return { completo: 0, "sin-creditos": 3, revisar: 4, error: 1 }[reason];
}

if (process.argv[1] && import.meta.url === pathToFileURL(fs.realpathSync(process.argv[1])).href) {
  main().then(
    (code) => (process.exitCode = code),
    (error) => {
      console.error(
        error.code === "ENOENT" && error.syscall?.startsWith("spawn")
          ? "No encuentro el comando gflow. Instálalo siguiendo --ayuda."
          : `Error: ${error.message}`
      );
      process.exitCode = 1;
    }
  );
}
