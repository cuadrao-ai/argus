import { expect, test } from "bun:test";
import { createFixtureBusinessDataSource } from "@/components/business-app/fixture-data";

test("seeded ventas use a server-shaped group with its full total", async () => {
  const source = createFixtureBusinessDataSource();
  const found = await source.search("cliente");
  const sales = found.groups.find((group) => group.kind === "ventas");
  expect(sales?.total).toBe(7);
  expect(sales?.rows.length).toBe(5);
  expect(sales?.rows[0].kind).toBe("ventas");
});
