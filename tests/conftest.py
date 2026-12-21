"""Las pruebas nunca llaman a servicios reales de IA ni leen las claves guardadas en el .env del proyecto."""

import os
import tempfile
from pathlib import Path

for _k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "MISTRAL_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "VIGIA_OLLAMA_MODELO"):
    os.environ.pop(_k, None)
os.environ["VIGIA_ENV_FILE"] = str(Path(__file__).resolve().parent / "_no_existe.env")
os.environ["VIGIA_OLLAMA"] = "0"
os.environ["VIGIA_ORIGINALES_DIR"] = tempfile.mkdtemp(prefix="vigia-originales-")  # los pantallazos de prueba no van a ~/.vigia
for _k in ("VIGIA_AL_DIA", "VIGIA_ABIERTOS"):  # las pruebas no descargan nada por su cuenta
    os.environ.setdefault(_k, "0")
