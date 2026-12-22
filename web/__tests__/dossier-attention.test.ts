import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, test } from "bun:test";
import i18next from "i18next";
import spanish from "@/public/locales/es-419/common.json";
import english from "@/public/locales/en/common.json";
import { createDossierFixtures, dossierFixtureIds } from "@/components/business-app/dossier-fixtures";
import { dossierProblems, problemWords, rowProblems } from "@/components/business-app/dossier-attention";
import { LISTO_GAPS, REVIEW_FLAG_CODES, RNC_REGISTRY_STATUSES, type BusinessDossier, type ListoGap } from "@/lib/business-dossier";

/** The enum values the checked API document lists under one field of one schema, up to the first line that is not a value. */
function contractEnum(schema: string, field: string): string[] {
  const lines = readFileSync(join(import.meta.dir, "../../docs/api/openapi.yaml"), "utf8").split("\n");
  const values: string[] = [];
  for (const line of lines.slice(lines.indexOf(field, lines.indexOf(`    ${schema}:`)) + 1)) {
    const value = line.match(/^ +- ([a-z_]+)$/);
    if (value) values.push(value[1]);
    else if (values.length) break;
  }
  return values;
}

async function setup(locale = "es-419") {
  const i18n = i18next.createInstance();
  await i18n.init({ lng: locale, fallbackLng: false, resources: { "es-419": { translation: spanish }, en: { translation: english } }, interpolation: { escapeValue: false } });
  const fixtures = createDossierFixtures([{ id: "scoped-account", nickname: "Client cash", type: "cash", currency: "DOP" }]);
  const problems = (dossier: BusinessDossier) => dossierProblems(dossier, i18n.t.bind(i18n));
  return { fixtures, problems, t: i18n.t.bind(i18n) };
}

describe("why a record is not Listos", () => {
  test("every gap the web names is one the API's dossier may send", () => {
    const sent = contractEnum("BusinessDossier", "        listo_gaps:");
    assert.ok(sent.length, "the API document lists the dossier's gaps");
    assert.deepEqual(LISTO_GAPS.filter((gap) => !sent.includes(gap)), []);
  });

  test("the web's review flag codes are the API's", () => {
    const sent = contractEnum("ReviewFlag", "        code:");
    assert.ok(sent.length, "the API document lists the flag codes");
    assert.deepEqual([...REVIEW_FLAG_CODES].sort(), [...sent].sort());
  });

  for (const locale of ["es-419", "en"]) {
    test(`a number of another type than its document says only the NCF title, on its row too, in ${locale}`, async () => {
      const { fixtures, problems, t } = await setup(locale);
      const dossier = await fixtures.dossier(dossierFixtureIds.fiscal);
      for (const confirm of [true, false]) {
        const [problem, ...others] = problems({ ...dossier, listo_gaps: ["review_flag"], review_flags: [{ code: "ncf_type_differs", field: "ncf", confirm }], duplicate_candidates: [] });
        const title = t("business.dossier.review_flag.ncf_malformed.title");
        assert.equal(others.length, 0);
        assert.equal(problem.title, title);
        assert.equal(problem.row, "fiscal_number");
        assert.equal(problemWords(rowProblems([problem], "fiscal_number")), title, "the status slot says the title, with no text line");
      }
    });
  }

  test("an accepted record's holds mark their rows in the open record's words, and a plain flag marks none", async () => {
    const { fixtures, problems, t } = await setup();
    const dossier = await fixtures.dossier(dossierFixtureIds.fiscal);
    const registros = (code: string) => ({ field: { invalid_ncf: "ncf", date_in_future: "occurred_on", expense_type_missing: "category" }[code] ?? null, words: `business.transactions.layout.workflow.missing.${code}` });
    const accepted = (missing: string[], review_flags: BusinessDossier["review_flags"]) => problems({ ...dossier, review_state: "accepted", listo_gaps: [], missing, reasons: Object.fromEntries(missing.map((code) => [code, registros(code)])), review_flags, duplicate_candidates: [] });

    const held = accepted(["invalid_ncf", "date_in_future", "expense_type_missing"], [{ code: "ncf_type_differs", field: "ncf", confirm: true }, { code: "itbis_high", field: "itbis", confirm: false }]);
    assert.deepEqual(held.map((problem) => [problem.reason, problem.row]), [["invalid_ncf", "fiscal_number"], ["date_in_future", "occurred_on"], ["expense_type_missing", null]]);
    assert.equal(problemWords(rowProblems(held, "fiscal_number")), t("business.dossier.review_flag.ncf_malformed.title"), "the QR hold says the title alone");
    assert.equal(problemWords(rowProblems(held, "occurred_on")), t("business.transactions.layout.workflow.missing.date_in_future"), "a reason with no dossier words says its Registros words");
    assert.equal(rowProblems(held, "itbis").length, 0, "a plain flag accepted over marks nothing");

    const malformed = accepted(["invalid_ncf"], [{ code: "ncf_malformed", field: "ncf", confirm: true }]);
    assert.equal(problemWords(rowProblems(malformed, "fiscal_number")), t("business.dossier.review_flag.ncf_malformed.text"), "a malformed number says what an open record says");

    assert.deepEqual(accepted([], [{ code: "ncf_type_differs", field: "ncf", confirm: false }, { code: "ncf_malformed", field: "ncf", confirm: true }]), [], "flags alone name no problem: the server's reasons do");
  });

  test("the web's register statuses are the API's", () => {
    const statuses = contractEnum("RegistryStatus", "      enum:");
    assert.ok(statuses.length, "the API document lists the register statuses");
    assert.deepEqual([...statuses, "not_found"].sort(), [...RNC_REGISTRY_STATUSES].sort());
  });

  for (const locale of ["es-419", "en"]) {
    test(`every reason has its own title and text in ${locale}, and none is the old fallback`, async () => {
      const { fixtures, problems } = await setup(locale);
      const dossier = await fixtures.dossier(dossierFixtureIds.fiscal);
      const fallback = /necesita más revisión|needs further review/i;
      for (const reason of LISTO_GAPS) {
        const reasons = { [reason]: { field: null, words: "", party: { name: null, tax_id: "130000018" } } };
        const [problem] = problems({ ...dossier, listo_gaps: [reason], reasons, review_flags: [], duplicate_candidates: [] });
        assert.equal(problem.reason, reason);
        for (const words of [problem.title, problem.text, problem.where]) {
          assert.ok(words.trim(), `${reason} says something`);
          assert.ok(!words.includes("business."), `${reason} has a key in ${locale}: ${words}`);
          assert.doesNotMatch(words, fallback);
        }
      }
    });
  }

  test("the problems equal listo_gaps item for item, in the server's order", async () => {
    const { fixtures, problems } = await setup();
    const dossier = await fixtures.dossier(dossierFixtureIds.fiscal);
    const gaps: ListoGap[] = ["check_details", "duplicate", "missing_date", "check_details", "missing_rnc", "invalid_ncf", "review_flag", "unverified_sender"];
    assert.deepEqual(problems({ ...dossier, listo_gaps: gaps }).map((problem) => problem.reason), gaps);
    assert.deepEqual(problems({ ...dossier, listo_gaps: [] }), []);
    assert.deepEqual(problems({ ...dossier, listo_gaps: undefined, blockers: [{ code: "unknown_funding", field: "funding" }] }), [], "a blocker is not a reason: only the server's gaps are");
  });

  test("each problem points at the row that fixes it", async () => {
    const { fixtures, problems } = await setup();
    const dossier = await fixtures.dossier(dossierFixtureIds.fiscal);
    const reasons = {
      missing_rnc: { field: "rnc", words: "business.transactions.layout.workflow.missing.missing_rnc" },
      missing_ncf: { field: "ncf", words: "business.transactions.layout.workflow.missing.missing_ncf" },
      missing_amount: { field: "amount", words: "business.dossier.gap.missing_amount.title" },
    };
    const at = (reason: ListoGap, more: Partial<BusinessDossier> = {}) => problems({ ...dossier, reasons, review_flags: [], ...more, listo_gaps: [reason] })[0];
    assert.equal(at("missing_rnc", { reasons: { missing_rnc: { ...reasons.missing_rnc, field: "occurred_on" } } }).row, "occurred_on", "the payload names the row");
    assert.equal(at("missing_ncf").row, "fiscal_number");
    assert.equal(at("missing_rnc").row, "rnc");
    assert.equal(at("missing_rnc").where, "Comprobante · RNC");
    assert.equal(at("missing_ncf").title, "Falta el NCF");
    assert.equal(at("missing_ncf").text, "Escríbelo como aparece en el documento.");
    assert.equal(at("missing_amount").where, "Montos · Total");
    assert.equal(at("invalid_ncf").title, "Revisa el NCF");
    assert.equal(at("invalid_ncf").text, "El NCF no tiene el formato de la serie B o E.");
    assert.equal(at("invalid_rnc", { review_flags: [{ code: "rnc_check_digit", field: "rnc", confirm: true }] }).text, "El dígito verificador de este RNC no coincide. Puede tener un número mal escrito.");
    assert.equal(at("invalid_rnc").text, "El RNC debe tener 9 dígitos (empresa) u 11 (cédula). Revisa que esté bien escrito.");
    assert.equal(at("review_flag", { review_flags: [{ code: "rnc_check_digit", field: "rnc", confirm: true }, { code: "amounts_mismatch", field: "amount", confirm: false, difference: "12.00" }] }).row, "amount");
    assert.equal(at("check_details", { year_to_check: true }).row, "occurred_on");
    assert.equal(at("check_details", { year_to_check: false }).row, null);
    assert.equal(at("unverified_sender").where, "General");
  });

  const LONG = "Distribuidora de Productos Agropecuarios y Ferreteros del Cibao Central & Asociados, SRL";
  const party = (name: string | null, tax_id: string) => ({ field: null, party: { name, tax_id } });
  const type = { field: "document_type" };
  const WHOSE: Record<string, [ListoGap, { field: string | null; party?: { name: string | null; tax_id: string } } | undefined, string, string][]> = {
    "es-419": [
      ["made_out_to_other", party("Panadería El Trigal, SRL", "130000018"), "No está a nombre de este negocio", "Está a nombre de Panadería El Trigal, SRL\n1-30-00001-8"],
      ["made_out_to_other", party(LONG, "130000018"), "No está a nombre de este negocio", `Está a nombre de ${LONG}\n1-30-00001-8`],
      ["made_out_to_other", party(null, "00100000015"), "No está a nombre de este negocio", "Está a nombre de 001-0000001-5"],
      ["made_out_to_other", undefined, "No está a nombre de este negocio", ""],
      ["issued_by_other", party("Constructora Bello, SRL", "130000034"), "No lo emitió este negocio", "Lo emitió Constructora Bello, SRL\n1-30-00003-4"],
      ["issued_by_other", party(null, "130000034"), "No lo emitió este negocio", "Lo emitió 1-30-00003-4"],
      ["looks_like_sale", type, "Parece una venta", "Lo emitió este negocio"],
      ["looks_like_purchase", type, "Parece una compra", "Está a nombre de este negocio"],
      ["purchase_only_number", type, "Parece una compra", "Este comprobante es para compras"],
    ],
    en: [
      ["made_out_to_other", party("Panadería El Trigal, SRL", "130000018"), "Not made out to this business", "It's made out to Panadería El Trigal, SRL\n1-30-00001-8"],
      ["issued_by_other", party(null, "130000034"), "Not issued by this business", "Issued by 1-30-00003-4"],
      ["issued_by_other", undefined, "Not issued by this business", ""],
      ["looks_like_sale", type, "Looks like a sale", "This business issued it"],
      ["looks_like_purchase", type, "Looks like a purchase", "It's made out to this business"],
      ["purchase_only_number", type, "Looks like a purchase", "This receipt type is for purchases"],
    ],
  };
  for (const [locale, rows] of Object.entries(WHOSE)) for (const [reason, detail, title, where] of rows) {
    test(`${reason} says "${where.replace("\n", " / ").slice(0, 60)}" in ${locale}`, async () => {
      const { fixtures, problems } = await setup(locale);
      const dossier = await fixtures.dossier(dossierFixtureIds.fiscal);
      const at = (document_type_editable: boolean) => problems({ ...dossier, document_type_editable, listo_gaps: [reason], reasons: detail ? { [reason]: { words: "", ...detail } } : {}, review_flags: [], duplicate_candidates: [] })[0];
      const problem = at(true);
      assert.deepEqual([problem.title, problem.where], [title, where]);
      assert.deepEqual([problem.row, problem.listed], detail === type ? ["document_type", false] : [null, Boolean(detail)]);
      assert.deepEqual([at(false).row, at(false).listed], [null, Boolean(detail)], "with no type to change, the list says why");
    });
  }

  test("Parece repetido says why the server thinks so and names the document to compare", async () => {
    const { fixtures, problems } = await setup();
    const dossier = await fixtures.dossier(dossierFixtureIds.fiscal);
    const candidate = { draft_id: "other-draft", version: 1, basis: "fiscal_number" as const, decisions: [] } as unknown as NonNullable<BusinessDossier["duplicate_candidates"]>[number];
    const [problem] = problems({ ...dossier, listo_gaps: ["duplicate"], duplicate_candidates: [candidate] });
    assert.equal(problem.title, "Parece repetido");
    assert.equal(problem.text, "Mismo RNC y NCF que otro documento.");
    assert.equal(problem.where, "General · Comparar");
    assert.equal(problem.compare, "other-draft");
  });
});
