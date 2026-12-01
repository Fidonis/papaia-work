from __future__ import annotations

from email import message_from_bytes, policy

from mailfakes import sample_message
from work_bff.mail import text
from work_bff.mail.model import Outgoing


def test_plain_message_is_read_with_headers_and_attachment() -> None:
    raw = sample_message(
        subject="=?utf-8?q?Lieferverzug_=C3=BCber_Auftrag?=",
        attachment=("Lieferplan.pdf", b"%PDF-1.7 data"),
    )
    detail = text.detail(raw, message_id="5", unread=True)
    assert detail.subject == "Lieferverzug über Auftrag"
    assert detail.sender is not None
    assert (detail.sender.name, detail.sender.email) == (
        "Bernd Brandt",
        "bernd.brandt@lieferant.example",
    )
    assert [a.email for a in detail.to] == ["lena.vogt@muster.example"]
    assert detail.body.startswith("Guten Tag,\n\nPosition 3")
    assert detail.body_source == "text"
    assert detail.date is not None and detail.date.isoformat() == "2026-11-20T09:12:00+01:00"
    assert [(a.id, a.name, a.content_type, a.size) for a in detail.attachments] == [
        ("0", "Lieferplan.pdf", "application/pdf", 13)
    ]
    found = text.attachment(raw, "0")
    assert found is not None and found.data == b"%PDF-1.7 data"
    assert text.attachment(raw, "1") is None
    assert text.attachment(raw, "x") is None


def test_html_alternative_is_not_an_attachment_and_plain_text_wins() -> None:
    raw = sample_message(body="Nur Text", html="<p>Mit <b>HTML</b></p>")
    detail = text.detail(raw, message_id="1")
    assert detail.body == "Nur Text"
    assert detail.attachments == []


def test_html_only_mail_becomes_text_without_markup_scripts_or_images() -> None:
    html = """<html><head><style>p{color:red}</style><title>t</title></head><body>
    <script>alert(1)</script>
    <h1>Rechnung</h1><p>Sehr geehrte Frau Vogt,<br>anbei die Rechnung.</p>
    <ul><li>Position&nbsp;1</li><li>Position 2</li></ul>
    <p>Zahlen Sie <a href="https://pay.example/x">hier</a>.</p>
    <img src="https://track.example/pixel.gif" alt="">
    <blockquote>Alte Nachricht</blockquote>
    </body></html>"""
    out = text.html_to_text(html)
    assert "alert" not in out and "color" not in out and "pixel" not in out
    assert "Rechnung\n\nSehr geehrte Frau Vogt,\nanbei die Rechnung." in out
    assert "• Position 1\n• Position 2" in out
    assert "hier <https://pay.example/x>" in out
    assert "> Alte Nachricht" in out


def test_format_flowed_is_joined() -> None:
    raw = (
        b"From: a@example.org\r\nTo: b@example.org\r\nSubject: x\r\n"
        b"Content-Type: text/plain; charset=utf-8; format=flowed\r\n\r\n"
        b"Das ist ein langer \r\nAbsatz.\r\n> zitiert \r\n> weiter\r\n-- \r\nSignatur\r\n"
    )
    detail = text.detail(raw, message_id="1")
    # Trailing spaces are dropped for display, also the one of the signature separator.
    assert detail.body == "Das ist ein langer Absatz.\n> zitiert weiter\n--\nSignatur"


def test_unknown_charset_and_broken_headers_do_not_fail() -> None:
    raw = (
        b"From: =?x-unknown?q?Kaputt?= <k@example.org>\r\nTo: \r\nSubject: =?utf-8?b?!!!?=\r\n"
        b"Date: not a date\r\nContent-Type: text/plain; charset=x-unknown\r\n\r\nInhalt \xe4\r\n"
    )
    detail = text.detail(raw, message_id="1")
    assert detail.sender is not None and detail.sender.email == "k@example.org"
    assert detail.date is None
    assert detail.body.startswith("Inhalt")


def test_forwarded_message_is_one_attachment() -> None:
    inner = sample_message(subject="Original")
    outer = (
        b"From: a@example.org\r\nTo: b@example.org\r\nSubject: Fwd\r\nMIME-Version: 1.0\r\n"
        b'Content-Type: multipart/mixed; boundary="b"\r\n\r\n--b\r\n'
        b"Content-Type: text/plain\r\n\r\nSiehe unten\r\n--b\r\n"
        b"Content-Type: message/rfc822\r\n\r\n" + inner + b"\r\n--b--\r\n"
    )
    detail = text.detail(outer, message_id="1")
    assert detail.body == "Siehe unten"
    assert [(a.name, a.content_type) for a in detail.attachments] == [
        ("Original.eml", "message/rfc822")
    ]
    found = text.attachment(outer, "0")
    assert found is not None and b"Subject: Original" in found.data


def test_build_threads_a_reply_and_keeps_bcc_out_of_the_headers() -> None:
    original = message_from_bytes(
        sample_message(message_id="<b2@lieferant.example>"), policy=policy.default
    )
    in_reply_to, references = text.reply_headers(original)
    out = Outgoing(
        from_name="Lena Vogt",
        from_address="lena.vogt@muster.example",
        to=["bernd.brandt@lieferant.example"],
        cc=[],
        bcc=["archiv@muster.example"],
        subject="AW: Lieferverzug",
        body="Einverstanden.\n",
    )
    mime = text.build(out, in_reply_to=in_reply_to, references=references)
    assert mime["In-Reply-To"] == "<b2@lieferant.example>"
    assert mime["References"] == "<b2@lieferant.example>"
    assert mime["From"] == "Lena Vogt <lena.vogt@muster.example>"
    assert mime["Bcc"] is None
    assert mime["Message-ID"].endswith("@muster.example>")
    assert out.recipients == ["bernd.brandt@lieferant.example", "archiv@muster.example"]
