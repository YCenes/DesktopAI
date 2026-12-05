"""Framework ve cihaz bağımsız ses sözleşmeleri."""
from enum import Enum
from typing import Protocol, Callable
from threading import Event
from dataclasses import dataclass, field

SAMPLE_RATE = 16_000
MAX_SECONDS = 15
MAX_INPUT_BYTES = SAMPLE_RATE * 2 * MAX_SECONDS
MAX_CAPTURE_BYTES = 48000 * 2 * 2 * MAX_SECONDS
MAX_OUTPUT_BYTES = 22_050 * 2 * 30
TEST_SENTENCE = 'Merhaba. Bu NOVA yerel Türkçe ses testidir. Bir, iki, üç.'


class VoiceState(str, Enum):
    IDLE = 'idle'
    LISTENING = 'listening'
    TRANSCRIBING = 'transcribing'
    REVIEWING = 'reviewing'
    PROCESSING = 'processing'
    SPEAKING = 'speaking'
    ERROR = 'error'
    CANCELLED = 'cancelled'


MESSAGES = {
    'VOICE_RECYCLE_FAILED': 'Ses modeli temizliği doğrulanamadı. Metniniz korundu; dinleme kapalı tutulur. CAN’ı yeniden başlatın.',
    'VOICE_BUSY': 'Ses işlemi sürüyor. Önce bitirin veya iptal edin.',
    'VOICE_WORKER_BUSY': 'Önceki ses işlemi kapanıyor. Kısa süre bekleyip yeniden deneyin.',
    'VOICE_SESSION_STALE': 'Bu kontrol eski bir ses oturumuna ait. Güncel durumu bekleyip yeniden deneyin.',
    'VOICE_SESSION_USED': 'Bu kayıt oturumu daha önce kullanıldı. Düğmeyi bırakıp yeniden basın.',
    'VOICE_CLOSED': 'Ses servisi kapanmış. NOVA’yı yeniden başlatın.',
    'MIC_PERMISSION': 'Mikrofon erişimi kapalı. Windows Ayarlar > Gizlilik ve güvenlik > Mikrofon bölümünü kontrol edin.',
    'MIC_UNAVAILABLE': 'Mikrofon bulunamadı veya başka bir uygulama tarafından kullanılıyor.',
    'MIC_DEVICE_CHANGED': 'Seçilen mikrofon değişmiş veya kaldırılmış. Listeyi yenileyip yeniden seçin.',
    'AUDIO_FORMAT': 'Mikrofon ses biçimi desteklenmiyor veya doğrulanamadı.',
    'VAD_NO_SPEECH': 'Ses bölümleme konuşmayı ayıramadı. Kaydı yeniden deneyin.',
    'AUDIO_EMPTY': 'Anlaşılır konuşma algılanmadı. Yeniden basılı tutarak konuşun.',
    'AUDIO_LIMIT': 'Kayıt sınırı aşıldı. En fazla 15 saniye konuşabilirsiniz.',
    'AUDIO_OVERFLOW': 'Ses kaydında veri kaybı oldu. Yeniden deneyin.',
    'STT_TIMEOUT': 'Yerel konuşma tanıma zaman aşımına uğradı.',
    'STT_FAILED': 'Yerel konuşma tanıma tamamlanamadı.',
    'TTS_TIMEOUT': 'Yerel ses üretimi zaman aşımına uğradı.',
    'TTS_FAILED': 'Türkçe ses üretilemedi. Metin yanıtını okuyabilirsiniz.',
    'OUTPUT_UNAVAILABLE': 'Ses çıkış aygıtı kullanılamıyor. Windows ses ayarlarını kontrol edin.',
    'OUTPUT_DEVICE_CHANGED': 'Seçilen ses çıkış aygıtı değişmiş veya kaldırılmış. Aygıt listesini yenileyip yeniden seçin.',
    'PLAYBACK_TIMEOUT': 'Ses çalma zaman aşımına uğradı. Çıkış aygıtını kontrol edip yeniden deneyin.',
    'TTS_INVALID_AUDIO': 'Üretilen ses boş veya PCM biçimi geçersiz. Metin yanıtını okuyabilirsiniz.',
    'VOICE_MODELS': 'Yerel ses modelleri eksik veya bütünlük kontrolü başarısız. Geliştirme kurulumunu kontrol edin.',
    'VOICE_DEPENDENCY': 'Yerel ses bağımlılıkları eksik. Geliştirme kurulumunu kontrol edin.',
    'VOICE_CANCELLED': 'Ses etkileşimi iptal edildi. Çalışan görevler iptal edilmedi.',
    'VOICE_FAILED': 'Ses etkileşimi tamamlanamadı.',
    'ARITHMETIC_INVALID': 'Algılanan aritmetik ifade desteklenmiyor. Algılanan metni kontrol edip yeniden deneyin.',
    'ARITHMETIC_DIVISION_BY_ZERO': 'Sıfıra bölme yapılamaz.',
    'ARITHMETIC_LIMIT': 'Algılanan aritmetik ifade güvenli işlem sınırını aşıyor.',
}


class VoiceError(Exception):
    def __init__(self, code):
        self.code = code if code in MESSAGES else 'VOICE_FAILED'
        self.message = MESSAGES[self.code]
        super().__init__(self.message)


@dataclass
class AudioClip:
    data: bytearray
    sample_rate: int = SAMPLE_RATE
    channels: int = 1
    def duration(self): return len(self.data) / (2 * self.channels * self.sample_rate)
    def __len__(self): return len(self.data)


@dataclass(frozen=True)
class RecognitionResult:
    text: str
    metrics: dict[str, float] = field(default_factory=dict)


class AudioDevice(Protocol):
    def start(self) -> None: ...
    def finish(self) -> AudioClip: ...
    def discard(self) -> None: ...
    def play(self, pcm: bytes, rate: int, volume: float, cancel: Event,
             on_started: Callable[[], None] | None = None) -> dict: ...
    def outputs(self) -> dict: ...
    def select_output(self, device_id: int | None) -> dict: ...
    def inputs(self) -> dict: ...
    def select_input(self, device_id: int | None) -> dict: ...


class SpeechEngine(Protocol):
    def recognize(self, pcm: AudioClip, cancel: Event) -> str: ...
    def recognize_detailed(self, pcm: AudioClip, cancel: Event) -> RecognitionResult: ...
    def synthesize(self, text: str, cancel: Event) -> tuple[bytes, int]: ...
    def close(self) -> None: ...


def validate_pcm(pcm, rate):
    if (not isinstance(pcm, (bytes, bytearray)) or not pcm or len(pcm) % 2
            or len(pcm) > MAX_OUTPUT_BYTES or type(rate) is not int or rate != 22050):
        raise VoiceError('TTS_INVALID_AUDIO')
