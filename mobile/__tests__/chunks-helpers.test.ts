// The small decisions around a chunked upload that machine.test.ts does not
// reach: whether a file goes in chunks at all, whether every part has landed,
// how many parts the screens show, and the headers each part goes up with.

import { createHash } from "node:crypto";
import { allLanded, isChunked, partsOf, wantsChunks, type RowLike } from "../src/upload/machine";

const CHUNK = 8 * 1024 * 1024;

const row = (over: Partial<RowLike> = {}): RowLike => ({
  status: "presigned",
  sha256: null,
  url_expires_at: null,
  put_url: null,
  asset_id: "a",
  attempts: 0,
  next_attempt_at: 0,
  size: 3 * CHUNK + 5, // four parts, the last 5 bytes
  upload_mode: "resumable",
  upload_protocol: "s3",
  session_url: null,
  chunk_size: CHUNK,
  bytes_done: 0,
  parts_done: null,
  part_urls: null,
  needs_status: 0,
  restart: 0,
  ...over,
});

describe("whether a file goes in chunks", () => {
  it("asks for chunks only above one chunk's worth", () => {
    expect(wantsChunks({ size: CHUNK })).toBe(false);
    expect(wantsChunks({ size: CHUNK + 1 })).toBe(true);
    expect(wantsChunks({ size: 0 })).toBe(false);
  });

  it("is chunked only once the server agreed to a resumable upload", () => {
    expect(isChunked({ upload_mode: "resumable" })).toBe(true);
    expect(isChunked({ upload_mode: "single" } as Pick<RowLike, "upload_mode">)).toBe(false);
    expect(isChunked({ upload_mode: null })).toBe(false);
  });
});

describe("partsOf", () => {
  it("counts the short last part, and a small file as one", () => {
    expect(partsOf({ size: 3 * CHUNK + 5, chunk_size: CHUNK })).toBe(4);
    expect(partsOf({ size: 3 * CHUNK, chunk_size: CHUNK })).toBe(3);
    expect(partsOf({ size: 10, chunk_size: CHUNK })).toBe(1);
    expect(partsOf({ size: 0, chunk_size: CHUNK })).toBe(1);
  });

  it("uses the default chunk when the row has none yet", () => {
    expect(partsOf({ size: 2 * CHUNK + 1, chunk_size: null })).toBe(3);
  });

  it("follows the chunk size the server chose", () => {
    expect(partsOf({ size: 20 * 1024 * 1024, chunk_size: 5 * 1024 * 1024 })).toBe(4);
  });
});

describe("allLanded on S3 and Azure: every part number heard back", () => {
  it("is false until all four parts are in", () => {
    expect(allLanded(row())).toBe(false);
    expect(allLanded(row({ parts_done: "[1,2,3]" }))).toBe(false);
    expect(allLanded(row({ parts_done: "[1,2,3,4]" }))).toBe(true);
  });

  it("does not care about order or repeats", () => {
    expect(allLanded(row({ parts_done: "[4,2,1,3]" }))).toBe(true);
    expect(allLanded(row({ parts_done: "[1,1,2,2,3,3]" }))).toBe(false);
  });

  it("does not count a part that does not exist toward the total", () => {
    expect(allLanded(row({ parts_done: "[1,2,3,5]" }))).toBe(false);
  });

  it("reads a damaged record as nothing landed, never as done", () => {
    expect(allLanded(row({ parts_done: "not json" }))).toBe(false);
    expect(allLanded(row({ parts_done: '{"1":true}' }))).toBe(false);
    expect(allLanded(row({ parts_done: '["1","2","3","4"]' }))).toBe(false);
  });

  it("ignores bytes_done, which only Google reports", () => {
    expect(allLanded(row({ bytes_done: 3 * CHUNK + 5 }))).toBe(false);
  });
});

describe("allLanded on Google: the byte count it holds", () => {
  const gcs = (over: Partial<RowLike> = {}) => row({ upload_protocol: "gcs", ...over });

  it("is true only once every byte is held", () => {
    expect(allLanded(gcs({ bytes_done: 3 * CHUNK }))).toBe(false);
    expect(allLanded(gcs({ bytes_done: 3 * CHUNK + 4 }))).toBe(false);
    expect(allLanded(gcs({ bytes_done: 3 * CHUNK + 5 }))).toBe(true);
  });

  it("ignores part numbers, which Google never sends", () => {
    expect(allLanded(gcs({ parts_done: "[1,2,3,4]", bytes_done: 0 }))).toBe(false);
  });
});

describe("the headers a part goes up with", () => {
  type Chunks = typeof import("../src/upload/chunks");

  function load(): Chunks {
    let mod!: Chunks;
    jest.isolateModules(() => {
      jest.doMock("expo-crypto", () => ({
        CryptoDigestAlgorithm: { MD5: "MD5" },
        digest: jest.fn(async (algo: string, bytes: Uint8Array) => {
          expect(algo).toBe("MD5");
          return Uint8Array.from(createHash("md5").update(bytes).digest()).buffer;
        }),
      }));
      jest.doMock("expo-file-system", () => ({}));
      jest.doMock("expo-file-system/legacy", () => ({}));
      mod = require("../src/upload/chunks");
    });
    return mod;
  }

  const bytes = new Uint8Array(new TextEncoder().encode("hello").buffer as ArrayBuffer);

  it("gives S3 and Azure the base64 MD5 they check the part against", async () => {
    const { partHeaders, md5Base64 } = load();
    expect(await md5Base64(bytes)).toBe("XUFAKrxLKna5cZ2REBfFkg==");
    for (const protocol of ["s3", "azure"] as const) {
      expect(await partHeaders(protocol, { start: 0, end: 5 }, 5, bytes, "video/mp4")).toEqual({
        "Content-Type": "video/mp4",
        "Content-MD5": "XUFAKrxLKna5cZ2REBfFkg==",
      });
    }
  });

  it("tells Google which bytes these are, last byte inclusive", async () => {
    const { partHeaders } = load();
    const second = await partHeaders("gcs", { start: CHUNK, end: 2 * CHUNK }, 3 * CHUNK + 5, bytes, "video/mp4");
    expect(second).toEqual({
      "Content-Type": "video/mp4",
      "Content-Range": `bytes ${CHUNK}-${2 * CHUNK - 1}/${3 * CHUNK + 5}`,
    });
  });
});
