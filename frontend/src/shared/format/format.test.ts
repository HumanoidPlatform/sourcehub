import { afterEach, describe, expect, it } from "vitest";
import {
  fmtAgo, fmtDate, fmtDateTimeZone, fmtUntil, isoToLocalInput, localInputToIso, mediaList, money,
  taskTarget, titleCase, utcDateOf,
} from ".";

describe("fmtAgo", () => {
  const now = Date.parse("2026-09-20T12:00:00Z");
  const ago = (ms: number) => new Date(now - ms).toISOString();
  const MIN = 60_000;

  it("says how long ago, coarsening as it gets older", () => {
    expect(fmtAgo(ago(20_000), now)).toBe("just now");
    expect(fmtAgo(ago(5 * MIN), now)).toBe("5 min ago");
    expect(fmtAgo(ago(59 * MIN), now)).toBe("59 min ago");
    expect(fmtAgo(ago(60 * MIN), now)).toBe("1 h ago");
    expect(fmtAgo(ago(23 * 60 * MIN), now)).toBe("23 h ago");
    expect(fmtAgo(ago(30 * 60 * MIN), now)).toBe("yesterday");
    // ICU versions differ on "Sep" and "Sept"
    expect(fmtAgo(ago(5 * 24 * 60 * MIN), now)).toMatch(/^15 Sept? 2026$/);
  });

  it("passes through what it cannot read", () => {
    expect(fmtAgo(null, now)).toBe("—");
    expect(fmtAgo("not a date", now)).toBe("not a date");
  });
});

describe("fmtUntil", () => {
  const now = Date.parse("2026-09-20T12:00:00Z");
  const ahead = (ms: number) => new Date(now + ms).toISOString();
  const MIN = 60_000;

  it("says how long is left, coarsening as it gets further away", () => {
    expect(fmtUntil(ahead(20_000), now)).toBe("in under a minute");
    expect(fmtUntil(ahead(12 * MIN), now)).toBe("in 12 min");
    expect(fmtUntil(ahead(5 * 60 * MIN), now)).toBe("in 5 h");
    expect(fmtUntil(ahead(47 * 60 * MIN), now)).toBe("in 47 h");
    expect(fmtUntil(ahead(3 * 24 * 60 * MIN), now)).toBe("in 3 days");
  });

  it("is closed at the deadline itself, as the server rules", () => {
    expect(fmtUntil(ahead(0), now)).toBe("closed");
    expect(fmtUntil(ahead(-MIN), now)).toBe("closed");
  });

  it("passes through what it cannot read", () => {
    expect(fmtUntil(null, now)).toBe("—");
    expect(fmtUntil("not a date", now)).toBe("not a date");
  });
});

describe("datetime-local round trip", () => {
  // Never assert on a particular zone: the test runner's is not the user's.
  it("survives input → ISO → input", () => {
    const local = "2026-10-05T18:00";
    const iso = localInputToIso(local);
    expect(iso).toMatch(/Z$/);
    expect(isoToLocalInput(iso)).toBe(local);
  });

  it("is blank or null for nothing, and for nonsense", () => {
    expect(localInputToIso("")).toBeNull();
    expect(localInputToIso("nope")).toBeNull();
    expect(isoToLocalInput(null)).toBe("");
    expect(isoToLocalInput("nope")).toBe("");
  });

  it("measures the delivery rule on the UTC date, as the database does", () => {
    const iso = localInputToIso("2026-10-25T22:00")!;
    expect(utcDateOf("2026-10-25T22:00")).toBe(iso.slice(0, 10));
    expect(utcDateOf("")).toBeNull();
  });

  it("shows a deadline with its year and zone", () => {
    const s = fmtDateTimeZone("2026-10-05T18:00:00Z");
    expect(s).toMatch(/2026/);
    expect(s).toMatch(/GMT|UTC|[A-Z]{2,5}T|\+\d/);
    expect(fmtDateTimeZone(null)).toBe("—");
  });
});

describe("money", () => {
  it("drops cents on a whole amount and keeps two otherwise", () => {
    expect(money("72500")).toBe("$72,500");
    expect(money("72500.00")).toBe("$72,500");
    expect(money("12.5")).toBe("$12.50");
    expect(money(0.1)).toBe("$0.10");
    expect(money(0)).toBe("$0");
  });

  it("formats other currencies in their own symbol", () => {
    expect(money("500", "EUR")).toBe("€500");
    expect(money("1500.25", "INR")).toBe("₹1,500.25");
  });

  it("shows a dash for nothing and passes through what it cannot read", () => {
    expect(money(null)).toBe("—");
    expect(money(undefined)).toBe("—");
    expect(money("")).toBe("—");
    expect(money("n/a")).toBe("n/a");
  });
});

describe("words", () => {
  it("title-cases a code", () => {
    expect(titleCase("proposals_received")).toBe("Proposals Received");
    expect(titleCase("in_qa")).toBe("In Qa");
  });

  it("reads a task's size from its quantity, or the old free text", () => {
    expect(taskTarget({ target: null, target_quantity: 250, target_unit: "photos" })).toBe("250 photos");
    expect(taskTarget({ target: null, target_quantity: 2.5, target_unit: "hours" })).toBe("2.5 hours of footage");
    expect(taskTarget({ target: null, target_quantity: 40, target_unit: "audio_clips" })).toBe("40 audio clips");
    expect(taskTarget({ target: null, target_quantity: 40, target_unit: null })).toBe("40");
    expect(taskTarget({ target: "about 300 shelves", target_quantity: null, target_unit: null })).toBe("about 300 shelves");
    expect(taskTarget({ target: null, target_quantity: null, target_unit: null })).toBe("—");
  });

  it("reads capture_spec.media in either shape", () => {
    expect(mediaList({ media: ["photo", "video"] })).toEqual(["photo", "video"]);
    expect(mediaList({ media: "video" })).toEqual(["video"]);
    expect(mediaList({})).toEqual([]);
    expect(mediaList(null)).toEqual([]);
  });
});

// A date column (due_on, delivery_due_on, starts_on) arrives as "YYYY-MM-DD".
// new Date() reads that as midnight UTC, and toLocaleDateString shows it in the
// viewer's zone, so anyone west of UTC sees the day before.
describe("fmtDate across time zones", () => {
  const zone = process.env.TZ;
  afterEach(() => {
    if (zone === undefined) delete process.env.TZ;
    else process.env.TZ = zone;
  });

  it("shows a calendar date as that date east of UTC", () => {
    process.env.TZ = "Asia/Kolkata";
    expect(fmtDate("2026-03-01")).toBe("1 Mar 2026");
  });

  it.fails("fmtDate: shows a calendar date as that date west of UTC", () => {
    process.env.TZ = "America/New_York";
    expect(fmtDate("2026-03-01")).toBe("1 Mar 2026");
  });

  it("is a dash for nothing and passes through what it cannot read", () => {
    expect(fmtDate(null)).toBe("—");
    expect(fmtDate("someday")).toBe("someday");
  });
});
