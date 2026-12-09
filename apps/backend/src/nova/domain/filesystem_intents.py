"""Canonical resolver'ın dar, offline filesystem dilbilgisi."""
import re
from nova.domain.text import normalize_text,matching_text

def resolve_filesystem(text):
    from nova.domain.routing import FilesystemRequest,Clarification,Unsupported,Conversation
    def request(**values):
        from nova.domain.filesystem import name
        from nova.domain.tasks import TaskError
        try:
            if values['name'] is not None:name(values['name'],text=values['operation']!='create_directory')
        except TaskError:return Clarification(reason='ambiguous_target',missing_fields=('request',))
        return FilesystemRequest(**values)
    clean=normalize_text(text).strip().rstrip('.!?');key=matching_text(clean)
    if not re.search(r'\b(?:dosya\w*|klasör\w*|dizin\w*|belgeler\w*|masaüst\w*|metin\w*)\b|\.txt\b',key):return None
    # Existing search/open/MCP grammars retain ownership.
    if re.search(r'\b(?:github|repo\w*|issue\w*)\b|\baç\b|\bara\b|\bbul\b',key):return None
    if not re.search(r'\b(?:göster\w*|listele\w*|oku\w*|oluştur\w*|kopyala\w*|taşı\w*|değiştir\w*|sil\w*|yaz\w*|kaydet\w*|düzenle\w*|çalıştır\w*|birleştir\w*)\b',key):return None
    if any(c in key for c in ('"','“','”','`','‘','’')) or re.search(r'\b(?:gösterme\w*|listeleme\w*|okuma\w*|oluşturma\w*|kopyalama\w*|taşıma\w*|değiştirme\w*|silme\w*|sakın|istemiyorum|varsay\w*|diyelim|örneğin|olsaydı|istesem|nasıl|hakkında)\b',key):return Conversation()
    if re.search(r'\b(?:sonra|ardından|veya|ve|ya da)\b',key) or len(re.findall(r'\b(?:göster|listele|oku|oluştur|kopyala|taşı|değiştir|sil)\b',key))>1:return Clarification(reason='multiple_intents',missing_fields=('request',))
    if re.search(r'\b(?:sil|yaz|kaydet|düzenle|birleştir|üzerine|overwrite|onaysız|izinsiz|çalıştır|terminal|powershell|cmd|indir)\b',key):return Unsupported(reason='unsupported_capability')
    p=re.fullmatch(r'(belgeler|masaüstü)(?:mün|mın|mde|nde|nün)? (?:klasörümün |klasörünün |dizininin )?(?:içeriğini|dosyalarını) (?:göster|listele)',key)
    if p:return request(operation='list_directory',target='documents' if p[1]=='belgeler' else 'desktop',name=None,destination=None)
    p=re.fullmatch(r'(?:masaüstümde|belgeler klasörümde) (.+?) (?:adında|isimli) (?:bir )?klasör oluştur',clean,flags=re.I)
    if p:return request(operation='create_directory',target='desktop' if key.startswith('masaüstümde') else 'documents',name=p[1],destination=None)
    if re.fullmatch(r'(?:seçtiğim|bu) (?:metin )?dosyasını oku|(?:seçtiğim|bu) (?:metin )?dosyayı oku',key):return request(operation='read_text_file',target='selection',name=None,destination=None)
    if re.fullmatch(r'(?:seçtiğim|bu) dosyanın bilgilerini göster',key):return request(operation='get_file_info',target='selection',name=None,destination=None)
    p=re.fullmatch(r'(?:bu|seçtiğim) dosyanın adını (.+?) olarak değiştir',clean,flags=re.I)
    if p:return request(operation='rename_path',target='selection',name=p[1],destination=None)
    p=re.fullmatch(r'(.+?\.txt) dosyasını (belgeler|masaüstü) klasörüne (kopyala|taşı)',clean,flags=re.I)
    if p:return request(operation='copy_file' if matching_text(p[3])=='kopyala' else 'move_file',target='name:'+p[1],name=p[1],destination='documents' if matching_text(p[2])=='belgeler' else 'desktop')
    p=re.fullmatch(r'(?:seçtiğim|bu) dosyayı (?:seçtiğim|seçili) klasöre (kopyala|taşı)',key)
    if p:return request(operation='copy_file' if p[1]=='kopyala' else 'move_file',target='selection',name=None,destination='selection')
    p=re.fullmatch(r'(?:seçili|seçtiğim) klasörde (.+?\.txt) (?:adında|isimli) (?:bir )?metin dosyası oluştur',clean,flags=re.I)
    if p:return request(operation='create_text_file',target='selection',name=p[1],destination=None)
    if re.fullmatch(r'(?:seçili|seçtiğim) klasörün içeriğini (?:göster|listele)',key):return request(operation='list_directory',target='selection',name=None,destination=None)
    if re.fullmatch(r'(?:seçili|seçtiğim) klasörde (.+?) (?:adında|isimli) (?:bir )?klasör oluştur',clean,flags=re.I):
        p=re.fullmatch(r'(?:seçili|seçtiğim) klasörde (.+?) (?:adında|isimli) (?:bir )?klasör oluştur',clean,flags=re.I)
        return request(operation='create_directory',target='selection',name=p[1],destination=None)
    return Clarification(reason='unresolved_reference',missing_fields=('request',))
