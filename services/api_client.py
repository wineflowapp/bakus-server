import requests

SERVER_URL = "http://127.0.0.1:8000"


def validate_license(adega_id: str, pin_code: str, pc_id: str, app_version: str = "1.0.0"):
    try:
        response = requests.post(
            f"{SERVER_URL}/license/validate",
            json={
                "adega_id": adega_id,
                "pin_code": pin_code,
                "pc_id": pc_id,
                "app_version": app_version,
            },
            timeout=5,
        )
        return response.json()
    except Exception as e:
        return {"ok": False, "message": f"Erro de ligação: {e}"}