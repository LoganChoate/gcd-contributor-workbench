import { describe, expect, it } from "vitest";
import {
  generateOfflineStructuredBundle,
  generateOfflineTsvBundle,
  SAMPLE_ISSUE_DRAFT,
  validateDraftOffline,
} from "./sampleData";

describe("sampleData offline exporters", () => {
  it("generates upstream headerless TSV with 14 issue columns and 16 sequence columns", () => {
    const draft = structuredClone(SAMPLE_ISSUE_DRAFT);
    draft.no_volume = true;
    draft.volume = "99";
    const report = validateDraftOffline(draft);
    const bundle = generateOfflineTsvBundle(draft, report);

    const issueLines = bundle.issue_tsv_content.trimEnd().split("\n");
    // Line 0 is the 14-column issue row, followed by 16-column sequence rows
    expect(issueLines.length).toBe(1 + draft.sequences.length);

    const issueCols = issueLines[0].split("\t");
    expect(issueCols).toHaveLength(14);
    // Upstream order: number(0), volume(1), ..., editing(9), isbn(10), notes(11), barcode(12), on_sale_date(13)
    expect(issueCols[0]).toBe(draft.number);
    expect(issueCols[1]).toBe(""); // empty volume when no_volume is true
    expect(issueCols[10]).toBe("none"); // no_isbn
    expect(issueCols[11]).toBe(draft.notes);
    expect(issueCols[12]).toBe("none"); // no_barcode
    expect(issueCols[13]).toBe(draft.on_sale_date);

    const seqLines = bundle.sequences_tsv_content.trimEnd().split("\n");
    expect(seqLines).toHaveLength(draft.sequences.length);
    const seq1Cols = seqLines[1].split("\t");
    expect(seq1Cols).toHaveLength(16);
    // Upstream order: ..., job_number(12), reprint_notes(13), synopsis(14), notes(15)
    expect(seq1Cols[12]).toBe(draft.sequences[1].job_number);
    expect(seq1Cols[13]).toBe(draft.sequences[1].reprint_notes);
    expect(seq1Cols[14]).toBe(draft.sequences[1].synopsis);
  });

  it("generates upstream JSON and YAML structured payloads with brand_emblem, string page_count, and story_set", () => {
    const draft = structuredClone(SAMPLE_ISSUE_DRAFT);
    const report = validateDraftOffline(draft);

    const jsonBundle = generateOfflineStructuredBundle(draft, "json", report);
    expect(jsonBundle.format).toBe("json");
    expect(jsonBundle.issue_filename).toBe("issue.json");
    expect(jsonBundle.sequences_filename).toBe("sequences.json");

    const parsedIssue = JSON.parse(jsonBundle.issue_content) as Record<
      string,
      unknown
    >;
    expect(parsedIssue.brand_emblem).toBe(draft.brand);
    expect(typeof parsedIssue.page_count).toBe("string");
    expect(parsedIssue.page_count).toBe("36");
    expect(Array.isArray(parsedIssue.story_set)).toBe(true);
    const storySet = parsedIssue.story_set as Array<Record<string, unknown>>;
    expect(storySet).toHaveLength(draft.sequences.length);
    expect(typeof storySet[0].page_count).toBe("string");

    const parsedSeqs = JSON.parse(jsonBundle.sequences_content) as {
      story_set: Array<Record<string, unknown>>;
    };
    expect(parsedSeqs.story_set).toHaveLength(draft.sequences.length);

    const yamlBundle = generateOfflineStructuredBundle(draft, "yaml", report);
    expect(yamlBundle.format).toBe("yaml");
    expect(yamlBundle.issue_filename).toBe("issue.yaml");
    expect(yamlBundle.sequences_filename).toBe("sequences.yaml");
    expect(yamlBundle.issue_content).toContain("brand_emblem:");
    expect(yamlBundle.issue_content).toContain('page_count: "36"');
    expect(yamlBundle.sequences_content).toContain("story_set:");
  });
});
