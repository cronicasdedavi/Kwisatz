from __future__ import annotations

from app.tools import calculations


def test_finds_real_sums_and_ignores_dates_ranges_and_versions():
    assert calculations("Calcule 1234 * 5678 e salve") == [("1234 * 5678", "7006652")]
    assert calculations("2,5 + 1 x 4") == [("2,5 + 1 x 4", "6,5")]
    for text in ("hoje é 22/12/2026", "páginas 10-20", "versão 1.2.3", "(2+3)*4", "10% + 5", "1.200 + 3",
                 "Python 3.14", "call 21 98888-7777"):
        assert calculations(text) == [], text


def test_pure_sum_is_answered_without_model(client, auth_headers):
    conv = client.post("/api/v1/conversations", json={}, headers=auth_headers).json()["id"]
    reply = client.post(f"/api/v1/conversations/{conv}/messages", json={"content": "Quanto é 1234*5678?"},
                        headers=auth_headers).json()["assistant_message"]
    assert reply["content"] == "1234*5678 = 7006652" and reply["model"] == "kwisatz-calculadora"
