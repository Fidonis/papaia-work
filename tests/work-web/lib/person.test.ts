import { initials, issuerHost, languageName } from "@/lib/person";

describe("initials", () => {
  it("takes the first letters of the first and the last word", () => {
    expect(initials("Erika Maria Muster")).toBe("EM");
    expect(initials("  erika ")).toBe("E");
    expect(initials("")).toBe("?");
  });
});

describe("issuerHost", () => {
  it("shows host and port of the issuer", () => {
    expect(issuerHost("https://host.docker.internal:8110/realms/papaia")).toBe("host.docker.internal:8110");
    expect(issuerHost("not a url")).toBe("not a url");
    expect(issuerHost(null)).toBe("");
  });
});

describe("languageName", () => {
  it("names a language tag in the language of the page", () => {
    expect(languageName("de", "de")).toBe("Deutsch");
    expect(languageName("de", "en")).toBe("German");
    expect(languageName(null, "de")).toBe("");
    expect(languageName("@@", "de")).toBe("@@");
  });
});
