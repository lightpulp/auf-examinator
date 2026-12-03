"""Settings for the AI exam checker. Change values here, not in the code."""
import os

# Ollama model used for reading scans, checking answers and item analysis.
# qwen3-vl:8b can read images. (qwen3:8b is text-only and cannot read scans.)
MODEL = os.getenv("CHECKER_MODEL", "qwen3-vl:8b")
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")

# Let the model "think" before writing the item analysis (slower, better reasoning).
ANALYSIS_THINK = True
# Let the model "think" before reading the answer key / a student's paper. Much slower; may help
# with messy handwriting. Can also be switched on in the UI's sidebar.
READ_THINK = False

# Scanner
# Use the scanner whose name contains this text. Windows may also list old printers/scanners,
# so we pick the Epson by name. Set CHECKER_SCANNER to "" to use any scanner.
SCANNER_NAME = os.getenv("CHECKER_SCANNER", "EPSON")
SCAN_DPI = 300          # 300 is good for handwriting
SCAN_GRAYSCALE = True

# Images are shrunk to this many pixels on the long side before going to the model.
MAX_IMAGE_SIDE = 1600

# Where exams, scans, results and reports are saved.
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
SYLLABUS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "syllabus.json")

# Checking
# Identification answers this close to the key (0-100) count as a spelling slip.
FUZZY_THRESHOLD = 85
# True  = send EVERY answered item to the AI for checking.
# False = exact/letter matches are checked by rules; only unclear answers go to the AI.
AI_CHECK_ALL = False
