import pytest

from app.privacy import code_hash, codes_in, redact, redact_text


@pytest.mark.parametrize("text", [
    "call 01XXX-110234 now", "01712345678", "+8801712345678", "+880 1712-345678", "০১৭১২৩৪৫৬৭৮",
    "amar number ০১৭১২-৩৪৫৬৭৮.", "017 1234 5678", "(017)12345678", "01xxx-110234", "8801712345678",
])
def test_phones_are_replaced(text):
    clean = redact_text(text)
    assert "[phone:" in clean
    assert "345678" not in clean and "110234" not in clean and "৩৪৫৬৭৮" not in clean and "5678" not in clean


@pytest.mark.parametrize("text", [
    "TX-7043816 BC-1029", "85,000 Tk at 11:01 PM", "2027-01-01T23:01:00+06:00", "৮৫০০০ টাকা", "01-01-2027 1110", "FZ-1",
])
def test_ids_amounts_and_dates_survive(text):
    assert redact_text(text) == text


def test_equal_numbers_look_equal():
    assert redact_text("+8801712345678") == redact_text("০১৭১২৩৪৫৬৭৮") != redact_text("01712345679")


def test_fields_are_dropped_and_codes_become_hashes():
    clean = redact({"phone": "01XXX-1", "code": "482913", "deep": [{"token": "secret", "text": "01712345678"}]})
    assert "phone" not in clean and clean["code"] is None and "token" not in clean["deep"][0]
    assert clean["code_hash"] in codes_in("code holo ৪৮২৯১৩") and code_hash("111111") not in codes_in("482913")
