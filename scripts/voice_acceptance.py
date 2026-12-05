"""PTT kabulünde kopyalanan metni yan etkisiz çözümle; mikrofon/LLM/task çağırmaz."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'apps/backend/src'))
from nova.domain.text import normalize_text,TextError
from nova.domain.router import IntentRouter
from nova.domain.application_aliases import registered_application
from nova.domain.arithmetic import tokenize


def inspect_text(text,source='raw_stt'):
    if source not in ('raw_stt','edited_text'):raise ValueError('Geçersiz metin kaynağı.')
    result=dict(input_source=source,input_text=text,raw_stt=text if source=='raw_stt' else None,
                normalized_text=None,intent=None,canonical_arguments=None,
                error_code=None,execution_performed=False,llm_calls=0)
    try:
        result['normalized_text']=normalize_text(text)
        route=IntentRouter().route(text);result['intent']=route.intent.value
        if route.arithmetic:
            result['canonical_arguments']=dict(tokens=list(map(str,tokenize(route.arithmetic.expression))),value=route.arithmetic.value)
        elif route.action:
            app=registered_application(route.action.target) if route.action.operation=='open_application' else None
            result['canonical_arguments']=dict(operation=route.action.operation,target=route.action.target,
                registered_app_id=app.app_id if app else None,executable=False)
    except TextError as error:
        result['error_code']=error.code
        result['intent']='arithmetic_error' if error.code.startswith('ARITHMETIC_') else 'invalid'
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--text',required=True,help='UI’dan aynen kopyalanan raw veya ayrıca etiketlenmiş düzeltilmiş metin')
    parser.add_argument('--source',choices=['raw_stt','edited_text'],default='raw_stt')
    args=parser.parse_args()
    print(json.dumps(inspect_text(args.text,args.source),ensure_ascii=False,indent=2))
