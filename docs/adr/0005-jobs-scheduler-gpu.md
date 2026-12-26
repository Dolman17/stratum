# ADR-0005 Durable jobs, scheduler and GPU lease
- `jobs` in Postgres is the truth. Enqueueing writes the job and an `outbox` row in the caller's transaction. A Celery message only says "queue X has work"; the worker then claims the highest-priority due job with `FOR UPDATE SKIP LOCKED`. Lost or duplicated messages are therefore harmless.
- Failures retry with exponential backoff and jitter, then become `dead` and can be replayed by hand. Stale running jobs are recovered from their heartbeat.
- The scheduler holds a Postgres advisory lock, so only one is active. Times are evaluated in Europe/London. `schedule_runs` has a unique (schedule, occurrence) key, so a duplicate scheduler or a repeated autumn hour cannot run twice; catch-up is bounded.
- One row in `gpu_leases` holds a fencing token and heartbeat. Ollama and transcription both need it. Before switching workload the previous model is unloaded. External GPU load is detected through nvidia-smi and heavy jobs are deferred.
