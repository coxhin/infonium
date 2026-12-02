from pathlib import Path

from huggingface_hub import snapshot_download

MODEL = "nvidia/Nemotron-3-Diarization"
REVISION = "52a432672732425e4c19765b9fec9b5810e6f4ba"
WEIGHTS = Path(__file__).parent / "weights"

if __name__ == "__main__":
    snapshot_download(
        MODEL,
        revision=REVISION,
        local_dir=WEIGHTS,
        allow_patterns=["*.json", "*.safetensors"],
        token=False,
    )
