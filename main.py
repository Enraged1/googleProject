import sys
import time
import mss
import numpy as np
import cv2
import pygetwindow as gw
import requests
import base64
import io
import wave
import os
from pathlib import Path
from typing import Optional

# --- New Imports for TTS ---
from gtts import gTTS 

from PyQt6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout, 
                             QLabel, QPushButton, QStackedWidget, QProgressBar,
                             QLineEdit, QTextEdit, QScrollArea, QFrame, QSizePolicy,
                             QComboBox)  
from PyQt6.QtCore import Qt, QTimer, QThread, pyqtSignal, QPoint, QUrl
from PyQt6.QtGui import QImage, QPixmap, QFont
from PyQt6.QtMultimedia import QMediaPlayer, QAudioOutput
import speech_recognition as sr


# ==========================================
# 1. GOOGLE TTS IMPLEMENTATION
# ==========================================
class GoogleTTS:
    """Text-to-Speech using Google TTS (gTTS)"""
    
    def __init__(self, language: str = 'en', slow: bool = False):
        self.language = language
        self.slow = slow
    
    def speak(self, text: str, output_path: str, language: Optional[str] = None, slow: Optional[bool] = None) -> str:
        if not text:
            # Avoid crashing on empty text
            print("Warning: TTS received empty text.")
            return ""
        
        lang = language or self.language
        is_slow = slow if slow is not None else self.slow
        
        print(f"Generating speech for: '{text[:30]}...'")
        
        # Create TTS object
        try:
            tts = gTTS(text=text, lang=lang, slow=is_slow)
            
            # Save to file
            output_path = Path(output_path)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            
            # Save absolute path to ensure QMediaPlayer finds it
            abs_path = str(output_path.resolve())
            tts.save(abs_path)
            print(f"Audio saved to: {abs_path}")
            
            return abs_path
        except Exception as e:
            print(f"TTS Error: {e}")
            return ""

# ==========================================
# 2. WORKER THREAD (Handles Video Capture)
# ==========================================
class WindowCaptureWorker(QThread):
    frame_captured = pyqtSignal(QImage)

    def __init__(self, target_window_name):
        super().__init__()
        self.target_name = target_window_name
        self.running = True
        
        # --- API CONFIGURATION ---
        self.api_url = "https://example.com/api/v1/upload_frame" # REPLACE THIS
        self.api_key = "YOUR_API_KEY_HERE"                       # REPLACE THIS
        self.last_api_time = 0
        self.api_interval = 1.0 

    def run(self):
        with mss.mss() as sct:
            while self.running:
                try:
                    # 1. Capture Logic
                    windows = gw.getWindowsWithTitle(self.target_name)
                    if not windows:
                        time.sleep(1)
                        continue
                    
                    window = windows[0]
                    if window.isMinimized or window.width <= 0:
                        time.sleep(1)
                        continue

                    monitor = {"top": window.top, "left": window.left, "width": window.width, "height": window.height}
                    img = sct.grab(monitor)
                    frame_np = np.array(img)
                    frame_bgr = cv2.cvtColor(frame_np, cv2.COLOR_BGRA2BGR)

                    # 2. Update GUI Preview
                    frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
                    h, w, ch = frame_rgb.shape
                    qt_image = QImage(frame_rgb.data, w, h, ch * w, QImage.Format.Format_RGB888)
                    self.frame_captured.emit(qt_image)

                    # 3. API SEND LOGIC
                    if time.time() - self.last_api_time > self.api_interval:
                        # self.send_frame_to_api(frame_bgr) # Uncomment to enable API
                        self.last_api_time = time.time()
                    
                    time.sleep(0.03) 

                except Exception as e:
                    print(f"Capture Loop Error: {e}")
                    break
    
    def stop(self):
        self.running = False
        self.wait()

    def send_frame_to_api(self, frame_bgr):
        try:
            resized_frame = cv2.resize(frame_bgr, (640, 480))
            _, buffer = cv2.imencode('.jpg', resized_frame)
            jpg_as_text = base64.b64encode(buffer).decode('utf-8')

            payload = { "image": jpg_as_text, "timestamp": time.time() }
            headers = { "Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json" }

            requests.post(self.api_url, json=payload, headers=headers, timeout=2)

        except Exception as e:
            print(f"API Send Error: {e}")

# ==========================================
# 3. VOICE WORKER (Updated with GoogleTTS)
# ==========================================
class VoiceWorker(QThread):
    status_update = pyqtSignal(str)      
    chat_update = pyqtSignal(str, bool) 
    
    def __init__(self):
        super().__init__()
        self.running = True
        self.recognizer = sr.Recognizer()
        
        # --- CONFIGURATION ---
        self.WAKE_WORD = "genius"  
        self.API_URL = "http://localhost:5000/api/process_audio_command" 
        
        # --- INITIALIZE GOOGLE TTS ---
        self.tts = GoogleTTS(language='en')

        # Audio Player Setup
        self.player = QMediaPlayer()
        self.audio_output = QAudioOutput()
        self.player.setAudioOutput(self.audio_output)

    def run(self):
        self.status_update.emit(f"Say '{self.WAKE_WORD}' to start...")
        
        with sr.Microphone() as source:
            self.recognizer.adjust_for_ambient_noise(source, duration=1)
            
            while self.running:
                try:
                    print("Waiting for wake word...")
                    audio = self.recognizer.listen(source, timeout=1, phrase_time_limit=5)
                    
                    try:
                        text = self.recognizer.recognize_google(audio).lower()
                        print(f"Heard: {text}")
                        
                        if self.WAKE_WORD in text:
                            self.trigger_active_mode(source)
                            
                    except sr.UnknownValueError:
                        pass 
                        
                except sr.WaitTimeoutError:
                    pass 
                except Exception as e:
                    print(f"Voice Error: {e}")

    def trigger_active_mode(self, source):
        self.status_update.emit("Listening for command...")
        
        try:
            command_audio = self.recognizer.listen(source, timeout=5, phrase_time_limit=10)
            self.status_update.emit("Processing...")
            
            wav_data = io.BytesIO()
            with wave.open(wav_data, "wb") as f:
                f.setnchannels(1)
                f.setsampwidth(command_audio.sample_width)
                f.setframerate(command_audio.sample_rate)
                f.writeframes(command_audio.get_raw_data())
            wav_data.seek(0)
            
            self.send_to_api(wav_data)
            
        except sr.WaitTimeoutError:
            self.status_update.emit("Timed out. Say 'Genius' again.")

    def send_to_api(self, audio_file):
        try:
            # If you don't actually have a backend running yet, 
            # you can simulate a response by uncommenting the block below:
            '''
            # SIMULATION BLOCK
            time.sleep(1)
            ai_text = "I heard you perfectly. I am generating this audio using Google TTS."
            self.chat_update.emit(ai_text, False)
            audio_path = self.tts.speak(ai_text, "response.mp3")
            if audio_path: self.play_audio(audio_path)
            self.status_update.emit(f"Say '{self.WAKE_WORD}'...")
            return
            '''

            files = {'file': ('command.wav', audio_file, 'audio/wav')}
            
            # Send POST request
            response = requests.post(self.API_URL, files=files, timeout=10)
            
            if response.status_code == 200:
                data = response.json()
                
                # 1. Get Text Response
                ai_text = data.get("text", "I processed your request.")
                self.chat_update.emit(ai_text, False) 
                
                # 2. GENERATE AUDIO LOCALLY USING GOOGLE TTS
                # We ignore 'audio_url' from API and use 'text' instead
                self.status_update.emit("Generating Speech...")
                
                # Save to a generic filename (will be overwritten each time)
                audio_path = self.tts.speak(ai_text, "response.mp3")
                
                # 3. Play the generated file
                if audio_path:
                    self.play_audio(audio_path)
                
                self.status_update.emit(f"Say '{self.WAKE_WORD}'...")
            else:
                self.status_update.emit("API Error")
                print(response.text)
                
        except Exception as e:
            self.status_update.emit("Connection Failed")
            print(f"API Send Error: {e}")

    def play_audio(self, file_path):
        # Stop previous playback if any
        self.player.stop()
        
        # Load local file
        # Note: We must use QUrl.fromLocalFile for local paths
        url = QUrl.fromLocalFile(file_path)
        self.player.setSource(url)
        self.player.play()

    def stop(self):
        self.running = False
        self.wait()
# ==========================================
# STATISTICS SCREEN (Restored)
# ==========================================
class StatisticsScreen(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout()
        layout.setContentsMargins(20, 20, 20, 20)
        
        lbl_title = QLabel("📊 Usage Statistics")
        lbl_title.setStyleSheet("font-size: 18px; font-weight: bold; color: #333;")
        layout.addWidget(lbl_title)
        
        # Example Content
        stats_container = QFrame()
        stats_container.setStyleSheet("background-color: #f5f5f5; border-radius: 10px; padding: 15px;")
        stats_layout = QVBoxLayout(stats_container)
        
        stats_layout.addWidget(QLabel("Commands Processed: 12"))
        stats_layout.addWidget(QLabel("Active Time: 00:45:20"))
        stats_layout.addWidget(QLabel("API Latency: 120ms"))
        
        layout.addWidget(stats_container)
        layout.addStretch()
        
        self.setLayout(layout)
# ==========================================
# 4. CHAT SCREEN
# ==========================================
class ChatScreen(QWidget):
    def __init__(self):
        super().__init__()
        
        self.main_layout = QVBoxLayout()
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.setLayout(self.main_layout)

        self.lbl_status = QLabel("Initializing Voice...")
        self.lbl_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_status.setStyleSheet("color: #666; font-style: italic; font-size: 12px; margin: 5px;")
        self.main_layout.addWidget(self.lbl_status)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setStyleSheet("border: none; background-color: #f9f9f9;")
        
        self.msg_container = QWidget()
        self.msg_layout = QVBoxLayout(self.msg_container)
        self.msg_layout.addStretch()
        self.msg_layout.setSpacing(10)
        
        self.scroll_area.setWidget(self.msg_container)
        self.main_layout.addWidget(self.scroll_area)

        input_container = QWidget()
        input_container.setStyleSheet("background-color: white; border-top: 1px solid #ddd;")
        input_layout = QHBoxLayout(input_container)
        input_layout.setContentsMargins(10, 10, 10, 10)

        self.input_field = QLineEdit()
        self.input_field.setPlaceholderText("Type a message...")
        self.input_field.setStyleSheet("border: 1px solid #ccc; border-radius: 15px; padding: 8px; background-color: #f0f0f0;")
        self.input_field.returnPressed.connect(self.send_message)

        self.btn_send = QPushButton("➤")
        self.btn_send.setFixedSize(35, 35)
        self.btn_send.setStyleSheet("background-color: #3498db; color: white; border-radius: 17px; font-weight: bold;")
        self.btn_send.clicked.connect(self.send_message)

        input_layout.addWidget(self.input_field)
        input_layout.addWidget(self.btn_send)
        self.main_layout.addWidget(input_container)

        # Start Voice Thread
        self.voice_thread = VoiceWorker()
        self.voice_thread.status_update.connect(self.lbl_status.setText)
        self.voice_thread.chat_update.connect(self.add_bubble)
        self.voice_thread.start()

        self.add_bubble("Hello! Say 'Genius' to speak to me.", is_user=False)

    def send_message(self):
        text = self.input_field.text().strip()
        if not text: return
        self.add_bubble(text, is_user=True)
        self.input_field.clear()
        
        # Simulate interaction manually if needed
        # QTimer.singleShot(600, lambda: self.add_bubble("I heard: " + text, is_user=False))

    def add_bubble(self, text, is_user):
        row_widget = QWidget()
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(10, 2, 10, 2)

        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setMaximumWidth(220)
        color = '#3498db' if is_user else '#e0e0e0'
        text_color = 'white' if is_user else 'black'
        lbl.setStyleSheet(f"background-color: {color}; color: {text_color}; border-radius: 10px; padding: 10px;")

        if is_user:
            row_layout.addStretch()
            row_layout.addWidget(lbl)
        else:
            row_layout.addWidget(lbl)
            row_layout.addStretch()

        self.msg_layout.addWidget(row_widget)
        QTimer.singleShot(10, lambda: self.scroll_area.verticalScrollBar().setValue(self.scroll_area.verticalScrollBar().maximum()))

# ==========================================
# 5. SCREEN SHARE SCREEN
# ==========================================
# ==========================================
# 5. SCREEN SHARE SCREEN (Updated with Dropdown)
# ==========================================
class ScreenShareScreen(QWidget):
    def __init__(self):
        super().__init__()
        self.worker = None 
        
        layout = QVBoxLayout()
        layout.setContentsMargins(20, 20, 20, 20)
        
        lbl = QLabel("🖥️ Window Share")
        lbl.setStyleSheet("font-size: 18px; font-weight: bold;")
        layout.addWidget(lbl)

        # --- SELECTION AREA ---
        select_layout = QHBoxLayout()
        

        # Dropdown for windows
        self.combo_windows = QComboBox()
        
        # ADD THIS STYLESHEET
        self.combo_windows.setStyleSheet("""
            QComboBox {
                padding: 5px;
                border: 1px solid #ccc;
                border-radius: 5px;
                background-color: white; /* Main box background */
                color: black;
            }
            QComboBox::drop-down {
                border: none;
            }
            QComboBox::down-arrow {
                image: none; /* Optional: Uses default arrow if not set */
                border-left: 1px solid #ccc;
                width: 15px;
            }
            /* This specific part fixes the dropdown list transparency */
            QComboBox QAbstractItemView {
                background-color: white;
                border: 1px solid #ccc;
                selection-background-color: #3498db;
                color: black;
            }
        """)
        
        select_layout.addWidget(self.combo_windows)
        
        # Refresh button (small icon or text)
        self.btn_refresh = QPushButton("🔄")
        self.btn_refresh.setFixedSize(30, 30)
        self.btn_refresh.setToolTip("Refresh Window List")
        self.btn_refresh.clicked.connect(self.populate_window_list)
        select_layout.addWidget(self.btn_refresh)
        
        layout.addLayout(select_layout)

        # Start/Stop Button
        self.btn_toggle = QPushButton("Start Sharing")
        self.btn_toggle.clicked.connect(self.toggle_sharing)
        self.btn_toggle.setStyleSheet("background-color: #3498db; color: white; padding: 10px; border-radius: 5px;")
        layout.addWidget(self.btn_toggle)

        # Video Feed
        self.video_label = QLabel("Select a window above")
        self.video_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.video_label.setStyleSheet("background-color: black; color: white; border-radius: 10px;")
        
        self.video_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.video_label.setScaledContents(True) 
        self.video_label.setMinimumHeight(200) 
        self.video_label.setMaximumHeight(300) 
        layout.addWidget(self.video_label)

        self.setLayout(layout)
        
        # Populate list on startup
        self.populate_window_list()

    def populate_window_list(self):
        """Fetches all visible window titles and adds them to the dropdown."""
        self.combo_windows.clear()
        windows = gw.getAllTitles()
        # Filter out empty strings and the app's own window
        clean_list = [w for w in windows if w.strip() and w != "AI Assistant"]
        self.combo_windows.addItems(sorted(clean_list))

    def toggle_sharing(self):
        if self.worker is not None and self.worker.isRunning():
            self.worker.stop()
            self.worker = None
            self.btn_toggle.setText("Start Sharing")
            self.btn_toggle.setStyleSheet("background-color: #3498db; color: white; padding: 10px;")
            self.video_label.setText("Stopped")
            self.combo_windows.setEnabled(True) # Re-enable dropdown
            self.btn_refresh.setEnabled(True)
            return

        target_name = self.combo_windows.currentText()
        if not target_name:
            self.video_label.setText("No window selected!")
            return

        self.worker = WindowCaptureWorker(target_name)
        self.worker.frame_captured.connect(self.update_frame)
        self.worker.start()
        
        self.btn_toggle.setText(f"Stop Sharing ({target_name[:10]}...)")
        self.btn_toggle.setStyleSheet("background-color: #e74c3c; color: white; padding: 10px;")
        
        # Disable selection while sharing to prevent errors
        self.combo_windows.setEnabled(False)
        self.btn_refresh.setEnabled(False)

    def update_frame(self, qt_image):
        self.video_label.setPixmap(QPixmap.fromImage(qt_image))

# ==========================================
# 6. MAIN CONTROLLER
# ==========================================
class SmartAssistant(QWidget):
    def __init__(self):
        super().__init__()
        self.is_bubble_mode = False
        self.old_geometry = None
        self.drag_start_point = None
        self.drag_offset = None
        
        self.initUI()
        
    def initUI(self):
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(380, 600)
        self.center_on_screen()

        self.layout = QVBoxLayout()
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.setLayout(self.layout)

        # --- A. MAIN APP CONTAINER ---
        self.main_container = QWidget()
        self.main_container.setStyleSheet("QWidget#MainContainer { background-color: white; border-radius: 15px; border: 1px solid #999; }")
        self.main_container.setObjectName("MainContainer")
        
        # Header
        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(15, 10, 10, 5)
        
        title = QLabel("AI Assistant")
        title.setStyleSheet("border: none; font-weight: bold; font-size: 14px; color: #333;")
        
        btn_minimize = QPushButton("—")
        btn_minimize.setFixedSize(30, 30)
        btn_minimize.setStyleSheet("background-color: #eee; border-radius: 15px; border: none; font-weight: bold;")
        btn_minimize.clicked.connect(self.switch_to_bubble)
        
        btn_close = QPushButton("✕")
        btn_close.setFixedSize(30, 30)
        btn_close.setStyleSheet("background-color: #ff5555; color: white; border-radius: 15px; border: none; font-weight: bold;")
        btn_close.clicked.connect(self.close)

        header_layout.addWidget(title)
        header_layout.addStretch()
        header_layout.addWidget(btn_minimize)
        header_layout.addWidget(btn_close)

        # Stacked Screens
        self.stack = QStackedWidget()
        self.stack.addWidget(StatisticsScreen())  # Index 0 (Restored)
        self.stack.addWidget(ChatScreen())        # Index 1
        self.stack.addWidget(ScreenShareScreen()) # Index 2
        
        self.stack.setCurrentIndex(1) # Start on Chat (Index 1)

        # Navigation Bar
        nav_layout = QHBoxLayout()
        nav_layout.setContentsMargins(10, 5, 10, 15)
        
        btn_stats = QPushButton("Stats")
        btn_stats.clicked.connect(lambda: self.stack.setCurrentIndex(0))

        btn_chat = QPushButton("Chat")
        btn_chat.clicked.connect(lambda: self.stack.setCurrentIndex(1))

        btn_share = QPushButton("Share")
        btn_share.clicked.connect(lambda: self.stack.setCurrentIndex(2))

        for btn in [btn_stats, btn_chat, btn_share]:
            btn.setStyleSheet("padding: 8px; background-color: #f5f5f5; border-radius: 8px; font-weight: bold;")
            nav_layout.addWidget(btn)

        container_layout = QVBoxLayout(self.main_container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.addLayout(header_layout)
        container_layout.addWidget(self.stack)
        container_layout.addLayout(nav_layout)

        # --- B. BUBBLE CONTENT ---
        self.bubble = QLabel("AI")
        self.bubble.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.bubble.setStyleSheet("background-color: #2ecc71; color: white; border-radius: 30px; font-size: 18px; font-weight: bold; border: 2px solid white;")
        self.bubble.hide()

        self.layout.addWidget(self.main_container)
        self.layout.addWidget(self.bubble)
    # --- LOGIC ---
    def switch_to_bubble(self):
        self.is_bubble_mode = True
        self.old_geometry = self.geometry()
        self.main_container.hide()
        self.bubble.show()
        screen = self.screen().availableGeometry()
        self.setGeometry(screen.width() - 80, 60, 60, 60)

    def switch_to_normal(self):
        self.is_bubble_mode = False
        self.bubble.hide()
        self.main_container.show()
        if self.old_geometry:
            self.setGeometry(self.old_geometry)
        else:
            self.resize(380, 600)
            self.center_on_screen()

    def center_on_screen(self):
        screen = self.screen().availableGeometry()
        x = (screen.width() - 380) // 2
        y = (screen.height() - 600) // 2
        self.move(x, y)

    # --- DRAG LOGIC ---
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_start_point = event.globalPosition().toPoint()
            self.drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.MouseButton.LeftButton and self.drag_offset:
            self.move(event.globalPosition().toPoint() - self.drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event):
        if self.is_bubble_mode and event.button() == Qt.MouseButton.LeftButton:
            distance = (event.globalPosition().toPoint() - self.drag_start_point).manhattanLength()
            if distance < 5:
                self.switch_to_normal()

if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = SmartAssistant()
    window.show()
    sys.exit(app.exec())
