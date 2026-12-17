import { expect, test } from "bun:test";
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";

const WEB = path.resolve(import.meta.dir, "..");
const SOURCE = /\.(ts|tsx)$/;
// Split so a grep of the tree for the old names finds nothing, this file included.
const OLD_DAY = new RegExp(["today" + "Iso", "iso" + "Day", "local" + "Day", "toDate" + "String"].join("|"));

test("the Business's day has one owner in the web", () => {
  const found = ["app", "components", "lib"].flatMap((root) =>
    (readdirSync(path.join(WEB, root), { recursive: true }) as string[])
      .filter((file) => SOURCE.test(file))
      .map((file) => path.join(root, file))
      .filter((file) => OLD_DAY.test(readFileSync(path.join(WEB, file), "utf8"))));
  expect(found).toEqual([]);
});
