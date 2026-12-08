"""Look of the dashboard: a dark theme, the colours of each source and the style sheet (QSS) of Qt.

DashboardColors is the palette of the Qt widgets and the reference for every view, so they all speak
the same language: green = ArUco, orange = colour only, cyan = both detectors, grey = lost (ghost),
yellow = selected. The picture (imageDrawing, BGR) and the 3D twin (twinPanel, RGBA from 0 to 1)
keep the same colours in their own format: change them there too.
"""

import pyqtgraph as pg
from pyqtgraph.Qt import QtCore, QtWidgets


# Colours of the dashboard, as #rrggbb. Class attributes, not globals (team rule). Never created:
# its attributes are read.
class DashboardColors:
    background: str = "#111318"
    panel: str = "#1a1d24"
    raised: str = "#232733"
    border: str = "#2c3240"
    text: str = "#e6e8ee"
    muted: str = "#8a93a6"
    accent: str = "#22c3e6"
    good: str = "#4cd964"
    warning: str = "#ffb340"
    bad: str = "#ff5a52"

    # Who found each stone
    aruco: str = "#4cd964"
    color: str = "#ff9500"
    both: str = "#22c3e6"

    # Beacon map: seen floor, unknown floor, piles with an exact count and with a lower bound
    floorSeen: str = "#d0e5de"
    floorUnknown: str = "#5c666e"
    pileExact: str = "#ecab48"
    pileLowerBound: str = "#efcfa1"
    pileEdge: str = "#4b371f"
    pileText: str = "#171c21"


# The Qt application with the dark theme: Fusion style and the style sheet (QSS, like CSS) of
# every widget. Called once by main, before any window.
def createDashboardApplication() -> QtWidgets.QApplication:
    # 1. Create the Qt application and set up pyqtgraph. The OpenGL contexts are shared because
    #    pyqtgraph reuses shader programs after a robot window has been closed. row-major: the
    #    images are numpy arrays (row, column), as OpenCV gives them, not transposed
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    application = pg.mkQApp("Vision dashboard")
    pg.setConfigOptions(antialias=True, imageAxisOrder="row-major")

    # 2. Apply the style sheet, with the colours of DashboardColors
    colors = DashboardColors
    styleSheet: str = f"""
    /* Base and toolbar */
    QWidget {{ background: {colors.background}; color: {colors.text}; font-size: 13px; }}
    QToolBar {{ background: {colors.panel}; border: none; border-bottom: 1px solid {colors.border};
               spacing: 6px; padding: 6px; }}
    QLabel {{ background: transparent; }}
    QToolBar QLabel {{ color: {colors.muted}; padding: 0 4px; }}

    /* Buttons and drop-down lists */
    QToolButton, QPushButton {{ background: {colors.raised}; border: 1px solid {colors.border};
                               border-radius: 6px; padding: 5px 12px; }}
    QToolButton:hover, QPushButton:hover {{ border-color: {colors.accent}; }}
    QToolButton:checked, QPushButton:checked {{ background: {colors.accent};
                                               color: {colors.background};
                                               border-color: {colors.accent}; font-weight: bold; }}
    QComboBox {{ background: {colors.raised}; border: 1px solid {colors.border}; border-radius: 6px;
                padding: 4px 8px; }}

    /* Panels, and the status cards (#card, #cardTitle, #cardValue are set by StatusCards) */
    QGroupBox {{ background: {colors.panel}; border: 1px solid {colors.border}; border-radius: 8px;
                margin-top: 14px; padding: 10px 8px 8px 8px; font-weight: bold; }}
    QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px;
                       color: {colors.accent}; }}
    QFrame#card {{ background: {colors.panel}; border: 1px solid {colors.border};
                  border-radius: 8px; }}
    QLabel#cardTitle {{ background: transparent; color: {colors.muted}; font-size: 11px; }}
    QLabel#cardValue {{ background: transparent; font-size: 18px; font-weight: bold; }}

    /* Table of stones */
    QTableWidget {{ background: {colors.panel}; border: 1px solid {colors.border};
                   border-radius: 8px; gridline-color: {colors.border};
                   selection-background-color: {colors.raised}; }}
    QHeaderView::section {{ background: {colors.raised}; color: {colors.muted}; border: none;
                           padding: 5px; }}

    /* Sliders, splitters and status bar */
    QSlider::groove:horizontal {{ height: 6px; background: {colors.raised}; border-radius: 3px; }}
    QSlider::handle:horizontal {{ background: {colors.accent}; width: 14px; margin: -5px 0;
                                 border-radius: 7px; }}
    QSplitter::handle {{ background: {colors.border}; }}
    QStatusBar {{ background: {colors.panel}; color: {colors.muted};
                 border-top: 1px solid {colors.border}; }}
    """
    application.setStyle("Fusion")
    application.setStyleSheet(styleSheet)
    return application
