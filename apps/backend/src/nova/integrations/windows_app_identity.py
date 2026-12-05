"""Handle-bound, offline Windows Authenticode verification; never executes an image."""
from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
from dataclasses import dataclass, asdict
import hashlib
import os
import uuid

from nova.domain.tasks import TaskError
from nova.infrastructure.windows_native import WindowsNative


def unavailable():
    return TaskError('APP_VERIFICATION_UNAVAILABLE', 'Güvenilir imza kanıtı alınamadı. İzin verilmedi; doğrulamayı daha sonra açıkça yeniden başlatın.', 409)


class GUID(c.Structure):
    _fields_ = [('data', c.c_ubyte * 16)]


class TrustFile(c.Structure):
    _fields_ = [('size', w.DWORD), ('path', w.LPCWSTR), ('handle', w.HANDLE), ('subject', c.c_void_p)]


class TrustData(c.Structure):
    _fields_ = [('size', w.DWORD), ('policy', c.c_void_p), ('sip', c.c_void_p),
               ('ui', w.DWORD), ('revocation', w.DWORD), ('choice', w.DWORD), ('file', c.POINTER(TrustFile)),
               ('action', w.DWORD), ('state', w.HANDLE), ('url', w.LPCWSTR),
               ('flags', w.DWORD), ('context', w.DWORD), ('settings', c.c_void_p)]


class CatalogInfo(c.Structure):
    _fields_ = [('size', w.DWORD), ('path', w.WCHAR * 260)]


class TrustCatalog(c.Structure):
    _fields_ = [('size',w.DWORD),('version',w.DWORD),('catalog',w.LPCWSTR),('tag',w.LPCWSTR),
               ('member',w.LPCWSTR),('handle',w.HANDLE),('hash',c.POINTER(c.c_ubyte)),
               ('hash_size',w.DWORD),('context',c.c_void_p),('admin',w.HANDLE)]


class NoEmbeddedSignature(Exception):
    pass


class Signer(c.Structure):
    _fields_ = [('size', w.DWORD), ('as_of', w.FILETIME), ('cert_count', w.DWORD), ('certs', c.c_void_p),
               ('signer_type', w.DWORD), ('signer', c.c_void_p), ('error', w.DWORD),
               ('counter_count', w.DWORD), ('counters', c.c_void_p), ('chain', c.c_void_p)]


class ProviderCert(c.Structure):
    # Only the documented prefix is accessed.
    _fields_ = [('size', w.DWORD), ('certificate', c.c_void_p)]


class CertificateContext(c.Structure):
    _fields_ = [('encoding',w.DWORD),('encoded',c.POINTER(c.c_ubyte)),('length',w.DWORD)]


class ChainParameters(c.Structure):
    _fields_ = [('size', w.DWORD), ('flags', w.DWORD), ('extra', c.c_void_p)]


class ChainStatus(c.Structure):
    _fields_ = [('size', w.DWORD), ('error', w.DWORD), ('chain', w.LONG), ('element', w.LONG), ('extra', c.c_void_p)]


class Authenticode:
    def __init__(self):
        if os.name != 'nt':
            raise unavailable()
        self.trust = c.WinDLL('wintrust.dll', winmode=0x800)
        self.crypto = c.WinDLL('crypt32.dll', winmode=0x800)
        self.trust.WinVerifyTrust.argtypes = [w.HWND, c.POINTER(GUID), c.POINTER(TrustData)]
        self.trust.WinVerifyTrust.restype = w.LONG
        self.trust.WTHelperProvDataFromStateData.argtypes = [w.HANDLE]
        self.trust.WTHelperProvDataFromStateData.restype = c.c_void_p
        self.trust.WTHelperGetProvSignerFromChain.argtypes = [c.c_void_p, w.DWORD, w.BOOL, w.DWORD]
        self.trust.WTHelperGetProvSignerFromChain.restype = c.POINTER(Signer)
        self.trust.WTHelperGetProvCertFromChain.argtypes = [c.POINTER(Signer), w.DWORD]
        self.trust.WTHelperGetProvCertFromChain.restype = c.POINTER(ProviderCert)
        self.crypto.CertVerifyCertificateChainPolicy.argtypes = [c.c_void_p, c.c_void_p, c.POINTER(ChainParameters), c.POINTER(ChainStatus)]
        self.crypto.CertVerifyCertificateChainPolicy.restype = w.BOOL
        self.crypto.CertGetNameStringW.argtypes = [c.c_void_p, w.DWORD, w.DWORD, c.c_void_p, w.LPWSTR, w.DWORD]
        self.crypto.CertGetNameStringW.restype = w.DWORD

    def verify(self, handle, path, *, policy='microsoft_production_root', leaf_pins=(), return_leaf=False):
        if policy not in ('microsoft_production_root','reviewed_authenticode_leaf') or policy=='reviewed_authenticode_leaf' and not leaf_pins:
            raise TaskError('APP_SIGNATURE_INVALID','Kayıtlı imza politikası veya signer pin bulunamadı.',403)
        try:
            return (self._verify(handle,path) if policy=='microsoft_production_root'
                    else self._verify(handle, path, policy=policy, leaf_pins=leaf_pins, return_leaf=return_leaf))
        except NoEmbeddedSignature:
            if policy!='microsoft_production_root':raise TaskError('APP_SIGNATURE_INVALID','Kayıtlı embedded signer doğrulanamadı.',403) from None
            return self._catalog(handle, path)

    def _catalog(self, handle, path):
        lib = self.trust
        lib.CryptCATAdminAcquireContext2.argtypes=[c.POINTER(w.HANDLE),c.c_void_p,w.LPCWSTR,c.c_void_p,w.DWORD]
        lib.CryptCATAdminAcquireContext2.restype=w.BOOL
        lib.CryptCATAdminCalcHashFromFileHandle2.argtypes=[w.HANDLE,w.HANDLE,c.POINTER(w.DWORD),c.POINTER(c.c_ubyte),w.DWORD]
        lib.CryptCATAdminCalcHashFromFileHandle2.restype=w.BOOL
        lib.CryptCATAdminEnumCatalogFromHash.argtypes=[w.HANDLE,c.POINTER(c.c_ubyte),w.DWORD,w.DWORD,c.c_void_p]
        lib.CryptCATAdminEnumCatalogFromHash.restype=w.HANDLE
        lib.CryptCATCatalogInfoFromContext.argtypes=[w.HANDLE,c.POINTER(CatalogInfo),w.DWORD]
        lib.CryptCATCatalogInfoFromContext.restype=w.BOOL
        lib.CryptCATAdminReleaseCatalogContext.argtypes=[w.HANDLE,w.HANDLE,w.DWORD]
        lib.CryptCATAdminReleaseCatalogContext.restype=w.BOOL
        lib.CryptCATAdminReleaseContext.argtypes=[w.HANDLE,w.DWORD]
        lib.CryptCATAdminReleaseContext.restype=w.BOOL
        admin=w.HANDLE(); catalog=None
        if not lib.CryptCATAdminAcquireContext2(c.byref(admin),None,'SHA256',None,0): raise unavailable()
        try:
            count=w.DWORD()
            rewind(handle)
            if not lib.CryptCATAdminCalcHashFromFileHandle2(admin,handle,c.byref(count),None,0) or count.value!=32: raise unavailable()
            digest=(c.c_ubyte*count.value)()
            rewind(handle)
            if not lib.CryptCATAdminCalcHashFromFileHandle2(admin,handle,c.byref(count),digest,0): raise unavailable()
            catalog=lib.CryptCATAdminEnumCatalogFromHash(admin,digest,count,0,None)
            if not catalog: raise TaskError('APP_SIGNATURE_INVALID','Dosya için güvenilir SHA256 katalog imzası bulunamadı.',403)
            info=CatalogInfo();info.size=c.sizeof(info)
            if not lib.CryptCATCatalogInfoFromContext(catalog,c.byref(info),0): raise unavailable()
            data=TrustCatalog(c.sizeof(TrustCatalog),0,info.path,bytes(digest).hex().upper(),str(path),handle,digest,count.value,None,admin)
            # Catalog bytes are stable too; member hash comes from the already guarded image handle.
            from pathlib import Path
            with WindowsNative().guarded(Path(info.path)):
                try: return self._verify(handle,path,data)
                except NoEmbeddedSignature: raise unavailable() from None
        finally:
            released=True
            if catalog: released=bool(lib.CryptCATAdminReleaseCatalogContext(admin,catalog,0))
            released=bool(lib.CryptCATAdminReleaseContext(admin,0)) and released
            if not released: raise unavailable()

    def _verify(self, handle, path, catalog=None, *, policy='microsoft_production_root', leaf_pins=(), return_leaf=False):
        action = GUID((c.c_ubyte * 16).from_buffer_copy(uuid.UUID('00aac56b-cd44-11d0-8cc2-00c04fc295ee').bytes_le))
        file = TrustFile(c.sizeof(TrustFile), str(path), handle, None)
        # No native dialogs/network. Whole-chain revocation, excluding root, cache only.
        data = TrustData()
        data.size = c.sizeof(data)
        data.ui = 2
        data.revocation = 1
        data.choice = 1 if catalog is None else 2
        data.file = c.pointer(file) if catalog is None else c.cast(c.pointer(catalog),c.POINTER(TrustFile))
        data.action = 1
        data.flags = 0x1000 | 0x80
        result = None
        try:
            rewind(handle)
            status = self.trust.WinVerifyTrust(w.HWND(-1), c.byref(action), c.byref(data))
            if status != 0:
                if status & 0xffffffff == 0x800B0100: raise NoEmbeddedSignature()
                # Missing/offline revocation evidence is not treated as a valid signature.
                if status & 0xffffffff in (0x80092013, 0x800B010E, 0x800B010A):
                    raise unavailable()
                raise TaskError('APP_SIGNATURE_INVALID', 'Not Defteri imzası güvenilir biçimde doğrulanamadı; izin verilmedi.', 403)
            provider = self.trust.WTHelperProvDataFromStateData(data.state)
            signer = self.trust.WTHelperGetProvSignerFromChain(provider, 0, False, 0) if provider else None
            if not signer or signer.contents.size < c.sizeof(Signer) or signer.contents.error or not signer.contents.chain:
                raise unavailable()
            parameters = ChainParameters(c.sizeof(ChainParameters), 0, None)
            chain_status = ChainStatus(); chain_status.size = c.sizeof(chain_status)
            # CERT_CHAIN_POLICY_MICROSOFT_ROOT=7; no test-root/unknown-root allowances.
            chain_policy=7 if policy=='microsoft_production_root' else 2
            if not self.crypto.CertVerifyCertificateChainPolicy(c.c_void_p(chain_policy), signer.contents.chain, c.byref(parameters), c.byref(chain_status)) or chain_status.error:
                raise TaskError('APP_SIGNATURE_INVALID', 'Üretim Microsoft kök zinciri doğrulanamadı.', 403)
            certificate = self.trust.WTHelperGetProvCertFromChain(signer, 0)
            if not certificate or not certificate.contents.certificate:
                raise unavailable()
            if policy=='reviewed_authenticode_leaf':
                context=c.cast(certificate.contents.certificate,c.POINTER(CertificateContext)).contents
                if not context.encoded or not 0<context.length<=65536:raise unavailable()
                fingerprint=hashlib.sha256(c.string_at(context.encoded,context.length)).hexdigest()
                if fingerprint not in leaf_pins:
                    raise TaskError('APP_SIGNATURE_INVALID','Uygulamaya özel reviewed signer pin eşleşmedi; otomatik rotation yapılmadı.',403)
            organization = c.create_string_buffer(b'2.5.4.10')
            name = c.create_unicode_buffer(256)
            length = self.crypto.CertGetNameStringW(certificate.contents.certificate, 3, 0, c.cast(organization, c.c_void_p), name, len(name))
            if not 1 < length < len(name) or name.value != 'Microsoft Corporation':
                raise TaskError('APP_SIGNATURE_INVALID', 'Doğrulanmış imzanın yayıncısı desteklenen Microsoft kimliği değil.', 403)
            result = ('Microsoft Corporation',fingerprint) if return_leaf else 'Microsoft Corporation'
        finally:
            data.action = 2  # WTD_STATEACTION_CLOSE, including failed verification.
            if self.trust.WinVerifyTrust(w.HWND(-1), c.byref(action), c.byref(data)) != 0:
                raise unavailable()
        return result


def rewind(handle):
    kernel=c.WinDLL('kernel32.dll',use_last_error=True,winmode=0x800)
    kernel.SetFilePointerEx.argtypes=[w.HANDLE,c.c_longlong,c.c_void_p,w.DWORD]
    kernel.SetFilePointerEx.restype=w.BOOL
    if not kernel.SetFilePointerEx(handle,0,None,0): raise unavailable()


def hash_handle(handle):
    import msvcrt
    kernel = c.WinDLL('kernel32.dll', use_last_error=True, winmode=0x800)
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.DuplicateHandle.argtypes = [w.HANDLE, w.HANDLE, w.HANDLE, c.POINTER(w.HANDLE), w.DWORD, w.BOOL, w.DWORD]
    kernel.DuplicateHandle.restype = w.BOOL
    kernel.CloseHandle.argtypes = [w.HANDLE]
    duplicate = w.HANDLE()
    current = kernel.GetCurrentProcess()
    if not kernel.DuplicateHandle(current, handle, current, c.byref(duplicate), 0, False, 2):
        raise unavailable()
    try:
        fd = msvcrt.open_osfhandle(duplicate.value, os.O_RDONLY | os.O_BINARY)
    except Exception:
        kernel.CloseHandle(duplicate)
        raise unavailable() from None
    with os.fdopen(fd, 'rb') as stream:
        stream.seek(0)
        return hashlib.file_digest(stream, 'sha256').hexdigest()


@dataclass(frozen=True)
class AppIdentity:
    path: str
    sha256: str
    identity: str
    publisher: str
    installation_kind: str | None = None
    trust_policy: str | None = None
    policy_version: str | None = None
    signer_sha256: str | None = None
    user_sid: str | None = None
    risk_acknowledged: bool | None = None

    def public(self):
        value=asdict(self)
        return value if self.installation_kind else {k:value[k] for k in ('path','sha256','identity','publisher')}


class WindowsAppVerifier:
    def __init__(self, native=None, trust=None):
        self.native = native
        self.trust = trust

    @property
    def policy_version(self):
        from nova.infrastructure.application_registry import policy_manifest_version
        return policy_manifest_version()

    @contextmanager
    def locked(self, app_id='windows.notepad', *, installation_kind=None):
        if self.native is None:self.native=WindowsNative()
        if self.trust is None:self.trust=Authenticode()
        native,trust=self.native,self.trust
        from nova.infrastructure.application_registry import application_image,installation_definition
        from nova.infrastructure.protected_installation import protected_installation,user_installation
        from contextlib import ExitStack
        path = application_image(native, app_id,installation_kind)
        definition=installation_definition(app_id,installation_kind)
        with ExitStack() as stack:
            if definition.verification_policy=='reviewed_authenticode_leaf':
                stack.enter_context(user_installation(native,path,definition) if definition.installation_policy=='user_vscode_c' else protected_installation(native,path,definition))
            info=stack.enter_context(native.guarded(path))
            digest = hash_handle(info.handle)
            if definition.verification_policy=='reviewed_authenticode_leaf':
                publisher,signer=trust.verify(info.handle,path,policy=definition.verification_policy,leaf_pins=definition.leaf_pins,return_leaf=True)
                user=definition.installation_policy=='user_vscode_c'
                yield AppIdentity(str(path),digest,native.fingerprint(info),publisher,'user' if user else 'machine',definition.installation_policy,self.policy_version,signer,native.user_sid() if user else None,False)
            else:
                publisher=trust.verify(info.handle,path)
                yield AppIdentity(str(path), digest, native.fingerprint(info), publisher)
