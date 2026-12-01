# -*- mode: python ; coding: utf-8 -*-
"""精简打包：python -m PyInstaller build_exe.spec --noconfirm --clean

与旧版的区别（旧版单是分析依赖就跑了 80+ 分钟、成品 500MB+）：
  * 不再 collect_all('akshare'/'matplotlib') 全量收集。实测 import akshare 只会额外
    拉起 pyarrow，而 plotly/panel/bokeh/skimage/sklearn/scipy/sphinx 全是 collect_all
    扫描进来、运行时根本用不到的冗余。
  * 依赖交给 PyInstaller 的 import 图自动跟随，只人工排除确定用不到的大库。
  * forced_flow_system.engine.index_metrics 是自带 argparse 的独立脚本（且相对导入
    指向不存在的 engine.data_sources），没有任何模块 import 它，故排除。

产物：dist/被动资金流工作站/被动资金流工作站.exe（onedir，启动快、稳定）。
注意：data/ 不打包，运行时放在 exe 同级，或设环境变量 FORCED_FLOW_DATA_ROOT，或在设置页指定。
"""
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

block_cipher = None
ROOT = Path(SPECPATH).resolve()  # spec 所在目录 = 项目根

datas, binaries, hiddenimports = [], [], []

# 本项目子模块：tools/ 里的抓取入口都是函数内延迟 import，需要显式带上
hiddenimports += [
    m for m in collect_submodules('forced_flow_system')
    if not m.endswith('engine.index_metrics')
]

hiddenimports += [
    'matplotlib.backends.backend_qtagg',
    'akshare', 'baostock',
    'pandas', 'numpy', 'requests', 'openpyxl', 'lxml', 'bs4',
    'structural_strategy.data_sources.ifind_http',
]

# akshare 运行时会读包内 data/*.json、*.js（约 1.7MB）
datas += collect_data_files('akshare')

excludes = [
    # 文档 / 测试链
    'sphinx', 'sphinxcontrib', 'docutils', 'pytest', '_pytest',
    'matplotlib.tests', 'matplotlib.sphinxext', 'numpy.tests', 'pandas.tests',
    # 实测不会被 import 的重库（import akshare/pandas/pyarrow 后均未加载）
    'scipy', 'sklearn', 'plotly', 'panel', 'bokeh', 'skimage', 'statsmodels',
    'botocore', 'boto3', 's3fs', 'distributed', 'tables', 'h5py', 'mypy', 'mypy_extensions',
    'numba', 'llvmlite', 'cv2', 'tensorflow', 'torch', 'dask', 'xarray',
    'IPython', 'jupyter', 'jupyter_client', 'jupyter_core', 'notebook',
    'nbformat', 'nbconvert', 'qtconsole',
    # 其他 GUI 框架
    'tkinter', 'PyQt4', 'PyQt5', 'PyQt6', 'wx',
    # PySide6 未使用的重量级模块
    'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'PySide6.QtWebEngineQuick',
    'PySide6.QtWebEngine', 'PySide6.QtPdf', 'PySide6.QtPdfWidgets',
    'PySide6.Qt3DCore', 'PySide6.Qt3DRender', 'PySide6.Qt3DInput', 'PySide6.Qt3DLogic',
    'PySide6.Qt3DAnimation', 'PySide6.Qt3DExtras',
    'PySide6.QtCharts', 'PySide6.QtDataVisualization',
    'PySide6.QtMultimedia', 'PySide6.QtMultimediaWidgets', 'PySide6.QtSpatialAudio',
    'PySide6.QtQuick', 'PySide6.QtQuick3D', 'PySide6.QtQuickWidgets', 'PySide6.QtQml',
    'PySide6.QtQuickControls2', 'PySide6.QtDesigner', 'PySide6.QtHelp',
    'PySide6.QtSql', 'PySide6.QtTest', 'PySide6.QtBluetooth', 'PySide6.QtNfc',
    'PySide6.QtPositioning', 'PySide6.QtLocation', 'PySide6.QtSensors',
    'PySide6.QtSerialPort', 'PySide6.QtSerialBus', 'PySide6.QtWebSockets',
    'PySide6.QtWebChannel', 'PySide6.QtRemoteObjects', 'PySide6.QtScxml',
    'PySide6.QtStateMachine', 'PySide6.QtTextToSpeech', 'PySide6.QtHttpServer',
    'PySide6.QtNetworkAuth', 'PySide6.QtOpenGL', 'PySide6.QtOpenGLWidgets',
    'PySide6.QtUiTools', 'PySide6.QtConcurrent', 'PySide6.QtDBus',
]

a = Analysis(
    ['forced_flow_system/desktop/__main__.py'],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
# 二进制定向过滤：excludes 只挡 Python 模块，挡不住 PySide6 的 hook 顺带收进来的 Qt DLL。
# 本程序只有 QtWidgets（栅格绘制），Quick/Qml/Pdf/软件 OpenGL 兜底都用不到。
_DROP_BINARIES = (
    'opengl32sw.dll', 'Qt6Quick', 'Qt6Qml', 'Qt6Pdf',
    'Qt6VirtualKeyboard', 'Qt6Designer', 'Qt6Charts', 'Qt6Multimedia',
)
a.binaries = [
    b for b in a.binaries
    if not any(tag in Path(b[0]).name for tag in _DROP_BINARIES)
]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name='被动资金流工作站',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe, a.binaries, a.zipfiles, a.datas,
    strip=False, upx=False, upx_exclude=[],
    name='被动资金流工作站',
)
