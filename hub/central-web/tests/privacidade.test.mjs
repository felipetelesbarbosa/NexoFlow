import { test } from "node:test";
import assert from "node:assert/strict";
import { readFile, readdir } from "node:fs/promises";

test("atalhos do Hub não distribuem destinos privados do Cloudflare", async () => {
  for (const base of ["src", "tests/browser"]) {
    for (const name of await readdir(base, { recursive: true })) {
      if (!/\.(?:tsx?|m?js)$/.test(name)) continue;
      const source = await readFile(base + "/" + name, "utf8");
      for (const [url] of source.matchAll(/https:\/\/(?:one\.)?dash\.cloudflare\.com[^"'\s`<>]*/gi)) {
        assert.ok(["https://one.dash.cloudflare.com/", "https://dash.cloudflare.com/profile"].includes(url),
          "Atalho administrativo fora da lista pública permitida");
      }
    }
  }
});

test("o guia do DBeaver mantém os parâmetros de conexão fora do Git público", async () => {
  const doc = await readFile("../../docs/planejamento/etapa-3-5/C_POSTGRESQL_DBEAVER.md", "utf8");
  const privateData = /(?:\b\d{1,3}(?:\.\d{1,3}){3}\b|\S+@\S+|SHA256:[\w+/]+|postgres(?:ql)?:\/\/|\bssh\s+-|\/(?:srv|opt|root|etc|home)\/)/i;
  assert.ok(!privateData.test(doc), "O guia contém uma referência de conexão");
});
