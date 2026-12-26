import { sha256 } from "@noble/hashes/sha2.js";
import { bytesToHex } from "@noble/hashes/utils.js";
import { post, raw } from "./api";

/** Upload a recording in checked pieces. Choosing the same file again carries on from the last piece that arrived. */
export async function importRecording(meetingId: string, file: File, chunkBytes: number, progress: (part: number) => void) {
  const upload_key = bytesToHex(sha256(new TextEncoder().encode(`${meetingId}|${file.name}|${file.size}|${file.lastModified}`))).slice(0, 40);
  const { recording, received } = await post("/meetings/{id}/recordings", { id: meetingId }, { upload_key, track: "import", filename: file.name } as never);
  if (recording.status === "verified") return recording;
  const have = new Set(received);
  const total = Math.max(1, Math.ceil(file.size / chunkBytes));
  const whole = sha256.create();
  for (let n = 0; n < total; n++) {
    const piece = new Uint8Array(await file.slice(n * chunkBytes, (n + 1) * chunkBytes).arrayBuffer());
    whole.update(piece);
    if (!have.has(n)) await raw("PUT", "/recordings/{id}/chunks/{n}", { params: { id: recording.id, n }, body: new Blob([piece]), headers: { "X-Chunk-Sha256": bytesToHex(sha256(piece)), "Content-Type": "application/octet-stream" } });
    progress((n + 1) / total);
  }
  return post("/recordings/{id}/complete", { id: recording.id }, { total_chunks: total, sha256: bytesToHex(whole.digest()) });
}
