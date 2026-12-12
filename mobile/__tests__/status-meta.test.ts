// The words a worker reads for each status, and the fallback for one the app
// has no word for. The asset and assignment maps mirror database enums, so
// they are read against db/*.sql: a value added there without a word here
// would show a worker a raw snake_case code.

import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { assetStatus, assignmentStatus, captureStatus, meta, SECTION_ORDER } from "../src/status";

function dbEnum(name: string): string[] | undefined {
  const dir = join(__dirname, "../../db");
  let values: string[] | undefined;
  const create = new RegExp(String.raw`CREATE\s+TYPE\s+${name}\s+AS\s+ENUM\s*\(([^)]*)\)`, "i");
  const add = new RegExp(String.raw`ALTER\s+TYPE\s+${name}\s+ADD\s+VALUE\s+(?:IF\s+NOT\s+EXISTS\s+)?'(\w+)'`, "gi");
  for (const file of readdirSync(dir).filter((f) => f.endsWith(".sql")).sort()) {
    const sql = readFileSync(join(dir, file), "utf8").replace(/--[^\n]*/g, "");
    const m = create.exec(sql);
    if (m) values = [...(m[1] ?? "").matchAll(/'(\w+)'/g)].map((v) => v[1] ?? "");
    for (const a of sql.matchAll(add)) values?.push(a[1] ?? "");
  }
  return values;
}

describe("every database status has a word on the phone", () => {
  it.each([
    ["asset_status", assetStatus],
    ["assignment_status", assignmentStatus],
  ] as const)("%s", (name, map) => {
    const values = dbEnum(name);
    expect(values).toBeDefined();
    expect(values!.filter((v) => !(v in map))).toEqual([]);
  });

  it("orders the board by every assignment status it can show", () => {
    expect([...SECTION_ORDER].sort()).toEqual(Object.keys(assignmentStatus).filter((k) => k !== "cancelled").sort());
  });
});

describe("meta", () => {
  it("finds the word for a known status", () => {
    expect(meta(captureStatus, "confirmed")).toEqual({ label: "Uploaded", tone: "success" });
    expect(meta(assetStatus, "quarantined").tone).toBe("critical");
  });

  it("shows an unknown status as itself, and nothing as a dash", () => {
    expect(meta(captureStatus, "teleported")).toEqual({ label: "teleported", tone: "neutral" });
    expect(meta(captureStatus, null)).toEqual({ label: "—", tone: "neutral" });
    expect(meta(captureStatus, undefined)).toEqual({ label: "—", tone: "neutral" });
  });
});
