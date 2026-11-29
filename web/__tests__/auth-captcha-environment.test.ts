import { describe, expect, test } from "bun:test";
import { captchaTokenForEnvironment, captchaPlanForEnvironment } from "../lib/auth-captcha";

describe("browser CAPTCHA configuration", () => {
  test("allows an explicit production-QA CAPTCHA token only for loopback", () => {
    expect(
      captchaTokenForEnvironment({
        nodeEnv: "production",
        apiUrl: "http://localhost:8000/api/v1",
        localQaToken: "local-qa-proof",
      }),
    ).toBe("local-qa-proof");
    expect(
      captchaTokenForEnvironment({
        nodeEnv: "production",
        apiUrl: "https://api.argus.example/api/v1",
        localQaToken: "local-qa-proof",
      }),
    ).toBeNull();
  });

  test("keeps ordinary production closed and development deterministic", () => {
    expect(
      captchaTokenForEnvironment({
        nodeEnv: "production",
        apiUrl: "http://localhost:8000/api/v1",
        localQaToken: "",
      }),
    ).toBeNull();
    expect(
      captchaTokenForEnvironment({
        nodeEnv: "development",
        apiUrl: "http://localhost:8000/api/v1",
        localQaToken: "",
      }),
    ).toBe("argus-local-browser-qa");
  });

  test.each([
    [" cuadrao-key ", "argus-key", "cuadrao-key"],
    [undefined, "argus-key", "argus-key"],
    ["   ", "argus-key", "argus-key"],
    ["cuadrao-key", undefined, "cuadrao-key"],
    [undefined, undefined, undefined],
    [" ", " ", undefined],
  ])("resolves canonical and legacy site keys (%s, %s)", (canonical, legacy, expected) => {
    expect(captchaPlanForEnvironment({
      nodeEnv: "production",
      apiUrl: "https://api.argus.example/api/v1",
      localQaToken: undefined,
      cuadraoTurnstileSiteKey: canonical,
      turnstileSiteKey: legacy,
    })).toEqual(expected ? { kind: "turnstile", siteKey: expected } : { kind: "unavailable" });
  });

  test("requires a configured challenge for a hosted browser", () => {
    expect(
      captchaPlanForEnvironment({
        nodeEnv: "production",
        apiUrl: "https://api.argus.example/api/v1",
        localQaToken: "",
        turnstileSiteKey: "public-site-key",
      }),
    ).toEqual({
      kind: "turnstile",
      siteKey: "public-site-key",
    });
    expect(
      captchaPlanForEnvironment({
        nodeEnv: "production",
        apiUrl: "https://api.argus.example/api/v1",
        localQaToken: "",
        turnstileSiteKey: "",
      }),
    ).toEqual({ kind: "unavailable" });
  });
});
