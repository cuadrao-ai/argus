import { expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import path from "node:path";
import yaml from "js-yaml";
import type { z } from "zod";
import { amountsPreviewSchema } from "@/lib/business-api";
import { INHERITED_SOURCES } from "@/lib/business-dossier";
import { reportAnswerSchema } from "@/lib/business-reports-api";
// What the real routes answered for three accepted purchases: Servicios typed with Bienes the rest of the net, Bienes alone, and neither side. tests/test_registros_split_purchase_postgres.py records it and holds it to the routes.
import recorded from "@cuadrao/shared/registros-split-purchases.json";

type Contract = { $ref?: string; enum?: unknown[]; anyOf?: Contract[]; oneOf?: Contract[]; items?: Contract; properties?: Record<string, Contract>; additionalProperties?: Contract | boolean };
const contract = (yaml.load(readFileSync(path.join(import.meta.dir, "../../docs/api/openapi.yaml"), "utf8")) as { components: { schemas: Record<string, Contract> } }).components.schemas;
const named = (node: Contract): Contract => node.$ref ? named(contract[node.$ref.split("/").pop()!]) : node;

/** Each place the answer holds a value the contract lists, with every value the contract allows there. */
function* allowed(schema: Contract, value: unknown, at: (string | number)[] = []): Generator<{ at: (string | number)[]; value: unknown }> {
  const node = named(schema);
  for (const option of [...node.anyOf ?? [], ...node.oneOf ?? []]) yield* allowed(option, value, at);
  if (value === null || value === undefined) return;
  for (const option of node.enum ?? []) yield { at, value: option };
  if (Array.isArray(value)) { if (node.items) for (const [index, item] of value.entries()) yield* allowed(node.items, item, [...at, index]); return; }
  if (typeof value !== "object") return;
  for (const [key, item] of Object.entries(value)) {
    const child = node.properties?.[key] ?? (typeof node.additionalProperties === "object" ? node.additionalProperties : null);
    if (child) yield* allowed(child, item, [...at, key]);
  }
}

/** The contract's values the web parser refuses, as `place=value`. */
function refused(name: string, parser: z.ZodType, answer: unknown): string[] {
  const places = [...allowed(contract[name], answer)];
  expect(places.length).toBeGreaterThan(0);
  return places.filter(({ at, value }) => {
    const changed = structuredClone(answer) as Record<string | number, unknown>;
    const holder = at.slice(0, -1).reduce((node, key) => node[key] as Record<string | number, unknown>, changed);
    holder[at.at(-1)!] = value;
    return !parser.safeParse(changed).success;
  }).map(({ at, value }) => `${at.join(".")}=${value}`);
}

test("Registros reads the purchases accepted with both sides, one side and neither", () => {
  const answer = reportAnswerSchema.parse(recorded.query);
  const sides = answer.items.map((row) => [row.services_amount ?? null, row.goods_amount ?? null, row.inheritance?.goods_amount.field]);
  expect(sides).toContainEqual(["300.00", "700.00", "net_amount_remainder"]);
  expect(sides).toContainEqual([null, "1000.00", "net_amount"]);
  expect(sides).toContainEqual([null, null, "net_amount"]);
  expect(answer.items.map((row) => row.inheritance?.services_amount.field)).toContain("receipt_lines");
});

test("the dossier's amounts preview reads a typed side with the rest of the net", () => {
  expect(amountsPreviewSchema.parse(recorded.amounts_preview).inheritance.goods_amount).toMatchObject({ field: "net_amount_remainder", value: "700.00", inherited: true });
});

test("a linked field follows the sources the contract lists, and no other", () => {
  expect([...INHERITED_SOURCES]).toEqual(named(contract.InheritedValue).properties!.field.enum as string[]);
});

test("the Registros parser takes every value the contract allows a row, a card or a total", () => {
  expect(refused("ReportAnswer", reportAnswerSchema, recorded.query)).toEqual([]);
});

test("the amounts preview parser takes every value the contract allows", () => {
  expect(refused("AmountsPreview", amountsPreviewSchema, recorded.amounts_preview)).toEqual([]);
});
