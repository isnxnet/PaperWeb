import io
import re
from functools import lru_cache
from threading import RLock


FORMULA = re.compile(r"(?<![\\$])\$\$([^$]{1,500})\$\$|\$([^$\r\n]{1,250})\$(?!\$)")
_MATH_LOCK = RLock()


@lru_cache(maxsize=96)
def math_png(expression: str, color: str) -> bytes:
    if not expression.strip() or len(expression) > 500 or "$" in expression:
        raise ValueError("Invalid math expression.")
    with _MATH_LOCK:
        from matplotlib import rc_context
        from matplotlib.font_manager import FontProperties
        from matplotlib.mathtext import math_to_image

        image = io.BytesIO()
        with rc_context({"text.usetex": False, "mathtext.fontset": "dejavusans"}):
            math_to_image("$" + expression.strip().replace("\n", " ") + "$", image,
                          prop=FontProperties(size=12.5), dpi=110, format="png", color=color)
        return image.getvalue()
