"""Count unknown object classes reported by the world loader."""

from collections import Counter
import re


def count_missing_classes(log_text: str) -> dict[str, int]:
    return dict(Counter(re.findall(
        r"LoadObjects - Server is missing class[ \t]+(\S+)", log_text
    )))
