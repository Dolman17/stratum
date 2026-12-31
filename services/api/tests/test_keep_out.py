"""The name of the person a hearing is about never leaves. Every name here is made up."""

import pytest
from stratum.ai.keep_out import Guard, Hider, restore

WHO = ["Jonathan Marsh"]


@pytest.mark.parametrize("text", [
    "Jonathan Marsh left early", "MARSH, JONATHAN", "Mr Marsh said so", "marsh was late", "Jon was there", "ask Johnny", "J. Marsh", "J Marsh", "JMarsh", "signed J.M.", "signed JM", "Mr M. agreed",
    "see Statement_Marsh_v2.docx", "MarshStatement.pdf", "marshstatement.docx", "C:\\cases\\marsh\\x", "jmarsh2@example.test", "@jonmarsh99", "Marsh's van", "Marshs van", "the Mar-\nsh statement", "M a r s h", "Mar sh", "Már\u00adsh",
    "Marhs signed", "Masrh signed", "Mar5h signed", "Marsn signed", "Jonathon Marsh", "Johnathan", "jonathan smiht or jonathan marhs", "\u200bMar\u200bsh", "March told me that he left", "Jonathan\nMarsh", "ＭＡＲＳＨ",
])  # fmt: skip
def test_every_form_of_the_name_is_replaced(text):
    hide = Hider(WHO, [])
    out = hide(f"On Monday {text} by the gate.")
    assert "[" in out
    bare = "".join(c for c in out.lower().replace("\u00ad", "").replace("\u200b", "") if c.isalpha())
    assert "marsh" not in bare and "jon" not in bare and not Guard(WHO).found(out)


@pytest.mark.parametrize("text", ["The gate closed at 18:45 on 2 March 2026", "in March the policy changed", "It was a harbour pallet of stock", "Every pallet needs a signed delivery note", "The manager made a note", "[PERSON_3] and [EMPLOYEE_1] met"])
def test_ordinary_text_stays_as_it_is(text):
    assert Hider(WHO, [])(text) == text


@pytest.mark.parametrize("text", ["a harsh reply", "the marshalling yard", "marshs"])
def test_what_only_might_be_the_name_is_replaced_too(text):
    out = Hider(WHO, [])(text)
    assert "marsh" not in out.lower() and "harsh" not in out


def test_short_names_initials_and_double_names():
    assert "Li" not in (Hider(["Wei Li"], [])("Then Li spoke to Wei about lifting")) and "lifting" in Hider(["Wei Li"], [])("about lifting")
    assert Hider(["Harry Reed"], [])("HR wrote to H.R. and to H Reed").startswith("HR wrote to [EMPLOYEE_1]")
    out = Hider(["Ana Smith-Jones"], [])("Smith-Jones, Ms Jones, Ana Smith and A Smith Jones")
    assert "Smith" not in out and "Jones" not in out and "Ana" not in out
    assert "Brien" not in Hider(["Pat O'Brien"], [])("O’Brien, OBrien and Pat O'Brien")
    assert "José" not in Hider(["Jose Nunez"], [])("José Núñez")


def test_without_a_name_nothing_counts_as_safe():
    assert Guard([]).found("The gate was open") and Guard(["Mr"]).found("The gate was open")


def test_quotations_get_their_own_words_back():
    text = "Mr Marsh told Ada Bell that J. Marsh was “not there” & left.\nMarhs signed it."
    hide = Hider(WHO, [("Ada Bell", "PERSON")])
    sent = hide(text)
    assert sent and "Marsh" not in sent and "Bell" not in sent
    a, b = sent.split("\n")
    got = restore({"items": [{"ref": "D1.1", "quote": a, "text": b}], "conflicts": [{"ref_a": "[D1.1]", "quote_a": b, "ref_b": "D9.9", "quote_b": "made up"}]}, hide, {"D1.1": text})
    assert got["items"][0]["quote"] == text.split("\n")[0] and got["items"][0]["text"] == "Marhs signed it."
    assert got["conflicts"][0] == {"ref_a": "[D1.1]", "quote_a": "Marhs signed it.", "ref_b": "D9.9", "quote_b": "made up"}
