# Benchmark record
**No results exist for the target server yet.** Nothing in Stratum assumes a speed for it. Run each benchmark in Settings, AI and budget (Measure), or as below, and copy the figures here.

Expected fit on a GTX 1080 (8 GB), to be confirmed: a 7B or 8B model at Q4 with an 8k context, or Whisper small or medium at INT8, one at a time. A 14B model needs the processor as well, so it is for overnight work.

```bash
docker compose exec worker-gpu stratum benchmark --provider ollama --model qwen2.5:7b
```
```bash
docker compose exec -T worker-gpu sh -c 'mkdir -p /var/lib/stratum/benchmark && cat > /var/lib/stratum/benchmark/speech.wav' < speech.wav
```
```bash
docker compose exec worker-gpu stratum benchmark --provider whisper --model small --audio /var/lib/stratum/benchmark/speech.wav
```
For Whisper, use at least two minutes of your own voice reading invented text, saved as WAV. Live transcription needs a real-time factor of 0.5 or lower.

| Date | Model | Card or processor | Driver | Time to first word | Tokens a second | Real-time factor | Peak VRAM | Quality checks | Decision |
|---|---|---|---|---|---|---|---|---|---|
| | | | | | | | | | |

### Build machine, for comparison only
26 December 2026, 4 virtual processors (Intel Xeon, 2.1 GHz), 16 GB, no graphics card, invented text and computer-made speech. These prove that the software works. They say nothing about your server.

| Model | Result |
|---|---|
| whisper small, INT8 | Real-time factor 0.21 to 0.24 over 36 seconds. Live mode allowed. Wording almost exact |
| qwen2.5:3b | 10 to 12 tokens a second. Passed citation and extraction, **failed classification**. Its licence does not allow paid work: use qwen2.5:7b |
| bge-m3 | Passed. 0.26 seconds for three passages |

Computer-made speech is clearer than a real meeting. Expect more mistakes with real voices, accents, and people talking over each other.

## Synthetic load
Beyond single models, record: transcription of a one-hour file while the screens are in use; search time with 10,000 passages; the time and size of a nightly backup.
