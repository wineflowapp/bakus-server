CURRENT_VERSION = "1.0.0"


def get_current_version():
    return CURRENT_VERSION


def check_for_updates():
    return {
        "has_update": False,
        "latest_version": CURRENT_VERSION,
        "message": "Não há atualizações disponíveis."
    }