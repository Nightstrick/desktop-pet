import sys

from PySide6.QtWidgets import QApplication

from pet.ui.pet_window import PetWindow

def main():
    app = QApplication(sys.argv)
    windows = PetWindow()
    windows.show()  #显示窗口
    sys.exit(app.exec()); #事件循环
if __name__ == "__main__":
    main()