import sys
from PySide6.QtWidgets import QApplication, QDialog

from splash_screen import SplashScreen
from login_dialog import LoginDialog
from main_window import MainWindow
from sync_client import SyncClient
sync_client = SyncClient()

window = None
sync_client = SyncClient()


def start_main():
    global window

    login = LoginDialog(sync_client)
    if login.exec() != QDialog.Accepted:
        sys.exit()

    info = login.result_data
    window = MainWindow()
    window.sync_client = sync_client
    window.server_online = bool(info.get("online"))
    window.logged_email = info.get("email", "")

    try:
        if hasattr(window, "update_connection_status_label"):
            window.update_connection_status_label(force=window.server_online)
    except Exception:
        pass

    window.show()


if __name__ == "__main__":
    qt_app = QApplication(sys.argv)
    qt_app.setQuitOnLastWindowClosed(False)

    splash = SplashScreen(start_main)
    splash.show()

    sys.exit(qt_app.exec())
