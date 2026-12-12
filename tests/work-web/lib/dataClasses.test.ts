import { DATA_CLASSES, classRank, highestClass, isDataClass, routeTakes } from "@/lib/dataClasses";

describe("data classes", () => {
  it("know the scale of the platform, lowest first", () => {
    expect(DATA_CLASSES[0]).toBe("public");
    expect(DATA_CLASSES.at(-1)).toBe("professional_secret");
    expect(isDataClass("employee")).toBe(true);
    expect(isDataClass("Internal")).toBe(false);
    expect(isDataClass(undefined)).toBe(false);
  });

  it("count a value off the scale as the highest class", () => {
    expect(classRank("unknown")).toBe(classRank("professional_secret"));
    expect(highestClass(["internal", null, "personal", undefined])).toBe("personal");
    expect(highestClass(["public", "unknown"])).toBe("professional_secret");
    expect(highestClass([null, undefined, ""])).toBeNull();
  });

  it("leave a route of unknown class to the gateway", () => {
    expect(routeTakes("confidential", "personal")).toBe(true);
    expect(routeTakes("confidential", "confidential")).toBe(true);
    expect(routeTakes("internal", "special")).toBe(false);
    expect(routeTakes(undefined, "special")).toBe(true);
    expect(routeTakes("internal", null)).toBe(true);
    expect(routeTakes("odd", "special")).toBe(true);
  });
});
