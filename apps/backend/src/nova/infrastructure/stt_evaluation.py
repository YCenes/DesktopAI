"""Yerel STT değerlendirmesi: metrikler ürün transkripsiyonunu değiştirmez."""
import re
import unicodedata
from nova.domain.router import IntentRouter
from nova.domain.text import TextError


def normalized(text):
    text=unicodedata.normalize('NFC',text).translate(str.maketrans({'İ':'i','I':'ı'})).lower().replace("'",'').replace('’','')
    return ' '.join(re.findall(r'\w+(?:[.,]\d+)?|[+*/()=−-]',text,flags=re.UNICODE))


def distance(a,b):
    row=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        nextrow=[i]
        for j,y in enumerate(b,1):nextrow.append(min(nextrow[-1]+1,row[j]+1,row[j-1]+(x!=y)))
        row=nextrow
    return row[-1]


def intent(text):
    if not text:return 'empty'
    try:return IntentRouter().route(text).intent.value
    except TextError as error:return 'arithmetic_error' if error.code.startswith('ARITHMETIC_') else 'invalid'


def score(reference,actual,expected_intent):
    ref,hyp=normalized(reference),normalized(actual)
    words=ref.split();chars=ref.replace(' ','')
    observed=intent(actual)
    return dict(word_edits=distance(words,hyp.split()),reference_words=len(words),
                char_edits=distance(chars,hyp.replace(' ','')),reference_chars=len(chars),
                wer=distance(words,hyp.split())/max(1,len(words)),cer=distance(chars,hyp.replace(' ',''))/max(1,len(chars)),
                exact=ref==hyp,intent=observed,intent_correct=observed==expected_intent,
                command_correct=command_signature(reference)==command_signature(actual) if expected_intent in {'arithmetic','action_request'} else ref==hyp)


def command_signature(text):
    """Yalnız ölçüm: yanlış operand/işlem aynı sonucu verse de doğru sayılmaz."""
    from nova.domain.arithmetic import expression_text,tokenize
    try:
        result=IntentRouter().route(text)
        if result.intent.value=='arithmetic':return ('arithmetic',tuple(map(str,tokenize(expression_text(text)))))
        if result.action:return ('action',result.action.operation,normalized(result.action.target))
    except TextError:pass
    return ('text',normalized(text))
