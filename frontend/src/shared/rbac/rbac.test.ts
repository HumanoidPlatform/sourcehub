// What the console offers each person: the capability check and the two
// scope-gated questions on top of it. The server decides for real
// (api/deps.py require_member_admin); these only decide what to render, so a
// mistake here shows a control that 403s, or hides one that would work.

import { describe, expect, it } from "vitest";
import type { Session } from "@api/client";
import { can, canEditOrgProfile, canManagePeople } from ".";

function session(over: Partial<Session> = {}): Session {
  return {
    access_token: "a", refresh_token: "r", user_id: "u1", org_id: "o1",
    org_kind: "client", org_name: "Acme", role: "client", scope: "owner",
    capabilities: ["user.manage", "profile.manage", "request.create"],
    must_change_password: false,
    ...over,
  };
}

describe("can", () => {
  it("reads the token's capability list", () => {
    expect(can(session(), "request.create")).toBe(true);
    expect(can(session(), "invoice.raise")).toBe(false);
  });

  it("is false with no session, and for a stored session that predates capabilities", () => {
    expect(can(null, "request.create")).toBe(false);
    const old = { ...session(), capabilities: undefined } as unknown as Session;
    expect(can(old, "request.create")).toBe(false);
  });

  it("matches whole capability names only", () => {
    expect(can(session({ capabilities: ["user.manage"] }), "user")).toBe(false);
    expect(can(session({ capabilities: ["user.manage"] }), "user.manage.all")).toBe(false);
  });
});

describe("canManagePeople", () => {
  it.each([
    ["owner", true],
    ["manager", true],
    ["member", false],
  ])("a %s may manage people: %s", (scope, want) => {
    expect(canManagePeople(session({ scope }))).toBe(want);
  });

  it("needs the capability as well as the scope", () => {
    expect(canManagePeople(session({ capabilities: ["profile.manage"] }))).toBe(false);
    expect(canManagePeople(null)).toBe(false);
  });
});

describe("canEditOrgProfile", () => {
  // org_kind is db/001's enum; only clients and delivery partners (tenant)
  // have an editable profile so far
  it.each([
    ["client", true],
    ["tenant", true],
    ["aggregator", false],
    ["business", false],
    ["sponsor", false],
    ["platform", false],
  ])("a %s owner may edit its profile: %s", (org_kind, want) => {
    expect(canEditOrgProfile(session({ org_kind }))).toBe(want);
  });

  it("is for owners and managers, not every member", () => {
    expect(canEditOrgProfile(session({ scope: "manager" }))).toBe(true);
    expect(canEditOrgProfile(session({ scope: "member" }))).toBe(false);
    expect(canEditOrgProfile(session({ capabilities: ["user.manage"] }))).toBe(false);
  });
});
