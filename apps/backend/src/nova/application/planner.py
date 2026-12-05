"""Explicit cloud proposal only. Uses ChatService's provider, lock and budget ledger."""
import json
import threading
import time
from uuid import uuid4
from nova.domain.llm import ProviderError
from nova.domain.tasks import TaskError,identifier
from nova.domain.planning import manifest,parse_candidate,VERSION
from nova.infrastructure.budget_store import usd
from nova.application.planning_request import build_request,PROBE_GOAL,PROMPT

class PlannerService:
    def __init__(self,chat,plans,clock=time.monotonic):
        self.chat,self.plans,self.clock=chat,plans,clock
        self.enabled=False;self.epoch=0;self.tickets={};self.requests={};self.thread=None
        self.selected={}
        self.plans.instruction_authority=self.instruction_authority

    def instruction_authority(self,spec):
        self.plans.skills.check(spec)
        # Plan gate -> chat lock may otherwise invert planner publication order.
        # Never wait while holding the plan/SQLite gate.
        if not self.chat.lock.acquire(blocking=False):raise TaskError('WORKFLOW_BUSY','Planlama kapısı meşgul; otomatik bekleme yok.',409)
        try:
            life=getattr(self.chat,'instruction_capabilities',None)
            if life is None or life.binding_status()!=spec['provenance']['binding_sha256']:
                raise TaskError('INSTRUCTION_CAPABILITY_INVALID','Talimatlı plan uyumluluğu geçersiz veya süresi dolmuş. Bu taslak başlatılmadı; otomatik yeniden planlama yok.',409)
        finally:self.chat.lock.release()

    def inspect_instruction(self,goal,skill_id,revision):
        from nova.application.planning_request import instruction_request
        from nova.infrastructure.budget_store import estimate
        with self.chat.lock:
            view=self.inspect(goal)
            if view['status']!='eligible':return view
            skill,row=self.plans.skills.instruction(skill_id,revision)
            m=manifest(goal)
            if not set(m['tools'])<=set(skill.allowed_tools):raise TaskError('SKILL_SCOPE_INVALID','Hedef seçilen becerinin araç kapsamını aşıyor; normal görev yolu kullanılabilir.',422)
            cfg=self.chat.store.settings();request=instruction_request(self.chat.catalog.get(cfg['model']),goal,self.plans.tasks.registry,skill)
            life=getattr(self.chat,'instruction_capabilities',None)
            binding=life.binding_status() if life else None
            context=dict(skill_id=skill.skill_id,version=skill.version,manifest_sha256=skill.manifest_sha256,admission_id=row['admission_id'],revision=row['revision'],instructions=skill.instructions,model_id=request.model.model_id,requested_provider=request.model.provider_id,binding_sha256=binding)
            self.selected[view['ticket']]=context
            self.selected={k:v for k,v in self.selected.items() if k in self.tickets}
            return {**view,'instruction':context,'estimated_usd':usd(estimate(request)),'block_code':None if binding else 'INSTRUCTION_CAPABILITY_UNVERIFIED','reply':'Yalnız hedef ve aşağıdaki seçilmiş talimat snapshot’ı buluta gönderilecek. Ayrı gönderim onayı gereklidir.'}

    def base(self):
        return dict(enabled=self.enabled,status='idle',goal=None,ticket=None,request_id=None,reply=None,plan=None,
                    estimated_usd=None,actual_usd=None,usage_known=True,block_code=self.block())

    def block(self):
        try:
            settings=self.chat.store.settings()
            profile=self.chat.catalog.get(settings['model']) # expired prices always stay blocked
            if not self.chat.simulated and not self.chat.catalog.supports_planner(build_request(profile,PROBE_GOAL,self.plans.tasks.registry)):return 'PLANNER_CAPABILITY_UNVERIFIED'
            if not self.chat.state()['available']:return 'PLANNER_PROVIDER_OR_BUDGET'
        except ProviderError as e:return e.code
        return None

    def configure(self,enabled):
        with self.chat.lock:
            self.enabled=enabled;self.epoch+=1;self.tickets.clear()
            self.selected.clear()
            if not enabled:
                for view in self.requests.values():
                    if view['status']=='running':view.update(status='cancelled',reply='Planlama beklemesi iptal edildi; sağlayıcı işleminin durduğu garanti edilmez.')
            return self.base()

    def inspect(self,goal):
        with self.chat.lock:
            view=self.base();view['goal']=goal
            if manifest(goal) is None:return {**view,'status':'clarification','reply':'Hedef planlamaya uygun değil. İki ila dört açık salt okunur sistem bilgisi belirtin; disk için harf gerekli. Bilinen tekil/A/B/C isteklerini yerel yoldan kullanın.'}
            ticket=str(uuid4());self.tickets[ticket]=(goal,self.epoch,self.chat.generation,self.clock()+120,self.plans.tasks.session_id)
            while len(self.tickets)>20:del self.tickets[next(iter(self.tickets))]
            return {**view,'status':'eligible','ticket':ticket,'reply':'Yalnız aşağıdaki hedef buluta gönderilecek. Henüz çağrı veya görev yok.'}

    def start(self,goal,ticket,request_id):
        identifier(request_id);identifier(ticket)
        with self.chat.lock:
            receipt=self.tickets.get(ticket)
            if not self.enabled:raise TaskError('PLANNER_DISABLED','LLM planlama bu oturumda kapalı.',403)
            if not receipt or receipt!=(goal,self.epoch,self.chat.generation,receipt[3],self.plans.tasks.session_id) or self.clock()>=receipt[3] or manifest(goal) is None:raise TaskError('PLANNER_STALE','Bulut hedef onayı eski veya değiştirilmiş; hedefi yeniden inceleyin.',409)
            if request_id in self.requests:raise TaskError('REQUEST_REPLAY','Planlama isteği zaten kaydedildi.',409)
            if self.chat.active or self.chat.closed:raise ProviderError('CHAT_BUSY')
            context=self.selected.get(ticket)
            block=self.block() if context is None else None
            if block:raise TaskError(block,'Planlama kapalı: geçerli fiyat, açık sağlayıcı/iki bütçe ve doğrulanmış structured endpoint gereklidir.',409)
            cfg=self.chat.store.settings()
            if context:
                from nova.application.planning_request import instruction_request
                skill,row=self.plans.skills.instruction(context['skill_id'],context['revision'])
                if skill.manifest_sha256!=context['manifest_sha256'] or row['admission_id']!=context['admission_id']:raise TaskError('SKILL_STALE','Beceri değişti; bulut bağlamını yeniden inceleyin.',409)
                life=getattr(self.chat,'instruction_capabilities',None)
                if life is None or context['binding_sha256'] is None or life.binding_status()!=context['binding_sha256']:raise TaskError('INSTRUCTION_CAPABILITY_INVALID','Talimat planlayıcısı için geçerli uyumluluk kabulü gerekli.',409)
                life.pacing_preflight()
                request=instruction_request(self.chat.catalog.get(cfg['model']),goal,self.plans.tasks.registry,skill)
            else:request=build_request(self.chat.catalog.get(cfg['model']),goal,self.plans.tasks.registry)
            from nova.infrastructure.budget_store import estimate
            if context and estimate(request)>5_000_000:raise ProviderError('BUDGET_EXHAUSTED')
            upper=self.chat.store.reserve(request_id,request_id,request)
            del self.tickets[ticket]
            self.selected.pop(ticket,None)
            view={**self.base(),'status':'running','goal':goal,'request_id':request_id,'estimated_usd':usd(upper),'usage_known':False}
            if context:view.update(instruction=context,block_code=None)
            self.requests[request_id]=view
            while len(self.requests)>20:del self.requests[next(iter(self.requests))]
            self.chat.active='planner:'+request_id
            self.thread=threading.Thread(target=self.run,args=(request_id,request,self.epoch,self.chat.generation),daemon=True,name='nova-planner')
            try:self.thread.start()
            except BaseException:
                self.chat.active=None;view.update(status='failed',block_code='PLANNER_START_FAILED');raise
            return dict(view)

    def run(self,rid,request,epoch,generation):
        observations={}
        try:
            context=self.requests[rid].get('instruction')
            provider=self.chat.provider
            if context:
                with self.chat.lock:
                    if not self.enabled or self.chat.closed or epoch!=self.epoch or generation!=self.chat.generation:raise ProviderError('CHAT_BUSY')
                    self.plans.skills.instruction(context['skill_id'],context['revision'])
                    if self.chat.instruction_capabilities.binding_status()!=context['binding_sha256']:raise TaskError('INSTRUCTION_CAPABILITY_INVALID','Talimat uyumluluğu gönderimden önce değişti.',409)
                def observe(value):observations.update(value)
                provider=provider.diagnostic(observe)
            response=provider.complete(request)
            if response.model_id!=request.model.model_id:raise ProviderError('PROVIDER_RESPONSE')
            with self.chat.lock:
                if self.chat.closed:return
                actual=self.chat.store.reconcile(rid,response.usage)
                view=self.requests[rid];view.update(actual_usd=usd(actual) if actual is not None else None,usage_known=response.usage is not None)
                if view['status']=='cancelled' or not self.enabled or epoch!=self.epoch or generation!=self.chat.generation:
                    view.update(status='cancelled');return
                candidate=parse_candidate(response.text,view['goal'])
                if candidate['kind']=='plan':
                    spec=dict(schema_version=2,plan_id=str(uuid4()),goal=view['goal'],template='dynamic_read',drive=None,threshold=None,steps=candidate['steps'],provenance=dict(source='llm',model_id=request.model.model_id,price_version=request.model.price_version,request_id=rid,policy_version=VERSION))
                    context=view.get('instruction')
                    if context:
                        from nova.domain.skills import fingerprint
                        from nova.domain.instruction_skills import PROFILE
                        spec.update(schema_version=6,template='instruction_skill',skill={k:context[k] for k in ('skill_id','version','manifest_sha256','admission_id','revision')})
                        spec['skill'].update(origin='imported_instruction',inputs={})
                        spec['provenance'].update(source='llm_instruction',profile=PROFILE,binding_sha256=context['binding_sha256'],goal_sha256=fingerprint(view['goal']))
                        self.instruction_authority(spec)
                    plan=self.plans.persist(spec)
                    view.update(status='ready',plan=plan,reply='LLM plan önerisi doğrulandı. Henüz araç çalışmadı; önizleyip ayrıca başlatın.')
                else:view.update(status=candidate['kind'],reply='Hedef için ek bilgi gerekli; açık sistem bilgisi boyutlarını belirtin.' if candidate['kind']=='clarification' else 'İstenen plan bu kapsamda desteklenmiyor.')
        except Exception as error:
            with self.chat.lock:
                view=self.requests.get(rid)
                if view and view['status']!='cancelled':view.update(status='failed',block_code=error.code if isinstance(error,(ProviderError,TaskError)) else 'PLANNER_CANDIDATE_INVALID',reply='Planlama yanıtı veya güncel uyumluluk doğrulanamadı. Görev çalıştırılmadı; otomatik tekrar yok. Maliyet rezervasyonunu kontrol edin.')
        finally:
            with self.chat.lock:
                if self.requests.get(rid,{}).get('instruction'):
                    try:self.chat.instruction_capabilities.record_pacing(observations)
                    except Exception:self.requests[rid].update(status='failed',plan=None,block_code='PROVIDER_RATE_LIMIT')
                if self.chat.active=='planner:'+rid:self.chat.active=None

    def view(self,rid,cancel=False):
        identifier(rid)
        with self.chat.lock:
            if rid not in self.requests:raise TaskError('PLANNER_NOT_FOUND','Planlama isteği bulunamadı.',404)
            v=self.requests[rid]
            if cancel and v['status']=='running':v.update(status='cancelled',reply='Yerel bekleme iptal edildi; sağlayıcı işlemi sürüyor olabilir.')
            return dict(v)

    def close(self):
        # Cancel publication before TaskStore closes. An in-flight provider need not stop.
        self.configure(False)
