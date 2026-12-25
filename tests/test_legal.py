import pytest

from astrodaily.config import get_settings


@pytest.mark.parametrize("path,title", [("/legal/terms", "Terms and Conditions"), ("/legal/privacy", "Privacy Policy")])
def test_pages_are_public_html(client, path, title):
    r = client.get(path)  # no sign-in needed: the app opens them before anyone has an account
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert f"<h1>{title}</h1>" in r.text
    assert "viewport" in r.text  # readable on a phone


def test_privacy_says_what_the_code_really_does(client):
    t = client.get("/legal/privacy").text
    assert "Gemini" in t and "do <b>not</b> send your name, email, birth date" in t
    assert "Tele-MANAS" in t
    assert "delete a birth profile, a chat, or your whole account" in t
    assert "you can ask Dhruv from a notification, and the question and reply are saved in your chat" in t
    assert "Chat photos:" in t and "We do not save the photo itself" in t
    assert "the photo is sent to Gemini with that message to answer it" in t


def test_terms_say_it_is_not_advice_and_dhruv_is_an_ai(client):
    t = client.get("/legal/terms").text
    assert "is medical, legal, financial or mental-health advice" in t
    assert "an AI, not a person or an astrologer" in t
    assert "14416" in t


def test_contact_block_defaults_to_the_support_address_and_can_be_overridden(client, monkeypatch):
    assert 'mailto:support@astrodaily.co.in' in client.get("/legal/privacy").text
    monkeypatch.setenv("LEGAL_CONTACT_EMAIL", "help@example.com")
    get_settings.cache_clear()
    try:
        t = client.get("/legal/privacy").text
        assert 'mailto:help@example.com' in t
        monkeypatch.setenv("LEGAL_CONTACT_EMAIL", '<script>x</script>')
        get_settings.cache_clear()
        assert "<script>x</script>" not in client.get("/legal/terms").text  # escaped
    finally:
        monkeypatch.delenv("LEGAL_CONTACT_EMAIL")
        get_settings.cache_clear()


def test_pages_match_the_website(client):
    terms = client.get("/legal/terms").text
    assert "<h2>Premium</h2>" in terms and "Refunds follow Google Play" in terms
    assert "Creative Commons" in terms
    privacy = client.get("/legal/privacy").text
    assert "Subscription:" in privacy and "GitHub" in privacy
    assert "Usage and crashes" in privacy and "Firebase Analytics and Crashlytics" in privacy
    assert 'href="/legal/privacy"' in terms and 'href="https://astrodaily.co.in/delete-account.html"' in privacy


def test_pages_are_not_in_the_api_docs(client):
    assert "/legal/terms" not in client.get("/openapi.json").text
