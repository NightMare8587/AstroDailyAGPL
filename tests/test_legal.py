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
    assert "<h2>Premium</h2>" in terms and 'Refunds are explained in <a href="https://astrodaily.co.in/refunds.html">' in terms
    assert "Creative Commons" in terms
    privacy = client.get("/legal/privacy").text
    assert "Subscription:" in privacy and "GitHub" in privacy
    assert "Usage and crashes" in privacy and "Firebase Analytics and Crashlytics" in privacy
    assert 'href="/legal/privacy"' in terms and 'href="https://astrodaily.co.in/delete-account.html"' in privacy


def test_privacy_names_the_notification_records_in_both_languages(client):
    en = client.get("/legal/privacy").text
    assert "when you last opened the app, and when you had last opened it on an earlier day" in en
    assert "the last time you opened each feature that a notification can be about" in en
    assert "when you tapped it and when the screen it points to opened" in en
    hi = client.get("/legal/privacy", params={"lang": "hi"}).text
    assert "आपने ऐप आख़िरी बार कब खोला" in hi and "हर एक आपने आख़िरी बार कब खोली" in hi
    assert "आपने उसे कब टैप किया और उससे जुड़ी स्क्रीन कब खुली" in hi


def test_privacy_reminders_are_true_for_old_and_new_apps(client):
    en = client.get("/legal/privacy").text
    assert "at most one a day in older app versions)" in en and "up to six notifications a day" in en
    assert "you can choose All, Fewer or Off" in en
    hi = client.get("/legal/privacy", params={"lang": "hi"}).text
    assert "पुराने ऐप वर्शन में दिन में अधिकतम एक)" in hi and "अधिकतम छह नोटिफ़िकेशन" in hi


def test_payments_are_google_play_with_one_line_for_past_razorpay_ones(client):
    terms, privacy = client.get("/legal/terms").text, client.get("/legal/privacy").text
    assert terms.count("Razorpay") == 1 and privacy.count("Razorpay") == 1
    assert "3-day free trial" in terms and "paid through Razorpay in the past" in terms
    assert "Google Play takes the payment" in privacy


def test_meta_trial_starts_and_the_advertising_id_are_said_and_there_is_no_draft_line(client):
    privacy = client.get("/legal/privacy").text
    assert "that a free trial started and its price, your phone's advertising ID" in privacy
    assert "delete or reset the advertising ID" in privacy
    for path, updated in (("/legal/terms", "1 January 2027"), ("/legal/privacy", "2 January 2027")):
        page = client.get(path).text
        assert "draft" not in page and f"Last updated {updated}" in page


@pytest.mark.parametrize("path,title,words", [
    ("/legal/terms", "नियम और शर्तें", ["अंतिम अपडेट 1 जनवरी 2027", "यह सलाह नहीं है", "मार्गदर्शन के लिए हैं", "3 दिन", "14416", 'href="/legal/privacy?lang=hi"']),
    ("/legal/privacy", "गोपनीयता नीति", ["Meta (Facebook SDK)", "विज्ञापन आईडी", "मुफ़्त ट्रायल",
                                          'href="https://astrodaily.co.in/hi/delete-account.html"', "अंतिम अपडेट 2 जनवरी 2027"])])
def test_the_hindi_pages(client, path, title, words):
    page = client.get(path, params={"lang": "hi"}).text
    assert '<html lang="hi">' in page and f"<h1>{title}</h1>" in page and "अंतिम अपडेट" in page
    assert "support@astrodaily.co.in" in page and "{email}" not in page
    for word in words:
        assert word in page, word
    assert '<html lang="en">' in client.get(path, params={"lang": "fr"}).text


def test_pages_are_not_in_the_api_docs(client):
    assert "/legal/terms" not in client.get("/openapi.json").text
