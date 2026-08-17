import sys, unicodedata, time, json, os
from dataclasses import dataclass

from PyQt5.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QTextEdit, QPlainTextEdit,
    QMessageBox, QFileDialog, QSpinBox, QStackedWidget
)
from PyQt5.QtCore import QTimer, Qt
from PyQt5.QtGui import QFont

import serial
from serial.tools import list_ports

# OCR
import pdfplumber
from pdf2image import convert_from_path
import pytesseract

# ASR
import vosk
import sounddevice as sd
import numpy as np


# configuraciones
ASR_MODEL_PATH = r"C:\Users\mseil\OneDrive\Escritorio\jjfoihsdfhsadkjhsadg\sfjliuasfdbyucibycbusa\vosk-model-small-es-0.42\vosk-model-small-es-0.42"
PDF_DPI = 200
POPPLER_PATH = r"C:\Users\mseil\Downloads\Release-25.12.0-0\poppler-25.12.0\Library\bin"
TESSERACT_CMD = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD

# braille
BRAILLE_MAP = {
    "a":0b000001, "b":0b000011, "c":0b001001, "d":0b011001, "e":0b010001,
    "f":0b001011, "g":0b011011, "h":0b010011, "i":0b001010, "j":0b011010,
    "k":0b000101, "l":0b000111, "m":0b001101, "n":0b011101, "o":0b010101,
    "p":0b001111, "q":0b011111, "r":0b010111, "s":0b001110, "t":0b011110,
    "u":0b100101, "v":0b100111, "w":0b111010, "x":0b101101, "y":0b111101,
    "z":0b110101,
    "ñ":0b111011,
    "á":0b110111,
    "é":0b101110,
    "í":0b001100,
    "ó":0b101100,
    "ú":0b111110,
    "ü":0b110011,
    " ":0b000000,
}

CAPITAL_SIGN = 0b101000


def strip_accents_keep_enye(text: str) -> str:
    return text.lower()


def text_to_bits(text: str):
    bits_list = []
    for ch in text:
        if ch in "\r\n\t":
            ch = " "
        if ch == " ":
            bits_list.append(BRAILLE_MAP[" "])
            continue


        if ch.isalpha() and ch.upper() == ch and ch.lower() != ch:
            base = ch.lower()
            cell = BRAILLE_MAP.get(base)
            if cell is not None:
                bits_list.append(CAPITAL_SIGN)
                bits_list.append(cell)
                continue
            ch = base


        if ch in BRAILLE_MAP:
            bits_list.append(BRAILLE_MAP[ch])
            continue

        decomp = unicodedata.normalize("NFD", ch)
        base_letters = "".join(
            c for c in decomp if unicodedata.category(c).startswith("L")
        )
        if base_letters:
            base = base_letters[0].lower()
            cell = BRAILLE_MAP.get(base)
            if cell is not None:
                bits_list.append(cell)
                continue
    return bits_list


def bits_to_unicode(bits: int) -> str:
    return chr(0x2800 + (bits & 0x3F))

@dataclass
class BoardInfo:
    port: str
    board_id: int
    ser: serial.Serial


def safe_open(port, baud=115200, max_attempts=3):

    for attempt in range(max_attempts):
        try:
            s = serial.Serial(port, baud, timeout=0.2, write_timeout=0.5)
            time.sleep(2.0)
            s.reset_input_buffer()
            s.reset_output_buffer()
            return s
        except (OSError, serial.SerialException) as e:
            print(f"[DEBUG] Intento {attempt+1} fallido para {port}: {e}")
            time.sleep(0.5)
    return None


def discover_boards():
    boards = []
    print("--- Detectando Arduinos ---")
    ports = list_ports.comports()
    print("Puertos detectados:")
    for p in ports:
        print(f"  {p.device} - {p.description}")

    for p in ports:
        port = p.device
        s = safe_open(port)
        if s is None:
            print(f"[DEBUG] No se pudo abrir {port}")
            continue

        try:
            success = False
            for i in range(10):
                s.write(b"WHO\n")
                s.flush()
                time.sleep(0.2)
                line = s.readline().decode(errors="ignore").strip()
                print(f"[DEBUG] Respuesta {port}: '{line}'")
                if line.startswith("BRAILLE_ARDUINO:"):
                    board_id = int(line.split(":", 1)[1].strip())
                    boards.append(BoardInfo(port=port, board_id=board_id, ser=s))
                    print(f"[DEBUG] Arduino OK -> Puerto={port}, ID={board_id}")
                    success = True
                    break
            if not success:
                print(f"[DEBUG] {port} abierto pero no respondió WHO (lo cierro)")
                s.close()
        except Exception as e:
            print(f"[DEBUG] Error en {port}: {e}")
            try:
                s.close()
            except:
                pass

    boards.sort(key=lambda b: b.board_id)
    print(f"[DEBUG] Total Arduinos detectados: {len(boards)}")
    return boards

def swap_dot3_dot6(bits: int) -> int:
        # intercambia bit2 (dot3) con bit5 (dot6)
        b2 = (bits >> 2) & 1
        b5 = (bits >> 5) & 1
        bits &= ~((1 << 2) | (1 << 5))
        bits |= (b2 << 5) | (b5 << 2)
        return bits & 0x3F

class BrailleApp(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Prototipo B1")
        self.resize(1200, 700)

        
        self.boards = discover_boards()
        self.queue = []          
        self.idx = 0
        self.prev_active = None 

        self.timer = QTimer()
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.send_next_module)

        
        self.pdf_path = None
        self.pdf_num_pages = 0

        
        self.asr_model = None
        self.usb_mic_index = self.detect_usb_mic()

        
        self.font_text = QFont("Segoe UI", 12)
        self.font_braille = QFont("Segoe UI", 26)

        
        self.stack = QStackedWidget()
        self.menu_page = self.build_menu_page()
        self.text_page = self.build_text_page()
        self.ocr_page = self.build_ocr_page()
        self.asr_page = self.build_asr_page()

        self.stack.addWidget(self.menu_page)  
        self.stack.addWidget(self.text_page)  
        self.stack.addWidget(self.ocr_page)   
        self.stack.addWidget(self.asr_page) 

        
        self.status_label = QLabel("Listo.")
        self.status_label.setObjectName("StatusLabel")
        self.update_arduino_status()

        main_layout = QVBoxLayout()
        main_layout.setContentsMargins(16, 12, 16, 12)
        main_layout.setSpacing(8)
        main_layout.addWidget(self.stack)
        main_layout.addWidget(self.status_label)
        self.setLayout(main_layout)

        if not self.boards:
            QMessageBox.warning(
                self, "Sin Arduinos",
                "No se detectó ningún Arduino respondiendo WHO.\n"
                "Puedes seguir usando texto/OCR/ASR, pero no se enviará a Braille."
            )


    def make_title(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("TitleLabel")
        lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        return lbl

    def make_section_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("SectionLabel")
        return lbl

    def update_arduino_status(self):
        if self.boards:
            info = ", ".join(f"ID {b.board_id} ({b.port})" for b in self.boards)
        else:
            info = "Ninguno"

        if self.usb_mic_index is not None:
            mic_txt = f" | Mic USB idx={self.usb_mic_index}"
        else:
            mic_txt = " | Mic por defecto"

        self.status_label.setText(f"Arduinos detectados: {info}{mic_txt}")


    def detect_usb_mic(self):

        try:
            devices = sd.query_devices()
            print("[DEBUG] Dispositivos de audio detectados:")
            for i, dev in enumerate(devices):
                print(f"  {i}: {dev['name']} (in={dev['max_input_channels']}, out={dev['max_output_channels']})")

            for i, dev in enumerate(devices):
                if dev["max_input_channels"] > 0 and "usb" in dev["name"].lower():
                    print(f"[DEBUG] Usando micrófono USB como input: idx={i}, nombre='{dev['name']}'")
                    return i

            print("[DEBUG] No se encontró micro USB, se usará el dispositivo de entrada por defecto.")
        except Exception as e:
            print(f"[DEBUG] Error detectando micro USB: {e}")

        return None


    def build_menu_page(self):
        w = QWidget()
        v = QVBoxLayout()
        v.setContentsMargins(40, 40, 40, 40)
        v.setSpacing(24)

        title = QLabel("Proyecto Braille")
        title.setObjectName("MenuTitleLabel")
        title.setAlignment(Qt.AlignCenter)
        v.addWidget(title)

        subtitle = QLabel("Selecciona el modo de entrada")
        subtitle.setAlignment(Qt.AlignCenter)
        v.addWidget(subtitle)

        btn1 = QPushButton("Texto → Braille")
        btn2 = QPushButton("PDF (OCR) → Braille")
        btn3 = QPushButton("Audio (ASR Vosk) → Braille")

        for b in (btn1, btn2, btn3):
            b.setMinimumHeight(64)

        btn1.clicked.connect(lambda: self.stack.setCurrentIndex(1))
        btn2.clicked.connect(lambda: self.stack.setCurrentIndex(2))
        btn3.clicked.connect(lambda: self.stack.setCurrentIndex(3))

        v.addWidget(btn1)
        v.addWidget(btn2)
        v.addWidget(btn3)
        v.addStretch(1)

        w.setLayout(v)
        return w

    def build_text_page(self):
        w = QWidget()
        main = QVBoxLayout()
        main.setContentsMargins(16, 16, 16, 16)
        main.setSpacing(12)

        header = QHBoxLayout()
        title = self.make_title("Texto → Braille")
        btn_back = QPushButton("← Volver al menú")
        btn_back.clicked.connect(lambda: self.go_back_menu())
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(btn_back)
        main.addLayout(header)


        cols = QHBoxLayout()
        cols.setSpacing(16)


        left = QVBoxLayout()
        left.addWidget(self.make_section_label("Texto de entrada"))
        self.text_in = QTextEdit()
        self.text_in.setPlaceholderText("Escribe aquí el texto normal...")
        self.text_in.setFont(self.font_text)
        left.addWidget(self.text_in)


        center = QVBoxLayout()
        center.addWidget(self.make_section_label("Braille (preview)"))
        self.text_braille_out = QPlainTextEdit()
        self.text_braille_out.setReadOnly(True)
        self.text_braille_out.setFont(self.font_braille)
        center.addWidget(self.text_braille_out)


        right = QVBoxLayout()
        right.addWidget(self.make_section_label("Acciones"))
        btn_send = QPushButton("Enviar al Braille\n(1s por letra)")
        btn_reset = QPushButton("Limpiar texto")
        btn_test = QPushButton("Test pines")
        btn_send.clicked.connect(self.on_text_send)
        btn_reset.clicked.connect(self.on_text_reset)
        btn_test.clicked.connect(self.test_all)

        for b in (btn_send, btn_reset, btn_test):
            b.setMinimumHeight(48)
            right.addWidget(b)

        right.addStretch(1)

        cols.addLayout(left, 3)
        cols.addLayout(center, 3)
        cols.addLayout(right, 1)

        main.addLayout(cols)
        w.setLayout(main)
        return w

    def build_ocr_page(self):
        w = QWidget()
        main = QVBoxLayout()
        main.setContentsMargins(16, 16, 16, 16)
        main.setSpacing(12)

        header = QHBoxLayout()
        title = self.make_title("PDF (OCR) → Braille")
        btn_back = QPushButton("← Volver al menú")
        btn_back.clicked.connect(lambda: self.go_back_menu())
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(btn_back)
        main.addLayout(header)


        top = QHBoxLayout()
        top.setSpacing(12)


        file_box = QVBoxLayout()
        file_box.addWidget(self.make_section_label("Archivo PDF"))
        file_row = QHBoxLayout()
        self.btn_load_pdf = QPushButton("Cargar PDF")
        self.lbl_pdf = QLabel("Sin archivo cargado")
        self.lbl_pdf.setWordWrap(True)
        file_row.addWidget(self.btn_load_pdf)
        file_row.addWidget(self.lbl_pdf)
        file_box.addLayout(file_row)


        range_box = QVBoxLayout()
        range_box.addWidget(self.make_section_label("Rango de páginas"))
        range_row = QHBoxLayout()
        range_row.addWidget(QLabel("Inicio:"))
        self.spin_page_start = QSpinBox()
        self.spin_page_start.setMinimum(1)
        self.spin_page_start.setMaximum(1)
        range_row.addWidget(self.spin_page_start)
        range_row.addWidget(QLabel("Fin:"))
        self.spin_page_end = QSpinBox()
        self.spin_page_end.setMinimum(1)
        self.spin_page_end.setMaximum(1)
        range_row.addWidget(self.spin_page_end)
        range_box.addLayout(range_row)


        self.btn_process_ocr = QPushButton("Procesar rango (texto/OCR)")

        top.addLayout(file_box, 3)
        top.addLayout(range_box, 2)
        top.addWidget(self.btn_process_ocr, 1)
        main.addLayout(top)


        center = QHBoxLayout()
        center.setSpacing(16)

        left = QVBoxLayout()
        left.addWidget(self.make_section_label("Texto extraído"))
        self.ocr_text_out = QTextEdit()
        self.ocr_text_out.setReadOnly(True)
        self.ocr_text_out.setFont(self.font_text)
        left.addWidget(self.ocr_text_out)

        right = QVBoxLayout()
        right.addWidget(self.make_section_label("Braille (preview)"))
        self.ocr_braille_out = QPlainTextEdit()
        self.ocr_braille_out.setReadOnly(True)
        self.ocr_braille_out.setFont(self.font_braille)
        right.addWidget(self.ocr_braille_out)

        center.addLayout(left, 3)
        center.addLayout(right, 3)
        main.addLayout(center)


        bottom = QHBoxLayout()
        bottom.setSpacing(12)

        self.lbl_stats = QLabel("Chars: 0 | Palabras: 0 | Chars válidos braille: 0")
        self.lbl_stats.setObjectName("StatsLabel")

        self.btn_ocr_send = QPushButton("Reenviar al Braille (1s/letra)")
        self.btn_ocr_reset = QPushButton("Reiniciar / Limpiar")

        bottom.addWidget(self.lbl_stats, 4)
        bottom.addStretch(1)
        bottom.addWidget(self.btn_ocr_send)
        bottom.addWidget(self.btn_ocr_reset)

        main.addLayout(bottom)


        self.btn_load_pdf.clicked.connect(self.on_load_pdf)
        self.btn_process_ocr.clicked.connect(self.on_process_ocr)
        self.btn_ocr_send.clicked.connect(self.on_ocr_send)
        self.btn_ocr_reset.clicked.connect(self.on_ocr_reset)

        w.setLayout(main)
        return w

    def build_asr_page(self):
        w = QWidget()
        main = QVBoxLayout()
        main.setContentsMargins(16, 16, 16, 16)
        main.setSpacing(12)

        header = QHBoxLayout()
        title = self.make_title("Audio (ASR Vosk) → Braille")
        btn_back = QPushButton("← Volver al menú")
        btn_back.clicked.connect(lambda: self.go_back_menu())
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(btn_back)
        main.addLayout(header)


        top = QHBoxLayout()
        top.setSpacing(12)

        time_box = QHBoxLayout()
        time_box.addWidget(self.make_section_label("Segundos a grabar:"))
        self.spin_seconds = QSpinBox()
        self.spin_seconds.setMinimum(1)
        self.spin_seconds.setMaximum(300)
        self.spin_seconds.setValue(5)
        time_box.addWidget(self.spin_seconds)

        self.btn_record_asr = QPushButton("Grabar y transcribir")

        top.addLayout(time_box, 2)
        top.addWidget(self.btn_record_asr, 1)
        top.addStretch(1)
        main.addLayout(top)


        center = QHBoxLayout()
        center.setSpacing(16)

        left = QVBoxLayout()
        left.addWidget(self.make_section_label("Texto reconocido"))
        self.asr_text_out = QTextEdit()
        self.asr_text_out.setReadOnly(True)
        self.asr_text_out.setFont(self.font_text)
        left.addWidget(self.asr_text_out)

        right = QVBoxLayout()
        right.addWidget(self.make_section_label("Braille (preview)"))
        self.asr_braille_out = QPlainTextEdit()
        self.asr_braille_out.setReadOnly(True)
        self.asr_braille_out.setFont(self.font_braille)
        right.addWidget(self.asr_braille_out)

        center.addLayout(left, 3)
        center.addLayout(right, 3)
        main.addLayout(center)


        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.btn_asr_send = QPushButton("Reenviar al Braille (1s/letra)")
        self.btn_asr_reset = QPushButton("Reiniciar / Limpiar")
        bottom.addWidget(self.btn_asr_send)
        bottom.addWidget(self.btn_asr_reset)
        main.addLayout(bottom)


        self.btn_record_asr.clicked.connect(self.on_record_asr)
        self.btn_asr_send.clicked.connect(self.on_asr_send)
        self.btn_asr_reset.clicked.connect(self.on_asr_reset)

        w.setLayout(main)
        return w


    def go_back_menu(self):
        self.timer.stop()
        self.queue = []
        self.idx = 0
        self.prev_active = None
        self.stack.setCurrentIndex(0)
        self.status_label.setText("Listo.")

    def start_braille_sequence(self, text: str):
        if not self.boards:
            QMessageBox.warning(self, "Sin Arduinos", "No hay Arduinos conectados.")
            return

        bits_list = text_to_bits(text)
        if not bits_list:
            QMessageBox.information(self, "Sin texto", "El texto a enviar está vacío.")
            return


        self.queue = []
        num_modules = 2
        for i, bits in enumerate(bits_list):
            board_idx = (i // num_modules) % len(self.boards)
            module_idx = i % num_modules
            self.queue.append((board_idx, module_idx, bits))

        self.idx = 0
        self.prev_active = None

        self.status_label.setText(f"Enviando {len(self.queue)} celdas a Braille...")

        self.timer.stop()
        self.send_next_module()
        if len(self.queue) > 1:
            self.timer.start()



    def send_next_module(self):

        if self.prev_active is not None:
            bidx_prev, midx_prev = self.prev_active
            try:
                ser_prev = self.boards[bidx_prev].ser
                ser_prev.write(f"CELL 00 {midx_prev}\n".encode())
                ser_prev.flush()
            except Exception as e:
                print(f"[DEBUG] Error apagando anterior: {e}")


        if self.idx >= len(self.queue):
            self.timer.stop()
            self.prev_active = None
            self.status_label.setText("Secuencia Braille terminada.")
            return


        bidx, midx, bits = self.queue[self.idx]
        try:
            ser = self.boards[bidx].ser
            send_bits = bits
            if self.boards[bidx].board_id == 1 and midx == 0:
                send_bits = swap_dot3_dot6(bits)

            ser.write(f"CELL {send_bits:02X} {midx}\n".encode())
            # ser.write(f"CELL {bits:02X} {midx}\n".encode())
            ser.flush()
            print(f"[DEBUG] Celda {self.idx+1}/{len(self.queue)} -> "
                  f"ArduinoID={self.boards[bidx].board_id} ({self.boards[bidx].port}), "
                  f"Modulo={midx}, Bits={bits:02X}")
        except Exception as e:
            print(f"[DEBUG] Error enviando CELL: {e}")

        self.prev_active = (bidx, midx)
        self.idx += 1
        self.status_label.setText(
            f"Mostrando celda {self.idx}/{len(self.queue)} en Braille..."
        )

    def reset_braille_hw(self):
        self.timer.stop()
        self.idx = 0
        self.queue = []
        self.prev_active = None
        for b in self.boards:
            try:
                b.ser.write(b"CLEAR\n")
                b.ser.flush()
            except:
                pass

    def test_all(self):
        self.reset_braille_hw()
        for b in self.boards:
            try:
                b.ser.write(b"TEST\n")
                b.ser.flush()
                print(f"[DEBUG] TEST -> ArduinoID={b.board_id}")
            except Exception as e:
                print(f"[DEBUG] Error TEST ArduinoID={b.board_id}: {e}")
        self.status_label.setText("Testeando pines (200ms por punto en cada Arduino).")


    def on_text_send(self):
        text = self.text_in.toPlainText()
        self.text_braille_out.setPlainText(
            "".join(bits_to_unicode(b) for b in text_to_bits(text.lower()))
        )
        self.start_braille_sequence(text.lower())

    def on_text_reset(self):
        self.text_in.clear()
        self.text_braille_out.clear()
        self.reset_braille_hw()
        self.status_label.setText("Texto limpiado.")


    def on_load_pdf(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Seleccionar PDF", "", "PDF (*.pdf)"
        )
        if not path:
            return
        if not os.path.isfile(path):
            QMessageBox.warning(self, "Error", "El archivo seleccionado no existe.")
            return

        self.pdf_path = path


        try:
            with pdfplumber.open(self.pdf_path) as pdf:
                self.pdf_num_pages = len(pdf.pages)
        except Exception as e:
            QMessageBox.critical(self, "Error PDF", f"No se pudo abrir el PDF:\n{e}")
            self.pdf_path = None
            return

        self.lbl_pdf.setText(f"{self.pdf_path} ({self.pdf_num_pages} páginas)")
        self.spin_page_start.setMaximum(self.pdf_num_pages)
        self.spin_page_end.setMaximum(self.pdf_num_pages)
        self.spin_page_start.setValue(1)
        self.spin_page_end.setValue(self.pdf_num_pages)
        self.status_label.setText("PDF cargado correctamente.")

    def on_process_ocr(self):
        if not self.pdf_path:
            QMessageBox.warning(self, "Sin PDF", "Primero carga un archivo PDF.")
            return

        start = self.spin_page_start.value()
        end = self.spin_page_end.value()
        if start > end:
            start, end = end, start

        text_total = ""
        self.status_label.setText(
            f"Procesando páginas {start}–{end} (texto directo / OCR)..."
        )

        try:
            with pdfplumber.open(self.pdf_path) as pdf:
                end = min(end, len(pdf.pages))
                for page_num in range(start - 1, end):
                    page = pdf.pages[page_num]
                    raw_text = page.extract_text() or ""
                    if raw_text.strip():
                        print(f"[DEBUG] Página {page_num+1}: texto directo")
                        text_total += raw_text + "\n"
                    else:
                        print(f"[DEBUG] Página {page_num+1}: sin texto, usando OCR")
                        images = convert_from_path(
                            self.pdf_path,
                            dpi=PDF_DPI,
                            first_page=page_num+1,
                            last_page=page_num+1,
                            poppler_path=POPPLER_PATH
                        )
                        if images:
                            img = images[0]
                            ocr_text = pytesseract.image_to_string(img, lang="spa")
                            text_total += ocr_text + "\n"
        except Exception as e:
            QMessageBox.critical(self, "Error OCR", f"Ocurrió un error:\n{e}")
            self.status_label.setText("Error durante el OCR.")
            return

        self.ocr_text_out.setPlainText(text_total)


        chars_total = len(text_total)
        words_total = len(text_total.split())

        norm = strip_accents_keep_enye(text_total)
        valid_chars = sum(1 for ch in norm if ch in BRAILLE_MAP)

        self.lbl_stats.setText(
            f"Chars: {chars_total} | Palabras: {words_total} | "
            f"Chars válidos braille: {valid_chars}"
        )


        bits_list = text_to_bits(text_total.lower())
        self.ocr_braille_out.setPlainText(
            "".join(bits_to_unicode(b) for b in bits_list)
        )

        self.status_label.setText("OCR terminado. Enviando al Braille...")

        self.start_braille_sequence(text_total.lower())

    def on_ocr_send(self):
        text = self.ocr_text_out.toPlainText()
        self.start_braille_sequence(text)

    def on_ocr_reset(self):
        self.reset_braille_hw()
        self.ocr_text_out.clear()
        self.ocr_braille_out.clear()
        self.lbl_stats.setText("Chars: 0 | Palabras: 0 | Chars válidos braille: 0")
        self.status_label.setText("OCR reiniciado / limpiado.")


    def on_record_asr(self):
        seconds = self.spin_seconds.value()
        try:

            if self.asr_model is None:
                print("[DEBUG] Cargando modelo Vosk...")
                self.status_label.setText("Cargando modelo Vosk...")
                self.asr_model = vosk.Model(ASR_MODEL_PATH)
                self.status_label.setText("Modelo Vosk cargado.")

            fs = 16000
            num_samples = int(seconds * fs)
            QMessageBox.information(
                self, "Grabando",
                f"Se grabarán {seconds} segundos de audio.\n"
                "Habla después de cerrar este mensaje."
            )


            record_kwargs = {
                "samplerate": fs,
                "channels": 1,
                "dtype": "int16"
            }
            if self.usb_mic_index is not None:
                record_kwargs["device"] = self.usb_mic_index
                msg_mic = f" (mic USB idx={self.usb_mic_index})"
            else:
                msg_mic = " (dispositivo por defecto)"

            print(f"[DEBUG] Grabando {seconds}s{msg_mic}...")
            self.status_label.setText(f"Grabando {seconds} segundos de audio{msg_mic}...")
            audio = sd.rec(num_samples, **record_kwargs)
            sd.wait()
            print("[DEBUG] Grabación terminada. Transcribiendo...")
            self.status_label.setText("Transcribiendo audio...")

            rec = vosk.KaldiRecognizer(self.asr_model, fs)

            rec.AcceptWaveform(audio.tobytes())
            result = rec.Result()
            data = json.loads(result)
            text = data.get("text", "")

            self.asr_text_out.setPlainText(text)
            bits_list = text_to_bits(text)
            self.asr_braille_out.setPlainText(
                "".join(bits_to_unicode(b) for b in bits_list)
            )
            self.status_label.setText("ASR completado. Enviando al Braille...")


            self.start_braille_sequence(text)

        except Exception as e:
            QMessageBox.critical(self, "Error ASR", f"Error en grabación/transcripción:\n{e}")
            self.status_label.setText("Error en ASR.")

    def on_asr_send(self):
        text = self.asr_text_out.toPlainText()
        self.start_braille_sequence(text)

    def on_asr_reset(self):
        self.reset_braille_hw()
        self.asr_text_out.clear()
        self.asr_braille_out.clear()
        self.status_label.setText("ASR reiniciado / limpiado.")


    def reset_all(self):
        self.reset_braille_hw()
        self.text_in.clear()
        self.text_braille_out.clear()
        self.ocr_text_out.clear()
        self.ocr_braille_out.clear()
        self.asr_text_out.clear()
        self.asr_braille_out.clear()
        self.lbl_stats.setText("Chars: 0 | Palabras: 0 | Chars válidos braille: 0")
        self.status_label.setText("Todo limpiado.")

    def closeEvent(self, event):

        try:
            self.timer.stop()
        except:
            pass
        for b in getattr(self, "boards", []):
            try:
                if b.ser:
                    b.ser.close()
            except:
                pass
        super().closeEvent(event)


if __name__ == "__main__":
    app = QApplication(sys.argv)

    app.setStyleSheet("""
        QWidget {
            background-color: #20232A;
            color: #F5F5F5;
            font-family: Segoe UI, Arial;
            font-size: 13px;
        }
        #MenuTitleLabel {
            font-size: 26px;
            font-weight: 700;
            margin-bottom: 4px;
        }
        #TitleLabel {
            font-size: 20px;
            font-weight: 600;
            margin-bottom: 6px;
        }
        #SectionLabel {
            font-size: 13px;
            font-weight: 600;
            margin-bottom: 4px;
        }
        #StatsLabel {
            color: #BBBBBB;
        }
        #StatusLabel {
            font-size: 11px;
            color: #AAAAAA;
            padding-top: 4px;
        }
        QTextEdit, QPlainTextEdit {
            background-color: #252830;
            border: 1px solid #3A3F4B;
            border-radius: 6px;
            padding: 6px;
        }
        QPushButton {
            background-color: #3C78D8;
            border-radius: 6px;
            font-size: 22px;
            padding: 8px 14px;
            font-weight: 600;
        }
        QPushButton:hover {
            background-color: #5690F0;
        }
        QPushButton:pressed {
            background-color: #2F5EA3;
        }
        QPushButton:disabled {
            background-color: #555A66;
            color: #AAAAAA;
        }
        QSpinBox {
            background-color: #252830;
            border: 1px solid #3A3F4B;
            border-radius: 4px;
            padding: 2px 6px;
        }
        QLabel {
            line-height: 1.3em;
        }
    """)

    win = BrailleApp()
    win.show()
    sys.exit(app.exec_())
