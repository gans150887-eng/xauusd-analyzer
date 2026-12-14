"""Accurate Online API connection check."""

import requests


API_URL = "https://account.accurate.id/api/db-list.do"


def get_databases(access_token: str) -> list:
    if not access_token.strip():
        raise RuntimeError("Accurate access token tidak boleh kosong.")
    try:
        response = requests.get(
            API_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20,
        )
    except requests.RequestException as error:
        raise RuntimeError(
            f"Tidak dapat terhubung ke Accurate Online ({type(error).__name__})."
        ) from error

    try:
        payload = response.json()
    except ValueError:
        if response.status_code >= 400:
            raise RuntimeError(f"Accurate Online mengembalikan HTTP {response.status_code}.")
        raise RuntimeError("Accurate Online mengembalikan respons JSON yang tidak valid.")

    if not isinstance(payload, dict):
        raise RuntimeError("Accurate Online mengembalikan format respons yang tidak dikenal.")
    if response.status_code >= 400:
        raise RuntimeError(f"Accurate Online mengembalikan HTTP {response.status_code}.")
    if payload.get("s") is not True:
        detail = payload.get("d")
        if isinstance(detail, list):
            detail = "; ".join(str(item) for item in detail)
        if not detail:
            detail = "token tidak valid atau tidak memiliki akses"
        raise RuntimeError(f"Accurate Online menolak koneksi: {detail}")

    databases = payload.get("d")
    if not isinstance(databases, list):
        raise RuntimeError("Respons Accurate Online tidak berisi daftar data usaha yang valid.")
    for database in databases:
        if not isinstance(database, dict) or "id" not in database or "alias" not in database:
            raise RuntimeError("Respons Accurate Online berisi data usaha dengan format tidak valid.")
    return databases


def test_connection(access_token: str) -> dict:
    databases = get_databases(access_token)
    return {"database_count": len(databases)}
