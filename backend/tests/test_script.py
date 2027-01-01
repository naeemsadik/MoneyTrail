from app.graphs.nodes.plain_words import MESSAGES, NOT_KNOWN, NOT_YOURS, OTHER_ACCOUNT, RECEIVED
from app.llm.script import _LETTERS, WRITE_IN, one_script, wrong_letters


def test_a_stray_bangla_syllable_becomes_latin():
    assert one_script("support paowa jayনি. ৫০০ taka", "banglish") == "support paowa jayni. 500 taka"
    assert one_script("bondho hoyeছে।", "banglish") == "bondho hoyechhe."


def test_whole_sentences_in_the_wrong_letters_are_noticed():
    assert wrong_letters("আমাদের রেকর্ডে এই শাখার ঠিকানা নেই।", "banglish")
    assert not wrong_letters("support paowa jayনি. 500 taka, doya kore branch e jogajog korun", "banglish")
    assert not wrong_letters("আমাদের রেকর্ডে নেই।", "bangla")


def test_bangla_stays_bangla_and_every_letter_is_known():
    assert one_script("আপনার টাকা", "bangla") == "আপনার টাকা"
    letters = [chr(c) for c in (*range(0x0995, 0x09A9), *range(0x09AA, 0x09B1), 0x09B2, *range(0x09B6, 0x09BA))]
    assert all(_LETTERS[c].isascii() for c in letters)


def test_every_fixed_sentence_exists_in_all_three_languages():
    for texts in (*MESSAGES.values(), RECEIVED, NOT_KNOWN, NOT_YOURS, OTHER_ACCOUNT):
        assert set(texts) == set(WRITE_IN)
        assert texts["banglish"] == one_script(texts["banglish"], "banglish") and texts["english"].isascii()
