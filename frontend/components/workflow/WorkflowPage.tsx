"use client";
import {useWorkspace} from './useWorkspace';
import {WorkspaceFrame} from './WorkspaceFrame';
import {OverviewView} from './OverviewView';
import {BackgroundView} from './BackgroundView';
import {ExploreView} from './ExploreView';
import {ShortlistView,CompareView} from './ShortlistView';
import {PlanView} from './PlanView';
import {WritingView} from './WritingView';
import {ProgressView} from './ApplicationViews';
import {PortalView} from './PortalView';
import {InterviewView} from './InterviewView';
export type View='overview'|'background'|'explore'|'shortlist'|'compare'|'plan'|'writing'|'portal'|'interview'|'progress';
const titles:Record<View,string>={overview:'工作台',background:'个人信息',explore:'探索方向',shortlist:'选校大表',compare:'选校大表',plan:'申请规划',writing:'文书工作室',portal:'网申助手',interview:'面试与视频',progress:'申请规划'};
export function WorkflowPage({view}:{view:View}){const w=useWorkspace();const title=titles[view];return <WorkspaceFrame w={w} title={title}>{w.state&&(view==='overview'?<OverviewView w={w}/>:view==='background'?<BackgroundView w={w}/>:view==='explore'?<ExploreView key={w.identity.identity?.workspace_id} w={w}/>:view==='shortlist'?<ShortlistView w={w}/>:view==='compare'?<CompareView w={w}/>:view==='plan'?<PlanView w={w}/>:view==='portal'?<PortalView w={w}/>:view==='interview'?<InterviewView w={w}/>:view==='progress'?<PlanView w={w}/>:<WritingView key={w.identity.identity?.workspace_id} w={w}/>)}</WorkspaceFrame>;}
