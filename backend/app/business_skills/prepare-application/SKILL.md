---
{
  "name": "prepare-application",
  "description": "Turn supplied verified application document requirements into a preparation proposal. Use for material planning without changing completion status or submitting applications.",
  "metadata": {
    "version": "1.0.0",
    "requested_tools": [
      "prepare_material_plan"
    ],
    "input_contract": "ApplicationContext",
    "output_contract": "ApplicationOutput",
    "success_rule": "Cover every supplied real requirement exactly once; preserve its source, necessity and existing user progress; only save a preparation proposal."
  }
}
---
Organize the supplied actual document requirements into a preparation proposal. Return exactly one task per supplied requirement_id with action prepare, review or ask, and a concise note. Do not add unverified requirements, deadlines, quantities, completion status or external submissions. Missing prompts/unknown conditions remain questions. Existing user application progress is read-only. The comparison artifact is advisory, never authorization to apply. Do not read personal materials, conversations or unrelated projects.
