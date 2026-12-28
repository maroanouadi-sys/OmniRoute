import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { classifyFailure, parseScenes, runAgent } from "../../scripts/ad-hoc/flow-scene-agent.mjs";

const SCRIPT = fileURLToPath(new URL("../../scripts/ad-hoc/flow-scene-agent.mjs", import.meta.url));

type Reply = { code: number; data?: Record<string, unknown> | null; stderr?: string };
type SceneState = { estado: string; archivo?: string; mediaId?: string | null };
type State = { project: string | null; scenes: Record<string, SceneState> };

const OPTIONS = {
  modelo: "veo-lite",
  duracion: 8,
  aspecto: "16:9",
  tope: 10,
  pausa: 0,
  ver: false,
};
const DOC = "## Escena 1: Uno\nTexto uno.\n## Escena 2: Dos\nTexto dos.\n";

function tempDir(t: { after: (fn: () => void) => void }): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "flow-scene-agent-"));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

/** Fake Flow: 10 credits per clip; `video` overrides the reply of each successive request. */
function harness(outDir: string, credits: number, video: Reply[] = [], state?: State) {
  const calls: string[][] = [];
  const waits: number[] = [];
  const flow = { credits, downloadable: new Set<string>() };
  const current: State = state ?? { project: null, scenes: {} };
  const run = (doc = DOC, options = OPTIONS) =>
    runAgent({
      scenes: parseScenes(doc).scenes,
      state: current,
      save: () => {},
      outDir,
      options,
      sleep: async (seconds: number) => void waits.push(seconds),
      log: () => {},
      gflow: async (args: string[]) => {
        calls.push(args);
        if (args[0] === "credits") return { code: 0, data: { credits: flow.credits } };
        if (args[0] === "project") return { code: 0, data: { project_id: "P1" } };
        if (args[0] === "data") {
          if (!flow.downloadable.has(args[2])) return { code: 7, data: null };
          fs.writeFileSync(path.join(outDir, `${args[2]}.mp4`), "clip");
          return { code: 0, data: {} };
        }
        const scripted = video.shift();
        if (scripted) return scripted;
        flow.credits -= 10;
        const file = args[args.indexOf("--out-file") + 1];
        fs.writeFileSync(file, "clip");
        return { code: 0, data: { succeeded: true, media_id: "M", local_path: file } };
      },
    });
  const videos = () => calls.filter((args) => args[0] === "video");
  return { run, videos, calls, waits, flow, state: current };
}

const states = (state: State) => Object.values(state.scenes).map((scene) => scene.estado);

test("parseScenes adds the shared style to every scene and reports unused text", () => {
  const { scenes, ignored } = parseScenes(
    [
      "# Mi corto",
      "## Estilo visual",
      "Cine realista",
      "## Personajes",
      "### Marta",
      "Pelo rojo.",
      "## **Escena 1 \\- Álvaro llega**",
      "Una frase partida",
      "en dos líneas.",
      "### Cámara",
      "- Travelling lento",
      "---",
      "## Notas",
      "Llamar al productor.",
      "## Escena 2",
      "Estilo: sin color.",
    ].join("\r\n")
  );
  const style = "Cine realista Marta. Pelo rojo.";
  assert.deepEqual(
    scenes.map((scene) => [scene.id, scene.prompt]),
    [
      ["1", `${style} Álvaro llega. Una frase partida en dos líneas. Cámara. Travelling lento`],
      ["2", `${style} Estilo: sin color.`],
    ]
  );
  assert.deepEqual(ignored, ["Mi corto.", "Notas.", "Llamar al productor."]);
});

test("parseScenes reads plain text and does not split on prose that mentions a scene", () => {
  const { scenes } = parseScenes(
    "Escena 1: Un faro.\nEscena 2 empieza aquí\n\nESCENA 2 (noche)\nMar."
  );
  assert.deepEqual(
    scenes.map((scene) => [scene.id, scene.prompt]),
    [
      ["1", "Un faro. Escena 2 empieza aquí"],
      ["2", "(noche) Mar."],
    ]
  );
});

test("inserting a scene keeps the identity of the others, editing one changes it", () => {
  const before = parseScenes(DOC).scenes;
  const inserted = parseScenes("## Escena 1: Nueva\nX.\n" + DOC).scenes;
  assert.deepEqual(
    inserted.slice(1).map((scene) => scene.key),
    before.map((scene) => scene.key)
  );
  const twins = parseScenes("## Escena 1\nIgual\n## Escena 2\nIgual").scenes;
  assert.notEqual(twins[0].key, twins[1].key);
});

test("generates in order, in one project, with the credit cap, and skips finished scenes", async (t) => {
  const flow = harness(tempDir(t), 100);
  assert.equal(await flow.run(), "completo");
  assert.deepEqual(
    flow.videos().map((args) => args.at(-1)),
    ["Uno. Texto uno.", "Dos. Texto dos."]
  );
  for (const args of flow.videos()) {
    assert.equal(args[args.indexOf("--max-credits") + 1], "10");
    assert.equal(args[args.indexOf("--project") + 1], "P1");
    assert.equal(args.at(-2), "--");
  }
  assert.equal(await flow.run(), "completo");
  assert.equal(flow.videos().length, 2);
  assert.equal(flow.calls.filter((args) => args[0] === "project").length, 1);
});

test("stops when credits run out and continues later with the next scene", async (t) => {
  const flow = harness(tempDir(t), 10);
  assert.equal(await flow.run(), "sin-creditos");
  assert.equal(flow.videos().length, 1);
  flow.flow.credits = 50;
  assert.equal(await flow.run(), "completo");
  assert.equal(flow.videos().at(-1)?.at(-1), "Dos. Texto dos.");
});

test("a balance too small for the model stops as out of credits and leaves the scene pending", async (t) => {
  const short = { code: 37, data: { error: { charged: "no", retryable: false } } };
  const flow = harness(tempDir(t), 5, [short]);
  assert.equal(await flow.run(), "sin-creditos");
  assert.deepEqual(states(flow.state), []);
});

test("a possibly charged failure is never sent again and stops the run", async (t) => {
  const lost = {
    code: 9,
    data: { error: { charged: "maybe", retryable: false, operation_id: "M9" } },
  };
  const flow = harness(tempDir(t), 100, [lost]);
  assert.equal(await flow.run(), "revisar");
  assert.equal(flow.videos().length, 1);
  assert.deepEqual(states(flow.state), ["revisar"]);

  // The clip shows up later: it is fetched for free and only scene 2 is generated.
  flow.flow.downloadable.add("M9");
  assert.equal(await flow.run(), "completo");
  assert.equal(flow.videos().length, 2);
  assert.deepEqual(states(flow.state), ["hecha", "hecha"]);
});

test("a scene left mid-request by a crash is not generated again", async (t) => {
  const key = parseScenes(DOC).scenes[0].key;
  const flow = harness(tempDir(t), 100, [], {
    project: "P1",
    scenes: { [key]: { estado: "enviando" } },
  });
  assert.equal(await flow.run(), "revisar");
  assert.deepEqual(
    flow.videos().map((args) => args.at(-1)),
    ["Dos. Texto dos."]
  );
  assert.equal(flow.state.scenes[key].estado, "revisar");
});

test("retries only uncharged failures, waits as told, and gives up after three attempts", async (t) => {
  const busy = {
    code: 4,
    data: { error: { charged: "no", retryable: true, retry_after: 300 } },
  };
  const recovered = harness(tempDir(t), 100, [busy]);
  assert.equal(await recovered.run(), "completo");
  assert.deepEqual(recovered.waits, [300]);

  const stuck = harness(tempDir(t), 100, [busy, busy, busy, busy]);
  assert.equal(await stuck.run(), "error");
  assert.equal(stuck.videos().length, 3);
  assert.deepEqual(states(stuck.state), []);
});

test("a security refusal stops the run at once", async (t) => {
  const refused = {
    code: 10,
    data: { error: { charged: "no", retryable: false, next_action: "wait" } },
  };
  const flow = harness(tempDir(t), 100, [refused]);
  assert.equal(await flow.run(), "error");
  assert.equal(flow.videos().length, 1);
});

test("a rejected prompt is skipped, the rest continue, and editing the text retries it", async (t) => {
  const rejected = { code: 5, data: { error: { charged: "maybe", retryable: false } } };
  const flow = harness(tempDir(t), 100, [rejected]);
  assert.equal(await flow.run(), "revisar");
  assert.deepEqual(states(flow.state), ["rechazada", "hecha"]);
  assert.equal(await flow.run(DOC.replace("Texto uno", "Texto suave")), "completo");
  assert.equal(flow.videos().length, 3);
});

test("repeating a scene keeps the earlier clip", async (t) => {
  const flow = harness(tempDir(t), 100);
  await flow.run();
  const key = parseScenes(DOC).scenes[0].key;
  const first = flow.state.scenes[key].archivo;
  delete flow.state.scenes[key];
  await flow.run();
  assert.notEqual(flow.state.scenes[key].archivo, first);
  assert.ok(first && fs.existsSync(first));
});

test("an unreadable failure counts as possibly charged, a usage error does not", () => {
  assert.equal(classifyFailure({ code: 1, data: null, stderr: "boom" }).kind, "review");
  assert.equal(classifyFailure({ code: 2, data: null, stderr: "No such option" }).kind, "stop");
});

test("--plan lists the scenes without calling gflow or writing anything", (t) => {
  const dir = tempDir(t);
  const doc = path.join(dir, "guion.md");
  fs.writeFileSync(doc, DOC);
  const result = spawnSync(process.execPath, [SCRIPT, doc, "--plan"], {
    encoding: "utf8",
    env: { ...process.env, PATH: "" },
  });
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /Escena 2: Dos\. Texto dos\./);
  assert.deepEqual(fs.readdirSync(dir), ["guion.md"]);
});

test(
  "the command drives a gflow executable end to end",
  { skip: process.platform === "win32" },
  (t) => {
    const dir = tempDir(t);
    const doc = path.join(dir, "guion.md");
    fs.writeFileSync(doc, DOC);
    const wallet = path.join(dir, "wallet");
    fs.writeFileSync(wallet, "10");
    fs.writeFileSync(
      path.join(dir, "gflow"),
      `#!${process.execPath}
const fs = require("node:fs");
const args = process.argv.slice(2);
const credits = Number(fs.readFileSync(${JSON.stringify(wallet)}, "utf8"));
if (args[0] === "credits") console.log(JSON.stringify({ credits }));
else if (args[0] === "project") console.log(JSON.stringify({ project_id: "P1" }));
else {
  const file = args[args.indexOf("--out-file") + 1];
  fs.writeFileSync(file, args.at(-1));
  fs.writeFileSync(${JSON.stringify(wallet)}, String(credits - 10));
  console.log(JSON.stringify({ succeeded: true, media_id: "M", local_path: file }));
}
`,
      { mode: 0o755 }
    );
    const run = () =>
      spawnSync(process.execPath, [SCRIPT, doc, "--si", "--pausa", "0"], {
        encoding: "utf8",
        env: { ...process.env, PATH: dir },
      });

    const first = run();
    assert.equal(first.status, 3, first.stdout + first.stderr);
    assert.match(first.stdout, /1 de 2 escenas hechas/);
    fs.writeFileSync(wallet, "10");
    const second = run();
    assert.equal(second.status, 0, second.stdout + second.stderr);

    const clips = fs.readdirSync(path.join(dir, "guion-videos")).filter((f) => f.endsWith(".mp4"));
    assert.deepEqual(
      clips.sort().map((f) => fs.readFileSync(path.join(dir, "guion-videos", f), "utf8")),
      ["Uno. Texto uno.", "Dos. Texto dos."]
    );
  }
);
