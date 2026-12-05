"""Çevrimdışı dosya replay'i; CAN, mikrofon, ağ veya model açmaz."""
import argparse
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/backend/src'))
from nova.domain.memory_replay import replay


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,help='cases ve profile içeren JSON; sayılar deney içindir')
    parser.add_argument('--template',action='store_true',help='Ölçülmemiş alanları null olan offline şablon; üretim ayarı değil')
    args=parser.parse_args()
    if args.template:
        requirement=dict(physical_increment_mib=None,commit_increment_mib=None)
        print(json.dumps(dict(profile=dict(reserve_physical_mib=None,reserve_commit_mib=None,
            margin_physical_mib=None,margin_commit_mib=None,max_age_ms=None,
            envelopes={'wake_load':{'cold':requirement,'warm':requirement}},released_envelopes={}),
            cases=[dict(stage='wake_load',path=path,trigger='enable',enabled=False,now_ms=None,
                        snapshot=None,after_release=None) for path in ('cold','warm')]),indent=2))
        return 0
    if args.input is None:parser.error('--input veya --template gerekir.')
    try:
        if args.input.stat().st_size>2_000_000:raise ValueError('Dosya çok büyük.')
        data=json.loads(args.input.read_text(encoding='utf-8-sig'))
        if set(data)!={'cases','profile'}:raise ValueError('Yalnız cases/profile kabul edilir.')
        print(json.dumps(replay(data['cases'],data['profile']),ensure_ascii=False,indent=2,allow_nan=False))
    except (ValueError,TypeError,KeyError,OSError):
        parser.error('Replay girdisi geçersiz; sınırlı sayısal cases/profile JSON gerekir.')
    return 0


if __name__=='__main__':raise SystemExit(main())
