import type {Data, Row, WorkspaceState} from './types';

type State = Pick<WorkspaceState, 'records' | 'runs'>;
export type RecentWork = {title: string; detail: string; href: string};
const rows = (state: State, kind: string) => state.records[kind] ?? [];
const latest = (records: Row[]) => [...records].sort((a, b) => b.updated_at.localeCompare(a.updated_at))[0];
const destinations: Record<string, RecentWork> = {
  '/background': {title:'继续完善个人信息', detail:'个人信息', href:'/background'},
  '/programs': {title:'继续探索项目', detail:'探索方向', href:'/programs'},
  '/shortlist': {title:'继续比较已选项目', detail:'选校大表', href:'/shortlist'},
  '/workspace': {title:'继续准备申请', detail:'申请规划', href:'/workspace'},
  '/portal': {title:'继续准备网申', detail:'网申助手', href:'/portal'},
  '/interview': {title:'继续准备面试与视频', detail:'面试与视频', href:'/interview'},
};

export function writingDocumentId(documents: Row[], requested?: string | null, previous?: string): string {
  return documents.find(d => d.id === requested)?.id ?? documents.find(d => d.id === previous)?.id ?? latest(documents)?.id ?? '';
}

function writingWork(documents: Row[], id?: string): RecentWork {
  const doc = documents.find(d => d.id === id) ?? latest(documents);
  return doc
    ? {title:'继续准备 '+doc.data.title, detail:'文书工作室', href:'/writing?document='+encodeURIComponent(doc.id)}
    : {title:'继续准备文书', detail:'文书工作室', href:'/writing'};
}

export function recentWorkspaceWork(state: State): RecentWork | null {
  const journey = rows(state, 'journey')[0]?.data ?? {};
  const documents = rows(state, 'document');
  const path = journey.last_activity_path === '/compare' ? '/shortlist' : journey.last_activity_path === '/progress' ? '/workspace' : journey.last_activity_path;
  if (journey.last_activity_at) {
    if (path === '/writing') return writingWork(documents, journey.last_document_id);
    if (destinations[path]) return destinations[path];
  }
  // Older workspaces may have no navigation timestamp. Use actual saved work.
  const doc = latest(documents);
  const search = [...state.runs].filter(r => r.kind === 'discover').sort((a,b) => b.created_at.localeCompare(a.created_at))[0];
  if (search && (!doc || search.created_at > doc.updated_at)) return destinations['/programs'];
  return doc ? writingWork(documents, doc.id) : null;
}

export function hasExplorationHistory(state: State): boolean {
  return rows(state, 'journey')[0]?.data.explore_mode === 'catalog'
    || state.runs.some(r => r.kind === 'discover')
    || rows(state, 'recommendation').some(row => Array.isArray(row.data.items) && row.data.items.length > 0);
}

export function materialReadiness(materials: Data): {prepared: number; total: number} {
  const applicable = ['cv_status','transcript_status','degree_certificate_status','motivation_letter_status','portfolio_status'].filter(key => materials[key] !== 'not_applicable');
  return {prepared: applicable.filter(key => materials[key] === 'prepared').length, total: applicable.length};
}
