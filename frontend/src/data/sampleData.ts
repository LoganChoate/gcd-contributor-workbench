import type {
  AuditSnapshotHistoryPoint,
  AuditSnapshotSummary,
  CollectionItemRecord,
  CollectionSummary,
  DumpStatusResponse,
  ExtractionResult,
  ExtractorProvider,
  ForumVerificationRequest,
  GcdSearchResult,
  ImpactTarget,
  IssueDraft,
  SequenceDraft,
  StructuredExportBundle,
  StructuredExportFormat,
  TsvExportBundle,
  ValidationIssue,
  ValidationReport,
} from "../types/gcd";

export const SAMPLE_DUMP_STATUS: DumpStatusResponse = {
  dump_loaded: true,
  dump_filename: "2026-12-01_gcd_sqlite_preview.db",
  dump_path: "sample://offline-preview",
  fts_ready: true,
  job_status: "completed",
  progress_pct: 100,
  message: "Offline preview dataset active (backend unreachable or not started).",
  schema_warnings: [],
  last_updated: "2026-12-01T08:00:00Z",
  dump_date: "2026-12-01",
  age_days: 16,
  update_due: false,
  download_url: "https://www.comics.org/download/",
  freshness_message: "Preview dump is current (2026-12-01).",
};

export const SAMPLE_HISTORY: AuditSnapshotHistoryPoint[] = [
  {
    snapshot_id: "snap-2026-07",
    dump_date: "2026-07-01",
    analyzed_at: "2026-07-02T10:15:00Z",
    total_issues: 2184000,
    complete_issues: 1205000,
    overall_completeness_pct: 55.2,
  },
  {
    snapshot_id: "snap-2026-08",
    dump_date: "2026-08-01",
    analyzed_at: "2026-08-02T11:00:00Z",
    total_issues: 2196000,
    complete_issues: 1227500,
    overall_completeness_pct: 55.9,
  },
  {
    snapshot_id: "snap-2026-09",
    dump_date: "2026-09-01",
    analyzed_at: "2026-09-02T09:40:00Z",
    total_issues: 2208500,
    complete_issues: 1254400,
    overall_completeness_pct: 56.8,
  },
  {
    snapshot_id: "snap-2026-10",
    dump_date: "2026-10-01",
    analyzed_at: "2026-10-02T12:10:00Z",
    total_issues: 2221000,
    complete_issues: 1283700,
    overall_completeness_pct: 57.8,
  },
  {
    snapshot_id: "snap-2026-11",
    dump_date: "2026-11-01",
    analyzed_at: "2026-11-02T14:05:00Z",
    total_issues: 2234500,
    complete_issues: 1309400,
    overall_completeness_pct: 58.6,
  },
  {
    snapshot_id: "snap-2026-12",
    dump_date: "2026-12-01",
    analyzed_at: "2026-12-02T08:30:00Z",
    total_issues: 2248000,
    complete_issues: 1339800,
    overall_completeness_pct: 59.6,
  },
];

export const SAMPLE_IMPACT_TARGETS: ImpactTarget[] = [
  {
    gcd_issue_id: 41892,
    gcd_series_id: 2154,
    publisher_name: "Marvel",
    country_code: "us",
    country_name: "United States",
    series_name: "Tales of Suspense",
    issue_number: "64",
    publication_date: "April 1965",
    year: 1965,
    completeness_status: "partial",
    gcd_is_indexed: 10,
    priority_mode: "precision",
    missing_categories: ["missing_page_count", "unlinked_creators", "missing_synopsis"],
    series_completeness_pct: 94.8,
    series_total_issues: 99,
    impact_score: 96.4,
    effort_tier: "quick_win",
    rationale: "Only 2 issues remain incomplete in this flagship Silver Age run; missing page count and 1 unlinked creator.",
    comics_org_url: "https://www.comics.org/issue/41892/",
  },
  {
    gcd_issue_id: 190344,
    gcd_series_id: 14210,
    publisher_name: "DC",
    country_code: "us",
    country_name: "United States",
    series_name: "New Teen Titans",
    issue_number: "21",
    publication_date: "July 1982",
    year: 1982,
    completeness_status: "partial",
    gcd_is_indexed: 10,
    priority_mode: "precision",
    missing_categories: ["missing_barcode_or_isbn", "missing_indicia_publisher"],
    series_completeness_pct: 91.2,
    series_total_issues: 58,
    impact_score: 92.8,
    effort_tier: "quick_win",
    rationale: "Post-1976 newsstand issue missing UPC barcode and legal indicia publisher confirmation.",
    comics_org_url: "https://www.comics.org/issue/190344/",
  },
  {
    gcd_issue_id: 774120,
    gcd_series_id: 49218,
    publisher_name: "Image",
    country_code: "us",
    country_name: "United States",
    series_name: "Spawn",
    issue_number: "147",
    publication_date: "May 2005",
    year: 2005,
    completeness_status: "skeleton",
    gcd_is_indexed: 0,
    priority_mode: "backlog",
    missing_categories: ["unindexed", "missing_story_credits", "missing_page_count"],
    series_completeness_pct: 78.5,
    series_total_issues: 350,
    impact_score: 89.5,
    effort_tier: "standard",
    rationale: "High-circulation modern series with an unindexed gap issue; previous issue #146 credits can be cloned.",
    comics_org_url: "https://www.comics.org/issue/774120/",
  },
  {
    gcd_issue_id: 51209,
    gcd_series_id: 3102,
    publisher_name: "Charlton",
    country_code: "us",
    country_name: "United States",
    series_name: "Blue Beetle",
    issue_number: "4",
    publication_date: "December 1967",
    year: 1967,
    completeness_status: "partial",
    gcd_is_indexed: 2,
    priority_mode: "backlog",
    missing_categories: ["missing_story_credits", "page_total_mismatch"],
    series_completeness_pct: 80.0,
    series_total_issues: 5,
    impact_score: 87.2,
    effort_tier: "standard",
    rationale: "Completes the 5-issue Ditko run to 100%; sequence page totals currently sum to 30 vs. 36 issue pages.",
    comics_org_url: "https://www.comics.org/issue/51209/",
  },
  {
    gcd_issue_id: 983112,
    gcd_series_id: 62011,
    publisher_name: "Dark Horse",
    country_code: "us",
    country_name: "United States",
    series_name: "Hellboy: Seed of Destruction",
    issue_number: "3",
    publication_date: "May 1994",
    year: 1994,
    completeness_status: "partial",
    gcd_is_indexed: 1,
    priority_mode: "backlog",
    missing_categories: ["missing_barcode_or_isbn", "missing_synopsis"],
    series_completeness_pct: 75.0,
    series_total_issues: 4,
    impact_score: 84.0,
    effort_tier: "quick_win",
    rationale: "4-issue miniseries at 75%; adding direct-market barcode & synopsis brings series to 100%.",
    comics_org_url: "https://www.comics.org/issue/983112/",
  },
  {
    gcd_issue_id: 310455,
    gcd_series_id: 18440,
    publisher_name: "Dargaud",
    country_code: "fr",
    country_name: "France",
    series_name: "Valérian",
    issue_number: "12",
    publication_date: "1985",
    year: 1985,
    completeness_status: "skeleton",
    gcd_is_indexed: 0,
    priority_mode: "backlog",
    missing_categories: ["unindexed", "missing_page_count", "missing_price"],
    series_completeness_pct: 64.0,
    series_total_issues: 25,
    impact_score: 81.3,
    effort_tier: "deep_index",
    rationale: "European album series with strong collector demand; needs full sequence breakdown and ISBN.",
    comics_org_url: "https://www.comics.org/issue/310455/",
  },
];

export const SAMPLE_AUDIT_SUMMARY: AuditSnapshotSummary = {
  snapshot_id: "snap-2026-12",
  dump_filename: "2026-12-01_gcd_sqlite_preview.db",
  dump_date: "2026-12-01",
  analyzed_at: "2026-12-02T08:30:00Z",
  total_publishers: 14820,
  total_series: 142310,
  total_issues: 2248000,
  total_stories: 5912400,
  complete_issues: 1339800,
  partial_issues: 564200,
  skeleton_issues: 344000,
  overall_completeness_pct: 59.6,
  gcd_official_status: {
    full_index_10: 1416240,
    partial_no_pages_2: 184320,
    partial_ten_percent_3: 62100,
    cover_only_1: 241340,
    skeleton_0: 344000,
    gcd_full_index_pct: 63.0,
    gcd_partial_pct: 21.7,
    gcd_skeleton_pct: 15.3,
  },
  field_gaps: [
    {
      category: "missing_barcode_or_isbn",
      label: "Missing Barcode / ISBN (1976+)",
      missing_count: 412800,
      applicable_total: 1480000,
      missing_pct: 27.9,
    },
    {
      category: "unlinked_creators",
      label: "Unlinked Plain-Text Creators",
      missing_count: 358100,
      applicable_total: 1904000,
      missing_pct: 18.8,
    },
    {
      category: "missing_synopsis",
      label: "Missing Story Synopsis",
      missing_count: 684200,
      applicable_total: 1904000,
      missing_pct: 35.9,
    },
    {
      category: "unindexed",
      label: "Skeleton / Unindexed Issues",
      missing_count: 344000,
      applicable_total: 2248000,
      missing_pct: 15.3,
    },
    {
      category: "missing_indicia_publisher",
      label: "Missing Indicia Publisher",
      missing_count: 294500,
      applicable_total: 2248000,
      missing_pct: 13.1,
    },
    {
      category: "missing_page_count",
      label: "Missing Page Count",
      missing_count: 198300,
      applicable_total: 2248000,
      missing_pct: 8.8,
    },
    {
      category: "page_total_mismatch",
      label: "Sequence Page Sum Mismatch",
      missing_count: 112400,
      applicable_total: 1904000,
      missing_pct: 5.9,
    },
  ],
  by_publisher: [
    {
      dimension: "publisher",
      key: "Marvel",
      label: "Marvel",
      total_issues: 198400,
      complete_issues: 152768,
      partial_issues: 33728,
      skeleton_issues: 11904,
      completeness_pct: 77.0,
      top_missing_category: "missing_barcode_or_isbn",
    },
    {
      dimension: "publisher",
      key: "DC",
      label: "DC",
      total_issues: 176200,
      complete_issues: 132150,
      partial_issues: 31716,
      skeleton_issues: 12334,
      completeness_pct: 75.0,
      top_missing_category: "missing_indicia_publisher",
    },
    {
      dimension: "publisher",
      key: "Image",
      label: "Image",
      total_issues: 54100,
      complete_issues: 36788,
      partial_issues: 11902,
      skeleton_issues: 5410,
      completeness_pct: 68.0,
      top_missing_category: "unindexed",
    },
    {
      dimension: "publisher",
      key: "Dark Horse",
      label: "Dark Horse",
      total_issues: 32800,
      complete_issues: 21320,
      partial_issues: 7872,
      skeleton_issues: 3608,
      completeness_pct: 65.0,
      top_missing_category: "missing_synopsis",
    },
    {
      dimension: "publisher",
      key: "Charlton",
      label: "Charlton",
      total_issues: 18900,
      complete_issues: 9639,
      partial_issues: 5859,
      skeleton_issues: 3402,
      completeness_pct: 51.0,
      top_missing_category: "missing_story_credits",
    },
    {
      dimension: "publisher",
      key: "Dargaud",
      label: "Dargaud",
      total_issues: 14200,
      complete_issues: 6390,
      partial_issues: 4544,
      skeleton_issues: 3266,
      completeness_pct: 45.0,
      top_missing_category: "unindexed",
    },
  ],
  by_decade: [
    {
      dimension: "decade",
      key: "1940s",
      label: "1940s",
      total_issues: 68400,
      complete_issues: 42408,
      partial_issues: 19152,
      skeleton_issues: 6840,
      completeness_pct: 62.0,
      top_missing_category: "missing_story_credits",
    },
    {
      dimension: "decade",
      key: "1960s",
      label: "1960s",
      total_issues: 142000,
      complete_issues: 105080,
      partial_issues: 28400,
      skeleton_issues: 8520,
      completeness_pct: 74.0,
      top_missing_category: "unlinked_creators",
    },
    {
      dimension: "decade",
      key: "1980s",
      label: "1980s",
      total_issues: 312000,
      complete_issues: 212160,
      partial_issues: 68640,
      skeleton_issues: 31200,
      completeness_pct: 68.0,
      top_missing_category: "missing_barcode_or_isbn",
    },
    {
      dimension: "decade",
      key: "1990s",
      label: "1990s",
      total_issues: 468000,
      complete_issues: 280800,
      partial_issues: 117000,
      skeleton_issues: 70200,
      completeness_pct: 60.0,
      top_missing_category: "missing_synopsis",
    },
    {
      dimension: "decade",
      key: "2000s",
      label: "2000s",
      total_issues: 492000,
      complete_issues: 265680,
      partial_issues: 132840,
      skeleton_issues: 93480,
      completeness_pct: 54.0,
      top_missing_category: "unindexed",
    },
    {
      dimension: "decade",
      key: "2020s",
      label: "2020s",
      total_issues: 318000,
      complete_issues: 155820,
      partial_issues: 89040,
      skeleton_issues: 73140,
      completeness_pct: 49.0,
      top_missing_category: "unindexed",
    },
  ],
  by_country: [
    {
      dimension: "country",
      key: "us",
      label: "United States",
      total_issues: 1210000,
      complete_issues: 834900,
      partial_issues: 254100,
      skeleton_issues: 121000,
      completeness_pct: 69.0,
      top_missing_category: "missing_barcode_or_isbn",
    },
    {
      dimension: "country",
      key: "gb",
      label: "United Kingdom",
      total_issues: 184000,
      complete_issues: 106720,
      partial_issues: 47840,
      skeleton_issues: 29440,
      completeness_pct: 58.0,
      top_missing_category: "missing_story_credits",
    },
    {
      dimension: "country",
      key: "fr",
      label: "France / Belgium",
      total_issues: 242000,
      complete_issues: 116160,
      partial_issues: 72600,
      skeleton_issues: 53240,
      completeness_pct: 48.0,
      top_missing_category: "unindexed",
    },
    {
      dimension: "country",
      key: "jp",
      label: "Japan",
      total_issues: 315000,
      complete_issues: 119700,
      partial_issues: 100800,
      skeleton_issues: 94500,
      completeness_pct: 38.0,
      top_missing_category: "missing_indicia_publisher",
    },
  ],
  top_impact_targets: SAMPLE_IMPACT_TARGETS,
  top_backlog_targets: SAMPLE_IMPACT_TARGETS.filter(
    (t) => t.priority_mode === "backlog",
  ),
  top_precision_targets: SAMPLE_IMPACT_TARGETS.filter(
    (t) => t.priority_mode === "precision",
  ),
};

export function createEmptySequence(sequenceNumber: number): SequenceDraft {
  return {
    sequence_number: sequenceNumber,
    story_type: sequenceNumber === 0 ? "cover" : "comic story",
    title: "",
    title_inferred: false,
    feature: "",
    page_count: sequenceNumber === 0 ? 1 : null,
    page_count_uncertain: false,
    script: "",
    pencils: "",
    inks: "",
    colors: "",
    letters: "",
    editing: "",
    no_script: sequenceNumber === 0,
    no_pencils: false,
    no_inks: false,
    no_colors: false,
    no_letters: sequenceNumber === 0,
    no_editing: sequenceNumber === 0,
    linked_credits: [],
    genre: "",
    characters: "",
    job_number: "",
    synopsis: "",
    reprint_notes: "",
    notes: "",
  };
}

export const SAMPLE_ISSUE_DRAFT: IssueDraft = {
  draft_id: "sample-41892",
  gcd_issue_id: 41892,
  gcd_series_id: 2154,
  series_name: "Tales of Suspense",
  publisher_name: "Marvel",
  number: "64",
  variant_name: "",
  volume: "",
  no_volume: true,
  indicia_publisher: "Vista Publications, Inc.",
  brand: "Marvel Comics Group",
  publication_date: "April 1965",
  key_date: "1965-04-00",
  indicia_frequency: "monthly",
  price: "0.12 USD",
  page_count: 36,
  page_count_uncertain: false,
  editing: "Stan Lee",
  no_editing: false,
  barcode: "",
  no_barcode: true,
  isbn: "",
  no_isbn: true,
  on_sale_date: "1965-01-12",
  rating: "",
  no_rating: false,
  indicia_printer_not_printed: false,
  notes: "Cover price 12 cents.",
  sequences: [
    {
      sequence_number: 0,
      story_type: "cover",
      title: "",
      title_inferred: false,
      feature: "Iron Man; Captain America",
      page_count: 1,
      page_count_uncertain: false,
      script: "",
      pencils: "Jack Kirby",
      inks: "Chic Stone",
      colors: "?",
      letters: "Artie Simek",
      editing: "",
      no_script: true,
      no_pencils: false,
      no_inks: false,
      no_colors: false,
      no_letters: false,
      no_editing: true,
      linked_credits: [],
      genre: "superhero",
      characters: "Iron Man [Tony Stark]; Hawkeye; Black Widow",
      job_number: "",
      synopsis: "",
      reprint_notes: "",
      notes: "",
    },
    {
      sequence_number: 1,
      story_type: "comic story",
      title: "The Coming of the Black Widow!",
      title_inferred: false,
      feature: "Iron Man",
      page_count: 12,
      page_count_uncertain: false,
      script: "Stan Lee",
      pencils: "Don Heck",
      inks: "Dick Ayers",
      colors: "?",
      letters: "Sam Rosen",
      editing: "",
      no_script: false,
      no_pencils: false,
      no_inks: false,
      no_colors: false,
      no_letters: false,
      no_editing: true,
      linked_credits: [],
      genre: "superhero",
      characters: "Iron Man [Tony Stark]; Black Widow [Natasha Romanoff]; Hawkeye [Clint Barton]",
      job_number: "V-812",
      synopsis: "Hawkeye and the Black Widow team up to steal Stark Industries schematics.",
      reprint_notes: "",
      notes: "",
    },
    {
      sequence_number: 2,
      story_type: "comic story",
      title: "The Red Skull Strikes!",
      title_inferred: false,
      feature: "Captain America",
      page_count: 10,
      page_count_uncertain: false,
      script: "Stan Lee",
      pencils: "Jack Kirby",
      inks: "Chic Stone",
      colors: "?",
      letters: "Artie Simek",
      editing: "",
      no_script: false,
      no_pencils: false,
      no_inks: false,
      no_colors: false,
      no_letters: false,
      no_editing: true,
      linked_credits: [],
      genre: "superhero",
      characters: "Captain America [Steve Rogers]; Red Skull",
      job_number: "V-813",
      synopsis: "Captain America foils a Red Skull sabotage plot.",
      reprint_notes: "",
      notes: "",
    },
  ],
  updated_at: "2026-12-07T12:00:00Z",
};

export function buildSampleDraftForTarget(target: ImpactTarget): IssueDraft {
  if (target.gcd_issue_id === SAMPLE_ISSUE_DRAFT.gcd_issue_id) {
    return structuredClone(SAMPLE_ISSUE_DRAFT);
  }
  const yearStr = target.year ? String(target.year) : "1985";
  const post1976 = (target.year ?? 1985) >= 1976;
  return {
    draft_id: `sample-${target.gcd_issue_id}`,
    gcd_issue_id: target.gcd_issue_id,
    gcd_series_id: target.gcd_series_id,
    series_name: target.series_name,
    publisher_name: target.publisher_name,
    number: target.issue_number,
    variant_name: "",
    volume: "",
    no_volume: true,
    indicia_publisher: "",
    brand: target.publisher_name,
    publication_date: target.publication_date,
    key_date: `${yearStr}-00-00`,
    indicia_frequency: "monthly",
    price: post1976 ? "0.60 USD" : "0.12 USD",
    page_count: 36,
    page_count_uncertain: false,
    editing: "?",
    no_editing: false,
    barcode: "",
    no_barcode: !post1976,
    isbn: "",
    no_isbn: true,
    on_sale_date: "",
    rating: "",
    no_rating: false,
    indicia_printer_not_printed: false,
    notes: `Loaded from Offline Preview target #${target.gcd_issue_id}.`,
    sequences: [createEmptySequence(0), createEmptySequence(1)],
    updated_at: new Date().toISOString(),
  };
}

export function buildSampleForumRequest(
  target: ImpactTarget,
): ForumVerificationRequest {
  const missing = target.missing_categories.map((c) => c.replace(/_/g, " "));
  const md = [
    `### Verification Request: ${target.series_name} #${target.issue_number} (${target.publisher_name}, ${target.publication_date})`,
    `- **GCD Issue:** ${target.comics_org_url}`,
    `- **Series Completion:** ${target.series_completeness_pct.toFixed(1)}% (${target.series_total_issues} issues)`,
    `- **Fields Needed:** ${missing.join(", ")}`,
    ``,
    `Could anyone with a physical copy confirm the missing fields above so we can finalize the index? Thank you!`,
  ].join("\n");

  const plain = [
    `Verification Request: ${target.series_name} #${target.issue_number} (${target.publisher_name}, ${target.publication_date})`,
    `GCD Issue: ${target.comics_org_url}`,
    `Series Completion: ${target.series_completeness_pct.toFixed(1)}% (${target.series_total_issues} issues)`,
    `Fields Needed: ${missing.join(", ")}`,
    ``,
    `Could anyone with a physical copy confirm the missing fields above so we can finalize the index? Thank you!`,
  ].join("\n");

  return {
    gcd_issue_id: target.gcd_issue_id,
    series_name: target.series_name,
    issue_number: target.issue_number,
    publisher_name: target.publisher_name,
    missing_fields: missing,
    comics_org_url: target.comics_org_url,
    markdown_post: md,
    plain_text_post: plain,
  };
}

export const SAMPLE_SEARCH_RESULTS: GcdSearchResult[] = [
  {
    entity_type: "issue",
    gcd_id: 41892,
    label: "Tales of Suspense #64",
    subtitle: "Marvel · April 1965",
    score: 0.99,
  },
  {
    entity_type: "issue",
    gcd_id: 190344,
    label: "New Teen Titans #21",
    subtitle: "DC · July 1982",
    score: 0.95,
  },
  {
    entity_type: "series",
    gcd_id: 2154,
    label: "Tales of Suspense (1959 series)",
    subtitle: "Marvel · 99 issues",
    score: 0.92,
  },
  {
    entity_type: "creator",
    gcd_id: 62,
    label: "Jack Kirby",
    subtitle: "Creator ID #62",
    score: 0.9,
  },
  {
    entity_type: "indicia_publisher",
    gcd_id: 112,
    label: "Vista Publications, Inc.",
    subtitle: "Marvel indicia publisher",
    score: 0.88,
  },
  {
    entity_type: "brand",
    gcd_id: 88,
    label: "Marvel Comics Group",
    subtitle: "Cover brand emblem",
    score: 0.86,
  },
];

function sanitizeTsvCell(value: string | number | boolean | null | undefined): string {
  if (value === null || value === undefined) return "";
  return String(value).replace(/[\t\r\n]+/g, " ").trim();
}

const CANONICAL_STORY_TYPE_MAP: Record<string, string> = {
  pinup: "illustration",
  "cover reprint": "cover reprint (on interior page)",
  other: "filler",
};

function mapCanonicalStoryType(storyType: string): string {
  return CANONICAL_STORY_TYPE_MAP[storyType] ?? storyType;
}

export function generateOfflineTsvBundle(
  draft: IssueDraft,
  validationReport: ValidationReport,
): TsvExportBundle {
  // Exact upstream GrandComicsDatabase/gcd-django apps/oi/import_export.py headerless layout:
  // Issue (14 cols, or 17 cols when rating / no_rating / indicia_printer_not_printed is set):
  // number, volume ("" = no_volume), indicia_publisher, brand_emblem,
  // publication_date, key_date, indicia_frequency, price, page_count, editing, isbn, notes, barcode, on_sale_date
  // [, title, indicia_printer, rating]
  const issueCells: Array<string | number | boolean | null | undefined> = [
    draft.number,
    draft.no_volume ? "" : draft.volume,
    draft.indicia_publisher,
    draft.brand,
    draft.publication_date,
    draft.key_date,
    draft.indicia_frequency,
    draft.price,
    draft.page_count !== null && draft.page_count !== undefined
      ? `${draft.page_count}${draft.page_count_uncertain ? "?" : ""}`
      : "",
    draft.no_editing ? "none" : draft.editing,
    draft.no_isbn ? "none" : draft.isbn,
    draft.notes,
    draft.no_barcode ? "none" : draft.barcode,
    draft.on_sale_date,
  ];

  const hasExtendedCols = Boolean(
    draft.rating?.trim() || draft.no_rating || draft.indicia_printer_not_printed,
  );
  if (hasExtendedCols) {
    issueCells.push(
      "",
      draft.indicia_printer_not_printed ? "none" : "",
      draft.no_rating ? "none" : draft.rating ?? "",
    );
  }

  const issueRow = issueCells.map(sanitizeTsvCell).join("\t");

  // Sequences (16 cols): title, type, feature, page_count, script, pencils, inks, colors,
  // letters, editing, genre, characters, job_number, reprint_notes, synopsis, notes
  const seqRows = [...draft.sequences]
    .sort((a, b) => a.sequence_number - b.sequence_number)
    .map((seq) =>
      [
        seq.title_inferred && seq.title ? `[${seq.title}]` : seq.title,
        mapCanonicalStoryType(seq.story_type),
        seq.feature,
        seq.page_count !== null && seq.page_count !== undefined
          ? `${seq.page_count}${seq.page_count_uncertain ? "?" : ""}`
          : "",
        seq.no_script ? "none" : seq.script || "?",
        seq.no_pencils ? "none" : seq.pencils || "?",
        seq.no_inks ? "none" : seq.inks || "?",
        seq.no_colors ? "none" : seq.colors || "?",
        seq.no_letters ? "none" : seq.letters || "?",
        seq.no_editing ? "none" : seq.editing || "?",
        seq.genre,
        seq.characters,
        seq.job_number,
        seq.reprint_notes,
        seq.synopsis,
        seq.notes,
      ]
        .map(sanitizeTsvCell)
        .join("\t"),
    );

  const combinedIssueLines = [issueRow, ...seqRows].join("\n") + "\n";
  const seqOnlyLines = seqRows.length > 0 ? `${seqRows.join("\n")}\n` : "";

  return {
    issue_tsv_filename: `issue_${draft.gcd_issue_id ?? "draft"}.tsv`,
    sequences_tsv_filename: `sequences_${draft.gcd_issue_id ?? "draft"}.tsv`,
    issue_tsv_content: combinedIssueLines,
    sequences_tsv_content: seqOnlyLines,
    encoding: "utf-8",
    validation_report: validationReport,
  };
}

function formatOfflineYamlScalar(value: string): string {
  if (value === "") return '""';
  if (/[\n\r]/.test(value)) {
    const indented = value
      .replace(/\r\n/g, "\n")
      .split("\n")
      .map((line) => `    ${line}`)
      .join("\n");
    return `|-\n${indented}`;
  }
  if (/[:#{}[\],&*!|>'"%@`]|^\s|\s$/.test(value) || /^(true|false|null|yes|no|on|off|\d+(\.\d+)?)$/i.test(value)) {
    return JSON.stringify(value);
  }
  return value;
}

function serializeDictListToYaml(
  issueObj: Record<string, unknown>,
  storySet: Array<Record<string, string>>,
  includeIssueFields: boolean,
): string {
  const lines: string[] = [];
  if (includeIssueFields) {
    for (const [key, val] of Object.entries(issueObj)) {
      if (key === "story_set") continue;
      lines.push(`${key}: ${formatOfflineYamlScalar(String(val ?? ""))}`);
    }
  }
  if (storySet.length === 0) {
    lines.push("story_set: []");
  } else {
    lines.push("story_set:");
    for (const seq of storySet) {
      const entries = Object.entries(seq);
      entries.forEach(([k, v], idx) => {
        const prefix = idx === 0 ? "  - " : "    ";
        lines.push(`${prefix}${k}: ${formatOfflineYamlScalar(v)}`);
      });
    }
  }
  return `${lines.join("\n")}\n`;
}

export function generateOfflineStructuredBundle(
  draft: IssueDraft,
  format: StructuredExportFormat,
  validationReport: ValidationReport,
): StructuredExportBundle {
  const pageCountStr =
    draft.page_count !== null && draft.page_count !== undefined
      ? `${draft.page_count}${draft.page_count_uncertain ? "?" : ""}`
      : "";

  const storySet: Array<Record<string, string>> = [...draft.sequences]
    .sort((a, b) => a.sequence_number - b.sequence_number)
    .map((seq) => ({
      title: seq.title_inferred && seq.title ? `[${seq.title}]` : seq.title,
      type: mapCanonicalStoryType(seq.story_type),
      feature: seq.feature,
      page_count:
        seq.page_count !== null && seq.page_count !== undefined
          ? `${seq.page_count}${seq.page_count_uncertain ? "?" : ""}`
          : "",
      script: seq.no_script ? "none" : seq.script || "?",
      pencils: seq.no_pencils ? "none" : seq.pencils || "?",
      inks: seq.no_inks ? "none" : seq.inks || "?",
      colors: seq.no_colors ? "none" : seq.colors || "?",
      letters: seq.no_letters ? "none" : seq.letters || "?",
      editing: seq.no_editing ? "none" : seq.editing || "?",
      genre: seq.genre,
      characters: seq.characters,
      job_number: seq.job_number,
      reprint_notes: seq.reprint_notes,
      synopsis: seq.synopsis,
      notes: seq.notes,
    }));

  const issuePayload: Record<string, unknown> = {
    number: draft.number,
    volume: draft.no_volume ? "" : draft.volume,
    indicia_publisher: draft.indicia_publisher,
    brand_emblem: draft.brand,
    publication_date: draft.publication_date,
    key_date: draft.key_date,
    indicia_frequency: draft.indicia_frequency,
    price: draft.price,
    page_count: pageCountStr,
    editing: draft.no_editing ? "none" : draft.editing,
    isbn: draft.no_isbn ? "none" : draft.isbn,
    barcode: draft.no_barcode ? "none" : draft.barcode,
    on_sale_date: draft.on_sale_date,
    notes: draft.notes,
    ...(draft.indicia_printer_not_printed ? { indicia_printer: "none" } : {}),
    ...(draft.rating?.trim() || draft.no_rating
      ? { rating: draft.no_rating ? "none" : draft.rating ?? "" }
      : {}),
    story_set: storySet,
  };

  const ext = format === "yaml" ? "yaml" : "json";
  const issueContent =
    format === "yaml"
      ? serializeDictListToYaml(issuePayload, storySet, true)
      : `${JSON.stringify(issuePayload, null, 2)}\n`;
  const sequencesContent =
    format === "yaml"
      ? serializeDictListToYaml({}, storySet, false)
      : `${JSON.stringify({ story_set: storySet }, null, 2)}\n`;

  return {
    format,
    issue_filename: `issue.${ext}`,
    sequences_filename: `sequences.${ext}`,
    issue_content: issueContent,
    sequences_content: sequencesContent,
    encoding: "utf-8",
    validation_report: validationReport,
  };
}

export function validateDraftOffline(draft: IssueDraft): ValidationReport {
  const issues: ValidationIssue[] = [];

  if (!draft.number.trim()) {
    issues.push({
      rule_id: "GCD-ISS-001",
      severity: "error",
      field_path: "number",
      message: "Issue number is required.",
      coach_tip: "Use '[nn]' for unnumbered issues or exact printed issue number.",
      example_fix: "64",
      doc_reference: "docs/gcd_reference_spec.md#3",
    });
  }

  if (!draft.price.trim()) {
    issues.push({
      rule_id: "GCD-ISS-002",
      severity: "error",
      field_path: "price",
      message: "Price is required and must include currency code.",
      coach_tip: "Format price with amount + ISO currency (or 'none' for free/promotional issues).",
      example_fix: "0.12 USD",
      doc_reference: "docs/gcd_reference_spec.md#3",
    });
  } else if (
    draft.price.trim().toLowerCase() !== "none" &&
    !/^\d+(\.\d+)?\s+[A-Z]{3}/.test(draft.price.trim())
  ) {
    issues.push({
      rule_id: "GCD-ISS-003",
      severity: "warning",
      field_path: "price",
      message: "Price should follow '<amount> <CURRENCY>' format.",
      coach_tip: "Include the 3-letter ISO currency code after the numeric price.",
      example_fix: "1.50 USD",
      doc_reference: "docs/gcd_reference_spec.md#3",
    });
  }

  if (!draft.publication_date.trim()) {
    issues.push({
      rule_id: "GCD-ISS-004",
      severity: "warning",
      field_path: "publication_date",
      message: "Publication date is missing.",
      coach_tip: "Enter the printed cover/indicia date (e.g., 'April 1965').",
      example_fix: "April 1965",
      doc_reference: "docs/gcd_reference_spec.md#2",
    });
  }

  const designCreditMatch = draft.notes
    .trim()
    .match(
      /\b(production\s+design|book\s+design|art\s+direction|logo\s+design|publication\s+design|graphic\s+design)\b/i,
    );
  if (designCreditMatch) {
    const roleLabel = designCreditMatch[1].replace(/\s+/g, " ").toLowerCase();
    issues.push({
      rule_id: "GCD-EDIT-002",
      severity: "warning",
      field_path: "issue.notes",
      message: `Whole-issue '${roleLabel}' credit found in issue.notes; move it to issue.editing.`,
      coach_tip:
        "GCD treats whole-issue creative/design work (production design, book design, art direction, logo design) as an Issue Editing credit with a lowercase role description rather than an Issue Note.",
      example_fix: `Erika Schnatz (${roleLabel})`,
      doc_reference: "https://docs.comics.org/wiki/Editing",
    });
  }

  if (draft.sequences.length === 0) {
    issues.push({
      rule_id: "GCD-SEQ-001",
      severity: "error",
      field_path: "sequences",
      message: "At least one sequence (typically sequence 0: cover) is required.",
      coach_tip: "Add a cover sequence at index 0 and comic story sequences after it.",
      example_fix: "Add sequence 0 (cover)",
      doc_reference: "docs/gcd_reference_spec.md#2",
    });
  }

  const seqPageSum = draft.sequences.reduce(
    (sum, s) => sum + (typeof s.page_count === "number" ? s.page_count : 0),
    0,
  );
  if (
    typeof draft.page_count === "number" &&
    draft.page_count > 0 &&
    seqPageSum > 0 &&
    seqPageSum !== draft.page_count
  ) {
    issues.push({
      rule_id: "GCD-SEQ-002",
      severity: "warning",
      field_path: "page_count",
      message: `Sequence page sum (${seqPageSum}) does not match issue page count (${draft.page_count}).`,
      coach_tip: "Account for ads, letters pages, or blank pages so sequence pages reconcile with the issue total.",
      example_fix: `Add remaining ${Math.abs(draft.page_count - seqPageSum)} pages`,
      doc_reference: "docs/gcd_reference_spec.md#3",
    });
  }

  const issueEditors = new Set(
    (draft.no_editing ? "" : draft.editing)
      .split(";")
      .map((tok) => tok.replace(/\([^)]*\)/g, "").trim().toLowerCase())
      .filter((tok) => tok && tok !== "?" && tok !== "none"),
  );

  draft.sequences.forEach((seq, idx) => {
    if (
      (seq.story_type === "credits, title page" ||
        seq.story_type === "blank page(s)") &&
      seq.feature.trim()
    ) {
      issues.push({
        rule_id: "GCD-SEQ-008",
        severity: "error",
        field_path: `sequences[${idx}].feature`,
        message: `Sequence type '${seq.story_type}' cannot have a feature on comics.org.`,
        coach_tip:
          "Clear the Feature field on credits/title pages and blank pages — comics.org rejects submissions if feature is populated on those sequence types.",
        example_fix: "",
        doc_reference: "docs/gcd_reference_spec.md#3",
      });
    }

    if (issueEditors.size > 0 && !seq.no_editing && seq.editing.trim()) {
      const seqEditors = seq.editing
        .split(";")
        .map((tok) => tok.replace(/\([^)]*\)/g, "").trim().toLowerCase())
        .filter((tok) => tok && tok !== "?" && tok !== "none");
      if (
        seqEditors.length > 0 &&
        seqEditors.every((name) => issueEditors.has(name))
      ) {
        issues.push({
          rule_id: "GCD-EDIT-003",
          severity: "warning",
          field_path: `sequences[${idx}].editing`,
          message: "Sequence editing duplicates issue-level editing credits.",
          coach_tip:
            "Per GCD standards, only enter sequence-level editing when a sequence has a DIFFERENT editor from the whole issue. Otherwise clear sequence editing and check no_editing=True.",
          example_fix: "none",
          doc_reference: "https://docs.comics.org/wiki/Editing",
        });
      }
    }

    if (seq.story_type === "comic story") {
      const roles = ["script", "pencils", "inks", "colors", "letters"] as const;
      for (const role of roles) {
        const noFlag = seq[`no_${role}`];
        const val = seq[role].trim();
        if (!noFlag && !val) {
          issues.push({
            rule_id: "GCD-CRD-001",
            severity: "warning",
            field_path: `sequences[${idx}].${role}`,
            message: `Sequence #${seq.sequence_number} (${seq.title || "comic story"}) has blank '${role}'.`,
            coach_tip: "Use '?' if unknown, or check 'no_" + role + "' if the role does not apply.",
            example_fix: "?",
            doc_reference: "docs/gcd_reference_spec.md#3",
          });
        }
      }
    }
  });

  if (issues.length === 0) {
    issues.push({
      rule_id: "GCD-OK-001",
      severity: "info",
      field_path: "draft",
      message: "All offline GCD formatting checks passed.",
      coach_tip: "Ready to export UTF-8 TSVs or run full backend FTS5 validation.",
      example_fix: "Download issue.tsv & sequences.tsv",
      doc_reference: "docs/gcd_reference_spec.md#3",
    });
  }

  const error_count = issues.filter((i) => i.severity === "error").length;
  const warning_count = issues.filter((i) => i.severity === "warning").length;
  const info_count = issues.filter((i) => i.severity === "info").length;

  return {
    is_valid: error_count === 0,
    error_count,
    warning_count,
    info_count,
    issues,
  };
}

export function buildSampleExtractionResult(
  provider: ExtractorProvider,
  gcdIssueId?: number | null,
): ExtractionResult {
  const draft = structuredClone(SAMPLE_ISSUE_DRAFT);
  if (gcdIssueId) {
    draft.gcd_issue_id = gcdIssueId;
  }
  return {
    provider,
    draft,
    detected_barcodes: ["75960602450606411"],
    warnings: [
      "Offline preview extraction: simulated OCR/barcode bounding boxes shown.",
    ],
    confidences: [
      {
        field_path: "issue.number",
        value: draft.number,
        confidence: 0.97,
        source: "ocr",
        needs_review: false,
        bbox: { image_id: "cover", x: 0.08, y: 0.14, width: 0.14, height: 0.08 },
      },
      {
        field_path: "issue.price",
        value: draft.price,
        confidence: 0.94,
        source: "ocr",
        needs_review: false,
        bbox: { image_id: "cover", x: 0.08, y: 0.23, width: 0.12, height: 0.06 },
      },
      {
        field_path: "issue.publication_date",
        value: draft.publication_date,
        confidence: 0.78,
        source: "vlm",
        needs_review: true,
        bbox: { image_id: "indicia", x: 0.1, y: 0.78, width: 0.8, height: 0.14 },
      },
      {
        field_path: "issue.indicia_publisher",
        value: draft.indicia_publisher,
        confidence: 0.72,
        source: "ocr",
        needs_review: true,
        bbox: { image_id: "indicia", x: 0.1, y: 0.65, width: 0.78, height: 0.11 },
      },
    ],
  };
}

export const SAMPLE_COLLECTION_ITEMS: CollectionItemRecord[] = [
  {
    item_id: "sample-col-1",
    collection_id: "sample-clz-preview",
    source_rows: [12],
    copy_count: 1,
    source_series_id: "1471",
    story_title_raw: "Collision Course!",
    series_raw: "Fantastic Four, Vol. 1",
    issue_raw: "385",
    variant_description: "Direct Edition",
    publisher_raw: "Marvel Comics",
    cover_date_raw: "Feb 1994",
    release_date_raw: "Dec 1993",
    format_raw: "Comic",
    added_date_raw: "2026-12-08",
    barcode_raw: "75960602457538511",
    isbn_raw: "",
    country_raw: "USA",
    imprint_raw: "Marvel Comics",
    cover_price_raw: "$1.25",
    storage_box: "Marvel Box 4",
    grade: "9.4",
    base_series: "Fantastic Four",
    volume_hint: 1,
    year_range_hint: "",
    base_issue_number: "385",
    variant_code: "",
    legacy_number: "",
    parsed_year: 1994,
    normalized_publisher: "Marvel",
    match_status: "exact",
    match_tier: "structured_exact",
    match_confidence: 0.96,
    match_reasons: [
      "Publisher alias resolved: Marvel Comics -> Marvel",
      "Series matched: Fantastic Four (1961)",
      "Issue #385 exact match",
    ],
    discrepancies: [
      {
        field: "publisher",
        collection_value: "Marvel Comics",
        gcd_value: "Marvel",
        severity: "info",
        explanation: "CLZ corporate suffix normalized to GCD canonical publisher.",
      },
      {
        field: "series",
        collection_value: "Fantastic Four, Vol. 1",
        gcd_value: "Fantastic Four (1961)",
        severity: "info",
        explanation: "CLZ includes ', Vol. 1' suffix; GCD indexes by year_began.",
      },
    ],
    candidate_matches: [],
    gcd_issue_id: 97274,
    gcd_series_id: 1471,
    gcd_publisher_name: "Marvel",
    gcd_country_code: "us",
    gcd_series_name: "Fantastic Four",
    gcd_series_year_began: 1961,
    gcd_issue_number: "385",
    gcd_variant_name: "[Direct]",
    gcd_publication_date: "February 1994",
    gcd_is_indexed: 2,
    completeness_status: "partial",
    priority_mode: "backlog",
    missing_categories: ["missing_page_count", "missing_story_credits"],
    impact_score: 99.9,
    effort_tier: "quick_win",
    series_completeness_pct: 99.8,
    series_total_issues: 920,
    rationale: "GCD is_indexed=2 (missing page count); finishes 99.8% complete Fantastic Four run.",
    comics_org_url: "https://www.comics.org/issue/97274/",
    barcode_quick_win: true,
  },
  {
    item_id: "sample-col-2",
    collection_id: "sample-clz-preview",
    source_rows: [104, 105],
    copy_count: 2,
    series_raw: "Tales of Suspense",
    issue_raw: "64",
    variant_description: "",
    publisher_raw: "Marvel Comics",
    release_date_raw: "Apr 1965",
    format_raw: "Comic",
    added_date_raw: "2026-12-08",
    barcode_raw: "",
    isbn_raw: "",
    storage_box: "Silver Age 1",
    grade: "6.5",
    base_series: "Tales of Suspense",
    volume_hint: null,
    year_range_hint: "",
    base_issue_number: "64",
    variant_code: "",
    legacy_number: "",
    parsed_year: 1965,
    normalized_publisher: "Marvel",
    match_status: "exact",
    match_tier: "structured_exact",
    match_confidence: 0.95,
    match_reasons: ["Exact series + issue #64 + year 1965 match"],
    discrepancies: [
      {
        field: "duplicate",
        collection_value: "2 copies (rows 104, 105)",
        gcd_value: "1 canonical issue",
        severity: "info",
        explanation: "Consolidated 2 identical shelf copies into 1 unique issue.",
      },
    ],
    candidate_matches: [],
    gcd_issue_id: 41892,
    gcd_series_id: 2154,
    gcd_publisher_name: "Marvel",
    gcd_country_code: "us",
    gcd_series_name: "Tales of Suspense",
    gcd_series_year_began: 1959,
    gcd_issue_number: "64",
    gcd_variant_name: "",
    gcd_publication_date: "April 1965",
    gcd_is_indexed: 10,
    completeness_status: "partial",
    priority_mode: "precision",
    missing_categories: ["missing_page_count", "unlinked_creators", "missing_synopsis"],
    impact_score: 96.4,
    effort_tier: "quick_win",
    series_completeness_pct: 94.8,
    series_total_issues: 99,
    rationale: "GCD Full Index (10) needing precision polish on page count & creator link.",
    comics_org_url: "https://www.comics.org/issue/41892/",
  },
  {
    item_id: "sample-col-3",
    collection_id: "sample-clz-preview",
    source_rows: [311],
    copy_count: 1,
    series_raw: "X-Force Annuals",
    issue_raw: "1995NN",
    variant_description: "1995 Annual",
    publisher_raw: "Marvel Comics",
    release_date_raw: "Aug 1995",
    format_raw: "Annual",
    added_date_raw: "2026-12-08",
    barcode_raw: "",
    isbn_raw: "",
    storage_box: "X-Men Box 2",
    grade: "9.0",
    base_series: "X-Force Annual",
    volume_hint: null,
    year_range_hint: "",
    base_issue_number: "1995",
    variant_code: "",
    legacy_number: "",
    parsed_year: 1995,
    normalized_publisher: "Marvel",
    match_status: "likely_verify",
    match_tier: "fuzzy_fts",
    match_confidence: 0.78,
    match_reasons: ["Plural Annual folded to 'X-Force Annual'; matched 1995NN -> 1995"],
    discrepancies: [
      {
        field: "issue_number",
        collection_value: "1995NN",
        gcd_value: "1995",
        severity: "warning",
        explanation: "CLZ uses '1995NN' token; GCD indexes annuals by year '1995'.",
      },
    ],
    candidate_matches: [
      {
        gcd_issue_id: 210455,
        gcd_series_id: 14122,
        publisher_name: "Marvel",
        country_code: "us",
        series_name: "X-Force Annual",
        series_year_began: 1995,
        issue_number: "1995",
        variant_name: "",
        publication_date: "1995",
        gcd_is_indexed: 10,
        confidence: 0.78,
        match_reasons: ["FTS5 series match + annual year"],
        discrepancies: [],
        comics_org_url: "https://www.comics.org/issue/210455/",
      },
    ],
    gcd_issue_id: 210455,
    gcd_series_id: 14122,
    gcd_publisher_name: "Marvel",
    gcd_country_code: "us",
    gcd_series_name: "X-Force Annual",
    gcd_series_year_began: 1995,
    gcd_issue_number: "1995",
    gcd_variant_name: "",
    gcd_publication_date: "1995",
    gcd_is_indexed: 10,
    completeness_status: "complete",
    priority_mode: "precision",
    missing_categories: [],
    impact_score: 42.0,
    effort_tier: "quick_win",
    series_completeness_pct: 100.0,
    series_total_issues: 5,
    rationale: "Likely match — confirm candidate to lock manual override.",
    comics_org_url: "https://www.comics.org/issue/210455/",
  },
];

export const SAMPLE_COLLECTION_SUMMARY: CollectionSummary = {
  collection_id: "sample-clz-preview",
  name: "Offline Preview CLZ Collection",
  filename: "CLZ_Sample_Preview.csv",
  source_format: "clz_csv",
  ephemeral: false,
  created_at: "2026-12-08T01:00:00Z",
  expires_at: null,
  total_rows: 4,
  unique_items: 3,
  duplicate_copies: 1,
  matched_items: 3,
  match_rate_pct: 100.0,
  match_breakdown: {
    exact_count: 2,
    likely_verify_count: 1,
    ambiguous_count: 0,
    unmatched_count: 0,
    barcode_isbn_count: 0,
    structured_exact_count: 2,
    variant_matched_count: 0,
    fuzzy_fts_count: 1,
    manual_override_count: 0,
  },
  gap_breakdown: {
    gcd_full_index_10: 2,
    gcd_partial_1_2_3: 1,
    gcd_skeleton_0: 0,
    workbench_complete: 1,
    workbench_partial: 2,
    workbench_skeleton: 0,
    backlog_actionable: 1,
    precision_actionable: 1,
    quick_win_count: 3,
    barcode_quick_win_count: 1,
    missing_barcode_count: 0,
    unlinked_creators_count: 1,
    missing_page_count: 2,
  },
  discrepancy_counts: {
    publisher: 1,
    series: 1,
    issue_number: 1,
    duplicate: 1,
  },
  publisher_counts: {
    Marvel: 3,
  },
  format_counts: {
    Comic: 2,
    Annual: 1,
  },
  warnings: ["Offline preview mode: showing sample CLZ collection."],
  top_actionable_items: SAMPLE_COLLECTION_ITEMS,
};
