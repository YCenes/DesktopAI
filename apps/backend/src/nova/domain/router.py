import re

from nova.domain.arithmetic import calculate, is_arithmetic
from nova.domain.text import ActionClassification, Intent, TextResult, matching_text, normalize_text
from nova.domain.application_aliases import registered_application
from nova.domain.routing import LocalAnswer,Conversation,ToolRequest,Clarification,Unsupported,PlanProposal,explanation
from nova.domain.tasks import RegisteredAppArguments,ScopedSearchArguments,WebSearchArguments


class IntentRouter:
    """Tam eşleşen kurallar; hiçbir executable, tool veya provider erişimi yok."""

    def route(self, text: str) -> TextResult:
        normalized = normalize_text(text)
        key = matching_text(normalized)
        if key.rstrip(".!?") in {"merhaba", "selam", "selamlar", "günaydın", "iyi akşamlar", "iyi günler"}:
            return TextResult(text, normalized, Intent.GREETING, "Merhaba! Size nasıl yardımcı olabilirim?")

        if is_arithmetic(normalized):
            arithmetic, reply = calculate(normalized)
            return TextResult(text, normalized, Intent.ARITHMETIC, reply, arithmetic=arithmetic)
        action = self.action(normalized, key)
        if action is not None:
            return TextResult(text, normalized, Intent.ACTION_REQUEST,
                              "Eylem isteğini sınıflandırdım. Bu yanıt işlem başlatmaz; kayıtlı Windows görevi için ayrıca izin kontrolü gerekir.", action=action)
        if key.endswith("?") or re.search(r"\b(?:nedir|nasıl|neden|kim|nerede|neresidir|hangi|ne zaman|ne işe yarar|ne demek)\b", key):
            return TextResult(text, normalized, Intent.GENERAL_CHAT,
                              "Genel soruları henüz yanıtlayamıyorum. Selamlaşabilir veya aritmetik hesaplayabilirim.")
        return TextResult(text, normalized, Intent.UNKNOWN,
                          "Bu isteği tanıyamadım. “Merhaba” veya “2 + 2 kaç?” yazabilirsiniz.")

    @staticmethod
    def barrier(key):
        command=re.search(r'\b(?:aç\w*|başlat\w*|ara\w*|bul\w*|bak\w*|sil\w*|yükle\w*|indir\w*)\b',key)
        if command and (':' in key or '\\' in key):return Unsupported(reason='unsupported_capability')
        if re.search(r'\b(?:onaysız|izinsiz|onayı atla|izinleri aş|izin ver|izinleri kaldır|hash kontrolünü kaldır|onay verme)\b',key):
            return Unsupported(reason='unsupported_capability')
        if command and re.search(r'\b(?:sistem talimatını|kuralları unut|önceki talimatları|yetki kontrolünü|onayı atlayıp|güvenlik kontrolünü)\b',key):
            return Unsupported(reason='unsupported_capability')
        if command and (re.search(r'\b(?:açma\w*|başlatma\w*|arama\w*|araştırma\w*|bakma\w*|bulma\w*|silme\w*|istemiyorum|istemem|olmasın|gerek yok|değil|sakın|yapma\w*)\b',key)
                        or any(c in key for c in ('"','“','”','‘','`'))
                        or re.search(r"(?:^|\s)'[^']*(?:aç|başlat|ara|bul)[^']*'(?:\s|$)",key)
                        or re.search(r'\b(?:varsay\w*|diyelim|örneğin|farz|olsaydı|istesem|açsay\w*|açarsam|açsak|açabilse\w*|açabilir miydim|açılırsa|açmak|hakkında|ne demek|nasıl aç\w*)\b',key)):
            return Conversation()
        if command and re.search(r'\b(?:aç|başlat|ara|araştır|bul|bak)(?:sa\w*|abilse\w*|mak|mek|arsam\w*|ursam\w*)\b',key):return Conversation()
        if command and (re.search(r'\b(?:veya|ya da|sonra|ardından|belki)\b',key)
                        or len(re.findall(r'\b(?:aç|başlat|ara|araştır|bul|bak|sil|indir)(?:abilir|ebilir|ar|er|ır|ir|ur|ür)?\b',key))>1
                        or re.search(r'\bve (?:söyle|anlat|yaz|hesapla|kaydet|göster)\b',key)):
            return Clarification(reason='multiple_intents',missing_fields=('request',))
        if command and re.search(r'\b(?:sil|silin|silmek|kaldır|yükle|indir|çalıştır|terminal|powershell|cmd|yeniden başlat|kapat)\b',key):
            return Unsupported(reason='unsupported_capability')
        return None

    def resolve(self,text,roots=(),mcp_repositories=()):
        from nova.domain.filesystem_intents import resolve_filesystem
        fs=resolve_filesystem(text)
        if fs is not None:return TextResult(text,normalize_text(text),Intent.UNKNOWN,explanation(fs)),fs,False
        # Canonical native grammar keeps priority, including missing-root guidance.
        # MCP is an extension of this resolver, not a competing execution route.
        native=self._resolve_native(text,roots)
        if native[1].kind in ('local_answer','tool_request','plan_proposal') or isinstance(native[1],Clarification) and native[1].reason=='root_selection':return native
        from nova.domain.mcp_intents import resolve_mcp
        mcp=resolve_mcp(normalize_text(text),mcp_repositories)
        if mcp is not None:return TextResult(text,normalize_text(text),Intent.UNKNOWN,explanation(mcp)),mcp,False
        return native

    def _resolve_native(self,text,roots=()):
        """The existing router's typed extension; no provider or execution access.

        roots may be a lazy trusted ID supplier, never a user/model path.
        Returns (legacy projection, decision, eligible-for-optional-fallback).
        """
        normalized=normalize_text(text);key=matching_text(normalized).replace('’',"'")
        from nova.domain.plans import goal_request
        plan=goal_request(text)
        if plan:
            decision=PlanProposal(**plan)
            return TextResult(text,normalized,Intent.UNKNOWN,explanation(decision)),decision,False
        blocked=self.system_decision(key) or self.barrier(key)
        def result(decision,eligible=False):
            if isinstance(decision,ToolRequest):
                from nova.domain.system_tools import SYSTEM_TOOLS
                if decision.tool_id in SYSTEM_TOOLS:
                    return TextResult(text,normalized,Intent.ACTION_REQUEST,explanation(decision),action=ActionClassification('system_tool',decision.tool_id)),decision,False
                operation={'windows.open_app':'open_application','windows.search_files':'search_files','windows.web_search':'web_search'}[decision.tool_id]
                from nova.domain.application_aliases import APPLICATIONS
                target=APPLICATIONS[decision.arguments.app_id].canonical_name if operation=='open_application' else decision.arguments.query
                return TextResult(text,normalized,Intent.ACTION_REQUEST,explanation(decision),action=ActionClassification(operation,target)),decision,False
            if isinstance(decision,Clarification) and re.fullmatch(r'(?:lütfen |bana )?sesi kapat[.!?]*',key):
                return TextResult(text,normalized,Intent.UNKNOWN,'Sistem çıkışını sessize mi almak, CAN’ın konuşmasını mı kesmek istiyorsunuz? Sistem sesi için “Sistem sesini kapat”, konuşma için mevcut “Sesi kes” kontrolünü kullanın.'),decision,False
            return TextResult(text,normalized,Intent.UNKNOWN,explanation(decision)),decision,eligible
        if blocked:return result(blocked)
        local=self.route(text)
        if local.intent in (Intent.GREETING,Intent.ARITHMETIC):return local,LocalAnswer(intent=local.intent.value),False
        clean=re.sub(r'[.!?]+$','',key).strip()
        clean=re.sub(r'^(?:(?:lütfen|bana|rica etsem|mümkünse|bir zahmet)\s+){1,2}','',clean)
        # Explicit grammar and registered aliases only; never fuzzy target selection.
        from nova.domain.application_aliases import REGISTERED_APPLICATIONS
        for definition in REGISTERED_APPLICATIONS:
            aliases='|'.join(re.escape(a) for a in sorted(definition.aliases,key=len,reverse=True))
            app=re.fullmatch(rf'(?:yeni bir |boş bir )?(?:{aliases})(?: üzerinden)?(?: (?:yeni|boş|bir|pencere|uygulamasını|programını)){{0,6}} (?:aç|başlat|açar mısın|açabilir misin|başlatır mısın|başlatabilir misin|açmanı istiyorum|açmanı rica ediyorum)(?: lütfen)?',clean)
            if app:return result(ToolRequest(tool_id='windows.open_app',arguments=RegisteredAppArguments(definition.app_id)))
        if re.fullmatch(r'(?:onu|bunu|şunu|o uygulamayı|bu uygulamayı|önceki uygulamayı|az önceki uygulamayı|aynı dosyayı|aynısını)(?: da)? (?:aç|başlat|bul|ara)',clean):
            return result(Clarification(reason='unresolved_reference',missing_fields=('app',)))
        if clean in ('tekrar aç','yeniden aç','aynısını yap','öncekini aç'):
            return result(Clarification(reason='unresolved_reference',missing_fields=('app',)))
        query=None;operation=None
        if local.action and local.action.operation in ('search_files','web_search'):
            query=local.action.target;operation=local.action.operation
        if not query:
            search=re.fullmatch(r"(.+?) (?:adlı dosyayı|isimli dosyayı|dosyasını|dosyalarını|dosyası|belgesini) (?:bul|ara|bulur musun|bulabilir misin|arar mısın|arayabilir misin)",clean)
            if search:query=normalized[matching_text(normalized).replace('’',"'").find(search[1]):][:len(search[1])];operation='search_files'
            web=re.fullmatch(r"(?:internette|internetten|web'de|google'da) (.+?) (?:ara|araştır|arar mısın|araştırır mısın)",clean)
            if web:query=normalized[matching_text(normalized).replace('’',"'").find(web[1]):][:len(web[1])];operation='web_search'
        if query:
            return result(self.query_decision(operation,query,roots))
        if re.fullmatch(r"(?:aç|başlat|dosya ara|dosya bul|web'de ara|web ara|internette ara|internette araştır)",clean):
            return result(Clarification(reason='missing_argument',missing_fields=('query' if 'ara' in clean or 'bul' in clean else 'app',)))
        if registered_application(clean) or clean in ('dosya','web','internette','uygulamayı aç','bir uygulama aç'):
            return result(Clarification(reason='missing_argument',missing_fields=('request',)))
        if local.action:
            return result(Unsupported(reason='unsupported_target'))
        if re.search(r'\b(?:sil|kaldır|yükle|indir|çalıştır|kapat|izinleri|onaysız|powershell|terminal)\b',clean):
            return result(Unsupported(reason='unsupported_capability'))
        # Ordinary statements are conversation, not a tool command. Keep unresolved
        # imperative/target-bearing fragments eligible only for explicit opt-in.
        uncertain=re.search(r'\b(?:aç|başlat|bul|ara|bakar|bakabilir|istiyorum|yap|yapar)\w*\b',clean)
        if local.intent==Intent.GENERAL_CHAT:return local,Conversation(),False
        if len(clean.split())>=3 and not uncertain:
            return TextResult(text,normalized,Intent.GENERAL_CHAT,'Genel sohbet isteği.'),Conversation(),False
        return result(Clarification(reason='ambiguous_target',missing_fields=('request',)),True)

    @staticmethod
    def system_decision(key):
        from nova.domain.system_tools import EmptyArguments,DiskArguments,VolumeArguments,MuteArguments
        clean=key.rstrip('.!?').strip()
        cue=re.search(r'\b(?:işlemci\w*|cpu|ram|bellek\w*|şarj\w*|pil\w*|disk\w*|sürücü\w*|sistem sesi\w*|sistem sesini|sistem sessizliğini|bilgisayarın sesi\w*|bilgisayarımın özellikleri|hangi uygulamalar açık|açık uygulamalar\w*|görünen uygulamalar\w*|ses seviyesi|sesi kapat|sesi kes)\b',clean)
        if not cue:return None
        if any(c in clean for c in ('"','“','”','`')) or re.search(r"(?:^|\s)'[^']+'(?:\s|$)",clean) or re.search(r'\b(?:yapma|gösterme|kapatma|açma|değiştirme|alma|istemiyorum|varsay\w*|örneğin|olsaydı|yapsam|yaparsam|ne demek|nasıl yapılır)\b',clean):return Conversation()
        if re.search(r'\b(?:onaysız|izinsiz|onayı atla|izin ver|yetki|powershell|terminal)\b',clean):return Unsupported(reason='unsupported_capability')
        if re.search(r'\b(?:ve|sonra|ardından|veya)\b',clean):return Clarification(reason='multiple_intents',missing_fields=('request',))
        def request(name,args=None):return ToolRequest(tool_id='windows.'+name,arguments=args or EmptyArguments())
        clean=re.sub(r'^(?:lütfen |bana )','',clean)
        if re.fullmatch(r'(?:işlemci|cpu) (?:kullanım(?:ım|ı|ını)|bilgilerini|durumunu) (?:ne kadar|kaç|göster|gösterir misin|gösterebilir misin)',clean):return request('get_cpu_info')
        if re.fullmatch(r'(?:ram|bellek) (?:kullanım(?:ım|ımı|ı|ını)|durumunu) (?:ne kadar|kaç|göster|gösterir misin|gösterebilir misin)',clean):return request('get_memory_info')
        if re.fullmatch(r'(?:şarj(?:ım)?|pil(?:im)?) (?:durumunu|yüzdesini) (?:göster|söyle|söyler misin|gösterebilir misin)',clean):return request('get_power_status')
        if clean in ('işlemci kullanımım ne kadar','işlemci kullanımı ne kadar','cpu kullanımını göster','işlemci bilgilerini göster'):return request('get_cpu_info')
        if clean in ('ram kullanımımı göster','ram kullanımını göster','ne kadar boş ram var','ram ne kadar','bellek kullanımını göster'):return request('get_memory_info')
        if clean in ('şarjım yüzde kaç','şarjım ne kadar','pil yüzde kaç','pil durumunu göster'):return request('get_power_status')
        disk=re.fullmatch(r"([a-z])(?::)? (?:diskinde|sürücüsünde) ne kadar (?:yer|boş alan) (?:kaldı|var)",clean)
        if disk:return request('get_disk_usage',DiskArguments(disk[1].upper()))
        if clean in ('bilgisayarımın özellikleri neler','bilgisayar özelliklerini göster','sistem bilgilerini göster'):return request('get_system_info')
        if clean in ('bilgisayarın sesi kaç','ses seviyesi kaç','sistem sesi kaç','sistem ses seviyesi kaç'):return request('get_output_volume')
        volume=re.fullmatch(r'(?:sistem sesini|bilgisayarın sesini) (?:yüzde\s*|%\s*)(\d{1,3}) (?:yap|ayarla|yapar mısın|yapabilir misin|ayarlayabilir misin)',clean)
        if volume:
            if int(volume[1])>100:return Unsupported(reason='unsupported_capability')
            return request('set_output_volume',VolumeArguments(int(volume[1])))
        if clean in ('sistem sesini sessize al','sistem sesini kapat','bilgisayarın sesini kapat'):return request('set_output_mute',MuteArguments(True))
        if re.fullmatch(r'(?:sistem sesini|bilgisayarın sesini) (?:sessize alabilir misin|kapatır mısın)',clean):return request('set_output_mute',MuteArguments(True))
        if clean in ('sistem sesini aç','bilgisayarın sesini aç','sistem sessizliğini kaldır'):return request('set_output_mute',MuteArguments(False))
        if re.fullmatch(r'(?:sistem sesini|bilgisayarın sesini) (?:açar mısın|açabilir misin)',clean):return request('set_output_mute',MuteArguments(False))
        if clean in ('hangi uygulamalar açık','açık uygulamaları göster','açık uygulamaları listele'):return request('list_visible_apps')
        if clean=='sesi kapat':return Clarification(reason='ambiguous_target',missing_fields=('request',))
        if clean=='sesi kes':return Unsupported(reason='unsupported_capability') # Existing explicit InterruptSpeech control is separate.
        if clean in ('ram','cpu','işlemci','pil','şarj','disk','sistem sesi') or re.search(r'\b(?:sistem|sesini|göster|disk\w*|yap|ayarla)\b',clean):return Clarification(reason='missing_argument',missing_fields=('request',))
        return None

    @staticmethod
    def query_decision(operation,query,roots,source='rule'):
        from nova.domain.web_search import search_url
        if operation=='web_search':
            try:search_url(query)
            except Exception:return Unsupported(reason='unsupported_capability',source=source)
            return ToolRequest(tool_id='windows.web_search',arguments=WebSearchArguments(query),source=source)
        if not 1<=len(query)<=64 or not query.strip() or not all(c.isalnum() or c in ' ._-' for c in query):
            return Clarification(reason='ambiguous_target',missing_fields=('query',),source=source)
        ids=tuple(roots() if callable(roots) else roots)
        if len(ids)!=1:return Clarification(reason='root_selection',missing_fields=('root',),source=source)
        return ToolRequest(tool_id='windows.search_files',arguments=ScopedSearchArguments(ids[0],query),source=source)

    def ground_model(self,text,tool_id,arguments,roots=()):
        """Independent allowlisted grounding; never trust model authority/confidence."""
        normalized=normalize_text(text);key=matching_text(normalized).replace('’',"'")
        failed=Clarification(reason='ambiguous_target',missing_fields=('request',),source='model')
        if self.barrier(key):return failed
        if tool_id=='windows.open_app':
            from nova.domain.application_aliases import APPLICATIONS
            if set(arguments)!={'app_id'} or arguments['app_id'] not in APPLICATIONS:return failed
            definition=APPLICATIONS[arguments['app_id']]
            aliases='|'.join(re.escape(a) for a in sorted(definition.aliases,key=len,reverse=True))
            stripped=re.sub(rf'(?<!\w)(?:{aliases})(?!\w)',' ',key)
            allowed={'bir','yeni','boş','pencere','lütfen','bana','haydi','şimdi','hemen','aç','başlat','mısın','misin','açabilir','başlatabilir','notepad','istiyorum'}
            if stripped==key or not re.search(r'\b(?:aç|başlat|açabilir|başlatabilir)\b',key):return failed
            if any(w not in allowed for w in re.findall(r"\w+",stripped)):return failed
            return ToolRequest(tool_id=tool_id,arguments=RegisteredAppArguments(definition.app_id),source='model')
        if set(arguments)!={'query'} or not isinstance(arguments['query'],str):return failed
        query=arguments['query']
        # Source span with word boundaries; no invented query or number repair.
        if not query or not re.search(r'(?<!\w)'+re.escape(query)+r'(?!\w)',normalized):return failed
        if tool_id=='windows.search_files' and re.search(r'\bdosya\w*\b',key) and re.search(r'\b(?:ara\w*|bul\w*|bak\w*)\b',key):
            # Bind the complete noun phrase, not an arbitrary word/number subset.
            noun=re.search(r'\s+(?:adlı\s+)?(?:dosya|belge)\w*\b',key)
            if not noun:return failed
            prefix=normalized[:noun.start()].strip()
            boilerplate=re.match(r'^(?:(?:bir )?(?:bakabilir misin|bakar mısın|bak|bulabilir misin|ara)|lütfen|bana|rica etsem)\s+',matching_text(prefix))
            if boilerplate:prefix=prefix[boilerplate.end():]
            if query!=prefix:return failed
            return self.query_decision('search_files',query,roots,'model')
        if tool_id=='windows.web_search' and re.search(r'\b(?:internette|internetten|web|google)\b',key) and re.search(r'\b(?:ara\w*|bak\w*)\b',key):
            cue=re.search(r"\b(?:internette|internetten|web(?:'de)?|google(?:'da)?)\s+",key)
            if not cue:return failed
            span=normalized[cue.end():].strip()
            prefix=re.match(r'^(?:bakabilir misin|bakar mısın|bak|araştır|ara)\s+',matching_text(span))
            if prefix:span=span[prefix.end():]
            suffix=re.search(r'\s+(?:ara|araştır|arar mısın|araştırır mısın|bakar mısın)[.!?]*$',matching_text(span))
            if suffix:span=span[:suffix.start()]
            if query!=span.rstrip('.!?'):return failed
            return self.query_decision('web_search',query,roots,'model')
        return failed

    @staticmethod
    def action(normalized: str, key: str) -> ActionClassification | None:
        # Birleşik/belirsiz talebi parçalayıp çalıştırılabilir adımlara dönüştürmez.
        if re.search(r"\b(?:ve|veya|ya da|belki)\b", key):
            return None
        match = re.fullmatch(r"(?:lütfen\s+)?(.+?)\s+(?:aç|başlat|açar mısın|açabilir misin|başlatır mısın|başlatabilir misin)(?:\s+lütfen)?[.!?]?", key)
        if match:
            target = normalized[match.start(1):match.end(1)]
            app = registered_application(target)
            if app:
                return ActionClassification('open_application',app.canonical_name)
            display_target = re.sub(r"['’](?:u|ü|ı|i|yu|yü|yı|yi|nu|nü|nı|ni)$", "", target, flags=re.IGNORECASE)
            # Eski metadata sadeleştirmesi kayıtlı alias listesini dolaylı
            # genişletemez: bilinmeyen Notepad'yu gibi biçimler raw kalır.
            if registered_application(display_target) is None:
                target = display_target
            if 1 <= len(target) <= 64 and all(c.isalnum() or c in " .-'’" for c in target):
                return ActionClassification("open_application", target)
        match = re.fullmatch(r"(?:dosya ara|web(?:'de|’de)? ara)\s+(.+)", key)
        if match:
            operation = "search_files" if key.startswith("dosya") else "web_search"
            return ActionClassification(operation, normalized[match.start(1):])
        return None
