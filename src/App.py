import sys
import os
import io
from pathlib import Path
import importlib.util
import subprocess
import threading
from PySide6.QtCore import QPointF, Qt, QUrl, QMimeData, QObject, Signal, QThread, QSize, QTimer, QProcess
import logging
from PIL import Image
Image.MAX_IMAGE_PIXELS = None

# In the imports section
from PySide6.QtCore import QPointF, Qt, QUrl, QMimeData, QObject, Signal, QThread, QSize, QTimer, QProcess
from PySide6.QtGui import (
    QPixmap, QIcon, QDrag, QMouseEvent,
    QDragEnterEvent, QDragMoveEvent, QDragLeaveEvent, QDropEvent,
    QWheelEvent, QImage, QPainter, QFont
)

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QGroupBox, QRadioButton,
    QPushButton, QTabWidget, QStatusBar, QHBoxLayout, QLabel, QSplitter
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette, QColor

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QLabel,
    QVBoxLayout, QHBoxLayout, QPushButton,
    QListWidget, QListWidgetItem, QTextEdit, QSlider, QFrame,
    QFileDialog, QSizePolicy, QGraphicsView, QGraphicsScene, QSplitter,
    QStatusBar, QMenu, QProgressDialog, QMessageBox, QTabWidget,
    QGroupBox, QCheckBox, QRadioButton, QSpinBox, QComboBox, QProgressBar
)
from PySide6.QtGui import (
    QPixmap, QIcon, QDrag, QMouseEvent,
    QDragEnterEvent, QDropEvent, QWheelEvent, QImage, QPainter, QFont
)
from PIL import ImageQt
from PyQt6.QtGui import QImageReader
QImageReader.setAllocationLimit(2048)  # Increase to 1024 MB

# --- logging setup ---
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)

# --- paths ---
top_dir = Path(__file__).resolve().parent.parent
src_dir = Path(__file__).resolve().parent
sys.path.insert(0, str(src_dir))

# load cache manager
def _load_cache_manager():
    spec = importlib.util.spec_from_file_location(
        'cache', top_dir / 'Process' / 'cache.py'
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.CacheManager

CacheManager = _load_cache_manager()

# --- worker factory ---
def cache_worker_factory(input_dir, cache_dir):
    class CacheWorker(QObject):
        progress = Signal(str)
        finished = Signal(bool)
        cache_activity = Signal(str)

        def __init__(self, input_dir, cache_dir):
            super().__init__()
            self.input_dir = input_dir
            self.cache_dir = cache_dir
            self._is_cancelled = False

        def run(self):
            self.cache_activity.emit(f"Starting cache: {self.input_dir}")
            buf = io.StringIO()
            old_stdout = sys.stdout
            sys.stdout = buf
            success = False
            try:
                cm = CacheManager(input_dir=self.input_dir, cache_dir=self.cache_dir)
                cm.generate_pyramidal_cache()
                success = True
            except Exception as ex:
                self.cache_activity.emit(f"Cache failed: {ex}")
            finally:
                sys.stdout = old_stdout

            if not self._is_cancelled:
                for line in buf.getvalue().splitlines():
                    self.progress.emit(line)
                status = "Cache complete" if success else "Cache failed"
                self.cache_activity.emit(status)
                self.finished.emit(success)

        def cancel(self):
            self._is_cancelled = True

    return CacheWorker(input_dir, cache_dir)


class FileListWidget(QListWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDragEnabled(True)
        self.setMinimumHeight(150)

    def startDrag(self, supportedActions):
        item = self.currentItem()
        if not item:
            return
        mime = QMimeData()
        url = QUrl.fromLocalFile(item.data(Qt.UserRole))
        mime.setUrls([url])
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.CopyAction)


class ZoomableGraphicsView(QGraphicsView):
    zoomChanged = Signal(float)
    maxZoomReached = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene())
        self.setRenderHint(QPainter.Antialiasing)
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorUnderMouse)
        self.zoom_enabled = True
        self.zoom_factor = 1.0
        self.base_zoom = 1.0
        self.min_zoom = 0.1
        self.max_zoom = 20.0
        self.max_zoom_threshold = 5.5
        self.using_original = False
        self._drag_active = False

    def set_image(self, pixmap: QPixmap, preserve_view=False, quality_level=1.0, is_original=False):
        if preserve_view and self.scene() and self.scene().items():
            view_center = self.mapToScene(self.viewport().rect().center())
            old_zoom = self.zoom_factor
        else:
            view_center = None

        self.scene().clear()
        self.scene().addPixmap(pixmap)
        
        if preserve_view and view_center:
            new_center_x = view_center.x() * quality_level
            new_center_y = view_center.y() * quality_level
            
            self.zoom_factor = old_zoom * (quality_level / self.base_zoom)
            self.base_zoom = quality_level
            
            self.resetTransform()
            self.scale(self.zoom_factor, self.zoom_factor)
            self.centerOn(QPointF(new_center_x, new_center_y))
        else:
            self.fitInView(self.scene().itemsBoundingRect(), Qt.KeepAspectRatio)
            self.zoom_factor = 1.0
            self.base_zoom = quality_level
            
        self.using_original = is_original
        self.max_zoom = 1000.0 if is_original else 20.0
        self.zoomChanged.emit(self.zoom_factor)

    def enable_zoom(self, flag: bool):
        self.zoom_enabled = flag

    def wheelEvent(self, event: QWheelEvent):
        if not self.zoom_enabled:
            event.ignore()
            return
            
        if event.angleDelta().y() > 0:
            factor = 1.25
        else:
            factor = 1 / 1.25
            
        new_zoom = self.zoom_factor * factor
        
        if new_zoom < self.min_zoom:
            factor = self.min_zoom / self.zoom_factor
            new_zoom = self.min_zoom
        elif new_zoom > self.max_zoom:
            factor = self.max_zoom / self.zoom_factor
            new_zoom = self.max_zoom
        
        if (self.zoom_factor < self.max_zoom_threshold and 
            new_zoom >= self.max_zoom_threshold and 
            not self.using_original):
            self.maxZoomReached.emit()
            return
            
        self.zoom_factor = new_zoom
        self.scale(factor, factor)
        self.zoomChanged.emit(self.zoom_factor)

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._drag_active = True
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent):
        if event.mimeData().hasUrls() and self._drag_active:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent):
        self._drag_active = False
        event.accept()

    def dropEvent(self, event: QDropEvent):
        self._drag_active = False
        for url in event.mimeData().urls():
            fp = url.toLocalFile()
            if fp.lower().endswith(('.tif', '.tiff')):
                self.window().process_file(fp)
        event.acceptProposedAction()
        
    def contextMenuEvent(self, event):
        menu = QMenu(self)
        add_file = menu.addAction("Add File")
        add_folder = menu.addAction("Add Folder")
        
        action = menu.exec(event.globalPos())
        if action == add_file:
            self.window().choose_file()
        elif action == add_folder:
            self.window().choose_folder()


class ViewportFrame(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setMinimumSize(400, 400)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setStyleSheet("ViewportFrame { border: 1px solid #444; }")
        self.logo_overlay = QLabel(self)
        self.logo_overlay.setAlignment(Qt.AlignTop | Qt.AlignRight)
        self.logo_overlay.setAttribute(Qt.WA_TranslucentBackground)
        self.logo_overlay.setStyleSheet("background: transparent;")
        self.logo_overlay.show()
        self._drag_active = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_logo_position()

    def update_logo_position(self):
        if self.logo_overlay.isVisible() and self.logo_overlay.pixmap() and not self.logo_overlay.pixmap().isNull():
            margin = 10
            logo_size = self.logo_overlay.sizeHint()
            x = self.width() - logo_size.width() - margin
            self.logo_overlay.move(x, margin)

    def set_logo(self, pixmap: QPixmap):
        if pixmap.isNull():
            self.logo_overlay.hide()
        else:
            scaled_pix = pixmap.scaledToWidth(80, Qt.SmoothTransformation)
            self.logo_overlay.setPixmap(scaled_pix)
            self.logo_overlay.show()
            self.update_logo_position()

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._drag_active = True
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent):
        if event.mimeData().hasUrls() and self._drag_active:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent):
        self._drag_active = False
        event.accept()

    def dropEvent(self, event: QDropEvent):
        self._drag_active = False
        for url in event.mimeData().urls():
            fp = url.toLocalFile()
            if fp.lower().endswith(('.tif', '.tiff')):
                self.window().process_file(fp)
        event.acceptProposedAction()


class ProcessDatWorker(QObject):
    progress = Signal(str)
    finished = Signal(bool)
    
    def __init__(self, script_path):
        super().__init__()
        self.script_path = script_path
        self._is_cancelled = False
        
    def run(self):
        try:
            self.progress.emit(f"Starting process_dat.py at: {self.script_path}")
            
            # Run the process_dat.py script
            result = subprocess.run(
                [sys.executable, str(self.script_path)],
                capture_output=True,
                text=True,
                cwd=self.script_path.parent
            )
            
            if result.returncode == 0:
                for line in result.stdout.splitlines():
                    if line.strip():
                        self.progress.emit(line.strip())
                self.finished.emit(True)
            else:
                self.progress.emit(f"Error: {result.stderr}")
                self.finished.emit(False)
                
        except Exception as e:
            self.progress.emit(f"Failed to run process_dat.py: {str(e)}")
            self.finished.emit(False)
            
    def cancel(self):
        self._is_cancelled = True


class MainUI(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Monwatch UI Blizzard V2.0.0 – Satellite Renderer")
        self.resize(1440, 900)
        
        app_font = QFont("Segoe UI", 9)
        QApplication.setFont(app_font)

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage("Ready")
        self._prevent_duplicate_events = False
        self._cache_confirmation_pending = False

        self.input_dir = str(top_dir / 'public' / 'Download')
        self.cache_dir = str(top_dir / 'cache' / 'images')
        os.makedirs(self.cache_dir, exist_ok=True)

        images_dir = top_dir / 'public' / 'images'
        self.latest_path = images_dir / 'latest.png'
        self.pwards_path = images_dir / 'PWARDS.png'
        self.logo_path = images_dir / 'PWARDS.png'

        self.current_base = None
        self.current_original = None
        self.current_zoom = 1.0
        self.zoom_levels = [0.25, 0.5, 1.0]
        self.is_closing = False
        self.active_thread = None
        self.active_worker = None
        self.use_cache = True
        self.progressive_rendering = False
        self.current_quality_level = 0.25
        self._cache_confirmation_pending = True
        self._prevent_duplicate_events = False
        self._suppress_cache_enable_warning = False
        self._suppress_cache_disable_warning = False
        self._reload_timer = None
        self.cache_size_mb = 1000  # Default cache size in MB
        self.gpu_acceleration = False
        self.max_threads = 4
        self.render_quality = "Balanced"
        
        # Process DAT thread
        self.process_dat_thread = None
        self.process_dat_worker = None

        container = QWidget()
        self.setCentralWidget(container)
        self.main_layout = QHBoxLayout(container)
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setHandleWidth(2)
        self.main_layout.addWidget(self.splitter)

        self.left_panel = self._init_left_panel()
        self._init_center_panel()
        self.right_panel = self._init_right_panel()
        self.load_preview_images()
        
        if self.logo_path.exists():
            pixmap = QPixmap(str(self.logo_path))
            self.viewport_frame.set_logo(pixmap)
        else:
            print(f"Logo not found at {self.logo_path}")
            
        self.splitter.setSizes([200, 800, 300])
        self.reset_view()

    def closeEvent(self, event):
        self.is_closing = True
        if self.active_worker:
            self.active_worker.cancel()
        if self.active_thread and self.active_thread.isRunning():
            self.active_thread.quit()
            self.active_thread.wait(2000)
        if self._reload_timer and self._reload_timer.isActive():
            self._reload_timer.stop()
        if self.process_dat_worker:
            self.process_dat_worker.cancel()
        if self.process_dat_thread and self.process_dat_thread.isRunning():
            self.process_dat_thread.quit()
            self.process_dat_thread.wait(2000)
        super().closeEvent(event)

    def _init_left_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setSpacing(8)
        
        if self.logo_path.exists():
            logo_label = QLabel()
            logo_pix = QPixmap(str(self.logo_path)).scaledToWidth(150, Qt.SmoothTransformation)
            logo_label.setPixmap(logo_pix)
            logo_label.setAlignment(Qt.AlignCenter)
            layout.addWidget(logo_label)
        
        # Updated button data with Process Dat button
        button_data = [
            ('📥 Fetch L1b Data', lambda: self.log('Fetching satellite data...'), "#4A6572"),
            ('🖼 Generate Image', lambda: self.log('Processing image...'), "#2E7D32"),
            ('⚙ Download Satellite Data', self.run_process_dat, "#9C27B0"),  # New button - purple color
            ('🔄 Refresh', self.refresh_image, "#0277BD"),
        ]
        
        for text, callback, color in button_data:
            btn = QPushButton(text)
            btn.setStyleSheet(f"""
                QPushButton {{
                    background: {color};
                    color: white;
                    padding: 12px;
                    border-radius: 4px;
                    font-weight: bold;
                }}
                QPushButton:hover {{ 
                    background: #455A64; 
                    border: 1px solid {color};
                }}
                QPushButton:pressed {{ 
                    background: #37474F; 
                }}
            """)
            btn.clicked.connect(callback)
            layout.addWidget(btn)
        
        layout.addStretch()
        panel.setMinimumWidth(180)
        self.splitter.addWidget(panel)
        return panel

    def _init_center_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setSpacing(8)
        
        self.graphics_view = ZoomableGraphicsView()
        self.graphics_view.setScene(QGraphicsScene())
        self.graphics_view.zoomChanged.connect(self.handle_zoom_change)
        self.graphics_view.maxZoomReached.connect(self.confirm_load_original)

        self.viewport_frame = ViewportFrame(self)
        fl = QVBoxLayout(self.viewport_frame)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.addWidget(self.graphics_view)

        btns = QHBoxLayout()
        for txt, val in [('🔍-', -10), ('🔍+', 10)]:
            btn = QPushButton(txt)
            btn.setStyleSheet("padding: 6px;")
            btn.clicked.connect(lambda _, v=val: self.adjust_slider(v))
            btns.addWidget(btn)
        
        layout.addWidget(self.viewport_frame, 1)
        layout.addLayout(btns)
        
        self.splitter.addWidget(panel)

    def _init_right_panel(self):
        self.sidebar = QWidget()
        sidebar_layout = QVBoxLayout(self.sidebar)
        sidebar_layout.setSpacing(8)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        
        files_group = QGroupBox("Files")
        files_group.setStyleSheet("""
            QGroupBox {
                border: 1px solid #444;
                border-radius: 4px;
                margin-top: 1ex;
                font-weight: bold;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 3px 0 3px;
            }
        """)
        files_layout = QVBoxLayout(files_group)
        files_layout.setSpacing(8)
        
        file_btns = QHBoxLayout()
        btn_styles = """
            QPushButton { 
                padding: 8px; 
                border-radius: 4px; 
                background: #37474F; 
                color: white; 
            }
            QPushButton:hover { background: #455A64; }
        """
        
        add_btn = QPushButton("Add File")
        add_btn.setIcon(QIcon.fromTheme("list-add"))
        add_btn.clicked.connect(self.choose_file)
        add_btn.setStyleSheet(btn_styles)
        
        folder_btn = QPushButton("Open Folder")
        folder_btn.setIcon(QIcon.fromTheme("folder-open"))
        folder_btn.clicked.connect(self.choose_folder)
        folder_btn.setStyleSheet(btn_styles)
        
        file_btns.addWidget(add_btn)
        file_btns.addWidget(folder_btn)
        files_layout.addLayout(file_btns)
        
        self.file_list = FileListWidget()
        self.file_list.itemDoubleClicked.connect(self.file_item_double_clicked)
        self.populate_file_list()
        files_layout.addWidget(self.file_list, 1)
        
        sidebar_layout.addWidget(files_group)
        
        self.tab_widget = QTabWidget()
        self.tab_widget.setTabPosition(QTabWidget.West)
        self.tab_widget.setStyleSheet("""
            QTabBar::tab {
                width: 30px;
                height: 30px;
                padding: 0;
                background: #333;
                border: 1px solid #444;
            }
            QTabBar::tab:selected {
                background: #555;
            }
            QTabWidget::pane {
                border: none;
                background: #222;
            }
        """)
        
        self.scene_tab = self._create_scene_tab()
        self.design_tab = self._create_design_tab()
        self.performance_tab = self._create_performance_tab()
        self.development_tab = self._create_development_tab()
        
        self.tab_widget.addTab(self.scene_tab, "🎬")
        self.tab_widget.setTabToolTip(0, "Scene")

        self.tab_widget.addTab(self.design_tab, "🎨")
        self.tab_widget.setTabToolTip(1, "Design")

        self.tab_widget.addTab(self.performance_tab, "⚙")
        self.tab_widget.setTabToolTip(2, "Performance")

        self.tab_widget.addTab(self.development_tab, "🛠")
        self.tab_widget.setTabToolTip(3, "Development/Settings")
        
        sidebar_layout.addWidget(self.tab_widget, 5)
        self.splitter.addWidget(self.sidebar)
        self.sidebar.setMinimumWidth(300)
        return self.sidebar

    def _create_scene_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setSpacing(10)
        
        render_group = QGroupBox("Rendering")
        render_layout = QVBoxLayout(render_group)
        
        self.cache_checkbox = QCheckBox("Use Cache")
        self.cache_checkbox.setChecked(self.use_cache)
        self.cache_checkbox.stateChanged.connect(self.toggle_cache)
        render_layout.addWidget(self.cache_checkbox)
        
        self.progressive_checkbox = QCheckBox("Progressive Rendering")
        self.progressive_checkbox.setChecked(self.progressive_rendering)
        self.progressive_checkbox.setEnabled(not self.use_cache)
        self.progressive_checkbox.stateChanged.connect(self.toggle_progressive_rendering)
        render_layout.addWidget(self.progressive_checkbox)
        
        layout.addWidget(render_group)
        
        quality_group = QGroupBox("Quality Settings")
        quality_layout = QVBoxLayout(quality_group)

        slider_layout = QHBoxLayout()
        slider_layout.addWidget(QLabel("Quality Level:"))
        self.quality_label = QLabel("0.25")
        slider_layout.addWidget(self.quality_label)
        quality_layout.addLayout(slider_layout)

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(1, 3)
        self.slider.setValue(1)
        self.slider.setTickPosition(QSlider.TicksBelow)
        self.slider.setTickInterval(1)
        self.slider.setSingleStep(1)
        self.slider.valueChanged.connect(self.handle_quality_change)
        quality_layout.addWidget(self.slider)

        layout.addWidget(quality_group)
        
        reset_btn = QPushButton("Reset View")
        reset_btn.clicked.connect(self.reset_view)
        reset_btn.setStyleSheet("""
            QPushButton { 
                padding: 8px; 
                background: #5D4037; 
                color: white;
                border-radius: 4px;
            }
            QPushButton:hover { 
                background: #6D5047; 
            }
        """)
        layout.addWidget(reset_btn)
        
        layout.addStretch()
        return tab

    def _create_design_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setSpacing(10)
        
        theme_group = QGroupBox("UI Theme")
        theme_layout = QVBoxLayout(theme_group)
        
        themes = [
            ("Dark Theme", "dark"),
            ("Light Theme", "light"),
            ("Blue Theme", "blue"),
            ("Green Theme", "green"),
            ("Purple Theme", "purple")
        ]
        
        self.theme_buttons = []
        for name, theme_id in themes:
            btn = QRadioButton(name)
            btn.theme_id = theme_id
            if theme_id == "dark":
                btn.setChecked(True)
            self.theme_buttons.append(btn)
            theme_layout.addWidget(btn)
        
        layout.addWidget(theme_group)
        
        layout_group = QGroupBox("Layout Options")
        layout_options = QVBoxLayout(layout_group)
        
        layouts = [
            ("Default", "default"),
            ("Viewport Left", "left"),
            ("Viewport Right", "right"),
            ("Vertical Panels", "vertical"),
            ("Maximized View", "maximized")
        ]
        
        self.layout_buttons = []
        for name, layout_id in layouts:
            btn = QRadioButton(name)
            btn.layout_id = layout_id
            if layout_id == "default":
                btn.setChecked(True)
            self.layout_buttons.append(btn)
            layout_options.addWidget(btn)
        
        layout.addWidget(layout_group)
        
        apply_btn = QPushButton("Apply Settings")
        apply_btn.clicked.connect(self.apply_design_settings)
        apply_btn.setStyleSheet("""
            QPushButton { 
                padding: 8px; 
                background: #0277BD; 
                color: white;
                border-radius: 4px;
                font-weight: bold;
            }
            QPushButton:hover { 
                background: #0288D1; 
            }
        """)
        layout.addWidget(apply_btn)
        
        layout.addStretch()
        return tab

    def _create_performance_tab(self):
        """Create the enhanced performance tab with GPU acceleration, cache size control, etc."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setSpacing(10)
        
        # GPU Acceleration Section
        gpu_group = QGroupBox("GPU Acceleration")
        gpu_layout = QVBoxLayout(gpu_group)
        
        self.gpu_checkbox = QCheckBox("Enable GPU Rendering")
        self.gpu_checkbox.setChecked(self.gpu_acceleration)
        self.gpu_checkbox.stateChanged.connect(self.toggle_gpu_acceleration)
        gpu_layout.addWidget(self.gpu_checkbox)
        
        gpu_info = QLabel("Note: GPU acceleration requires compatible hardware")
        gpu_info.setStyleSheet("color: #888; font-size: 9pt;")
        gpu_info.setWordWrap(True)
        gpu_layout.addWidget(gpu_info)
        
        layout.addWidget(gpu_group)
        
        # Cache Management Section
        cache_group = QGroupBox("Cache Management")
        cache_layout = QVBoxLayout(cache_group)
        
        # Cache size slider
        cache_size_layout = QHBoxLayout()
        cache_size_layout.addWidget(QLabel("Cache Size:"))
        
        self.cache_size_label = QLabel(f"{self.cache_size_mb} MB")
        cache_size_layout.addWidget(self.cache_size_label)
        cache_size_layout.addStretch()
        
        cache_layout.addLayout(cache_size_layout)
        
        self.cache_size_slider = QSlider(Qt.Horizontal)
        self.cache_size_slider.setRange(100, 5000)  # 100MB to 5GB
        self.cache_size_slider.setValue(self.cache_size_mb)
        self.cache_size_slider.setTickPosition(QSlider.TicksBelow)
        self.cache_size_slider.setTickInterval(500)
        self.cache_size_slider.valueChanged.connect(self.update_cache_size_label)
        cache_layout.addWidget(self.cache_size_slider)
        
        # Cache usage indicator
        self.cache_usage_bar = QProgressBar()
        self.cache_usage_bar.setRange(0, 100)
        self.cache_usage_bar.setValue(45)  # Example value
        self.cache_usage_bar.setTextVisible(True)
        self.cache_usage_bar.setFormat("Cache Usage: %p%")
        cache_layout.addWidget(self.cache_usage_bar)
        
        layout.addWidget(cache_group)
        
        # Thread Management Section
        thread_group = QGroupBox("Thread Management")
        thread_layout = QVBoxLayout(thread_group)
        
        thread_count_layout = QHBoxLayout()
        thread_count_layout.addWidget(QLabel("Max Render Threads:"))
        
        self.thread_spinbox = QSpinBox()
        self.thread_spinbox.setRange(1, 16)
        self.thread_spinbox.setValue(self.max_threads)
        self.thread_spinbox.valueChanged.connect(self.update_max_threads)
        thread_count_layout.addWidget(self.thread_spinbox)
        thread_count_layout.addStretch()
        
        thread_layout.addLayout(thread_count_layout)
        
        layout.addWidget(thread_group)
        
        # Render Quality Section
        quality_group = QGroupBox("Render Quality")
        quality_layout = QVBoxLayout(quality_group)
        
        self.quality_combo = QComboBox()
        self.quality_combo.addItems(["Performance", "Balanced", "Quality", "Ultra Quality"])
        self.quality_combo.setCurrentText(self.render_quality)
        self.quality_combo.currentTextChanged.connect(self.update_render_quality)
        quality_layout.addWidget(self.quality_combo)
        
        quality_info = QLabel("Higher quality uses more memory and processing power")
        quality_info.setStyleSheet("color: #888; font-size: 9pt;")
        quality_info.setWordWrap(True)
        quality_layout.addWidget(quality_info)
        
        layout.addWidget(quality_group)
        
        # Performance Actions
        actions_group = QGroupBox("Performance Actions")
        actions_layout = QVBoxLayout(actions_group)
        
        optimize_btn = QPushButton("Optimize Performance")
        optimize_btn.clicked.connect(self.optimize_performance)
        optimize_btn.setStyleSheet("""
            QPushButton { 
                padding: 8px; 
                background: #2E7D32; 
                color: white;
                border-radius: 4px;
            }
            QPushButton:hover { 
                background: #388E3C; 
            }
        """)
        actions_layout.addWidget(optimize_btn)
        
        benchmark_btn = QPushButton("Run Benchmark")
        benchmark_btn.clicked.connect(self.run_benchmark)
        benchmark_btn.setStyleSheet("""
            QPushButton { 
                padding: 8px; 
                background: #F57C00; 
                color: white;
                border-radius: 4px;
            }
            QPushButton:hover { 
                background: #FF9800; 
            }
        """)
        actions_layout.addWidget(benchmark_btn)
        
        layout.addWidget(actions_group)
        
        layout.addStretch()
        return tab

    def _create_development_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setSpacing(10)
        
        log_group = QGroupBox("Log Console")
        log_layout = QVBoxLayout(log_group)
        
        self.log_console = QTextEdit()
        self.log_console.setReadOnly(True)
        self.log_console.setStyleSheet('''
            QTextEdit {
                background: #111; 
                color: #0f0; 
                font-family: Consolas, monospace;
                font-size: 10pt;
                border: none;
            }
        ''')
        log_layout.addWidget(self.log_console, 1)
        
        clear_btn = QPushButton("Clear Log")
        clear_btn.setStyleSheet("padding: 8px; background: #37474F; color: white;")
        clear_btn.clicked.connect(lambda: self.log_console.clear())
        log_layout.addWidget(clear_btn)
        
        layout.addWidget(log_group)
        
        input_group = QGroupBox("Input Directory")
        input_layout = QVBoxLayout(input_group)
        
        self.input_dir_label = QLabel(self.input_dir)
        self.input_dir_label.setWordWrap(True)
        input_layout.addWidget(self.input_dir_label)
        
        change_btn = QPushButton("Change Input Directory")
        change_btn.setStyleSheet("padding: 8px; background: #37474F; color: white;")
        change_btn.clicked.connect(self.choose_folder)
        input_layout.addWidget(change_btn)
        
        layout.addWidget(input_group)
        
        cache_group = QGroupBox("Cache Directory")
        cache_layout = QVBoxLayout(cache_group)
        
        self.cache_dir_label = QLabel(self.cache_dir)
        self.cache_dir_label.setWordWrap(True)
        cache_layout.addWidget(self.cache_dir_label)
        
        clear_cache_btn = QPushButton("Clear Cache")
        clear_cache_btn.setStyleSheet("padding: 8px; background: #D84315; color: white;")
        clear_cache_btn.clicked.connect(self.clear_cache)
        cache_layout.addWidget(clear_cache_btn)
        
        layout.addWidget(cache_group)
        
        debug_group = QGroupBox("Debug Tools")
        debug_layout = QVBoxLayout(debug_group)
        
        debug_cache_btn = QPushButton("Debug Cache")
        debug_cache_btn.setStyleSheet("padding: 8px; background: #5D4037; color: white;")
        debug_cache_btn.clicked.connect(self.run_debug_cache)
        debug_layout.addWidget(debug_cache_btn)
        
        layout.addWidget(debug_group)
        
        layout.addStretch()
        return tab

    def toggle_gpu_acceleration(self, state):
        """Toggle GPU acceleration"""
        self.gpu_acceleration = self.gpu_checkbox.isChecked()
        self.log(f"GPU acceleration {'enabled' if self.gpu_acceleration else 'disabled'}")
        
        if self.gpu_acceleration:
            self.log("Note: GPU acceleration is simulated in this version")
            
    def update_cache_size_label(self, value):
        """Update cache size label when slider changes"""
        self.cache_size_mb = value
        if value >= 1000:
            size_str = f"{value/1000:.1f} GB"
        else:
            size_str = f"{value} MB"
        self.cache_size_label.setText(size_str)
        self.log(f"Cache size set to: {size_str}")
        
    def update_max_threads(self, value):
        """Update maximum thread count"""
        self.max_threads = value
        self.log(f"Maximum render threads set to: {value}")
        
    def update_render_quality(self, quality):
        """Update render quality setting"""
        self.render_quality = quality
        self.log(f"Render quality set to: {quality}")
        
        # Adjust other settings based on quality
        if quality == "Performance":
            self.current_quality_level = 0.25
            self.slider.setValue(1)
        elif quality == "Balanced":
            self.current_quality_level = 0.5
            self.slider.setValue(2)
        elif quality == "Quality":
            self.current_quality_level = 1.0
            self.slider.setValue(3)
        elif quality == "Ultra Quality":
            self.progressive_rendering = True
            self.progressive_checkbox.setChecked(True)
            self.log("Ultra Quality enabled - using progressive rendering")
            
    def optimize_performance(self):
        """Optimize performance settings"""
        self.log("Optimizing performance settings...")
        
        # Set to balanced settings
        self.cache_size_slider.setValue(2000)  # 2GB
        self.thread_spinbox.setValue(4)
        self.quality_combo.setCurrentText("Balanced")
        self.gpu_checkbox.setChecked(True)
        
        self.log("Performance optimization complete!")
        self.status_bar.showMessage("Performance optimized")
        
    def run_benchmark(self):
        """Run a performance benchmark"""
        self.log("Starting performance benchmark...")
        self.status_bar.showMessage("Running benchmark...")
        
        # Simulate benchmark
        import time
        start_time = time.time()
        
        # Simulate some work
        for i in range(5):
            time.sleep(0.1)
            self.log(f"Benchmark progress: {(i+1)*20}%")
            
        elapsed = time.time() - start_time
        self.log(f"Benchmark completed in {elapsed:.2f} seconds")
        self.log(f"Performance Score: {1000/elapsed:.0f} ops/sec")
        self.status_bar.showMessage("Benchmark completed")

    def run_process_dat(self):
        """Run the process_dat.py script"""
        script_path = top_dir / 'Process' / 'process_dat.py'
        
        if not script_path.exists():
            self.log(f"Error: process_dat.py not found at {script_path}")
            QMessageBox.warning(
                self,
                "Script Not Found",
                f"process_dat.py not found at:\n{script_path}"
            )
            return
            
        # Show progress dialog
        self.process_dat_progress = QProgressDialog(
            "Running process_dat.py...",
            "Cancel",
            0, 0,
            self
        )
        self.process_dat_progress.setWindowTitle("Processing Data")
        self.process_dat_progress.setWindowModality(Qt.WindowModal)
        self.process_dat_progress.show()
        
        # Create worker and thread
        self.process_dat_worker = ProcessDatWorker(script_path)
        self.process_dat_thread = QThread()
        
        self.process_dat_worker.moveToThread(self.process_dat_thread)
        
        # Connect signals
        self.process_dat_worker.progress.connect(self.log)
        self.process_dat_worker.finished.connect(self._process_dat_finished)
        
        self.process_dat_thread.started.connect(self.process_dat_worker.run)
        self.process_dat_worker.finished.connect(self.process_dat_thread.quit)
        self.process_dat_worker.finished.connect(self.process_dat_worker.deleteLater)
        self.process_dat_thread.finished.connect(self.process_dat_thread.deleteLater)
        
        # Connect cancel button
        self.process_dat_progress.canceled.connect(self.process_dat_worker.cancel)
        
        # Start the thread
        self.process_dat_thread.start()
        
        self.log("Started process_dat.py script")
        
    def _process_dat_finished(self, success):
        """Handle completion of process_dat.py"""
        if self.process_dat_progress:
            self.process_dat_progress.close()
            
        if success:
            self.log("process_dat.py completed successfully!")
            self.status_bar.showMessage("Data processing complete")
            
            # Refresh file list since new files might have been created
            self.populate_file_list()
            
            QMessageBox.information(
                self,
                "Process Complete",
                "process_dat.py has finished processing data.\n"
                "Check the log for details."
            )
        else:
            self.log("process_dat.py failed or was cancelled")
            self.status_bar.showMessage("Data processing failed")
            
        self.process_dat_worker = None
        self.process_dat_thread = None

    def apply_design_settings(self):
        theme = "dark"
        for btn in self.theme_buttons:
            if btn.isChecked():
                theme = btn.theme_id
                break
        
        layout = "default"
        for btn in self.layout_buttons:
            if btn.isChecked():
                layout = btn.layout_id
                break
        
        self.log(f"Applied: Theme={theme}, Layout={layout}")
        self.apply_theme(theme)
        self.apply_layout(layout)
        self.current_layout = layout
    
    def apply_theme(self, theme):
        palette = QPalette()
        
        if theme == "dark":
            palette.setColor(QPalette.Window, QColor(53, 53, 53))
            palette.setColor(QPalette.WindowText, Qt.white)
            palette.setColor(QPalette.Base, QColor(25, 25, 25))
            palette.setColor(QPalette.AlternateBase, QColor(53, 53, 53))
            palette.setColor(QPalette.Text, Qt.white)
            palette.setColor(QPalette.Button, QColor(53, 53, 53))
            palette.setColor(QPalette.ButtonText, Qt.white)
            palette.setColor(QPalette.Highlight, QColor(142, 45, 197))
            palette.setColor(QPalette.HighlightedText, Qt.white)
            
        elif theme == "light":
            palette.setColor(QPalette.Window, QColor(240, 240, 240))
            palette.setColor(QPalette.WindowText, Qt.black)
            palette.setColor(QPalette.Base, QColor(255, 255, 255))
            palette.setColor(QPalette.AlternateBase, QColor(233, 231, 227))
            palette.setColor(QPalette.Text, Qt.black)
            palette.setColor(QPalette.Button, QColor(240, 240, 240))
            palette.setColor(QPalette.ButtonText, Qt.black)
            palette.setColor(QPalette.Highlight, QColor(0, 120, 215))
            palette.setColor(QPalette.HighlightedText, Qt.white)
            
        elif theme == "blue":
            palette.setColor(QPalette.Window, QColor(30, 60, 90))
            palette.setColor(QPalette.WindowText, Qt.white)
            palette.setColor(QPalette.Base, QColor(20, 40, 60))
            palette.setColor(QPalette.AlternateBase, QColor(40, 80, 120))
            palette.setColor(QPalette.Text, Qt.white)
            palette.setColor(QPalette.Button, QColor(30, 60, 90))
            palette.setColor(QPalette.ButtonText, Qt.white)
            palette.setColor(QPalette.Highlight, QColor(100, 160, 220))
            palette.setColor(QPalette.HighlightedText, Qt.black)
            
        elif theme == "green":
            palette.setColor(QPalette.Window, QColor(40, 80, 60))
            palette.setColor(QPalette.WindowText, Qt.white)
            palette.setColor(QPalette.Base, QColor(25, 50, 35))
            palette.setColor(QPalette.AlternateBase, QColor(60, 100, 80))
            palette.setColor(QPalette.Text, Qt.white)
            palette.setColor(QPalette.Button, QColor(40, 80, 60))
            palette.setColor(QPalette.ButtonText, Qt.white)
            palette.setColor(QPalette.Highlight, QColor(80, 160, 120))
            palette.setColor(QPalette.HighlightedText, Qt.black)
            
        elif theme == "purple":
            palette.setColor(QPalette.Window, QColor(50, 40, 80))
            palette.setColor(QPalette.WindowText, Qt.white)
            palette.setColor(QPalette.Base, QColor(35, 25, 60))
            palette.setColor(QPalette.AlternateBase, QColor(65, 50, 100))
            palette.setColor(QPalette.Text, Qt.white)
            palette.setColor(QPalette.Button, QColor(50, 40, 80))
            palette.setColor(QPalette.ButtonText, Qt.white)
            palette.setColor(QPalette.Highlight, QColor(142, 45, 197))
            palette.setColor(QPalette.HighlightedText, Qt.white)
        
        QApplication.instance().setPalette(palette)

    def apply_layout(self, layout_id):
        self.left_panel.setVisible(True)
        self.right_panel.setVisible(True)

        center_widget = None
        for i in range(self.splitter.count()):
            widget = self.splitter.widget(i)
            if widget not in (self.left_panel, self.right_panel):
                center_widget = widget
                break

        if not center_widget:
            if self.splitter.count() > 1:
                center_widget = self.splitter.widget(1)
            else:
                self.log("Error: Center content not found")
                return

        if layout_id == "default":
            order = [self.left_panel, center_widget, self.right_panel]
            sizes = [200, 800, 300]
        
        elif layout_id == "left":
            order = [center_widget, self.left_panel, self.right_panel]
            sizes = [800, 200, 300]
            
        elif layout_id == "right":
            order = [self.left_panel, self.right_panel, center_widget]
            sizes = [300, 200, 800]
            
        elif layout_id == "vertical":
            self.splitter.setOrientation(Qt.Vertical)
            order = [self.left_panel, center_widget, self.right_panel]
            sizes = [200, 600, 200]
            self.log("Vertical layout applied")
            
        elif layout_id == "maximized":
            self.left_panel.setVisible(False)
            self.right_panel.setVisible(False)
            order = [center_widget]
            sizes = [1440]
            self.log("Maximized view mode")
        else:
            order = [self.left_panel, center_widget, self.right_panel]
            sizes = [200, 800, 300]

        # Rearrange widgets
        for index, widget in enumerate(order):
            current_index = self.splitter.indexOf(widget)
            if current_index != index:
                self.splitter.insertWidget(index, widget)
        
        self.splitter.setSizes(sizes)

    def toggle_cache(self, state):
        if self._prevent_duplicate_events:
            return
            
        self._prevent_duplicate_events = True
    
        new_cache_state = self.cache_checkbox.isChecked()
    
        if new_cache_state:
            self._handle_enable_cache()
        else:
            self._handle_disable_cache()
    
        self.schedule_reload()
        self._prevent_duplicate_events = False

    def _handle_enable_cache(self):
        if self._suppress_cache_enable_warning:
            self.use_cache = True
            self._update_cache_state()
            return

        msg = QMessageBox(self)
        msg.setWindowTitle("Enable Cache")
        msg.setText("Enabling cache will regenerate cached images.\nThis may take some time.")
        msg.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        msg.setDefaultButton(QMessageBox.No)
    
        dont_ask = QCheckBox("Don't ask me again", msg)
        msg.setCheckBox(dont_ask)
    
        reply = msg.exec_()
    
        if reply == QMessageBox.Yes:
            if dont_ask.isChecked():
                self._suppress_cache_enable_warning = True
            self.use_cache = True
            self._update_cache_state()
        else:
            self.cache_checkbox.setChecked(False)
    
    def _handle_disable_cache(self):
        if self._suppress_cache_disable_warning:
            self.use_cache = False
            self._update_cache_state()
            return

        msg = QMessageBox(self)
        msg.setWindowTitle("Disable Cache")
        msg.setText("Disabling cache will use original images directly.\nThis requires more system resources.")
        msg.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        msg.setDefaultButton(QMessageBox.No)
    
        dont_ask = QCheckBox("Don't ask me again", msg)
        msg.setCheckBox(dont_ask)
    
        reply = msg.exec_()
    
        if reply == QMessageBox.Yes:
            if dont_ask.isChecked():
                self._suppress_cache_disable_warning = True
            self.use_cache = False
            self._update_cache_state()
        else:
            self.cache_checkbox.setChecked(True)

    def _update_cache_state(self):
        self.log(f"Cache {'enabled' if self.use_cache else 'disabled'}")
    
        self.progressive_checkbox.setEnabled(not self.use_cache)
    
        if self.use_cache:
            self.progressive_rendering = False
            self.progressive_checkbox.setChecked(False)
    
        if self.use_cache and self.current_original:
            self.process_file(self.current_original)

    def toggle_progressive_rendering(self, state):
        if self._prevent_duplicate_events:
            return
            
        self._prevent_duplicate_events = True
        
        self.progressive_rendering = self.progressive_checkbox.isChecked()
        self.log(f"Progressive rendering {'enabled' if self.progressive_rendering else 'disabled'}")
        
        if not self.use_cache:
            self.schedule_reload()
        self._prevent_duplicate_events = False

    def handle_quality_change(self, value):
        scale_map = {
            1: 0.25,
            2: 0.5,
            3: 1.0
        }

        self.current_quality_level = scale_map[value]

        if self.current_quality_level.is_integer():
            quality_str = str(int(self.current_quality_level))
        else:
            quality_str = f"{self.current_quality_level:.2f}".rstrip('0').rstrip('.')
            if quality_str == '':
                quality_str = '0'
    
        self.quality_label.setText(quality_str)

        self.schedule_reload()

    def schedule_reload(self):
        if self._reload_timer and self._reload_timer.isActive():
            self._reload_timer.stop()
            
        if self.current_base:
            self._reload_timer = QTimer.singleShot(500, self.load_current_image)

    def clear_cache(self):
        self.log("Clearing cache...")
        try:
            cache_path = Path(self.cache_dir)
            if cache_path.exists():
                # Count files before clearing
                files = list(cache_path.glob('*'))
                file_count = len(files)
                
                # Remove all files
                for file in files:
                    if file.is_file():
                        file.unlink()
                        
                self.log(f"Cleared {file_count} cached files")
                self.status_bar.showMessage(f"Cache cleared ({file_count} files)")
                
                # Update cache usage bar
                self.cache_usage_bar.setValue(0)
            else:
                self.log("Cache directory does not exist")
        except Exception as e:
            self.log(f"Error clearing cache: {str(e)}")

    def log(self, msg):
        if self.is_closing:
            return
            
        try:
            if hasattr(self, 'log_console'):
                self.log_console.append(msg)
                self.log_console.verticalScrollBar().setValue(
                    self.log_console.verticalScrollBar().maximum()
                )
        except RuntimeError:
            pass
        logging.info(msg)

    def populate_file_list(self):
        self.file_list.clear()
        p = Path(self.input_dir)
        if p.exists():
            files = list(p.glob('*.tif')) + list(p.glob('*.tiff'))
            if not files:
                self.file_list.addItem('No TIFF files found')
                return
                
            for f in files:
                it = QListWidgetItem(f.name)
                it.setData(Qt.UserRole, str(f))
                self.file_list.addItem(it)
        else: 
            self.file_list.addItem('Directory not found')

    def file_item_double_clicked(self, item):
        file_path = item.data(Qt.UserRole)
        if file_path:
            self.process_file(file_path)

    def choose_folder(self):
        d = QFileDialog.getExistingDirectory(self, 'Select Folder', self.input_dir)
        if d: 
            self.input_dir = d
            self.input_dir_label.setText(d)
            self.populate_file_list()
            self.log(f'Selected folder: {d}')
            self.status_bar.showMessage(f"Folder: {d}")

    def choose_file(self):
        p, _ = QFileDialog.getOpenFileName(
            self, 
            'Open TIFF File', 
            self.input_dir, 
            'TIFF Files (*.tif *.tiff)'
        )
        if p: 
            self.process_file(p)

    def process_file(self, fp):
        self.log(f'Processing file: {fp}')
        self.status_bar.showMessage(f"Processing: {Path(fp).name}...")
        self.current_original = fp

        if not self.use_cache:
            self.current_base = Path(fp).stem
            self.current_zoom = 1.0
            self.slider.setValue(100)
            self.load_current_image()
            self.log(f'Loaded directly: {fp}')
            self.status_bar.showMessage(f"Loaded: {Path(fp).name}")
            self.reset_view()
            return

        self.log(f'Starting cache generation: {fp}')
        self.status_bar.showMessage(f"Caching: {Path(fp).name}...")
        
        if self.active_worker:
            self.active_worker.cancel()
        if self.active_thread and self.active_thread.isRunning():
            self.active_thread.quit()
            self.active_thread.wait(2000)
        
        wk = cache_worker_factory(os.path.dirname(fp), self.cache_dir)
        th = QThread(self)
        self.active_worker = wk
        self.active_thread = th
        
        wk.moveToThread(th)
        
        wk.progress.connect(self.log, Qt.QueuedConnection)
        wk.cache_activity.connect(self.log, Qt.QueuedConnection)
        wk.finished.connect(self._after_cache, Qt.QueuedConnection)
        
        th.started.connect(wk.run)
        wk.finished.connect(th.quit)
        th.finished.connect(th.deleteLater)
        wk.finished.connect(wk.deleteLater)
        
        th.start()

    def _after_cache(self, success):
        if self.is_closing or not success or not self.current_original:
            return
            
        self.current_base = Path(self.current_original).stem
        self.current_zoom = 0.25
        self.slider.setValue(25)
        self.load_current_image()
        self.log(f'Completed: {self.current_original}')
        self.status_bar.showMessage(f"Loaded: {self.current_base}")
        self.active_worker = None
        self.active_thread = None
        self.reset_view()

    def load_current_image(self):
        if not self.current_base or self.is_closing: 
            return
        
        if self.use_cache:
            quality_str = f"{self.current_quality_level:.2f}".rstrip('0').rstrip('.')
            if quality_str.endswith('.'):
                quality_str = quality_str[:-1]
                self.reset_view()
            if self.current_quality_level == 1.0:
                file_path = Path(self.cache_dir) / f'{self.current_base}_x1.0.png'
                self.reset_view()
                if not file_path.exists():
                    file_path = Path(self.cache_dir) / f'{self.current_base}_0.png'
                    self.reset_view()
            else:
                file_path = Path(self.cache_dir) / f'{self.current_base}_x{quality_str}.png'
                self.reset_view()
            if not file_path.exists():
                file_path = Path(self.cache_dir) / f'{self.current_base}_x1.0.png'
                self.reset_view()
        else:
            file_path = Path(self.current_original)
            self.reset_view()
        
        try:
            if self.use_cache:
                pixmap = QPixmap(str(file_path))
            else:
                with Image.open(file_path) as img:
                    if self.current_quality_level < 1.0:
                        new_width = int(img.width * self.current_quality_level)
                        new_height = int(img.height * self.current_quality_level)
                        img = img.resize((new_width, new_height), Image.LANCZOS)
                    
                    qimg = ImageQt.ImageQt(img.convert('RGBA'))
                    pixmap = QPixmap.fromImage(qimg)
            
            preserve = self.graphics_view.scene() and self.graphics_view.scene().items()
            self.graphics_view.set_image(pixmap, preserve, self.current_quality_level, not self.use_cache)
        
            self.log(f'Loaded: {file_path.name} (Quality: {self.current_quality_level})')
            self.reset_view()
            self.status_bar.showMessage(f"Loaded: {file_path.name}")
        except Exception as e:
            self.log(f"Error loading image: {str(e)}")
            self.status_bar.showMessage(f"Error: {str(e)}")

    def confirm_load_original(self):
        if (not self.current_original or 
            self.graphics_view.using_original or 
            self.is_closing or 
            not self.use_cache):
            return
            
        reply = QMessageBox.question(
            self,
            "High Resolution Warning",
            "Are you sure you want to load the full resolution TIFF?\n"
            "This may require significant system resources.",
            QMessageBox.Yes | QMessageBox.No
        )
        
        if reply == QMessageBox.Yes:
            self.load_original_tiff()
        else:
            self.graphics_view.zoom_factor = self.graphics_view.max_zoom_threshold - 0.1
            self.graphics_view.resetTransform()
            self.graphics_view.scale(self.graphics_view.zoom_factor, self.graphics_view.zoom_factor)

    def load_original_tiff(self):
        if not self.current_original or self.is_closing:
            return
            
        try:
            progress = QProgressDialog(
                "Loading original TIFF...", 
                "Cancel", 
                0, 
                0, 
                self
            )
            progress.setWindowTitle("Loading High Resolution")
            progress.setWindowModality(Qt.WindowModal)
            progress.setCancelButton(None)
            progress.show()
            QApplication.processEvents()
            
            self.log(f"Loading original TIFF: {Path(self.current_original).name}")
            self.status_bar.showMessage("Loading original TIFF...")
            
            with Image.open(self.current_original) as img:
                qimg = ImageQt.ImageQt(img.convert('RGBA'))
                pixmap = QPixmap.fromImage(qimg)
            
            preserve = self.graphics_view.scene() and self.graphics_view.scene().items()
            self.graphics_view.set_image(pixmap, preserve, 0.25, True)
            
            self.log("Loaded original TIFF at full resolution")
            self.status_bar.showMessage(f"Original TIFF: {Path(self.current_original).name}")
            
        except Exception as e:
            self.log(f"Error loading original TIFF: {str(e)}")
            self.status_bar.showMessage(f"TIFF load failed: {str(e)}")
        finally:
            progress.close()

    def handle_zoom_change(self, zoom_factor):
        if self.is_closing:
            return
        try:
            zoom_str = f"{zoom_factor:.2f}".rstrip('0').rstrip('.')
            if zoom_str.endswith('.'):
                zoom_str = zoom_str[:-1]
            self.status_bar.showMessage(f"Zoom: {zoom_str}x")
        except RuntimeError:
            pass

    def adjust_slider(self, d): 
        self.slider.setValue(max(25, min(100, self.slider.value() + d)))
        
    def reset_view(self):
        if self.graphics_view.scene() and self.graphics_view.scene().items():
            self.graphics_view.fitInView(
                self.graphics_view.scene().itemsBoundingRect(), 
                Qt.KeepAspectRatio
            )
            self.graphics_view.zoom_factor = 0.25
            self.graphics_view.zoomChanged.emit(0.25)
            self.log("View reset to fit image")

    def load_preview_images(self):
        if self.current_base or self.is_closing: 
            self.reset_view()
            return
            
        for path in (self.latest_path, self.pwards_path):
            if path.exists():
                pix = QPixmap(str(path))
                self.graphics_view.set_image(pix)
                self.log(f'Loaded preview: {path.name}')
                self.status_bar.showMessage(f"Preview: {path.name}")
                self.reset_view()
                break

    def refresh_image(self): 
        self.load_preview_images()
        if self.current_original:
            self.process_file(self.current_original)

    def run_debug_cache(self):
        files = list(Path(self.input_dir).glob('*.tif')) + list(Path(self.input_dir).glob('*.tiff'))
        if files: 
            self.process_file(str(files[0]))
        else:
            self.log("No TIFF files found for debugging")


if __name__ == '__main__':
    app = QApplication(sys.argv)
    app.setStyleSheet('''
        QMainWindow, QWidget { 
            background: #222; 
            color: #EEE;
        }
        QSplitter::handle { 
            background: #444; 
        }
        QGroupBox {
            border: 1px solid #444;
            border-radius: 5px;
            margin-top: 1ex;
            font-weight: bold;
        }
        QGroupBox::title {
            subcontrol-origin: margin;
            left: 10px;
            padding: 0 3px 0 3px;
            color: #BBB;
        }
        QTabWidget::pane {
            border-top: 1px solid #444;
        }
        QSlider::groove:horizontal {
            height: 8px;
            background: #333;
            border-radius: 4px;
        }
        QSlider::handle:horizontal {
            background: #5D8AA8;
            width: 16px;
            margin: -4px 0;
            border-radius: 8px;
        }
        QProgressDialog {
            background: #333;
            color: #EEE;
            border: 1px solid #555;
        }
        QProgressBar {
            border: 1px solid #555;
            border-radius: 3px;
            text-align: center;
        }
        QProgressBar::chunk {
            background: #5D8AA8;
            border-radius: 2px;
        }
        QComboBox {
            border: 1px solid #555;
            border-radius: 3px;
            padding: 3px;
            background: #333;
            min-width: 6em;
        }
        QComboBox::drop-down {
            border: none;
        }
        QComboBox::down-arrow {
            image: none;
            border-left: 5px solid transparent;
            border-right: 5px solid transparent;
            border-top: 5px solid white;
        }
        QSpinBox {
            border: 1px solid #555;
            border-radius: 3px;
            padding: 3px;
            background: #333;
        }
        
        /* Fix for checkboxes */
        QCheckBox {
            spacing: 5px;
            color: #EEE;
        }
        QCheckBox::indicator {
            width: 16px;
            height: 16px;
        }
        QCheckBox::indicator:unchecked {
            border: 1px solid #777;
            background: #333;
        }
        QCheckBox::indicator:checked {
            border: 1px solid #777;
            background: #5D8AA8;
        }
        QCheckBox::indicator:disabled {
            border: 1px solid #444;
            background: #222;
        }
        
        /* Fix for radio buttons */
        QRadioButton {
            spacing: 5px;
            color: #EEE;
        }
        QRadioButton::indicator {
            width: 16px;
            height: 16px;
        }
        QRadioButton::indicator::unchecked {
            border: 1px solid #777;
            border-radius: 8px;
            background: #333;
        }
        QRadioButton::indicator:checked {
            border: 1px solid #777;
            border-radius: 8px;
            background: #5D8AA8;
        }
        QRadioButton::indicator:disabled {
            border: 1px solid #444;
            background: #222;
        }
    ''')
    window = MainUI()
    window.show()
    sys.exit(app.exec())