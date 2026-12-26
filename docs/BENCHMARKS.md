# Benchmark record
**No results exist for the target server yet.** Nothing in Stratum assumes a speed for it. Run each benchmark in Settings, AI, or as below, and copy the figures here.

Expected fit on a GTX 1080 (8 GB), to be confirmed: a 7B or 8B model at Q4 with an 8k context, or Whisper small or medium at INT8, one at a time. A 14B model needs the processor as well, so it is for overnight work.

```bash
docker compose exec worker-gpu stratum benchmark --provider ollama --model qwen2.5:7b
```
```bash
docker compose exec worker-gpu stratum benchmark --provider whisper --model small --audio /var/lib/stratum/benchmark/speech.wav
```
For Whisper, use at least two minutes of your own voice reading invented text, saved as WAV. Live transcription needs a real-time factor of 0.5 or lower.

| Date | Model | Card or processor | Driver | Time to first word | Tokens a second | Real-time factor | Peak VRAM | Quality checks | Decision |
|---|---|---|---|---|---|---|---|---|---|
| | | | | | | | | | |

## Synthetic load
Beyond single models, record: transcription of a one-hour file while the screens are in use; search time with 10,000 passages; the time and size of a nightly backup.
