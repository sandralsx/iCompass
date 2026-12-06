import type {Data} from './types';

export function DraftQuality({report}:{report:Data|undefined}){
 if(!report)return null;
 const m=report.metrics;
 return <details className="wl-more-tools"><summary>最近建议的生成检查</summary>
  <p className="wf-small">已检查素材引用范围；正文须由你接受后更新。</p>
  <p>{m.words} words · {m.characters} 字符{m.limit?' · 上限 '+m.limit+' '+m.unit:''}</p>
  {m.over_limit&&<p className="wf-warning" role="status">生成的建议超过已保存的长度上限，需要缩短。</p>}
  <p className="wf-small">仍需人工核对：{report.requires_review.join('；')}。</p>
 </details>;
}
