"""Bounded untrusted planning data. No provider, persistence or OS access."""
import json
import re
from dataclasses import fields
from nova.domain.text import normalize_text, matching_text
from nova.domain.system_tools import argument_type, valid_arguments

VERSION = 'read-planner-1'
# Wire/persisted plan policy stays v1; this independently versions grounding
# semantics in capability binding without making valid historical plans unreadable.
GROUNDING_VERSION = 'turkish-grounding-3-skills'
class GroundingError(ValueError):
    """A structurally readable candidate exceeds independently grounded goal scope."""
    pass
READ_TOOLS = {
 'windows.get_cpu_info': ('cpu', 'Makine CPU bilgisi ve kısa kullanım örneği; kalıcı tanı değildir.'),
 'windows.get_memory_info': ('memory', 'Fiziksel RAM kapasitesi, kullanılabilir alan ve kullanım oranı.'),
 'windows.get_power_status': ('power', 'Pil ve priz durumu; pil bulunmayabilir.'),
 'windows.get_disk_usage': ('disk', 'Açıkça belirtilen yerel disk harfinin kapasitesi; path kabul edilmez.'),
 'windows.get_system_info': ('system', 'Temel işletim sistemi ve donanım bilgileri; özel kimlikler yoktur.'),
 'windows.get_output_volume': ('audio', 'Sistem çıkış sesi ve mute durumunu okur; sesi değiştirmez.'),
 'windows.list_visible_apps': ('apps', 'Sınırlı görünür uygulama adları; process kaynak kullanımı değildir.'),
}
KINDS = {tool: item[0] for tool,item in READ_TOOLS.items()}
FACETS = {
 'cpu': r'(?:işlemci|cpu)(?:m(?:in|ın))?',
 'memory': r'(?:ram|bellek)(?:im(?:in)?|ım(?:ın)?)?',
 'power': r'(?:pil|batarya|şarj)(?:im(?:in)?|ım(?:ın)?)?|priz',
 'disk': r'(?P<drive>[a-z])\s+disk(?:i|im|imin|inde|indeki|inin)?',
 'system': r'(?:temel )?(?:sistem|bilgisayar)(?:im(?:in)?|ım(?:ın)?)? özellikler(?:i|im|imi|ini)?|işletim sistemi',
 'audio': r'(?:sistem (?:çıkış )?ses(?:i|im|imin|ini)?|ses seviy(?:esi|esini|em|emi))',
 'apps': r'(?:açık|görünür|görünen) uygulamalar(?:ı|ım|ımı|ın)?',
}
# This intentionally small vocabulary is a grounding boundary, not a general NL compiler.
WORDS = frozenset(('ve ile birlikte ayrıca bana lütfen bir de hem hemde kullanım kullanımım kullanımını '
 'kullanımımı oranı oranını durumu durumum durumunu durumumu seviyesini seviyemi kapasitesini kapasitesi '
 'bilgilerini bilgisi bilgilerini göster gösterir misin söyle söyler getir öğrenmek istiyorum '
 'kontrol et eder mısın kontrolünü bilgi hakkında boş kalan yer ne kadar kaç yüzde kullanımının '
 'şu an şuanki mevcut aynı anda durumlarını bilgileri olarak özetle').split())

# Closed inflection families for read-only residual qualifiers, not a general
# Turkish stemmer. Applied only AFTER privacy/negation/canonical/facet checks;
# cannot change a tool, drive, number, quoted text or the original cloud goal.
REPORT_NOUNS = (
    (r'kapasite(?:si(?:ni|nin)?|m(?:i|in)?|yi|nin)?', 'kapasitesi'),
    (r'yüzde(?:si(?:ni|nin)?|m(?:i|in)?|yi|nin)?', 'oranı'),
    (r'yoğunlu(?:k|ğ(?:u(?:nu|nun)?|um(?:u|un)?))', 'kullanım'),
    (r'rapor(?:da|unda|u|unu)?', 'bilgi'),
)
REPORT_WORDS = {
    'beraber':'birlikte',
    'bildir':'göster', 'bildirin':'göster', 'bildirir':'göster', 'bildirebilir':'göster',
    'incele':'göster', 'inceleyin':'göster', 'inceleyebilir':'göster',
}


def report_word(word):
    if word in REPORT_WORDS:return REPORT_WORDS[word]
    for pattern, canonical in REPORT_NOUNS:
        if re.fullmatch(pattern,word):return canonical
    return word

def manifest(goal):
    """Return only independently grounded facets; None means no cloud eligibility."""
    if type(goal) is not str or not 1 <= len(goal) <= 500:return None
    try:key=matching_text(normalize_text(goal))
    except ValueError:return None
    if re.search(r'[\\/:@"“”‘’`<>={}\[\]]',key) or re.search(r'\b(?:token|key|secret|şifre|anahtar|parola|onaysız|izinsiz)\b',key):return None
    from nova.domain.router import IntentRouter
    _,decision,_=IntentRouter().resolve(goal)
    if decision.kind in ('local_answer','tool_request','plan_proposal','unsupported'):return None
    # No generic fallback past a negation, quotation, hypothetical or unresolved target.
    if re.search(r"\b(?:gösterme\w*|söyleme\w*|bildirme\w*|inceleme\w*|etme\w*|istemiyorum|sakın|değil|olmasın|varsay\w*|olsaydı|diyelim|onu|bunu|önceki|örneğin)\b|'",key):return None
    threshold=None
    match=re.search(r'(?:yüzde\s*|%)(\d{1,3})\s+(?:üzerindeyse|üstündeyse)',key)
    if match:
        threshold=int(match[1])
        if threshold>100:return None
        key=key[:match.start()]+key[match.end():]
    found={};drive=None
    for kind,pattern in FACETS.items():
        matches=list(re.finditer(r'\b(?:'+pattern+r')\b',key))
        if len(matches)>1:return None
        if matches:
            m=matches[0];found[kind]=next(t for t,k in KINDS.items() if k==kind)
            if kind=='disk':drive=m['drive'].upper()
            key=key[:m.start()]+' '+key[m.end():]
    if not 2<=len(found)<=4 or threshold is not None and set(found)!= {'memory','apps'}:return None
    words=re.findall(r'\w+|[^\w\s.,!?;-]',key)
    if any(report_word(w) not in WORDS and w not in '.,!?;-' for w in words):return None
    return {'tools':sorted(found.values()),'drive':drive,'threshold':threshold}

def validate_steps(steps,goal):
    expected=manifest(goal)
    if expected is None:raise GroundingError('Plan hedefi doğrulanamadı.')
    if type(steps) is not list or not 2<=len(steps)<=4:raise ValueError('Adım sayısı geçersiz.')
    seen={};tools=[]
    for step in steps:
        if type(step) is not dict or set(step)!={'step_id','tool_id','arguments','depends_on','condition'}:raise ValueError('Adım biçimi geçersiz.')
        sid=step['step_id'];tool=step['tool_id'];args=step['arguments'];deps=step['depends_on'];cond=step['condition']
        if type(sid) is not str or not re.fullmatch('s[1-4]',sid) or sid in seen or type(tool) is not str or tool not in READ_TOOLS or tool in tools:raise ValueError('Araç veya adım geçersiz.')
        if type(args) is not dict or set(args)!={f.name for f in fields(argument_type(tool))}:raise ValueError('Argüman geçersiz.')
        if not valid_arguments(tool,argument_type(tool)(**args)):raise ValueError('Argüman değeri geçersiz.')
        if tool=='windows.get_disk_usage' and args['drive']!=expected['drive']:raise GroundingError('Disk hedefi eşleşmiyor.')
        if type(deps) is not list or len(deps)>3 or any(type(d) is not str or d not in seen for d in deps) or len(set(deps))!=len(deps):raise ValueError('Bağımlılık geçersiz.')
        if expected['threshold'] is not None and tool=='windows.list_visible_apps':
            if type(cond) is not dict or set(cond)!={'kind','source_step_id','percent'}:raise ValueError('Koşul eksik.')
            source=cond['source_step_id']
            if cond['kind']!='memory_usage_above' or type(source) is not str or seen.get(source)!='windows.get_memory_info' or source not in deps or type(cond['percent']) is not int or cond['percent']!=expected['threshold']:raise ValueError('Koşul eşleşmiyor.')
        elif cond is not None:raise GroundingError('İstenmeyen koşul.')
        seen[sid]=tool;tools.append(tool)
    if sorted(tools)!=expected['tools']:raise GroundingError('Araç kapsamı eşleşmiyor.')
    return steps

def parse_candidate(text,goal):
    def unique(items):
        d={}
        for k,v in items:
            if k in d:raise ValueError('Tekrarlı JSON alanı.')
            d[k]=v
        return d
    if type(text) is not str or len(text)>8192:raise ValueError('Yanıt boyutu geçersiz.')
    value=json.loads(text,object_pairs_hook=unique,parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Geçersiz sayı.')))
    if type(value) is not dict:raise ValueError('Yanıt biçimi geçersiz.')
    if set(value)=={'kind','steps'} and value['kind']=='plan':validate_steps(value['steps'],goal)
    elif set(value)=={'kind','reason'} and value['kind'] in ('clarification','unsupported') and value['reason'] in ('missing_information','ambiguous_goal','unsupported_scope'):pass
    else:raise ValueError('Aday sözleşmesi geçersiz.')
    return value

def catalog(registry):
    result=[]
    for tool,(_,description) in READ_TOOLS.items():
        definition=registry.resolve(tool)
        if definition.risk!='low' or definition.side_effect!='system_read':raise ValueError('Read-only katalog uyuşmazlığı.')
        properties={f.name:{'type':'string','pattern':'^[A-Z]$'} for f in fields(argument_type(tool))}
        result.append({'tool_id':tool,'description':description,'arguments':{'type':'object','properties':properties,'required':list(properties),'additionalProperties':False}})
    return result

def response_schema():
    def closed(properties):return {'type':'object','properties':properties,'required':list(properties),'additionalProperties':False}
    sid={'type':'string','enum':['s1','s2','s3','s4']}
    condition=closed({'kind':{'const':'memory_usage_above'},'source_step_id':sid,'percent':{'type':'integer','minimum':0,'maximum':100}})
    step=closed({'step_id':sid,'tool_id':{'type':'string','enum':list(READ_TOOLS)},'arguments':{'anyOf':[closed({}),closed({'drive':{'type':'string','pattern':'^[A-Z]$'}})]},'depends_on':{'type':'array','items':sid,'maxItems':3},'condition':{'anyOf':[{'type':'null'},condition]}})
    return {'anyOf':[closed({'kind':{'const':'plan'},'steps':{'type':'array','minItems':2,'maxItems':4,'items':step}}),closed({'kind':{'type':'string','enum':['clarification','unsupported']},'reason':{'type':'string','enum':['missing_information','ambiguous_goal','unsupported_scope']}})]}
