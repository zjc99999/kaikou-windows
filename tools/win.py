"""Windows 启动器：在加载业务脚本前先注入 MLX→PyTorch 兼容层。

用法（把原来的 `python tools/xxx.py` 换成 `python tools/win.py xxx.py`）：
    python tools/win.py voice.py script.txt out --takes 4
    python tools/win.py timeline.py script.txt vo out.json
    python tools/win.py ref_prep.py ...
    python tools/win.py recorder/server.py ...
    python tools/win.py doctor.py

兼容层映射到本机 ComfyUI 的模型与 Python 环境；所有参数原样透传给业务脚本。
"""
import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mlx_compat  # noqa: F401  —— import 即注入 sys.modules

if len(sys.argv) < 2:
    print(__doc__)
    sys.exit(1)

script = sys.argv[1]
if not Path(script).is_absolute():
    script = str(HERE / script)
sys.argv = [script] + sys.argv[2:]
runpy.run_path(script, run_name="__main__")
