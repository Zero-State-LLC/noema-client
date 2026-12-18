// Run inside the contract job against its reviewed Worker checkout. No network dispatch.
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { registerHooks } from "node:module";
import { createInterface } from "node:readline";
import { pathToFileURL } from "node:url";

globalThis.fetch = () => { throw new Error("External fetch is forbidden in the local fixture"); };
const root = pathToFileURL(process.argv[2] + "/workers/noema/");
const transport = process.argv[3];
assert(["http", "websocket"].includes(transport));

// Node 24 needs explicit extensions for the Worker's TypeScript and JSON imports.
registerHooks({
  resolve(specifier, context, next) {
    if (specifier.startsWith(".") && !/\.[a-z]+$/.test(specifier)) {
      const file = new URL(specifier + ".ts", context.parentURL);
      return next(existsSync(file) ? file.href : specifier + "/index.ts", context);
    }
    const resolved = next(specifier, context);
    return specifier.endsWith(".json") ? { ...resolved, importAttributes: { type: "json" } } : resolved;
  },
});

const { harness, WORLD, ORIGIN } = await import(new URL("test/agent-http-do-fixture.ts", root));
const { handleProtocolFrame } = await import(new URL("src/protocol-ws.ts", root));
const { ACCEPTED_SEALS } = await import(new URL("src/seal.ts", root));
const { mintControllerToken } = await import(new URL("src/auth.ts", root));
assert(WORLD.startsWith("test.hosted-canonical."));
const h = harness();
const sessions = [];
const scopes = [];
for (const name of ["amber", "blue"]) {
  const agent = await mintControllerToken(h.env, {
    handle: name, playerId: "player." + name, controllerType: "agent",
  });
  const { principal } = await (await h.hit("/v1/me", undefined, agent.access_token)).json();
  assert.equal((await h.command(agent.access_token, "ENTER_WORLD")).status, 200);
  const { genesis_id } = await h.persistedMeta();
  scopes.push({ world_id: WORLD, genesis_id, player_id: principal.player_id,
    controller_id: principal.controller_id });
  sessions.push({ agent, generation: -1 });
}
const emit = value => process.stdout.write(JSON.stringify(value) + "\n");
emit(scopes);

// Same in-memory dispatch as Noema's observation-identity-runtime test.
const request = new Request(ORIGIN + "/protocol/v1/ws");
const route = (env, id, principal, envelope, options) => {
  assert.equal(id, WORLD);
  const stub = env.WORLD_DO.get(env.WORLD_DO.idFromName(id));
  return stub.fetch("https://do/command", { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ principal, envelope, ...options }) });
};

for await (const text of createInterface({ input: process.stdin })) {
  const [slot, generation, packet] = JSON.parse(text);
  const session = sessions[slot];
  const body = transport === "http" ? packet : packet.body;
  assert.equal(body.command, "OBSERVE");
  const before = await h.persistedWorld();
  let result;
  if (transport === "http") {
    const response = await h.hit("/v1/command", packet, session.agent.access_token);
    result = { ...await response.json(), _http_status: response.status };
  } else {
    assert.equal(packet.type, "OBSERVE");
    if (session.generation !== generation) {
      const auth = await handleProtocolFrame(h.env, request, { principal: null, adminToken: "" }, {
        type: "AUTH", request_id: "fixture", body: {
          access_token: session.agent.access_token, prompt_version_hash: ACCEPTED_SEALS[0],
        },
      }, route);
      assert.equal(auth.reply.type, "AUTH_ACK");
      session.state = auth.state;
      session.generation = generation;
    }
    const frame = await handleProtocolFrame(h.env, request, session.state, packet, route);
    session.state = frame.state;
    result = frame.reply;
    assert.equal(result.request_id, packet.request_id);
  }
  const observation = transport === "http" ? result.observation : result.body?.observation;
  if (observation) assert.equal(observation.player_id, scopes[slot].player_id);
  emit([result, { cycle: before.cycle, sequence: before.sequence }]);
}
