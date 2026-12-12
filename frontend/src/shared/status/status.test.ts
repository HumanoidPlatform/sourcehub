// "Status vocabularies — ONE PER ENTITY, matching the database enums."
//
// The header of ./index.ts promises that; this holds it to it by reading the
// enums out of db/*.sql in order (CREATE TYPE, then ALTER TYPE … ADD VALUE),
// so a value added to the database without a label here fails a test instead
// of rendering as a raw snake_case word.

import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import {
  assetStatus, assignmentStatus, contractStatus, invoiceStatus, loanStatus, offerStatus,
  onboardingStatus, orgStatus, proposalStatus, requestStatus, statusMeta, taskStatus,
  waitingOn, workerStatus,
} from ".";

function dbEnums(): Map<string, string[]> {
  const dir = join(__dirname, "../../../../db");
  const enums = new Map<string, string[]>();
  const step = new RegExp(
    [
      String.raw`CREATE\s+TYPE\s+(\w+)\s+AS\s+ENUM\s*\(([^)]*)\)`,
      String.raw`ALTER\s+TYPE\s+(\w+)\s+ADD\s+VALUE\s+(?:IF\s+NOT\s+EXISTS\s+)?'(\w+)'`,
      String.raw`DROP\s+TYPE\s+(?:IF\s+EXISTS\s+)?(\w+)`,
    ].join("|"),
    "gi",
  );
  for (const file of readdirSync(dir).filter((f) => f.endsWith(".sql")).sort()) {
    const sql = readFileSync(join(dir, file), "utf8").replace(/--[^\n]*/g, "");
    for (const m of sql.matchAll(step)) {
      if (m[1]) enums.set(m[1], [...(m[2] ?? "").matchAll(/'(\w+)'/g)].map((v) => v[1] ?? ""));
      else if (m[3] && m[4]) enums.get(m[3])?.push(m[4]);
      else if (m[5]) enums.delete(m[5]);
    }
  }
  return enums;
}

const ENUMS = dbEnums();

describe("every database status has a label", () => {
  it.each([
    ["request_status", requestStatus],
    ["proposal_status", proposalStatus],
    ["contract_status", contractStatus],
    ["task_status", taskStatus],
    ["asset_status", assetStatus],
    ["assignment_status", assignmentStatus],
    ["task_offer_status", offerStatus],
    ["loan_status", loanStatus],
    ["worker_status", workerStatus],
    ["invoice_status", invoiceStatus],
    ["onboarding_status", onboardingStatus],
    ["org_status", orgStatus],
  ] as const)("%s", (name, map) => {
    const values = ENUMS.get(name);
    expect(values, `${name} not found in db/*.sql`).toBeDefined();
    expect(values!.filter((v) => !(v in map))).toEqual([]);
  });
});

describe("statusMeta", () => {
  it("returns the entity's own meaning of a shared word", () => {
    expect(statusMeta(proposalStatus, "submitted").owner).toBe("client");
    expect(statusMeta(taskStatus, "submitted").owner).toBe("partner");
  });

  it("shows an unknown value as itself, neutral and owned by no one", () => {
    expect(statusMeta(taskStatus, "teleported")).toEqual({ label: "teleported", tone: "neutral", owner: null });
    expect(statusMeta(taskStatus, null)).toEqual({ label: "—", tone: "neutral", owner: null });
  });
});

describe("waitingOn", () => {
  const delivered = statusMeta(contractStatus, "delivered"); // owner: client

  it("says You to the party who must act, and names them to everyone else", () => {
    expect(waitingOn(delivered, "client")).toBe("You");
    expect(waitingOn(delivered, "partner")).toBe("Client");
    expect(waitingOn(statusMeta(contractStatus, "disputed"), "client")).toBe("Platform");
    expect(waitingOn(statusMeta(taskStatus, "assigned"), "partner")).toBe("Supplier");
  });

  it("says No one when nothing is owed", () => {
    expect(waitingOn(statusMeta(contractStatus, "completed"), "client")).toBe("No one");
  });
});
