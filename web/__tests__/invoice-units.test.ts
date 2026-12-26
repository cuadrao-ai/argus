import { beforeAll, expect, test } from "bun:test";
import lines from "@cuadrao/shared/invoice-lines.json";
import i18next, { type TFunction } from "i18next";
import spanish from "@/public/locales/es-419/common.json";
import english from "@/public/locales/en/common.json";
import { printedUnit, quantityText, unitName } from "@/components/business-app/invoicing/invoice-units";

let es: TFunction, en: TFunction;
beforeAll(async () => {
  const words = i18next.createInstance();
  await words.init({ lng: "es-419", resources: { "es-419": { translation: spanish }, en: { translation: english } }, interpolation: { escapeValue: false } });
  es = words.getFixedT("es-419"); en = words.getFixedT("en");
});

// The table of units of the contract, in its order: the name in the list, then the quantities 1 and 4 on the paper.
const UNITS: [code: number, spanish: string[], english: string[]][] = [
  [43, ["Unidad", "1 unidad", "4 unidades"], ["Unit", "1 unit", "4 units"]],
  [13, ["Docena", "1 docena", "4 docenas"], ["Dozen", "1 dozen", "4 dozen"]],
  [6, ["Caja", "1 caja", "4 cajas"], ["Box", "1 box", "4 boxes"]],
  [31, ["Paquete", "1 paquete", "4 paquetes"], ["Package", "1 package", "4 packages"]],
  [32, ["Par", "1 par", "4 pares"], ["Pair", "1 pair", "4 pairs"]],
  [34, ["Pieza", "1 pieza", "4 piezas"], ["Piece", "1 piece", "4 pieces"]],
  [23, ["Libra", "1 libra", "4 libras"], ["Pound", "1 pound", "4 pounds"]],
  [21, ["Kilogramo", "1 kilogramo", "4 kilogramos"], ["Kilogram", "1 kilogram", "4 kilograms"]],
  [24, ["Litro", "1 litro", "4 litros"], ["Liter", "1 liter", "4 liters"]],
  [15, ["Galón", "1 galón", "4 galones"], ["Gallon", "1 gallon", "4 gallons"]],
  [26, ["Metro", "1 metro", "4 metros"], ["Meter", "1 meter", "4 meters"]],
  [41, ["Yarda", "1 yarda", "4 yardas"], ["Yard", "1 yard", "4 yards"]],
];
test("the table has every unit that a line can have, in the order of the list", () => {
  expect(UNITS.map(([code]) => code)).toEqual(lines.units.codes);
});
test.each(UNITS)("unit %i has its name for the list and its word after a quantity, in both languages", (code, inSpanish, inEnglish) => {
  const words = (t: TFunction) => [unitName(t, code), quantityText(t, "1", code), quantityText(t, "4", code)];
  expect([words(es), words(en)]).toEqual([inSpanish, inEnglish]);
});

test("only exactly one is singular, and thousands have their comma", () => {
  expect(["1.00", "0.5", "1.5", "1,5", "1000"].map(quantity => quantityText(es, quantity, 23))).toEqual(["1.00 libra", "0.5 libras", "1.5 libras", "1.5 libras", "1,000 libras"]);
});
test("a line without a unit shows only the number, and one without a quantity shows no unit", () => {
  expect([quantityText(es, "4", null), quantityText(es, "1000", null), quantityText(es, "", 43), quantityText(es, "x", null)]).toEqual(["4", "1,000", "-", "-"]);
});
test("a product prints its unit, or the first of the list when it has none yet, and nothing else prints one", () => {
  expect(printedUnit({ classification: "goods", unit: 24 })).toBe(24);
  expect(printedUnit({ classification: "goods" })).toBe(lines.units.default);
  expect([printedUnit({ classification: "services", unit: 24 }), printedUnit({ classification: null, unit: 24 }), printedUnit({ unit: 24 })]).toEqual([null, null, null]);
});
