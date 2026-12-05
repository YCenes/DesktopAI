import pytest
from nova.application.text_processing import TextProcessingService
from nova.domain.text import TextError
from nova.domain.arithmetic import calculate


@pytest.mark.parametrize('text,reply',[
    ('3 artı iki kaçtır.','Beş.'),('3 artı iki kaçtır?','Beş.'),
    ('İki artı iki kaçtır.','Dört.'),('2 + 2 kaçtır','Dört.'),
    ('1.5 + 2.5 kaçtır.','Dört.'),('1,5 + 2,5 kaçtır?','Dört.'),
])
def test_question_suffix_preserves_original_and_numbers(text,reply):
    result=TextProcessingService().process(text)
    assert result.original_text==text and result.reply==reply


@pytest.mark.parametrize('text',['3 artı iki kaçtır. sil','3 artı iki kaçtır!!','1.2.','3 artı iki kaçtır; komut'])
def test_only_known_terminal_question_suffix_is_removed(text):
    with pytest.raises(TextError):calculate(text)


@pytest.mark.parametrize('text,reply',[
    ('2 artı, 2 kaçtır.','Dört.'),('iki artı, iki kaçtır.','Dört.'),
    ('3 eksi, bir kaçtır?','İki.'),('iki çarpı, üç kaçtır.','Altı.'),
    ('iki kere, üç kaçtır.','Altı.'),('altı bölü, iki kaçtır.','Üç.'),
    ('2,5 artı, 1,5 kaçtır.','Dört.'),('2.5 artı, 1.5 kaçtır.','Dört.'),
])
def test_pause_comma_after_operator_preserves_decimal_and_original(text,reply):
    result=TextProcessingService().process(text)
    assert result.original_text==text and result.normalized_text==text and result.reply==reply


@pytest.mark.parametrize('text',['2, artı 2 kaçtır.','2 artı,, 2 kaçtır.','2 artı, 2 kaçtır. sil','2 artı, ali kaçtır.'])
def test_pause_rule_does_not_remove_other_commas_or_trailing_text(text):
    with pytest.raises(TextError):calculate(text)
