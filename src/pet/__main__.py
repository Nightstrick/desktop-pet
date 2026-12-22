import sys

from PySide6.QtWidgets import QApplication

from pet.app import PetApp
from pet.core.single_instance import SingleInstanceGuard


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    guard = SingleInstanceGuard()
    if not guard.acquire():
        guard.notify_existing()
        sys.exit(0)

    pet_app = PetApp()
    guard.set_activate_callback(pet_app.bring_to_front)
    app.aboutToQuit.connect(guard.release)
    pet_app.start()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
