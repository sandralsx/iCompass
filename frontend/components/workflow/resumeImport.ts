const numericPaths = new Set([
  'education.gpa.value', 'education.gpa.scale',
  'education.average_score.value', 'education.average_score.scale',
  'language.IELTS', 'language.TOEFL', 'standardized_test.GRE', 'standardized_test.GMAT',
]);
const text = (value: unknown) => typeof value === 'string' ? value.trim().replace(/\s+/g, ' ') : value;

export function normalizeResumeField(path: string, value: unknown): any {
  if (numericPaths.has(path)) {
    if (value == null || (typeof value === 'string' && !value.trim())) return null;
    if (typeof value === 'number' || typeof value === 'string' && /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(value.trim())) {
      const number = Number(value);
      if (Number.isFinite(number)) return number;
    }
  }
  if (path === 'education.courses') {
    let items = value;
    if (typeof items === 'string') {
      try { const parsed: unknown = JSON.parse(items); if (Array.isArray(parsed)) items = parsed; } catch { /* Plain course lists are also accepted. */ }
    }
    if (typeof items === 'string') items = items.split(/[,，、;；\n]+/);
    if (Array.isArray(items)) return [...new Set(items.map(text).filter(v => typeof v === 'string' && v))];
  }
  return text(value);
}

export function sameResumeField(path: string, current: unknown, incoming: unknown): boolean {
  const a = normalizeResumeField(path, current), b = normalizeResumeField(path, incoming);
  if (path === 'education.courses' && Array.isArray(a) && Array.isArray(b)) return JSON.stringify([...a].sort()) === JSON.stringify([...b].sort());
  return JSON.stringify(a) === JSON.stringify(b);
}

export function resumeFieldConflict(path: string, current: unknown, incoming: unknown): boolean {
  const old = normalizeResumeField(path, current);
  return old != null && old !== '' && (!Array.isArray(old) || old.length > 0) && !sameResumeField(path, current, incoming);
}

export function isBlankNewExperience(entry: {id?: string; data: Record<string, any>}): boolean {
  if (entry.id || Object.keys(entry.data.source ?? {}).length) return false;
  return ['title', 'organization', 'start', 'end', 'role', 'description', 'contribution', 'team_result'].every(key => !String(entry.data[key] ?? '').trim());
}

export function sameResumeExperience(a: Record<string, any>, b: Record<string, any>): boolean {
  const key = (value: unknown) => String(text(value) ?? '').toLowerCase();
  return key(a.title) === key(b.title) && key(a.organization) === key(b.organization);
}

export function resumeExperienceChange(existing: {data: Record<string, any>}[], incoming: Record<string, any>): 'new' | 'updated' | 'unchanged' {
  const prior = existing.find(row => sameResumeExperience(row.data, incoming));
  if (!prior) return 'new';
  return ['description', 'contribution', 'team_result', 'role', 'start', 'end'].some(key => incoming[key] != null && incoming[key] !== '' && text(prior.data[key]) !== text(incoming[key])) ? 'updated' : 'unchanged';
}
