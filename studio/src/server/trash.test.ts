import { mkdtemp, mkdir, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { countLinkedDocs, parseTrash } from "./trash.js";

describe("parseTrash", () => {
  it("reads path and trash", () => {
    expect(parseTrash('{"path":"a.docx","trash":".docmill/trash/a.docx"}')).toEqual({
      path: "a.docx",
      trash: ".docmill/trash/a.docx",
    });
  });
  it("reports an error for bad output", () => {
    expect(parseTrash("nope").error).toBeTruthy();
  });
});

describe("countLinkedDocs", () => {
  it("counts documents whose provenance points at the file", async () => {
    const root = await mkdtemp(path.join(os.tmpdir(), "trash-"));
    await writeFile(path.join(root, "sales.xlsx"), "x");
    await writeFile(path.join(root, "other.xlsx"), "x");
    await mkdir(path.join(root, "sub"));
    const prov = (file: string) => JSON.stringify({ numbers: [{ value: 1, source: { file } }] });
    await writeFile(path.join(root, "r.pptx"), "x");
    await writeFile(path.join(root, "sub", "s.pptx"), "x");
    await writeFile(path.join(root, "r.pptx.provenance.json"), prov(path.join(root, "sales.xlsx")));
    await writeFile(path.join(root, "sub", "s.pptx.provenance.json"), prov("sales.xlsx"));
    expect(await countLinkedDocs(root, "sales.xlsx")).toBe(2);
    expect(await countLinkedDocs(root, "other.xlsx")).toBe(0);
    await rm(path.join(root, "r.pptx"));
    expect(await countLinkedDocs(root, "sales.xlsx")).toBe(1);
  });
});
