"""Sabit izole yerel inference süreci. Backend stdin EOF'inde kendiliğinden çıkar."""
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / 'apps/backend/src'), str(root / '.venv/Lib/site-packages')]

if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--stt-model', choices=['tiny', 'base', 'small'], default='tiny')
    parser.add_argument('--beam-size', type=int, choices=[3, 5], default=3)
    from nova.integrations.stt_profiles import PROFILES
    parser.add_argument('--profile',choices=list(PROFILES),default='baseline')
    args = parser.parse_args()
    from nova.integrations.speech_worker import main
    main(args.stt_model, args.beam_size,args.profile)
