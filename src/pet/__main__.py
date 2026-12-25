import os
import sys

# 启用 Qt 内置 FreeType 字体引擎：彻底消除 Windows DirectWrite/ClearType 下的中文横画断墨与竖画过锐
if sys.platform == "win32":
    os.environ.setdefault("QT_QPA_PLATFORM", "windows:fontengine=freetype")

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
