import { expect, test, describe } from "bun:test";
import fs from "fs";
import path from "path";

describe("Spanish UI Smoke Harness", () => {
  const webRoot = path.resolve(__dirname, "..");
  const esLocalePath = path.join(webRoot, "public/locales/es-419/common.json");
  const enLocalePath = path.join(webRoot, "public/locales/en/common.json");

  const requiredSmokeKeys = [
    "settings.profile.title",
    "settings.profile.delete_account",
    "settings.app.language",
    "settings.sidebar.title",
    "settings.sidebar.description",
    "settings.sidebar.expanded",
    "settings.sidebar.collapsed",
    "settings.sidebar.hover",
    "settings.sidebar.close",
    "settings.logout",
    "settings.search_language",
    "settings.no_languages",
  ];

  const requiredSpanishStaticValues = {
    "auth.access_request.email_label": "Correo electrónico",
    "auth.login.password_placeholder": "Contraseña",
    "auth.login.loading": "Iniciando sesión...",
    "auth.password.show": "Mostrar contraseña",
    "auth.password.hide": "Ocultar contraseña",
    "settings.sidebar.title": "Preferencia de barra lateral",
    "settings.sidebar.description": "Elige cómo se comporta la barra lateral.",
    "settings.sidebar.expanded": "Expandida",
    "settings.sidebar.collapsed": "Solo iconos",
    "settings.sidebar.hover": "Al pasar el cursor",
    "settings.sidebar.close": "Cerrar modal de preferencias de la barra lateral",
  };

  function readLocale(localePath: string) {
    expect(fs.existsSync(localePath)).toBe(true);
    return JSON.parse(fs.readFileSync(localePath, "utf-8"));
  }

  function flattenKeys(obj: Record<string, unknown>, prefix = ""): Record<string, string> {
    return Object.keys(obj).reduce((acc: Record<string, string>, k: string) => {
      const pre = prefix.length ? prefix + "." : "";
      const keyPath = pre + k;
      const value = obj[k];

      if (typeof value === "object" && value !== null && !Array.isArray(value)) {
        const nestedValue = value as Record<string, unknown>;
        if (Object.keys(nestedValue).length === 0) {
          acc[keyPath] = "{}";
        } else {
          Object.assign(acc, flattenKeys(nestedValue, keyPath));
        }
      } else if (Array.isArray(value)) {
        if (value.length === 0) {
          acc[keyPath] = "[]";
        } else {
          value.forEach((item: unknown, index: number) => {
            const itemPath = keyPath + "[" + index + "]";
            if (typeof item === "object" && item !== null && !Array.isArray(item)) {
              const nestedItem = item as Record<string, unknown>;
              if (Object.keys(nestedItem).length === 0) {
                acc[itemPath] = "{}";
              } else {
                Object.assign(acc, flattenKeys(nestedItem, itemPath));
              }
            } else {
              acc[itemPath] = String(item);
            }
          });
        }
      } else {
        acc[keyPath] = String(value);
      }
      return acc;
    }, {});
  }

  function extractPlaceholders(text: string): string[] {
    const matches = text.match(/{{[^}]+}}/g);
    return matches ? matches.sort() : [];
  }

  function valueAtPath(source: unknown, keyPath: string): unknown {
    return keyPath.split(".").reduce<unknown>((current, segment) => {
      if (!current || typeof current !== "object") return undefined;
      return (current as Record<string, unknown>)[segment];
    }, source);
  }

  test("Spanish locale JSON exists and parses", () => {
    const json = readLocale(esLocalePath);
    expect(json).toBeDefined();
  });

  test("Spanish smoke keys exist for the private-alpha UI surface", () => {
    const en = readLocale(enLocalePath);
    const es = readLocale(esLocalePath);

    for (const key of requiredSmokeKeys) {
      expect(valueAtPath(en, key), `missing English key ${key}`).toBeString();
      expect(valueAtPath(es, key), `missing Spanish key ${key}`).toBeString();
      expect(String(valueAtPath(es, key)).trim(), `blank Spanish key ${key}`).not.toBe("");
    }
  });

  test("required Spanish static UI values do not fall back to English", () => {
    const es = readLocale(esLocalePath);

    for (const [key, expectedValue] of Object.entries(requiredSpanishStaticValues)) {
      expect(valueAtPath(es, key), `unexpected Spanish value for ${key}`).toBe(expectedValue);
    }
  });

  test("Source referencing verified keys", () => {
    // Basic checks to ensure source files still reference keys that exist in Spanish bundle
    const languageSource = fs.readFileSync(path.join(webRoot, "components/settings/LanguageModal.tsx"), "utf-8");
    expect(languageSource).toContain("settings.search_language");

    const sidebarPreferenceSource = fs.readFileSync(
      path.join(webRoot, "components/settings/SidebarPreferenceModal.tsx"),
      "utf-8",
    );
    expect(sidebarPreferenceSource).toContain('closeLabel={t("settings.sidebar.close")}');
    for (const key of [
      "settings.sidebar.title",
      "settings.sidebar.description",
      "settings.sidebar.expanded",
      "settings.sidebar.collapsed",
      "settings.sidebar.hover",
    ]) {
      expect(sidebarPreferenceSource).toContain(`t("${key}")`);
      expect(sidebarPreferenceSource).not.toContain(`t("${key}",`);
    }
  });

  test("English and Spanish locales should have identical keys", () => {
    const en = flattenKeys(readLocale(enLocalePath));
    const es = flattenKeys(readLocale(esLocalePath));

    const enKeys = Object.keys(en);
    const esKeys = Object.keys(es);

    const missingInEs = enKeys.filter((key) => !esKeys.includes(key));
    const missingInEn = esKeys.filter((key) => !enKeys.includes(key));

    expect(missingInEs).toEqual([]);
    expect(missingInEn).toEqual([]);
  });

  test("Matching keys should have identical placeholders", () => {
    const en = flattenKeys(readLocale(enLocalePath));
    const es = flattenKeys(readLocale(esLocalePath));

    for (const key of Object.keys(en)) {
      expect(Object.prototype.hasOwnProperty.call(es, key)).toBe(true);
      const enPlaceholders = extractPlaceholders(en[key]);
      const esPlaceholders = extractPlaceholders(es[key]);
      expect({ key, placeholders: esPlaceholders }).toEqual({ key, placeholders: enPlaceholders });
    }
  });

  test("English and Spanish are offered with no language environment configuration", () => {
    const probe = `
      import { ENABLED_LANGUAGE_CODES, ENABLED_LANGUAGES, landingLanguageChoices } from "./lib/language-features.ts";
      if (JSON.stringify(ENABLED_LANGUAGE_CODES) !== JSON.stringify(["en", "es-419"])) throw new Error("Both language codes must be available");
      if (!ENABLED_LANGUAGES.some((language) => language.code === "es-419")) throw new Error("Spanish option missing");
      if (landingLanguageChoices("en")[0]?.code !== "es-419") throw new Error("Spanish choice missing");
      if (landingLanguageChoices("es-419")[0]?.code !== "en") throw new Error("English choice missing");
    `;
    const result = Bun.spawnSync({
      cmd: [process.execPath, "--no-env-file", "-e", probe],
      cwd: webRoot,
      env: { PATH: process.env.PATH ?? "", NODE_ENV: "test" },
      stderr: "pipe",
      stdout: "pipe",
    });
    expect(result.exitCode, result.stderr.toString()).toBe(0);
  });

  test("I18n provider keeps the document language in sync", () => {
    const providerSource = fs.readFileSync(path.join(webRoot, "components/I18nProvider.tsx"), "utf-8");

    expect(providerSource).toContain("document.documentElement.lang");
    expect(providerSource).toContain("languageChanged");
    expect(providerSource).toContain("documentLanguage");
  });
});
