# Speech-recognition evaluation (T06)

Measures how well live calls are heard: word error rate (WER), invented text on silence, latency
and GPU memory, per Whisper model and setting. Nothing here runs in the normal test suite; the
unit tests for the filters are in `tests/test_stt_accuracy.py`.

| File | What it is |
|---|---|
| `sentences.json` | The reference sentences (what the customer really says) |
| `build_set.py` | Builds the synthetic set: 4 local voices × 16 sentences × phone conditions, plus clips with no speech |
| `run_eval.py` | Benchmarks **one** model per run with the production transcription code and prompt |
| `wer.py` | Word error rate with light normalisation |
| `audio/`, `results/`, `recordings/` | Generated / private, not committed |

## Synthetic set

```
cd backend
# needs the backend running (for its TTS voices) and a login token in a file
.venv/Scripts/python.exe -m tests.stt_eval.build_set --token-file <token file>
# stop the backend first so the GPU has room; Ollama may keep running
.venv/Scripts/python.exe -m tests.stt_eval.run_eval --model small --configs prod,noprompt,novad
```

Conditions: `clean16` (wideband, G.722), `tel8` (8 kHz A-law, like MicroSIP with PCMA/PCMU and
every telephone trunk), `tel8_noise` (+ background voices and hiss, ~10 dB SNR), `tel8_quiet`
(-34 dBFS), speed 0.85× / 1.2×, and eight `no_speech` clips whose right answer is empty.

**Limit:** the voices are synthetic and American. The set tests the pipeline, the models and the
filters. It cannot test a Pakistani accent, a real microphone or MicroSIP's echo canceller: for
that, use real recordings.

## Real recordings (only with the speaker's consent)

1. Add to the root `.env`:

   ```
   STT_CAPTURE_DIR=backend/tests/stt_eval/recordings
   ```

   Restart the backend. Every live utterance is then saved as a 16 kHz WAV, exactly as Whisper
   receives it, with a JSON of what was heard.
2. Make a test call and read the sentences of `sentences.json` in order, one at a time, with a
   pause after each. Add your own: different speeds, softly, with a TV or fan on, and in Urdu.
3. Write the references into `recordings/manifest.json` in the same format as
   `audio/manifest.json` (`id`, `file`, `reference`, `voice`, `condition`).
4. Run `run_eval.py --set tests/stt_eval/recordings/manifest.json --model <model>`.
5. **Remove `STT_CAPTURE_DIR` again afterwards** and delete the recordings when done: they are
   voice recordings of a person.
