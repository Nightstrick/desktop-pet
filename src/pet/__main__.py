import sys

from PySide6.QtWidgets import QApplication

from pet.ui.pet_window import PetWindow

def main():
    app = QApplication(sys.argv)
    windows = PetWindow()
    windows.show()
    sys.exit(app.exec()); 
if __name__ == "__main__":
    main()