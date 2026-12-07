"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useAdvising } from "./AdvisingProvider";
import Image from "next/image";
import { LanguageSwitcher } from "./LanguageProvider";
export function Shell({children}:{children:React.ReactNode}){
 const path=usePathname(),ctx=useAdvising(),home=path==='/';
 return <div className={home?"guided-app landing-app":"guided-app"}><header className="site-header"><Link href="/" className="brand"><span className="brand-symbol"><Image src="/brand/icompass-logo-v2.png" alt="" width={46} height={46} sizes="46px" priority/></span><span>iCompass</span></Link><div className="header-account"><LanguageSwitcher/>{ctx.identity?.authenticated?<>{home&&<Link href="/overview" className="button secondary landing-workspace-entry">我的申请</Link>}<span className="account-email" title={ctx.identity.email??''}>{ctx.identity.email}</span><button className="text-button" onClick={()=>void ctx.logout()} disabled={ctx.saving}>退出</button></>:<button className="button secondary login-entry" onClick={()=>void ctx.openAuth('登录后可继续上次的规划','login')} disabled={ctx.loading}>登录 / 注册</button>}</div></header><div className="app-body"><div id="main-content">
 {ctx.error&&<div className="notice error" role="alert">{ctx.error}<button onClick={()=>void(ctx.data?ctx.retry():ctx.reload())}>重试</button></div>}
 {home&&ctx.message&&<div className="notice" role="status">{ctx.message}<button aria-label="关闭提示" onClick={()=>ctx.report('')}>关闭</button></div>}
 {home?children:ctx.loading?<div className="loading-state" role="status"><span className="spinner"/>正在读取工作区…</div>:!ctx.data?<div className="empty-state panel"><h1>暂时无法读取资料</h1><button className="button" onClick={ctx.reload}>重新加载</button></div>:children}
 </div>{home&&<footer className="app-footer"><span>iCompass</span><span>让申请更有方向。</span></footer>}</div></div>;
}
