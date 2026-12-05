"""Pin'li Apache-2.0 KWS varlıklarını hazırlama; varsayılan yalnız plan gösterir."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tarfile
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
POC=ROOT/'.nova-smoke/phase07b1'


def extract_verified(archive, destination, spec):
    if archive.stat().st_size!=spec['archive_size'] or hashlib.sha256(archive.read_bytes()).hexdigest()!=spec['archive_sha256']:
        raise ValueError('Arşiv SHA256/boyutu doğrulanamadı.')
    destination.mkdir(parents=True,exist_ok=True)
    # extractall yok: yalnız exact regular-file allowlist; link/path traversal reddedilir.
    with tarfile.open(archive,'r:bz2') as tar:
        for name,item in spec['files'].items():
            if Path(name).name!=name:raise ValueError('Geçersiz varlık adı.')
            member=tar.getmember(spec['id']+'/'+name)
            if not member.isfile() or member.size!=item['size']:raise ValueError('Varlık türü/boyutu geçersiz.')
            data=tar.extractfile(member).read(item['size']+1)
            if hashlib.sha256(data).hexdigest()!=item['sha256']:raise ValueError('Varlık SHA256 geçersiz.')
            if name=='README.md' and b'license: Apache License 2.0' not in data:raise ValueError('Model lisansı doğrulanamadı.')
            target=destination/name
            if target.is_symlink() or target.resolve().parent!=destination.resolve():raise ValueError('Varlık yolu geçersiz.')
            target.write_bytes(data)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--download',action='store_true',help='İncelenen pin/hash ile modeli indirir; mikrofon açmaz')
    args=parser.parse_args(argv)
    spec=json.loads((ROOT/'contracts/wake_poc_model.json').read_text(encoding='utf-8'))
    print(spec['id'],spec['license'],spec['archive_size'],'byte')
    print('Kaynak: '+spec['source']);print('SHA256: '+spec['archive_sha256'])
    if not args.download:
        print('PLAN: indirme/kurulum/mikrofon işlemi yapılmadı. Hazırlamak için --download.');return
    if POC.is_symlink() or not POC.resolve().is_relative_to((ROOT/'.nova-smoke').resolve()):raise ValueError('POC yolu geçersiz.')
    POC.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(POC).free<128*1048576:raise ValueError('En az128MiB boş disk gerekli.')
    archive=POC/'model.tar.bz2'
    if not archive.exists():
        with urllib.request.urlopen(spec['source'],timeout=30) as response:data=response.read(spec['archive_size']+1)
        if len(data)!=spec['archive_size'] or hashlib.sha256(data).hexdigest()!=spec['archive_sha256']:
            raise ValueError('İndirme boyut/SHA256 doğrulaması başarısız.')
        archive.write_bytes(data)
    extract_verified(archive,POC/'model',spec)
    # Artifact README lisansı ile birlikte tam Apache metni de yerelde tutulur.
    license_url='https://raw.githubusercontent.com/k2-fsa/sherpa-onnx/v2.0.2/LICENSE'
    with urllib.request.urlopen(license_url,timeout=15) as response:license_text=response.read(20001)
    if len(license_text)>20000 or b'Apache License' not in license_text:raise ValueError('Apache license metni doğrulanamadı.')
    (POC/'model/LICENSE').write_bytes(license_text)
    print('Model+lisans hazır; upstream örnek audio çıkarılmadı. Mikrofon KAPALI.')


if __name__=='__main__':main()
