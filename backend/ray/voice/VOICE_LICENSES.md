# Voices and their licences

Checked 2026-12-22. Only ready-made voices are used. Ray does not clone anybody's voice.

## Pocket TTS (Kyutai)

| What | Licence | Where from |
|---|---|---|
| Code (`pocket-tts` 4.0.1) | MIT | https://github.com/kyutai-labs/pocket-tts |
| Model and ready-made voice files | CC BY 4.0 | https://huggingface.co/kyutai/pocket-tts-without-voice-cloning |

The repository above needs no sign-in. The other one, `kyutai/pocket-tts`, adds voice
cloning and asks you to accept terms; Ray does not use it. Kyutai lists prohibited uses,
including impersonating or cloning a voice without consent and presenting generated speech
as a real recording.

| Voice in Ray | Recording it was made from | Licence of the recording |
|---|---|---|
| Fantine | VCTK speaker p244 | CC BY 4.0 |
| Mary | VCTK speaker p333 | CC BY 4.0 |
| Charles | VCTK speaker p254 | CC BY 4.0 |
| Michael | VCTK speaker p360 | CC BY 4.0 |
| Peter | Voice-Zero `peter_yearsley` (LibriVox) | CC0 |

The licences of the recordings are stated per folder in
https://huggingface.co/kyutai/tts-voices/blob/main/README.md.

Attribution, required by CC BY 4.0: CSTR VCTK Corpus, Centre for Speech Technology
Research, University of Edinburgh (Yamagishi, Veaux, MacDonald). Pocket TTS by Kyutai.

Left out: `cosette` and `jean` (non-commercial only), and `giovanni`, `lola`, `juergen` and
`rafael` (no licence stated for their recordings).

## Kokoro

Model and voices `Kokoro-82M`: Apache-2.0, https://huggingface.co/hexgrad/Kokoro-82M.
Code `kokoro-onnx`: MIT.

## The Pocket TTS files

They go in `<voice_models_dir>/pocket/`, from
https://huggingface.co/kyutai/pocket-tts-without-voice-cloning, folder `languages/english`:

- `model.safetensors` and `embeddings/<voice>.safetensors` at revision
  `a7056f505a4a8ca72d8b5fb1440071d6f1a35739`
- `tokenizer.json` at revision `00eac05ed3d16bdc3f6b5d598874019c34a89214`
