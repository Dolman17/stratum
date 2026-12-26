# ADR-0001 Runtime versions and GTX 1080 compatibility
Status: accepted (Stage 0). Exact versions live in `uv.lock`, `package-lock.json` and `Cargo.lock`.

**Checked in the build environment:** Python 3.12, FastAPI, SQLAlchemy 2, Pydantic 2, Postgres 16 with pgvector, Redis 7, Node 22, React 19, Vite 8, TipTap 3, CTranslate2 4 (CPU compute types reported: int8, int8_float32, int16, float32), PyMuPDF, LibreOffice headless.

**Pascal (sm_61) constraints.** The GTX 1080 has no Tensor cores and no efficient FP16.
- CUDA 12.x is the last CUDA major release that supports Pascal; CUDA 13 removes it. NVIDIA driver branch 580 is the last to support it. Pin both: do not upgrade to driver 590+ or CUDA 13 images.
- Transcription compute type is `int8` or `float32`, never `float16`. The code refuses FP16 types when the device's compute capability is below 7.0.
- Whisper `small` or `medium` INT8 fits in 8GB. `large-v3` INT8 needs measuring on the host.
- 7B–8B Q4 language models fit fully in VRAM with a context near 4–8k tokens. A 14B model needs CPU offload and is for overnight use only.

**Consequence:** one heavy GPU job at a time (ADR-0005). No result here is a benchmark of the target machine. `stratum benchmark` must be run on it, and settings stay conservative until then.
