import {useEffect,useState,type ReactNode} from 'react';
import {createPortal} from 'react-dom';
export type Page='assistant'|'tasks'|'history'|'permissions'|'voice'|'settings'|'developer';
export const pages:{id:Page;title:string;description:string}[]=[
  {id:'assistant',title:'Asistan',description:'Sorun, birlikte ilerleyelim. İşlemler her zaman sizin kontrolünüzde.'},
  {id:'tasks',title:'Görevler ve planlar',description:'Önce inceleyin, sonra başlatın. İzin ve onaylar her adımda korunur.'},
  {id:'history',title:'Geçmiş',description:'Gerçek görevler, planlar ve kaydedilmiş sonuçları.'},
  {id:'permissions',title:'İzinler',description:'Hangi uygulama ve bilgilere erişilebileceğine siz karar verin.'},
  {id:'voice',title:'Ses ve uyandırma',description:'Yerel ses aygıtları ve açık izninizle çalışan uyandırma dinlemesi.'},
  {id:'settings',title:'Ayarlar',description:'Model, veri aktarımı ve harcama sınırları.'},
  {id:'developer',title:'Geliştirici',description:'Salt okunur tanılamalar ve açıkça ayrılmış simülasyon araçları.'},
];
const paths:Record<Page,string>={assistant:'M4 5h16v11H9l-5 4V5Z',tasks:'m5 6 2 2 4-4M5 13l2 2 4-4M14 6h5M14 13h5M5 20h14',history:'M4 11a8 8 0 1 1 2 7M4 4v7h7M12 7v5l3 2',permissions:'m12 3 8 4v5c0 5-8 9-8 9s-8-4-8-9V7l8-4Zm-3 9 2 2 4-4',voice:'M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0V5Zm-3 6v1a6 6 0 0 0 12 0v-1M12 18v4m-4 0h8',settings:'M4 7h16M4 17h16M8 4v6m8 4v6',developer:'m8 7-5 5 5 5m8-10 5 5-5 5m-3-13-2 20'};
export function Icon({name}:{name:Page}){return <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name]}/></svg>;}
export function StatusBadge({children,tone='neutral'}:{children:ReactNode;tone?:string}){return <span className={`status-badge tone-${tone}`}>{children}</span>;}
export function PageHeader({page}:{page:Page}){const item=pages.find(p=>p.id===page)!;return <header className="page-header"><p className="eyebrow">CAN · Çalışma alanınız</p><h1 id="page-title" tabIndex={-1}>{item.title}</h1><p>{item.description}</p></header>;}
// Move presentation only. The owning component and its request/state lifecycle stay mounted.
export function PortalSlot({target,children}:{target?:string;children:ReactNode}){
  const [node,setNode]=useState<HTMLElement|null>(null);
  useEffect(()=>{setNode(target?document.getElementById(target):null);},[target]);
  return target?(node?createPortal(children,node):null):<>{children}</>;
}
