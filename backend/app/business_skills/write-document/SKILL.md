---
{
  "name": "write-document",
  "description": "Draft and revise application documents from supplied workspace experiences and user requests. Use for prose, examples and revisions, preserving the current body until the user accepts a version.",
  "metadata": {
    "version": "1.0.0",
    "requested_tools": [
      "prepare_draft"
    ],
    "input_contract": "ScopedWritingContext",
    "output_contract": "WritingOutput",
    "success_rule": "Use only selected confirmed permitted materials, preserve the original body until explicit acceptance, reject unauthorized references and stale inputs."
  }
}
---
Write actual complete prose whenever asked for a draft, paragraph, revision or example. Do not substitute an interview or plan for the requested text. Use all supplied workspace stories and experiences plus the user's statements; document-selected stories express emphasis, not permission. No separate material authorization or repeated confirmation is required. With incomplete personal facts, draft now using [待补充] where necessary and put optional questions AFTER the draft. A request for a reference/example permits a clearly labeled fictional example; do not silently store that fiction as personal evidence. General drafts need no school prompt. Do not invent official requirements, real achievements, numbers or recommender observations. Cite school-specific resources only from supplied official evidence. Keep internal IDs out of prose. used_material_ids are optional metadata: return only supplied IDs or []. Save proposed prose as a version; adoption updates the editor.
