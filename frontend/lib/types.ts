export type Source = { id: string; url: string; title: string; entry_year: number | null; entry_term: string | null; observed_at: string };
export type Fact = { id: string; key: string; label: string; value: string | null; required: boolean; status: "reviewed" | "needs_review" | "conflict" | "not_found"; evidence_note: string | null; reviewed_at: string | null; source: Source | null };
export type Program = { id: string; university: string; title: string; degree: string; location: string; field: string; entry_year: number; entry_term: string; official_url: string; facts: Fact[]; coverage_note: string };
export type Task = { id: string; title: string; kind: string; completed: boolean };
export type Application = { id: string; program: Program; status: string; created_at: string; tasks: Task[] };
export type MaterialStatus = "unknown" | "not_started" | "preparing" | "ready";
export type MaterialKey = "resume" | "transcript" | "statement" | "recommendations" | "video_essay" | "coding_assessment";
export type Profile = Record<MaterialKey, MaterialStatus> & { display_name: string; undergraduate_major: string; interests: string; gpa: number | null; gpa_scale: number; toefl: number | null; ielts: number | null };
export type Gap = { key: string; label: string; requirement: string | null; fact_id: string; evidence_status: string; status: "met" | "partial" | "unmet" | "information_needed" | "not_required"; reason: string };

export const materialLabels: Record<MaterialKey, string> = {
  resume: "Resume / CV", transcript: "Transcripts", statement: "Statement of purpose",
  recommendations: "Recommendation letters", video_essay: "Video essay", coding_assessment: "Coding assessment",
};
export const statusLabels = { reviewed: "Reviewed", needs_review: "Needs review", conflict: "Source conflict", not_found: "Not researched" };
export const cycle = (p: Program) => `${p.entry_term.charAt(0).toUpperCase() + p.entry_term.slice(1)} ${p.entry_year}`;
